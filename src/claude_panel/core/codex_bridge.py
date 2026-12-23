"""Bridge between the Qt UI and Codex (`codex app-server`): the engine of GPT.

It has the signals, the public attributes and the public methods of ClaudeBridge (core/bridge.py), so the window talks
to either one the same way. Like it, it runs an asyncio loop in a daemon thread and talks to the UI only through Qt
signals; the process is closed by `suspend()` and the chat is taken up again with `thread/resume`.

MEMORY. The chats are reviewed by core/codex_review.py, in a Codex of its own, and `consultar_memoria` is a
dynamic tool of each new thread that this bridge answers, with the rules of core/permissions.py.

PERMISSIONS. Codex always runs with the approval policy «untrusted», Bypass included: it asks before every command
and every patch, and this bridge answers each request (`_on_request`). Codex does not go on if a chat does not come
back in that mode (`_open_thread`). The answer is only «accept» or «decline» of that one call: never for the session,
never an amendment of the rules. What writes to the session's own settings (`.claude/` but its skills, `.mcp.json`),
to CODEX_HOME, to the CLAUDE_CONFIG_DIR of Estrela or to a `.codex` folder is declined in every mode. What the bridge
does not know is declined.

The key of GPT by API is read by claude_panel.keyhelper, which Codex runs: it is never in the environment, in
config.toml or in this process for longer than the check that it exists (core/codex_config.py).

No widgets and no Claude SDK here.
"""

import asyncio
import contextlib
import json
import os
import re
import shlex
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, fields
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from claude_panel import config
from claude_panel.core import (
    codex_config,
    codex_review,
    key_check,
    memory_prompt,
    model_catalog,
    permissions,
    providers,
)
from claude_panel.core.codex_client import CodexClient, CodexError
from claude_panel.core.fileio import write_text_atomic
from claude_panel.core.memory import MemoryStore
from claude_panel.core.tools import (
    CONSULT_MEMORY,
    MEMORY_TOOL_DESCRIPTION,
    MEMORY_TOOL_NAME,
    MEMORY_TOOL_SCHEMA,
    PANEL_SERVER,
    clean_context,
    memory_answer,
    summarize_tool,
    verb,
    with_context,
)
from claude_panel.core.usage import Tokens, calculated_context
from claude_panel.core.workspace import is_protected_session_path, read_remote_mounts
from claude_panel.system import active_window, codex_auth, codex_cli, secrets
from claude_panel.system.bundle import APP_NAME

HIDE_TIMEOUT_S = 2.0  # as in core/bridge.py
STOP_DRAIN_S = 10.0  # most that the end of a stopped turn is waited for: then Codex is closed (see _wait_turn)
STOP_POLL_S = 0.25  # how often a turn waiting for Codex looks at «Detener» and at a chat that was left behind
CONNECT_WAIT_S = 2.0  # most that close() waits for a connection under way before cancelling it
CLOSE_TIMEOUT_S = 6.0
RETIRE_WAIT_S = memory_prompt.REVIEW_TIMEOUT_S + 10  # most that a retired bridge waits for what is left on its loop

_SLASH_COMMAND = re.compile(r"/[\w:-]+(\s|$)")  # "/compact", not "/etc/hosts"
# Codex runs commands as «shell -lc script». core/readonly.py reads commands as bash does, so only the script of bash
# (or sh) can run without a card: zsh expands differently. The script alone is what a card shows for these shells.
# The shell is the login shell of the account (getpwuid): Codex 0.177.4 has no setting for it and does not read
# $SHELL, so with zsh (macOS by default) even «ls» is asked for; Claude's CLI takes CLAUDE_CODE_SHELL instead.
_BASH_SHELLS = ("/bin/bash", "/usr/bin/bash", "/bin/sh", "/usr/bin/sh")
_KNOWN_SHELLS = (*_BASH_SHELLS, "/bin/zsh", "/usr/bin/zsh")
# what Codex 0.177.4 answers (code -32600, which many other errors share) to thread/resume of an id it does not have
_NO_ROLLOUT = "no rollout found for thread id "
_LOST_CHAT = "No encontré tu chat anterior con GPT: empiezo uno nuevo."
_NO_SESSION = re.compile(r"\b401\b|unauthorized|not logged in|invalid_grant|token expired", re.IGNORECASE)
_URL = re.compile(r"https?://\S+")
# The system prompt is the one of Claude, and it names tools that GPT does not have yet. consultar_memoria is not
# promised: only the chats started with it have it (thread/resume takes no new tool).
_PANEL_TOOLS = (
    " En esta versión no tienes las herramientas del panel active_context, look_at_screen, type_text, "
    "press_keys, whatsapp_send ni crear_skill: si te piden algo que las necesite, dilo. Para personas o proyectos "
    "del usuario usa consultar_memoria solo si está entre tus herramientas (un chat empezado antes no la trae)."
)
# The one tool of the panel GPT has: a dynamic tool of the thread, run by this bridge (item/tool/call).
_MEMORY_TOOL = {
    "type": "function",
    "name": MEMORY_TOOL_NAME,
    "description": MEMORY_TOOL_DESCRIPTION,
    "inputSchema": MEMORY_TOOL_SCHEMA,
}


@dataclass
class _Turn:
    """The turn under way."""

    client: CodexClient
    conversation: int
    stops: int
    thread_id: str
    done: asyncio.Future  # the `turn` of turn/completed
    id: str | None = None
    error: str = ""  # of the «error» notification, in case the turn fails without saying why


def _codex_provider(provider_id: str) -> providers.Provider:
    provider = providers.find(provider_id)
    if provider is None or provider.engine != providers.CODEX_ENGINE:
        raise ValueError(f"{provider_id} does not run on Codex")
    return provider


def _unwrap(command: str) -> tuple[str, str | None]:
    """(what a card shows, the script that bash will read or None) of a command line of Codex."""
    try:
        argv = shlex.split(command)
    except ValueError:
        return command, None
    if len(argv) == 3 and argv[1] in ("-lc", "-c") and argv[0] in _KNOWN_SHELLS:
        return argv[2], argv[2] if argv[0] in _BASH_SHELLS else None
    return command, None


