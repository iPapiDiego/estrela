"""The memory review of a chat of GPT: a short-lived `codex app-server` of its own. No Qt and no SDK here.

It reads the chat that Codex keeps and asks the small model of the provider of THAT chat, in an ephemeral thread
with no tools (`isolatedDynamicTools`, checked with Codex `REVIEW_MIN_VERSION`). It cannot act: every request of the
server is refused without a card, and a request or an item that is not talk gives the whole review up. It does not
touch the chat of the window, its config.toml or its account (the token is not renewed here).

The messages go to nobody else: GPT by API needs its key (the key helper reads it, it is never here but for the
check that it exists), and a chat of the ChatGPT subscription is only read if the account of this process is the one
that held it. The switch of the memory (`MemoryStore.enabled`) is looked at when the review gets its turn, right
before anything goes to the model and when its answer is kept. One review runs at a time in the whole app: each one
is a process of its own (~140 MB).
"""

import asyncio
import contextlib
import os
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from claude_panel import config
from claude_panel.core import codex_config, memory_prompt, providers
from claude_panel.core.codex_client import CodexClient, CodexError
from claude_panel.core.memory import MemoryStore
from claude_panel.core.tools import without_context
from claude_panel.system import codex_auth, codex_cli, secrets

REVIEW_MIN_VERSION = (0, 179, 0)  # the isolation of the thread was only checked with it
REVIEW_TIMEOUT_S = memory_prompt.REVIEW_TIMEOUT_S
PAGE_TURNS = 5  # of thread/turns/list: a page is one line, and a turn with captures is several MB of it
QUEUE_POLL_S = 0.05  # how often a review waiting for another one looks again (only while there is a queue)
STOP_WAIT_S = 4.0  # most that stop_reviews() waits for the processes to be gone
_TALK = ("userMessage", "reasoning", "agentMessage")  # the only items of a review that cannot act
# what Codex 0.179.0 answers (code -32600) to thread/turns/list of a chat it does not have
_GONE = "thread not loaded: "

_one_at_a_time = threading.Lock()  # a thread lock: each bridge has its own loop
_running: dict[asyncio.Task, asyncio.AbstractEventLoop] = {}  # reviews under way or waiting, for stop_reviews()


