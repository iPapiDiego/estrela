"""A client of `codex app-server` over stdio, on asyncio. No Qt and no SDK here.

The protocol is JSON-RPC without the «jsonrpc» field, one message per line. Three kinds come in: the answers to our
requests (`id`), notifications (`method`) and requests of the server (`id` and `method`, such as asking for an
approval), which must be answered. The ids of both sides are independent: `method` is what tells them apart.

Nothing of what goes through is ever logged: `account/login/start` carries an API key.
"""

import asyncio
import contextlib
import json
import os
import signal
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

from claude_panel import config
from claude_panel.core import providers
from claude_panel.system.bundle import APP_NAME

MAX_LINE_BYTES = 32 * 1024 * 1024  # as MAX_MESSAGE_BYTES of core/bridge.py: a capture is several MB in one line
TIMEOUT_S = 30
CLOSE_GRACE_S = 3  # for the process to end on its own before it is killed
_STDERR_TAIL = 2000  # what is kept of stderr, to say why the process died (a config.toml it does not take…)

NotificationCallback = Callable[[str, dict], None]
RequestHandler = Callable[[str, dict], Awaitable[object]]


class CodexError(Exception):
    """The app-server cannot answer (message for the user; never has a key in it)."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(providers.scrub(message))
        self.code = code


class CodexClient:
    """One `codex app-server` process. Every method is called from the same event loop.

    `on_notification(method, params)` is called in the loop, in the order they arrive. `on_request(method, params)`
    answers the requests of the server: what it returns is the result, and if it raises, the server gets an error;
    each runs in its own task, so one that waits for the user does not stop the reading. `on_closed()` is called
    once if the process ends without `close()`.
    """

    def __init__(
        self,
        on_notification: NotificationCallback | None = None,
        on_request: RequestHandler | None = None,
        on_closed: Callable[[], None] | None = None,
        close_grace: float = CLOSE_GRACE_S,
    ):
        self._on_notification = on_notification
        self._on_request = on_request
        self._on_closed = on_closed
        self._close_grace = close_grace
        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._errors: asyncio.Task | None = None
        self._stderr = b""
        self._pending: dict[int, asyncio.Future] = {}
        self._handlers: set[asyncio.Task] = set()
        self._next_id = 0
        self._open = False

    @property
    def running(self) -> bool:
        return self._open

    async def start(self, argv: Sequence[str], env: Mapping[str, str], cwd: str | Path) -> None:
        """Start the process. A client is started only once."""
        if self._process is not None:
            raise CodexError("Codex ya se había iniciado.")
        spawn = asyncio.ensure_future(
            asyncio.create_subprocess_exec(
                *argv,
                env=dict(env),
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=MAX_LINE_BYTES,
                start_new_session=True,  # `codex` is a Node launcher of the real program: killed as a group
            )
        )
        try:
            self._process = await asyncio.shield(spawn)
        except asyncio.CancelledError:  # it is being started: wait for it and end it with its whole group
            with contextlib.suppress(OSError):
                self._process = await spawn
                self._signal(signal.SIGKILL)
                await self._process.wait()
            raise
        except OSError as error:
            raise CodexError(f"No se pudo abrir Codex: {error.strerror or error}") from None
        self._open = True
        self._errors = asyncio.create_task(self._drain())
        self._reader = asyncio.create_task(self._read())

    async def initialize(self, timeout: float = TIMEOUT_S) -> dict:
        """The handshake, before anything else."""
        info = {"name": config.APP_ID, "title": APP_NAME, "version": config.VERSION}
        result = await self.request("initialize", {"clientInfo": info}, timeout)
        await self.notify("initialized")
        return result

    async def request(self, method: str, params: object = None, timeout: float = TIMEOUT_S):
        """Send a request and give back its result; CodexError with the server's message if it is an error."""
        self._next_id += 1
        request_id = self._next_id
        answer = asyncio.get_running_loop().create_future()
        self._pending[request_id] = answer
        try:
            message = {"id": request_id, "method": method}
            if params is not None:
                message["params"] = params
            await self._send(message)
            return await asyncio.wait_for(answer, timeout)
        except TimeoutError:
            raise CodexError(f"Codex no respondió a tiempo ({method}).") from None
        finally:
            self._pending.pop(request_id, None)
            if answer.done() and not answer.cancelled():
                answer.exception()  # it was seen, also when the send failed first: no warning from asyncio

    async def notify(self, method: str, params: object = None) -> None:
        message = {"method": method}
        if params is not None:
            message["params"] = params
        await self._send(message)

    async def close(self) -> None:
        """End the process and everything it started; its waiting requests fail. Calling it again does nothing."""
        process = self._process
        if process is None:
            return
        self._open = False  # before anything: this end is expected
        for task in list(self._handlers):
            task.cancel()
        try:
            if process.returncode is None:
                process.stdin.close()
                self._signal(signal.SIGTERM)
                try:
                    await asyncio.wait_for(process.wait(), self._close_grace)
                except TimeoutError:
                    pass
        finally:  # also when cancelled while waiting: nothing is left running and nobody keeps waiting
            self._signal(signal.SIGKILL)  # what is left of the group, even if the launcher ended
            self._fail_pending("Codex se cerró.")
        await process.wait()
        tasks = [task for task in (self._reader, self._errors, *self._handlers) if task is not None]
        for task in (self._reader, self._errors):
            if task is not None:
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _signal(self, number: int) -> None:
        try:
            os.killpg(self._process.pid, number)
        except (ProcessLookupError, PermissionError):  # already gone (macOS says EPERM for a group of zombies)
            pass

    async def _send(self, message: dict) -> None:
        if not self._open:
            raise CodexError("Codex no está abierto.")
        try:
            self._process.stdin.write((json.dumps(message) + "\n").encode())
            await self._process.stdin.drain()
        except (OSError, RuntimeError):  # broken pipe, or closing
            raise CodexError("Codex se cerró.") from None

    async def _drain(self) -> None:
        """Read stderr so the pipe never fills, keeping only its end."""
        while chunk := await self._process.stderr.read(4096):
            self._stderr = (self._stderr + chunk)[-_STDERR_TAIL:]

    async def _read(self) -> None:
        reason = "Codex se cerró."
        try:
            while line := await self._process.stdout.readline():
                self._dispatch(line)
        except ValueError:  # a line over MAX_LINE_BYTES: what follows cannot be read
            reason = "Codex envió un mensaje demasiado grande."
        except OSError:
            pass
        if not self._open:
            return
        self._open = False
        if self._errors is not None:  # what it said before ending, without waiting on a child that holds the pipe
            await asyncio.wait([self._errors], timeout=1)
        said = self._stderr.decode(errors="replace").strip()
        self._fail_pending(f"{reason} {said}".strip())
        for task in list(self._handlers):
            task.cancel()
        if self._on_closed is not None:
            self._on_closed()

    def _fail_pending(self, reason: str) -> None:
        for answer in self._pending.values():
            if not answer.done():
                answer.set_exception(CodexError(reason))

    def _dispatch(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        method = message.get("method")
        if method is None:
            self._resolve(message)
        elif "id" in message:
            task = asyncio.create_task(self._answer(message["id"], method, message.get("params") or {}))
            self._handlers.add(task)
            task.add_done_callback(self._handlers.discard)
        elif self._on_notification is not None:
            try:
                self._on_notification(method, message.get("params") or {})
            except Exception:  # noqa: BLE001 - a bug of the listener must not leave the answers unread
                pass

    def _resolve(self, message: dict) -> None:
        answer = self._pending.get(message.get("id"))
        if answer is None or answer.done():  # it timed out
            return
        error = message.get("error")
        if error is None:
            answer.set_result(message.get("result"))
        else:
            answer.set_exception(CodexError(str(error.get("message", "error")), error.get("code")))

    async def _answer(self, request_id: object, method: str, params: dict) -> None:
        if self._on_request is None:
            reply = {"error": {"code": -32601, "message": "not supported by this client"}}
        else:
            try:
                reply = {"result": await self._on_request(method, params)}
            except Exception:  # noqa: BLE001 - the server must get an answer; its text stays here
                reply = {"error": {"code": -32603, "message": "the client could not answer"}}
        try:
            await self._send({"id": request_id, **reply})
        except CodexError:  # closed meanwhile: nobody to answer
            pass