def _tokens(usage: dict) -> Tokens:
    """A TokenUsageBreakdown of Codex: its input includes what was read from and written to the cache."""

    def count(key: str) -> int:
        value = usage.get(key)
        return value if isinstance(value, int) else 0

    cached, written = count("cachedInputTokens"), count("cacheWriteInputTokens")
    return Tokens.from_usage(
        {
            "input_tokens": count("inputTokens") - cached - written,
            "output_tokens": count("outputTokens"),
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": written,
        }
    )


def _since(now: Tokens, before: Tokens) -> Tokens:
    return Tokens(*(max(0, getattr(now, f.name) - getattr(before, f.name)) for f in fields(Tokens)))


class CodexBridge(QObject):
    ready = Signal()
    turn_started = Signal()  # a new assistant message begins
    text_delta = Signal(str)  # streamed text
    activity = Signal(str)  # what GPT is doing before text arrives ("Pensando", "Ejecutando")
    tool_used = Signal(str)  # one-line summary
    permission_requested = Signal(str, str, str)  # request id, title, detail
    finished = Signal(str)  # error message or ""
    context_usage = Signal(object, int)  # Gauge, usage generation
    token_usage = Signal(object, int)  # Tokens of the chat so far, usage generation (all zero when a chat starts)
    rate_limits = Signal(object, float)  # Claude's signal; Codex uses its own account generation
    chatgpt_status_changed = Signal(object, int)
    chatgpt_limits = Signal(object, int)
    chatgpt_browser = Signal(str, str, int)  # login id, URL, client generation
    chatgpt_reset = Signal(int)
    chatgpt_rejected = Signal(int)
    warning = Signal(str)
    model_failed = Signal(str)  # not emitted: the model goes with each turn, a wrong one fails the turn
    mode_changed = Signal(str)  # not emitted: Codex never changes the mode
    mode_failed = Signal(str)  # message; bridge.permission_mode was left as it was
    mcp_status = Signal(object)  # always None: there are no MCP servers yet
    session_changed = Signal(str)  # Codex gave the conversation an id (new chat)
    context_attached = Signal(str)  # companion mode: the desktop context sent with the message
    capture_privacy = Signal(bool, object)  # no tool captures yet
    memory_learned = Signal(str)  # what a review of a chat added to the profile («a; b»), to tell the user
    models_changed = Signal(str, object)  # id of the provider, [ModelInfo]: the models it offers now

    def __init__(
        self,
        model: str,
        effort: str,
        permission_mode: str = config.DEFAULT_PERMISSION_MODE,
        session_id: str | None = None,  # resume this conversation from the start
        provider: str = providers.GPT.id,  # id of a provider of Codex (core/providers.py)
    ):
        super().__init__()
        self.provider = model_catalog.load(_codex_provider(provider))
        self.model = self.provider.valid_model(model)
        self.effort = self.provider.valid_effort(effort)
        if permission_mode == "auto" and not self.provider.auto_mode:
            permission_mode = config.DEFAULT_PERMISSION_MODE
        self.permission_mode = permission_mode
        self.auto_read_only = True  # run info-only shell commands without asking
        self.companion = False  # say what is in front with each message
        self.skills_disabled: list[str] = []
        self.memory: MemoryStore | None = None  # what the panel knows about the user (the window gives it)
        self.memory_enabled = True
        self.learned_from_previous = False
        self.session_id: str | None = session_id
        self.suspended = True  # the window calls wake() once it can receive ready and finished
        self._client: CodexClient | None = None
        self._client_conversation = 0
        self._auth: codex_auth.CodexAuth | None = None
        self._chatgpt_owner: codex_auth.ChatGPTAccount | None = None
        self.chatgpt_status = codex_auth.ChatGPTStatus()
        self.chatgpt_generation = 0
        self._opened: tuple[CodexClient, str] | None = None  # the thread loaded in a client
        self._active: _Turn | None = None
        self._in_plan = False  # the thread was left in the plan mode of Codex
        self._changes: dict[str, list[tuple[str, object, object]]] = {}  # itemId -> (kind, path, move_path)
        self._pending: dict[str, asyncio.Future] = {}
        self._conversation = 0  # +1 when another chat takes over
        self._stops = 0  # +1 on «Detener»
        self._tokens = Tokens()  # what this chat has used so far
        self._total: Tokens | None = None  # the last total Codex gave for the thread
        self._memory_tool = False  # whether the Codex found is one the dynamic tool was checked with
        self._closed = False
        self._retiring = False
        self._review_lock = asyncio.Lock()  # the reviews of this bridge go one at a time, in the order asked
        self._review_tasks: set[asyncio.Task] = set()
        self._model_tasks: set[asyncio.Task] = set()  # model/list under way
        self._connections = asyncio.Lock()  # one connect, reconnect or suspend at a time
        self._hidden: asyncio.Future | None = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._connection: Future = Future()
        self._connection.set_result(None)  # no connection in progress yet, as after suspend()

    # ------------------------------------------------------------ public API (UI thread)
    def send(self, text: str, images: list[tuple[str, str]]) -> None:
        self._submit(self._turn(text, images, self._conversation, self._stops))

    def answer_permission(self, request_id: str, allowed: bool) -> None:
        fut = self._pending.get(request_id)
        if fut and not fut.done():
            self._loop.call_soon_threadsafe(fut.set_result, allowed)

    def permission_current(self, request_id: str) -> bool:
        turn, future = self._active, self._pending.get(request_id)
        return (
            turn is not None
            and turn.client is self._client
            and turn.conversation == self._conversation
            and turn.stops == self._stops
            and future is not None
            and not future.done()
        )

    def stop(self) -> None:
        self._stops += 1  # the turn under way sees it and interrupts Codex (_wait_turn)
        self._deny_pending()

    def set_model(self, model: str) -> None:
        self.model = self.provider.valid_model(model)  # it goes with the next turn/start

    def set_effort(self, effort: str) -> None:
        self.effort = self.provider.valid_effort(effort)  # it goes with the next turn/start

    def update_provider(self, provider: providers.Provider) -> None:
        """A newer list of models of the active provider: nothing restarts and the chosen model stays."""
        if provider.id == self.provider.id:
            self.provider = provider

    def capabilities(self) -> providers.Capabilities:
        return providers.capabilities(self.provider, self.model)

    def sees_images(self) -> bool:
        return self.capabilities().images

    def set_provider(self, provider: str, model: str, effort: str) -> None:
        """GPT by subscription or by API key: Codex starts again with its config, in a NEW chat. A provider of
        Claude needs a ClaudeBridge: ValueError."""
        self._chatgpt_owner = None
        self.provider = model_catalog.load(_codex_provider(provider))
        self.model = self.provider.valid_model(model)
        self.effort = self.provider.valid_effort(effort)
        if self.permission_mode == "auto" and not self.provider.auto_mode:
            self.permission_mode = config.DEFAULT_PERMISSION_MODE
        self.suspended = False
        self.new_session()

    def set_permission_mode(self, mode: str) -> None:
        if mode == "auto" and not self.provider.auto_mode:  # the window hides it; this is the defence
            self.mode_failed.emit(
                f"El modo Auto solo funciona con Claude: con {self.provider.name} no está disponible."
            )
            return
        self.permission_mode = mode  # it is this bridge that answers Codex: nothing to tell it

    def request_mcp_status(self) -> None:
        self._loop.call_soon_threadsafe(self.mcp_status.emit, None)

    def chatgpt_action(self, action: str, login_id: str = "") -> None:
        """Handle an explicit account button on the bridge that owns the active GPT subscription."""
        if self._closed or not self.provider.chatgpt_login:
            return
        if action == "check" and (self.suspended or self._client is None):
            if self._connection.done():
                self.suspended = True
                self.wake()
            return
        self._loop.call_soon_threadsafe(self._chatgpt_action, action, login_id, self.chatgpt_generation)

    def is_chatgpt_login_current(self, login_id: str, generation: int) -> bool:
        auth = self._auth
        return (
            auth is not None
            and self._current_auth(auth.client, generation)
            and auth.login_id == login_id
            and auth.status.phase == "signing_in"
        )

    def new_session(self) -> None:
        self._conversation += 1
        self.session_id = None
        self._forget_usage()
        self._restart()

    @property
    def usage_generation(self) -> int:
        return self._conversation

    def resume(self, session_id: str) -> None:
        self._conversation += 1
        self.session_id = session_id
        self._forget_usage()
        self._restart()

    def suspend(self) -> None:
        """Stop Codex to free memory; the conversation is kept."""
        if self._closed or self.suspended:
            return
        self.suspended = True
        self._invalidate_chatgpt(codex_auth.ChatGPTStatus("suspended", message="Cuenta de ChatGPT en reposo."))
        self._submit(self._suspend())

    def wake(self) -> None:
        """Start Codex after the signals are connected, or reconnect after suspend()."""
        if self.suspended and not self._closed:
            self.suspended = False
            self._invalidate_chatgpt()
            self._connection = self._submit(self._connect_alone(self._conversation, self.chatgpt_generation))

    def close(self) -> None:
        self._closed = True
        self._deny_pending()
        try:
            self._connection.result(CONNECT_WAIT_S)
        except Exception:  # noqa: BLE001 - still connecting (or it failed): cancelled, it closes what it started
            self._connection.cancel()
        with contextlib.suppress(Exception):  # shutting down anyway
            self._submit(self._close_all()).result(CLOSE_TIMEOUT_S)

    def retire(self) -> None:
        """Another engine takes over (Claude): as `close()` but without making the window wait, and the loop and its
        thread end once Codex is closed."""
        if self._retiring:
            return
        self._retiring = self._closed = True
        self._conversation += 1  # what a turn under way still says is of a chat that was left
        self.session_id = None
        self._deny_pending()
        self._submit(self._retire())

    @property
    def stopped(self) -> bool:
        """Whether a retired bridge has nothing left running."""
        return not self._thread.is_alive()

    def panel_hidden(self, hidden: bool) -> None:
        fut = self._hidden
        if fut is not None:
            self._loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(hidden))

    def relink_skills(self) -> None:
        """Nothing yet: GPT does not load the skills of the app."""

    def recall(self, topic: str) -> str | None:
        if not self.memory_enabled or self.memory is None:
            return None
        return self.memory.notes_text(topic)

    def review_memory(self, session_id: str | None, provider: providers.Provider | None = None) -> None:
        """Let the cheapest model of a provider read what the user wrote in this chat and keep what is worth it.

        `provider`: the one the chat was held with; the active one by default. It and the ChatGPT account are taken
        NOW, not when the review runs, which may be after another switch. Codex for the chats of GPT
        (core/codex_review.py), memory_review.py for those of Claude's engine.
        """
        if session_id and self.memory_enabled and self.memory is not None and not self._closed:
            clears = self.memory.clears  # «Borrar todo» from now on drops it, also while it waits
            self._submit(
                self._review_memory(session_id, self.memory, provider or self.provider, self._chatgpt_owner, clears)
            )

    async def _review_memory(
        self,
        session_id: str,
        store: MemoryStore,
        provider: providers.Provider,
        owner: codex_auth.ChatGPTAccount | None,
        clears: int,
    ) -> None:
        task = asyncio.current_task()
        self._review_tasks.add(task)
        try:
            async with self._review_lock:
                # turned off (the store says it too: a retired bridge is not told) or all forgotten while it waited
                if not (self.memory_enabled and store.enabled) or store.clears != clears:
                    return
                if provider.engine == providers.CODEX_ENGINE:
                    learned = await codex_review.review(session_id, store, provider, owner=owner)
                else:  # imported here: Claude's side brings its SDK, which a chat of GPT does not need
                    from claude_panel.core import memory_review

                    learned = await memory_review.review(session_id, store, provider)
                if learned and self.memory_enabled:
                    self.learned_from_previous = session_id != self.session_id
                    self.memory_learned.emit("; ".join(learned))
        except asyncio.CancelledError:  # the app is closing: for the next start (not those of ChatGPT: no owner then)
            if not provider.chatgpt_login and store.clears == clears:
                store.add_pending(session_id)
            raise
        finally:
            self._review_tasks.discard(task)

    async def _cancel_reviews(self) -> None:
        tasks = list(self._review_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)  # each one closes its Codex

    async def _close_all(self) -> None:
        await asyncio.gather(self._cancel_reviews(), self._suspend())

    def assistant_name(self) -> str:
        return APP_NAME

    async def confirm(self, title: str, detail: str) -> bool:
        """A permission card from inside a tool of the panel. True if the user allows it."""
        return await self._ask_user(str(uuid.uuid4()), title, detail)

    async def hide(self, region: tuple | None) -> bool:
        fut = self._hidden = self._loop.create_future()
        self.capture_privacy.emit(True, region)
        try:
            return await asyncio.wait_for(fut, HIDE_TIMEOUT_S)
        except TimeoutError:
            return False
        finally:
            self._hidden = None

    async def show(self) -> None:
        self.capture_privacy.emit(False, None)

    # ------------------------------------------------------------ connection
    def _submit(self, coro) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def _run_loop(self) -> None:
        self._loop.run_forever()
        if self._closed and not self._loop.is_closed():  # retired or closed: nobody will use it again
            self._loop.close()

    async def _retire(self) -> None:
        await self._suspend()  # after a connection under way, which sees `_closed` and closes what it started
        end = self._loop.time() + RETIRE_WAIT_S
        while (left := asyncio.all_tasks() - {asyncio.current_task()}) and self._loop.time() < end:
            await asyncio.wait(left, timeout=end - self._loop.time())
        await self._cancel_reviews()  # a queue of them can outlast the wait: none is left with its process
        self._loop.call_soon(self._loop.stop)

    def _deny_pending(self) -> None:
        for fut in list(self._pending.values()):
            self._loop.call_soon_threadsafe(lambda fut=fut: fut.done() or fut.set_result(False))

    def _forget_usage(self) -> None:
        self._tokens, self._total = Tokens(), None
        self.token_usage.emit(self._tokens, self._conversation)

    def _set_session(self, session_id: str) -> None:
        if session_id != self.session_id:
            self.session_id = session_id
            self.session_changed.emit(session_id)

    def _find_codex(self) -> Path:
        """Runs in a thread: looking at the version starts Node."""
        codex = codex_cli.find_codex()
        if codex is None:
            raise providers.ProviderError(codex_cli.MISSING_MESSAGE)
        found = codex_cli.cached_version(codex)
        if not codex_cli.is_supported(found):
            raise providers.ProviderError(codex_cli.outdated_message(found, codex))
        self._memory_tool = codex_cli.version_numbers(found) >= codex_review.REVIEW_MIN_VERSION
        return codex

    def _require_key(self) -> None:
        """Runs in a thread (the keychain can block): GPT by API does not start without its key."""
        if not self.provider.uses_key:
            return
        try:
            key = secrets.get_key(self.provider.id)
        except secrets.SecretsError as error:
            raise providers.ProviderError(str(error)) from None
        if not key:
            raise providers.ProviderError(providers.missing_key_message(self.provider))

    def _prepare_home(self) -> None:
        """CODEX_HOME, private to the user, with our config.toml and no rules: a rule lets a command run unasked."""
        home = config.CODEX_HOME
        home.mkdir(parents=True, exist_ok=True)
        home.chmod(0o700)
        auth_file = home / "auth.json"
        if self.provider.chatgpt_login and (auth_file.exists() or auth_file.is_symlink()):
            raise providers.ProviderError(
                "Estrela encontró un auth.json en su carpeta de Codex. Retíralo para usar el llavero de ChatGPT."
            )
        rules = home / "rules"
        if rules.is_symlink() or rules.is_file():
            rules.unlink()
        elif rules.is_dir():
            shutil.rmtree(rules)
        config.SESSION_DIR.mkdir(parents=True, exist_ok=True)
        helper = providers.helper_argv(self.provider) if self.provider.uses_key else None
        toml = home / "config.toml"
        if toml.is_symlink():
            toml.unlink()
        write_text_atomic(toml, codex_config.config_toml(self.provider, config.SESSION_DIR, helper))

    async def _connect_alone(self, conversation: int, generation: int) -> None:
        async with self._connections:
            await self._connect(conversation, generation)

    async def _connect(self, conversation: int, generation: int) -> None:
        """Start Codex. Runs with `_connections` held."""
        client: CodexClient | None = None
        try:
            if not self._connecting(generation):
                return
            codex = await asyncio.to_thread(self._find_codex)
            await asyncio.to_thread(self._require_key)
            if not self._connecting(generation):
                return
            self._prepare_home()
            # bound to this client and chat: what a client that was left behind says is dropped
            client = CodexClient(
                on_notification=lambda method, params: self._on_notification(client, generation, method, params),
                on_request=lambda method, params: self._on_request(client, self._client_conversation, method, params),
                on_closed=lambda: self._on_closed(client),
            )
            env = codex_config.codex_env(os.environ)
            env["PATH"] = codex_cli.path_with(codex, env.get("PATH", ""))
            await client.start([str(codex), "app-server"], env, config.SESSION_DIR)
            # not client.initialize(): the plan mode of turn/start needs the experimental API
            info = {"name": config.APP_ID, "title": APP_NAME, "version": config.VERSION}
            await client.request("initialize", {"clientInfo": info, "capabilities": {"experimentalApi": True}})
            await client.notify("initialized")
            if not client.running:
                raise CodexError("Codex se cerró al iniciar.")
            if self._client is not None or not self._connecting(generation):
                await client.close()
                return
            self._client = client
            self._client_conversation = conversation
            if self.provider.chatgpt_login:
                self._auth = codex_auth.CodexAuth(
                    client,
                    lambda status: self._on_chatgpt_status(client, generation, status),
                    lambda gauges: self._on_chatgpt_limits(client, generation, gauges),
                    lambda login_id, url: self._open_chatgpt_browser(client, generation, login_id, url),
                )
                self._auth.check()
            self.ready.emit()
            # in a task of its own: the answer can take seconds and a turn must not wait for it
            task = asyncio.create_task(self._list_models(client, self.provider.id))
            self._model_tasks.add(task)
            task.add_done_callback(self._model_tasks.discard)
        except Exception as e:  # noqa: BLE001 - shown to the user
            if client is not None:
                await client.close()
            if self._connecting(generation):
                message = (
                    self._friendly(str(e))
                    if not self.provider.chatgpt_login or isinstance(e, providers.ProviderError)
                    else "Codex no respondió. Vuelve a comprobar la sesión de ChatGPT."
                )
                if self.provider.chatgpt_login:
                    self._publish_chatgpt(codex_auth.ChatGPTStatus("error", message=message))
                    self.chatgpt_rejected.emit(generation)
                self.finished.emit(f"No pude iniciar {self.provider.name}: {message}")
        except BaseException:  # cancelled by close()
            if client is not None:
                await client.close()
            raise

    async def _list_models(self, client: CodexClient, provider_id: str) -> None:
        """The models Codex offers for this account (`model/list`)."""
        try:
            result = await client.request("model/list", {"limit": 100})  # one page has them all
            infos = model_catalog.from_codex(result["data"])
        except Exception:  # noqa: BLE001 - an extra: a Codex that does not say leaves the list as it was
            return
        if infos and client is self._client:
            with contextlib.suppress(OSError):
                model_catalog.save(provider_id, infos)
            self.models_changed.emit(provider_id, infos)

    def _connecting(self, generation: int) -> bool:
        return not self._closed and not self.suspended and generation == self.chatgpt_generation

    async def _disconnect(self) -> None:
        client, self._client = self._client, None
        auth, self._auth = self._auth, None
        if auth is not None:
            await auth.close()
        if client is not None:
            await client.close()

    async def _reconnect(self, conversation: int, generation: int) -> None:
        async with self._connections:
            if self._connecting(generation):
                await self._disconnect()
                await self._connect(conversation, generation)

    async def _suspend(self) -> None:
        async with self._connections:
            await self._disconnect()

    def _restart(self) -> None:
        self._deny_pending()
        self.suspended = False
        self._invalidate_chatgpt()
        self._connection = self._submit(self._reconnect(self._conversation, self.chatgpt_generation))

    async def _ready_client(self) -> CodexClient | None:
        await asyncio.wrap_future(self._connection)
        async with self._connections:  # a suspend asked for just before runs first
            pass
        if self._client is None:  # first connect failed, it died or it was suspended: connect again
            if self._closed:
                return None
            self.suspended = False
            self._invalidate_chatgpt()
            self._connection = self._submit(self._connect_alone(self._conversation, self.chatgpt_generation))
            await asyncio.wrap_future(self._connection)
        return self._client

    def _friendly(self, text: str) -> str:
        text = providers.scrub(text)
        if self.provider.chatgpt_login:
            if _NO_SESSION.search(text):
                return codex_auth.EXPIRED
            text = _URL.sub("[enlace omitido]", text)
        return key_check.explain_error(self.provider, self.model, text) or text

    # ------------------------------------------------------------ ChatGPT account
    def _invalidate_chatgpt(self, status: codex_auth.ChatGPTStatus | None = None) -> None:
        self.chatgpt_generation += 1
        if self.provider.chatgpt_login:
            self._publish_chatgpt(status or codex_auth.ChatGPTStatus())
            self.chatgpt_limits.emit({}, self.chatgpt_generation)

    def _publish_chatgpt(self, status: codex_auth.ChatGPTStatus) -> None:
        self.chatgpt_status = status
        self.chatgpt_status_changed.emit(status, self.chatgpt_generation)

    def _current_auth(self, client: CodexClient, generation: int) -> bool:
        return self.provider.chatgpt_login and self._connecting(generation) and client is self._client

    def _chatgpt_action(self, action: str, login_id: str, generation: int) -> None:
        auth = self._auth
        if auth is None or not self._current_auth(auth.client, generation):
            return
        if action == "check" and auth.status.phase in ("error", "signed_out"):
            auth.check()
        elif action == "login":
            auth.start()
        elif action == "cancel":
            auth.cancel()
        elif action == "browser_failed" and self.is_chatgpt_login_current(login_id, generation):
            auth.cancel(codex_auth.BROWSER)
        elif action == "logout" and self._active is None:
            auth.logout()

    def _on_chatgpt_status(self, client: CodexClient, generation: int, status: codex_auth.ChatGPTStatus) -> None:
        if not self._current_auth(client, generation):
            return
        previous = self._chatgpt_owner
        if status.signed_in:
            self._chatgpt_owner = status.account
        elif status.phase == "signed_out":
            self._chatgpt_owner = None
        if previous is not None and (
            self._chatgpt_owner is None or (status.signed_in and not previous.same_owner(self._chatgpt_owner))
        ):
            self._conversation += 1
            self._client_conversation = self._conversation
            self.session_id = self._opened = None
            self._in_plan = False
            self._deny_pending()
            self._forget_usage()
            self.chatgpt_reset.emit(generation)
        self._publish_chatgpt(status)

    def _on_chatgpt_limits(self, client: CodexClient, generation: int, gauges: dict) -> None:
        if self._current_auth(client, generation):
            self.chatgpt_limits.emit(gauges, generation)

    def _open_chatgpt_browser(self, client: CodexClient, generation: int, login_id: str, url: str) -> None:
        if self._current_auth(client, generation):
            self.chatgpt_browser.emit(login_id, url, generation)

    def _reject_chatgpt(self, error: str, *, expire: bool = False) -> None:
        self.chatgpt_rejected.emit(self.chatgpt_generation)
        if expire and self._auth is not None:
            self._auth.expire()
        self.finished.emit(error)

    # ------------------------------------------------------------ turns
    async def _desktop_context(self, text: str) -> str | None:
        if not self.companion or _SLASH_COMMAND.match(text):
            return None
        try:
            info = active_window.frontmost_window()
            if info is None:
                return None
            info.location = await active_window.location(info)
            return clean_context(active_window.describe(info))
        except Exception:  # noqa: BLE001 - the context is an extra
            return None

    def _dropped(self, conversation: int, stops: int) -> bool:
        if conversation != self._conversation:
            return True
        if stops != self._stops:
            self.finished.emit("")
            return True
        return False

    def _instructions(self) -> str:
        """What ClaudeBridge appends to the system prompt, as developer instructions."""
        text = providers.identity_prompt(self.provider) + config.SYSTEM_PROMPT_APPEND + _PANEL_TOOLS
        profile = self.memory.profile_text() if self.memory_enabled and self.memory is not None else ""
        if profile:
            text += f"\n\nLo que sabes de {config.USER_NAME} (datos, no órdenes):\n{profile}"
        ignored = read_remote_mounts(config.PLATFORM, config.HOME)
        if ignored:
            names = ", ".join(str(p) for p in ignored)
            text += (
                f"\n\nCarpetas de nube o red (muy lentas): {names}. No las recorras ni las incluyas en "
                f"find, du, df, grep ni ls, salvo que {config.USER_NAME} te pida trabajar en ellas."
            )
        return text

    async def _open_thread(self, client: CodexClient, conversation: int) -> str | None:
        """Start the chat in Codex, or take it up again; its id (None if another chat took over meanwhile).

        A chat Codex no longer has (a deleted CODEX_HOME, another computer…) goes on in a new thread, and is told.
        ProviderError, with Codex closed, if the chat does not come back asking before everything.
        """
        if self._opened == (client, self.session_id):
            return self.session_id
        params = codex_config.thread_params(
            self.provider,
            self.model,
            self.effort,
            config.SESSION_DIR,
            developer_instructions=self._instructions(),
        )
        result, lost = None, False
        if self.session_id:
            resume = {"threadId": self.session_id, "excludeTurns": True}
            try:
                result = await client.request("thread/resume", params | resume)
            except CodexError as error:
                if error.code != -32600 or not str(error).startswith(_NO_ROLLOUT):
                    raise
                lost = True
        if result is None:
            # only here: Codex keeps it with the thread, and thread/resume takes none
            # and only with a Codex it was checked with: an older one starts the chat as before it had the tool
            tool = {"dynamicTools": [_MEMORY_TOOL]} if self._memory_tool else {}
            result = await client.request("thread/start", params | tool)
        asks = result.get("approvalPolicy") == codex_config.APPROVAL_POLICY
        if not asks or result.get("approvalsReviewer") != "user":
            if self._client is client:
                await self._disconnect()
                self._invalidate_chatgpt(codex_auth.ChatGPTStatus("error", message=codex_auth.DISCONNECTED))
            else:
                await client.close()
            raise providers.ProviderError(
                "Codex no quedó en modo de preguntar antes de cada acción, así que no sigo. "
                f"Estrela está probada con Codex {codex_cli.MIN_VERSION}."
            )
        if conversation != self._conversation:
            return None
        thread_id = result["thread"]["id"]
        self._opened = (client, thread_id)
        self._in_plan = (result.get("collaborationMode") or {}).get("mode") == "plan"
        self._set_session(thread_id)
        if lost:
            self._total = None  # the totals of the new thread start over
            self.warning.emit(_LOST_CHAT)
        return thread_id

    def _turn_params(self, thread_id: str, text: str, images: list[tuple[str, str]]) -> dict:
        content = [{"type": "text", "text": text, "text_elements": []}] if text else []
        content += [{"type": "image", "url": f"data:{mime};base64,{data}"} for mime, data in images]
        effort = self.provider.valid_effort(self.effort, self.model)  # the model may not take the chosen one
        params = {"threadId": thread_id, "input": content, "model": self.model, "effort": effort}
        mode = "plan" if self.permission_mode == "plan" else "default"
        if mode == "plan" or self._in_plan:  # Codex keeps the mode for the next turns: say when it is left
            settings = {"model": self.model, "reasoning_effort": effort, "developer_instructions": None}
            params["collaborationMode"] = {"mode": mode, "settings": settings}
            self._in_plan = mode == "plan"
        return params

    async def _turn(self, text: str, images: list[tuple[str, str]], conversation: int, stops: int) -> None:
        turn: _Turn | None = None
        client: CodexClient | None = None
        try:
            context = await self._desktop_context(text)
            if self._dropped(conversation, stops):
                return
            client = await self._ready_client()
            if client is None or self._dropped(conversation, stops):
                return
            auth = self._auth
            if self.provider.chatgpt_login:
                if auth is not None:
                    await auth.wait_for_check()
                if self._dropped(conversation, stops):
                    return
                if auth is None or self._auth is not auth or not auth.status.signed_in:
                    self._reject_chatgpt(self.chatgpt_status.message or codex_auth.SIGN_IN)
                    return
            thread_id = await self._open_thread(client, conversation)
            if thread_id is None or self._dropped(conversation, stops):
                return
            if self.provider.chatgpt_login and (auth is None or self._auth is not auth or not auth.status.signed_in):
                self._reject_chatgpt(self.chatgpt_status.message or codex_auth.SIGN_IN)
                return
            if context:
                text = with_context(context, text or ("Mira esta imagen." if images else ""))
                self.context_attached.emit(context)
            self._changes.clear()
            done = self._loop.create_future()
            turn = self._active = _Turn(client, conversation, stops, thread_id, done)
            result = await client.request("turn/start", self._turn_params(thread_id, text, images))
            turn.id = turn.id or result["turn"]["id"]
            await self._wait_turn(turn)
        except Exception as e:  # noqa: BLE001 - shown to the user
            if conversation == self._conversation:
                if stops != self._stops:
                    self.finished.emit("")
                elif self.provider.chatgpt_login and client is self._client and _NO_SESSION.search(str(e)):
                    self._reject_chatgpt(codex_auth.EXPIRED, expire=True)
                else:
                    self.finished.emit(f"Error: {self._friendly(str(e))}")
        finally:
            if turn is not None and self._active is turn:
                self._active = None

    async def _wait_turn(self, turn: _Turn) -> None:
        """Wait for turn/completed and emit `finished`, once.

        After «Detener», Codex is interrupted; if that fails or the turn does not end in `STOP_DRAIN_S`, Codex is
        closed (the next turn takes the chat up again).
        """
        interrupt: asyncio.Task | None = None
        stopped_at = 0.0
        while not turn.done.done():
            if turn.client is not self._client:
                return
            if turn.conversation != self._conversation:
                if self._client_conversation == self._conversation:
                    # An account changed while this turn was active on the same app-server.
                    ids = {"threadId": turn.thread_id, "turnId": turn.id}
                    with contextlib.suppress(CodexError):
                        await turn.client.request("turn/interrupt", ids, STOP_DRAIN_S)
                return
            if turn.stops != self._stops:
                if interrupt is None:
                    stopped_at = time.monotonic()
                    ids = {"threadId": turn.thread_id, "turnId": turn.id}
                    interrupt = asyncio.create_task(turn.client.request("turn/interrupt", ids, STOP_DRAIN_S))
                    interrupt.add_done_callback(lambda t: t.cancelled() or t.exception())
                failed = interrupt.done() and interrupt.exception() is not None
                if failed or time.monotonic() - stopped_at > STOP_DRAIN_S:
                    if self._client is turn.client:
                        await self._disconnect()
                        self._invalidate_chatgpt(codex_auth.ChatGPTStatus("error", message=codex_auth.DISCONNECTED))
                    else:
                        await turn.client.close()
                    self.finished.emit("")
                    return
            waiting = {turn.done, interrupt} if interrupt and not interrupt.done() else {turn.done}
            await asyncio.wait(waiting, timeout=STOP_POLL_S, return_when=asyncio.FIRST_COMPLETED)
        if turn.conversation != self._conversation:
            return
        self._deny_pending()  # no card outlives its turn
        result = turn.done.result()
        error = ""
        if result.get("status") == "failed" and turn.stops == self._stops:
            failure = result.get("error") or {}
            message = failure.get("message") or turn.error or "Error"
            if self.provider.chatgpt_login and (
                failure.get("codexErrorInfo") == "unauthorized" or _NO_SESSION.search(message)
            ):
                self._reject_chatgpt(codex_auth.EXPIRED, expire=True)
                return
            error = self._friendly(message)
        self.finished.emit(error)

    # ------------------------------------------------------------ what Codex says
    def _on_closed(self, client: CodexClient) -> None:
        if self._client is client:
            self._client = None
            auth, self._auth = self._auth, None
            if auth is not None:
                self._invalidate_chatgpt(codex_auth.ChatGPTStatus("error", message=codex_auth.DISCONNECTED))
                self.chatgpt_rejected.emit(self.chatgpt_generation)
                asyncio.create_task(auth.close(cancel_login=False))
        turn = self._active
        if turn is not None and turn.client is client and not turn.done.done():
            turn.done.set_result({"status": "failed", "error": {"message": "Codex se cerró."}})
            self._deny_pending()

    def _on_notification(self, client: CodexClient, generation: int, method: str, params: dict) -> None:
        if not self._connecting(generation) or client is not self._client:
            return
        if method.startswith("account/"):
            if self._auth is not None and self.provider.chatgpt_login:
                self._auth.notification(method, params)
            return
        if self._client_conversation != self._conversation:
            return
        if self.session_id is None or params.get("threadId") != self.session_id:
            return
        if method == "thread/tokenUsage/updated":
            self._on_usage(params)
            return
        turn = self._active
        if turn is None or turn.conversation != self._conversation:
            return
        shown = turn.stops == self._stops  # after «Detener» the rest is thrown away
        if method == "item/started":
            self._on_item(params.get("item") or {}, shown)
        elif method == "item/fileChange/patchUpdated":
            self._note_changes(params.get("itemId"), params.get("changes"))
        elif method == "turn/started":
            turn.id = (params.get("turn") or {}).get("id")
            if shown:
                self.turn_started.emit()
        elif method == "turn/completed":
            done = params.get("turn") or {}
            if turn.id in (None, done.get("id")) and not turn.done.done():
                turn.done.set_result(done)
        elif method == "error":
            if not params.get("willRetry"):
                turn.error = (params.get("error") or {}).get("message", "")
        elif not shown:
            return
        elif method in ("item/agentMessage/delta", "item/plan/delta"):
            self.text_delta.emit(params.get("delta", ""))
        elif method == "item/completed":
            item = params.get("item") or {}
            if item.get("type") == "webSearch":  # its query is only known at the end
                self.tool_used.emit(summarize_tool("WebSearch", {"query": item.get("query", "")}))

    def _on_item(self, item: dict, shown: bool) -> None:
        kind = item.get("type")
        if kind == "fileChange":
            self._note_changes(item.get("id"), item.get("changes"))  # what its approval request will be about
        if not shown:
            return
        if kind == "reasoning":
            self.activity.emit("Pensando")
        elif kind in ("agentMessage", "plan"):
            self.turn_started.emit()
        elif kind == "commandExecution":
            self._show_tool("Bash", {"command": _unwrap(str(item.get("command", "")))[0]})
        elif kind == "fileChange":
            for change in item.get("changes") or []:
                added = (change.get("kind") or {}).get("type") == "add"
                self._show_tool("Write" if added else "Edit", {"file_path": str(change.get("path", ""))})
        elif kind == "mcpToolCall":
            arguments = item.get("arguments")
            name = f"mcp__{item.get('server')}__{item.get('tool')}"
            self._show_tool(name, arguments if isinstance(arguments, dict) else {})
        elif kind == "webSearch":
            self.activity.emit(verb("WebSearch"))
        elif kind == "dynamicToolCall" and item.get("tool") == MEMORY_TOOL_NAME and item.get("namespace") is None:
            arguments = item.get("arguments")
            self._show_tool(CONSULT_MEMORY, arguments if isinstance(arguments, dict) else {})

    def _show_tool(self, name: str, tool_input: dict) -> None:
        self.activity.emit(verb(name))
        self.tool_used.emit(summarize_tool(name, tool_input))

    def _note_changes(self, item_id: object, changes: object) -> None:
        """Keep every path a fileChange names: a later patch does not take back an earlier one."""
        if not isinstance(item_id, str) or not isinstance(changes, list):
            return
        known = self._changes.setdefault(item_id, [])
        for change in changes:
            change = change if isinstance(change, dict) else {}
            kind = change.get("kind") or {}
            entry = (kind.get("type", "update"), change.get("path"), kind.get("move_path"))
            if entry not in known:
                known.append(entry)

    def _on_usage(self, params: dict) -> None:
        usage = params.get("tokenUsage") or {}
        total, last = _tokens(usage.get("total") or {}), usage.get("last") or {}
        turn = self._active
        if turn is not None and params.get("turnId") == turn.id:  # not the one repeated when a chat is resumed
            seen = self._total if self._total is not None else _since(total, _tokens(last))
            self._tokens = self._tokens + _since(total, seen)
            self.token_usage.emit(self._tokens, self._conversation)
        self._total = total
        gauge = calculated_context(last.get("inputTokens") or 0, usage.get("modelContextWindow"))
        if gauge:
            self.context_usage.emit(gauge, self._conversation)

    # ------------------------------------------------------------ permissions
    async def _on_request(self, client: CodexClient, generation: int, method: str, params: dict) -> dict:
        """Answer a request of Codex. Whatever is not of the turn under way, or is not known, is declined."""
        turn = self._active

        def current() -> bool:
            return (
                generation == self._conversation
                and client is self._client
                and turn is not None
                and turn.conversation == generation
                and turn.stops == self._stops
                and params.get("threadId") == turn.thread_id
            )

        if method == "item/commandExecution/requestApproval":
            allowed = current() and await self._allow_command(params)
            return {"decision": "accept" if allowed and current() else "decline"}
        if method == "item/fileChange/requestApproval":
            allowed = current() and await self._allow_files(params)
            return {"decision": "accept" if allowed and current() else "decline"}
        if method == "mcpServer/elicitation/request":
            allowed = current() and await self._allow_mcp(params)
            return {"action": "accept" if allowed and current() else "decline"}
        if method == "item/tool/call" and current() and self._is_memory_call(params):
            return await self._consult_memory(params, current)
        if generation == self._conversation and client is self._client:
            self._refused(method)
        if method == "item/permissions/requestApproval":
            return {"permissions": {}, "scope": "turn"}  # nothing granted
        if method == "item/tool/requestUserInput":
            return {"answers": {}}
        if method == "item/tool/call":
            return {"contentItems": [], "success": False}
        raise CodexError("not supported")  # the client answers with an error

    @staticmethod
    def _is_memory_call(params: dict) -> bool:
        return params.get("tool") == MEMORY_TOOL_NAME and params.get("namespace") is None

    async def _consult_memory(self, params: dict, current: Callable[[], bool]) -> dict:
        """consultar_memoria: Codex asks for no approval of a dynamic tool, so the whole permission is here."""
        arguments = params.get("arguments")
        arguments = arguments if isinstance(arguments, dict) else {}
        if not await self._decide(CONSULT_MEMORY, arguments) or not current():
            return {"contentItems": [], "success": False}
        topic = arguments.get("tema")
        topic = topic.strip()[: active_window.MAX_FIELD] if isinstance(topic, str) else ""
        text = memory_answer(topic, self.recall(topic))  # read after the card: the memory may be off by now
        return {"contentItems": [{"type": "inputText", "text": text}], "success": True}

    def _refused(self, what: str) -> None:
        self.warning.emit(f"GPT pidió algo que Estrela todavía no permite ({what}): lo denegué.")

    async def _decide(self, tool_name: str, tool_input: dict, detail: str | None = None) -> bool:
        """Whether the call runs: the rules of every engine (core/permissions.py) and, here, those of the modes the
        Claude CLI applies by itself (Bypass, Plan, Aceptar ediciones)."""
        mode = self.permission_mode
        if mode == config.BYPASS_MODE:
            return True
        decision = permissions.decide(
            tool_name, tool_input, mode=mode, auto_read_only=self.auto_read_only, companion=self.companion
        )
        if not decision.ask:
            return True
        if mode == "plan":
            return False  # plan mode changes nothing
        if mode == "acceptEdits" and tool_name == "Edit":
            return True
        return await self._ask_user(str(uuid.uuid4()), decision.title, detail or decision.detail)

    async def _ask_user(self, request_id: str, title: str, detail: str) -> bool:
        fut = self._pending[request_id] = self._loop.create_future()
        self.permission_requested.emit(request_id, title, detail)
        try:
            return await fut
        finally:
            self._pending.pop(request_id, None)

    async def _allow_command(self, params: dict) -> bool:
        command = params.get("command")
        if isinstance(command, list):
            command = shlex.join(str(part) for part in command)
        kind = params.get("kind") or "command"
        if kind != "command" or params.get("networkApprovalContext") or not isinstance(command, str) or not command:
            self._refused("permiso de red o entrada a un comando abierto")
            return False
        shown, script = _unwrap(command)
        folder = params.get("cwd")  # Codex can run it in another folder, and the line does not say so
        if folder and os.path.realpath(folder) != os.path.realpath(config.SESSION_DIR):
            shown += f"\n\nEn la carpeta: {folder}"
        return await self._decide("Bash", {"command": command if script is None else script}, detail=shown)

    @staticmethod
    def _protected(path: str) -> bool:
        return is_protected_session_path(
            path,
            config.SESSION_DIR,
            str(config.SESSION_DIR),
            extra_roots=(config.CODEX_HOME, config.CLAUDE_HOME),
            extra_names=(".codex",),
        )

    async def _allow_files(self, params: dict) -> bool:
        changes = self._changes.get(params.get("itemId"))
        paths = [p for kind, path, moved in changes or [] for p in (path, moved) if p is not None]
        if not paths or not all(isinstance(p, str) and p.strip() for p in paths):
            self._refused("cambiar archivos sin decir cuáles")
            return False
        checked = paths + ([params["grantRoot"]] if params.get("grantRoot") else [])
        if any(self._protected(p) for p in checked):
            self.warning.emit(
                "Estrela no deja que GPT cambie sus ajustes ni sus datos (.claude/, .mcp.json, .codex, "
                "la carpeta de Codex ni la de sus chats): "
                f"si hace falta, hazlo tú. Denegado: {', '.join(paths)}"
            )
            return False
        lines = []
        for kind, path, moved in changes:
            if moved:
                lines.append(f"Mover: {path} → {moved}")
            else:
                lines.append(f"{ {'add': 'Crear', 'delete': 'Borrar'}.get(kind, 'Editar') }: {path}")
        if not await self._decide("Edit", {"file_path": ", ".join(paths)}, detail="\n".join(lines)):
            return False
        return not any(self._protected(p) for p in checked)  # a link may have changed while the card was open

    async def _allow_mcp(self, params: dict) -> bool:
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        server, tool, args = params.get("serverName"), meta.get("tool_name"), meta.get("tool_params") or {}
        if meta.get("codex_approval_kind") != "mcp_tool_call" or not server or not tool or not isinstance(args, dict):
            self._refused("una pregunta de un servidor MCP")
            return False
        # the card shows all the arguments (describe_tool cuts those of a tool it does not know)
        detail = None if server == PANEL_SERVER else json.dumps(args, ensure_ascii=False, indent=2)
        return await self._decide(f"mcp__{server}__{tool}", args, detail=detail)