async def review(
    session_id: str, store: MemoryStore, provider: providers.Provider, owner: codex_auth.ChatGPTAccount | None = None
) -> list[str]:
    """Read the messages of the user in this chat of GPT not read yet, and join what is worth keeping.

    Returns the texts that entered the profile. `owner`: the ChatGPT account of the chat, needed by the
    subscription. Any failure returns [] and leaves the chat unread; by API it is also left pending, for the next
    start (who owned a chat of ChatGPT is not kept on disk, so that one cannot wait).
    With the memory off, or with another review reading this chat, it does nothing and the chat stays as it was.
    """
    if not store.enabled:
        return []
    if provider.chatgpt_login and owner is None:
        store.drop_pending(session_id)
        return []
    if not store.claim(session_id):
        return []
    task = asyncio.current_task()
    _running[task] = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(_in_turn(session_id, store, provider, owner), REVIEW_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - a review never breaks a chat
        if provider.uses_key:
            store.add_pending(session_id)
        return []
    finally:
        _running.pop(task, None)
        store.release(session_id)


def stop_reviews(wait_s: float = STOP_WAIT_S) -> None:
    """The app is closing: cancel the reviews of every loop and wait, `wait_s` at most, for their Codex to be gone.

    With no time left they are cancelled all the same. From any thread but those loops. Whatever bridge started them,
    a retired one included.
    """
    asked: set[asyncio.Task] = set()
    end = time.monotonic() + wait_s
    while _running:
        for task, loop in list(_running.items()):
            if not loop.is_running():
                _running.pop(task, None)
            elif task not in asked:
                asked.add(task)
                with contextlib.suppress(RuntimeError):  # the loop ended meanwhile
                    loop.call_soon_threadsafe(task.cancel)
        if time.monotonic() >= end:
            break
        time.sleep(0.01)


async def _in_turn(
    session_id: str, store: MemoryStore, provider: providers.Provider, owner: codex_auth.ChatGPTAccount | None
) -> list[str]:
    """The review, when it is its turn. The time limit counts the wait: no review outlives what a retired bridge
    (of either engine) waits for it, so none is left with its process or holding the turn."""
    async with _my_turn():
        if not store.enabled:  # turned off while it waited
            return []
        if provider.uses_key and not await _key_ready(session_id, store, provider):
            return []
        return await _review(session_id, store, provider, owner)


@contextlib.asynccontextmanager
async def _my_turn() -> AsyncIterator[None]:
    """Wait for the review under way, if any (cancelling the wait leaves the lock alone)."""
    while not _one_at_a_time.acquire(blocking=False):
        await asyncio.sleep(QUEUE_POLL_S)
    try:
        yield
    finally:
        _one_at_a_time.release()


async def _key_ready(session_id: str, store: MemoryStore, provider: providers.Provider) -> bool:
    """Whether the key of the provider is there. If it is gone the chat is dropped: it goes to nobody else; with
    the keychain locked it waits."""
    try:
        there = bool(await asyncio.to_thread(secrets.get_key, provider.id))
    except secrets.SecretsError:
        store.add_pending(session_id)
        return False
    if not there:
        store.drop_pending(session_id)
    return there


async def _find_codex() -> Path:
    codex = await asyncio.to_thread(codex_cli.find_codex)
    if codex is None:
        raise CodexError(codex_cli.MISSING_MESSAGE)
    if codex_cli.version_numbers(await asyncio.to_thread(codex_cli.cached_version, codex)) < REVIEW_MIN_VERSION:
        raise CodexError("Este Codex es anterior al que se comprobó para el repaso.")
    return codex


class _Reviewer:
    """What the app-server of one review says: the answer of the model, and whether it tried to do anything."""

    def __init__(self):
        self.done: asyncio.Future = asyncio.get_running_loop().create_future()  # the turn that ended, or None
        self.unsafe = False
        self.answer: list[str] = []
        self.client = CodexClient(on_notification=self._notified, on_request=self._refuse, on_closed=self._end)

    def _end(self, turn: dict | None = None) -> None:
        if not self.done.done():
            self.done.set_result(turn)

    def _give_up(self) -> None:
        self.unsafe = True
        self._end()

    def _notified(self, method: str, params: dict) -> None:
        if method in ("item/started", "item/completed"):
            item = params.get("item") or {}
            if item.get("type") not in _TALK:
                self._give_up()
            elif method == "item/completed" and item.get("type") == "agentMessage":
                self.answer.append(item.get("text", ""))
        elif method == "turn/completed":
            self._end(params.get("turn") or {})

    async def _refuse(self, method: str, params: dict) -> None:
        self._give_up()
        raise CodexError("Solicitud rechazada")  # the client answers with an error: nothing is approved

    async def start(self, codex: Path, provider: providers.Provider, folder: Path) -> None:
        config.CODEX_HOME.mkdir(parents=True, exist_ok=True)
        folder.mkdir(parents=True, exist_ok=True)
        env = codex_config.codex_env(os.environ)
        env["PATH"] = codex_cli.path_with(codex, env.get("PATH", ""))
        helper = providers.helper_argv(provider) if provider.uses_key else None
        argv = [str(codex), *codex_config.cli_overrides(provider, helper), "app-server"]
        await self.client.start(argv, env, folder)
        info = {"name": config.APP_ID, "version": config.VERSION}
        await self.client.request("initialize", {"clientInfo": info, "capabilities": {"experimentalApi": True}})
        await self.client.notify("initialized")

    async def same_account(self, owner: codex_auth.ChatGPTAccount) -> bool:
        """Whether this process is signed in as the owner of the chat. It does not renew the token: the Codex of the
        chat may be doing it, and two at once can end the session of the user."""
        try:
            account = codex_auth.account_from(await self.client.request("account/read", {"refreshToken": False}))
        except (CodexError, AttributeError):
            return False
        return account is not None and owner.same_owner(account)

    async def user_messages(self, session_id: str) -> list[str] | None:
        """The text of every message of the user in the chat, oldest first, without the desktop context; None if
        Codex no longer has the chat (a deleted CODEX_HOME, another computer…): there will be nothing to learn."""
        messages: list[str] = []
        cursor, seen = None, set()
        while True:
            params = {"threadId": session_id, "itemsView": "full", "sortDirection": "asc"}
            try:
                page = await self.client.request("thread/turns/list", params | {"limit": PAGE_TURNS, "cursor": cursor})
            except CodexError as error:
                if error.code == -32600 and str(error).startswith(_GONE):
                    return None
                raise
            for turn in page["data"]:
                messages += [_typed_text(i) for i in turn.get("items", []) if i.get("type") == "userMessage"]
            cursor = page.get("nextCursor")
            if not cursor:
                return messages
            if cursor in seen:
                raise CodexError("Cursor repetido")
            seen.add(cursor)

    async def ask(
        self, provider: providers.Provider, folder: Path, prompt: str, wanted: Callable[[], bool]
    ) -> str | None:
        """One turn in a thread of its own with no tools; the text the model answered. None if it is not `wanted`
        any more when the messages are about to be sent."""
        params = {
            "model": provider.small_model,
            "modelProvider": codex_config.API_PROVIDER_ID if provider.uses_key else "openai",
            "cwd": str(folder),
            "approvalPolicy": codex_config.APPROVAL_POLICY,
            "approvalsReviewer": "user",
            "sandbox": "read-only",
            "isolatedDynamicTools": True,  # with the next four: no tool, no MCP, no AGENTS.md, no skill
            "ephemeral": True,
            "environments": [],
            "baseInstructions": memory_prompt.SYSTEM_PROMPT,
            "developerInstructions": "",
            "config": {"model_reasoning_effort": "low"},
        }
        started = await self.client.request("thread/start", params)
        asks = started.get("approvalPolicy") == codex_config.APPROVAL_POLICY
        if not asks or started.get("approvalsReviewer") != "user" or self.unsafe:
            raise CodexError("Aislamiento no confirmado")
        turn = {"threadId": started["thread"]["id"], "model": provider.small_model, "effort": "low"}
        content = [{"type": "text", "text": prompt, "text_elements": []}]
        if not wanted():
            return None
        await self.client.request("turn/start", turn | {"input": content})
        result = await self.done
        if self.unsafe or not result or result.get("status") != "completed":
            raise CodexError("Repaso incompleto")
        return "".join(self.answer)


def _typed_text(item: dict) -> str:
    """The text parts of a userMessage (images and files are not read)."""
    text = "\n".join(part.get("text", "") for part in item.get("content", []) if part.get("type") == "text")
    return without_context(text)


async def _review(
    session_id: str, store: MemoryStore, provider: providers.Provider, owner: codex_auth.ChatGPTAccount | None
) -> list[str]:
    """The review itself, with its process; raises if it could not be done."""
    codex = await _find_codex()
    folder = config.CACHE_DIR / "memory-review"
    reviewer = _Reviewer()
    try:
        await reviewer.start(codex, provider, folder)
        if provider.chatgpt_login and not await reviewer.same_account(owner):  # before anything is read
            store.drop_pending(session_id)
            return []
        messages = await reviewer.user_messages(session_id)
        if not store.enabled:  # turned off while the chat was read
            return []
        unread = (messages or [])[store.reviewed_count(session_id) :]
        if not unread:
            store.drop_pending(session_id)
            return []
        typed = [m for m in unread if m.strip() and memory_prompt.written_by_user(m)]
        if not typed:  # only summaries, pastes and images: nothing the user wrote
            store.mark_reviewed(session_id, len(messages))
            return []
        known = [f"{f.key}: {f.text}" for f in store.facts[: memory_prompt.MAX_KNOWN]]
        prompt = memory_prompt.build_prompt(typed, known)
        answer = await reviewer.ask(provider, folder, prompt, lambda: store.enabled)
        if answer is None:
            return []
        ops = memory_prompt.parse_ops(answer)
        if ops is None:
            raise CodexError("Respuesta inválida")
        return store.apply_review(session_id, memory_prompt.unpinned_unless_asked(ops, typed), len(messages))
    finally:
        await reviewer.client.close()
