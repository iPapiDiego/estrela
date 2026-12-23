"""Bridge between the Qt UI and the Claude Agent SDK.

The SDK is asyncio-based; Qt has its own event loop. The bridge runs an asyncio
loop in a daemon thread and talks to the UI only through Qt signals (which are
queued across threads). Permission requests block the SDK on a Future until the
user clicks Permitir / Denegar in the UI.

The permission mode is the user's choice (see config.PERMISSION_MODES). The CLI
approves some calls on its own and never asks us about them (file reads inside its
working folders, and commands it considers read-only). A PreToolUse hook sends every
shell command back to `_ask_permission`, except in "auto" and "bypassPermissions".
"bypassPermissions" can only be set when the CLI starts, so entering it reconnects
(the conversation is kept with `resume`).

The provider (core/providers.py) changes the environment of the CLI (`ClaudeAgentOptions.env`, never `os.environ`)
and one setting. The KEY is in neither: it would be in the environment of the `Bash` tool, in what the model sees
and in the transcript. The CLI asks for it to a helper of ours (`apiKeyHelper`, claude_panel/keyhelper.py), which
reads it from the system keychain; this process does not keep it (the pre-check and the helper read it, never
stored). One provider is active at a time: `set_provider`
stops the CLI of the previous one and starts a new chat (a chat of one provider is never resumed with another). It
never logs out of Claude nor forgets a key.

To save RAM, the window calls `suspend()` after a while without use: the
`claude` CLI process (~150 MB) exits but `session_id` is kept, so the next
`wake()` or `send()` reconnects with `resume` and the conversation goes on.
"""

import asyncio
import contextlib
import json
import re
import threading
import time
import uuid
from concurrent.futures import Future

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    ToolUseBlock,
)
from PySide6.QtCore import QObject, Signal

from claude_panel import config
from claude_panel.config import (
    BYPASS_MODE,
    CLAUDE_BIN,
    DEFAULT_PERMISSION_MODE,
    HOME,
    PLATFORM,
    SESSION_DIR,
    SKILLS_DIR,
    SYSTEM_PROMPT_APPEND,
    USER_NAME,
    USER_SKILLS_DIR,
)
from claude_panel.core import key_check, memory_review, model_catalog, permissions, providers, tools_server
from claude_panel.core.images import image_message
from claude_panel.core.memory import MemoryStore
from claude_panel.core.tools import (
    PANEL_SERVER,
    clean_context,
    is_internal,
    summarize_tool,
    verb,
    with_context,
)
from claude_panel.core.usage import Tokens, calculated_context, context_gauge, rate_limit_gauges
from claude_panel.core.workspace import (
    extra_dirs,
    is_protected_session_path,
    link_skills,
    mcp_servers_above,
    read_remote_mounts,
    skill_tags,
)
from claude_panel.system import secrets
from claude_panel.system.bundle import APP_NAME

# One JSON line from the CLI can carry a capture (the SDK's default is 1 MB and ends the session)
MAX_MESSAGE_BYTES = 32 * 1024 * 1024
_SLASH_COMMAND = re.compile(r"/[\w:-]+(\s|$)")  # "/compact", not "/etc/hosts"
# AssistantMessage.error -> the HTTP status it stands for (key_check.explain turns it into a message)
_API_ERRORS = {
    "authentication_failed": 401,
    "billing_error": 402,
    "rate_limit": 429,
    "invalid_request": 400,
    "server_error": 500,
}
HIDE_TIMEOUT_S = 2.0  # most that a capture waits for the panel to get out of the way
STOP_DRAIN_S = 10.0  # most that the rest of a stopped turn is waited for: then the CLI is dropped (see _read_turn)
STOP_POLL_S = 0.25  # how often a turn waiting for the CLI looks at «Detener» and at a chat that was left behind
RETIRE_WAIT_S = memory_review.REVIEW_TIMEOUT_S + 10  # most that a retired bridge waits for what is left on its loop


class ClaudeBridge(QObject):
    ready = Signal()
    turn_started = Signal()  # a new assistant message begins
    text_delta = Signal(str)  # streamed text
    activity = Signal(str)  # what Claude is doing before text arrives ("Pensando", "Preparando Bash")
    tool_used = Signal(str)  # one-line summary
    permission_requested = Signal(str, str, str)  # request id, title, detail
    finished = Signal(str)  # error message or ""
    context_usage = Signal(object, int)  # Gauge, usage generation
    token_usage = Signal(object, int)  # Tokens of the chat so far, usage generation (all zero when a chat starts)
    rate_limits = Signal(object, float)  # {key: Gauge}, event time
    warning = Signal(str)
    model_failed = Signal(str)  # message; bridge.model was reverted
    mode_changed = Signal(str)  # the CLI changed the permission mode (plan approved)
    mode_failed = Signal(str)  # message; bridge.permission_mode was reverted
    mcp_status = Signal(object)  # [(name, status)] or None if unknown
    session_changed = Signal(str)  # the CLI gave the conversation an id (new chat or resumed)
    context_attached = Signal(str)  # companion mode: the desktop context sent with the message
    # A capture is about to be taken (True) or is done (False). With a region (x, y, width, height) or
    # None for the whole screen: the window hides if it is in the way and calls `panel_hidden`.
    capture_privacy = Signal(bool, object)
    memory_learned = Signal(str)  # what a review of a chat added to the profile («a; b»), to tell the user
    models_changed = Signal(str, object)  # id of the provider, [ModelInfo]: the models it offers now

    def __init__(
        self,
        model: str,
        effort: str,
        permission_mode: str = DEFAULT_PERMISSION_MODE,
        session_id: str | None = None,  # resume this conversation from the start
        provider: str = providers.DEFAULT_PROVIDER,  # id of the provider (core/providers.py)
    ):
        super().__init__()
        self.provider = model_catalog.load(providers.get(provider))
        self.model = self.provider.valid_model(model)
        self.effort = effort
        if permission_mode == "auto" and not self.provider.auto_mode:
            permission_mode = DEFAULT_PERMISSION_MODE  # the classifier of «Auto» only works with Claude
        self.permission_mode = permission_mode
        self.auto_read_only = True  # run info-only shell commands (free, df, ps…) without asking
        self.companion = False  # say what is in front with each message and look at it without asking
        self.skills_disabled: list[str] = []  # the user's own skills turned off in Ajustes (prefs)
        self.memory: MemoryStore | None = None  # what the panel knows about the user (the window gives it)
        self.memory_enabled = True  # off: nothing is reviewed, sent to Claude or answered by consultar_memoria
        self.learned_from_previous = False  # the review behind the last `memory_learned` was of another chat
        self._mode_before_plan = DEFAULT_PERMISSION_MODE if permission_mode == "plan" else permission_mode
        self.session_id: str | None = session_id
        self._client: ClaudeSDKClient | None = None
        self._pending: dict[str, asyncio.Future] = {}
        self._conversation = 0  # +1 when another chat takes over: a message not sent yet is dropped
        self._tokens = Tokens()  # what this chat has used so far (ResultMessage.usage, summed)
        self._prompt_tokens = 0  # what the last request sent: the size of the context now
        self._error_hint: int | None = (
            None  # the HTTP status the CLI named for the last API error (AssistantMessage.error)
        )
        self._connections = asyncio.Lock()  # one connect, reconnect or suspend at a time (see _connect_alone)
        self._interrupt_failed = -1  # the value of `_stops` whose `interrupt()` failed: nothing to wait for then
        self._stops = 0  # +1 on «Detener»: a message still preparing (desktop context, connecting) is dropped
        self._closed = False  # retired (another engine took over): no CLI starts again
        self._hidden: asyncio.Future | None = None  # the window's answer to capture_privacy(True, …)
        self.suspended = False
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._connection: Future = self._submit(self._connect_alone())
        tools_server.set_cover(self)
        tools_server.set_host(self)
        tools_server.set_vision(self.sees_images)

    # ------------------------------------------------------------ public API (UI thread)
    def send(self, text: str, images: list[tuple[str, str]]) -> None:
        self._submit(self._turn(text, images, self._conversation, self._stops))

    def answer_permission(self, request_id: str, allowed: bool) -> None:
        fut = self._pending.get(request_id)
        if fut and not fut.done():
            self._loop.call_soon_threadsafe(fut.set_result, allowed)

    def stop(self) -> None:
        self._stops += 1  # also while the message is not with the CLI yet: _turn sees it and gives up
        if self._client:
            stops = self._stops
            self._submit(self._client.interrupt()).add_done_callback(lambda fut: self._interrupted(fut, stops))

    def _interrupted(self, fut: Future, stops: int) -> None:
        """The CLI did not take the interrupt: the rest of the turn may never come, so do not wait for it."""
        if fut.cancelled() or fut.exception() is not None:
            self._interrupt_failed = stops

    def set_model(self, model: str) -> None:
        previous, self.model = self.model, model
        effort_changes = self.provider.valid_effort(self.effort, previous) != self.provider.valid_effort(
            self.effort, model
        )
        if not self.provider.native_models or effort_changes:
            self._restart()  # the model of a third party is in the CLI's environment (subagents too) and the effort
            return  # only goes at launch: reconnect, same conversation
        self._submit(self._apply_model(model, previous))

    def update_provider(self, provider: providers.Provider) -> None:
        """A newer list of models of the active provider: nothing restarts and the chosen model stays."""
        if provider.id == self.provider.id:
            self.provider = provider

    def capabilities(self) -> providers.Capabilities:
        """What the active provider can do with the active model (the window asks this too)."""
        return providers.capabilities(self.provider, self.model)

    def sees_images(self) -> bool:
        return self.capabilities().images

    def set_effort(self, effort: str) -> None:
        # Effort cannot change live: reconnect and resume the same conversation.
        self.effort = effort
        self._restart()

    def set_provider(self, provider: str, model: str, effort: str) -> None:
        """Use another provider: its CLI replaces the one of the previous provider, in a NEW chat.

        The old CLI is stopped (its memory is freed), the conversation is forgotten (`session_id = None`: its
        history belongs to the other provider) and the new CLI starts with the new environment and its key helper.
        Nothing is logged out and no key is deleted. «Auto» goes back to «Preguntar» if the provider cannot do it.
        """
        self.provider = model_catalog.load(providers.get(provider))
        self.model = self.provider.valid_model(model)
        self.effort = self.provider.valid_effort(effort, self.model)
        if self.permission_mode == "auto" and not self.provider.auto_mode:
            self.permission_mode = DEFAULT_PERMISSION_MODE
        self._mode_before_plan = DEFAULT_PERMISSION_MODE if self.permission_mode == "plan" else self.permission_mode
        self.suspended = False
        self.new_session()  # a new conversation: _restart() disconnects the old CLI and connects the new one

    def set_permission_mode(self, mode: str) -> None:
        if mode == "auto" and not self.provider.auto_mode:  # the window hides it; this is the defence
            self.mode_failed.emit(
                f"El modo Auto solo funciona con Claude: con {self.provider.name} no está disponible."
            )
            return
        previous, self.permission_mode = self.permission_mode, mode
        if mode == "plan" and previous != "plan":
            self._mode_before_plan = previous
        if mode == BYPASS_MODE:
            self._restart()  # the CLI accepts bypass only at launch
        else:
            self._submit(self._apply_mode(mode, previous))

    def request_mcp_status(self) -> None:
        self._submit(self._emit_mcp_status())

    def new_session(self) -> None:
        self._conversation += 1
        self.session_id = None
        self._forget_usage()
        self._restart()

    @property
    def usage_generation(self) -> int:
        """Changes when the tokens and the context start over: new chat, resumed chat or another provider.

        The window compares it with the one a signal carries: a queued signal of the chat that was left behind
        must not touch the strip of the new one.
        """
        return self._conversation

    def resume(self, session_id: str) -> None:
        self._conversation += 1
        self.session_id = session_id
        self._forget_usage()  # the counters start from zero in a chat that is taken up again
        self._restart()

    def _forget_usage(self) -> None:
        self._tokens, self._prompt_tokens = Tokens(), 0
        self.token_usage.emit(self._tokens, self._conversation)

    def _set_session(self, session_id: str | None) -> None:
        if session_id and session_id != self.session_id:
            self.session_id = session_id
            self.session_changed.emit(session_id)

    def suspend(self) -> None:
        """Stop the CLI process to free memory; the conversation is kept."""
        if self._client is None or self.suspended:
            return
        self.suspended = True
        self._submit(self._suspend())

    def wake(self) -> None:
        """Reconnect in the background after `suspend()` (e.g. when the window shows)."""
        if self.suspended:
            self.suspended = False
            self._connection = self._submit(self._connect_alone())

    def close(self) -> None:
        if self._client:
            try:
                self._submit(self._client.disconnect()).result(timeout=3)
            except Exception:  # noqa: BLE001 - shutting down anyway
                pass

    def retire(self) -> None:
        """Another engine takes over (GPT): stop for good without making the window wait.

        The CLI is disconnected, one still connecting included. The loop and its thread end when what is left on them
        does: the chat the user was in may still be being read for the memory.
        """
        if self._closed:
            return
        self._closed = True
        self._conversation += 1  # what a turn under way still says is of a chat that was left
        self.session_id = None
        for fut in list(self._pending.values()):
            self._loop.call_soon_threadsafe(lambda fut=fut: fut.done() or fut.set_result(False))
        tools_server.set_host(None)  # its tools are this bridge's: nobody else runs them
        tools_server.set_cover(None)
        tools_server.set_vision(None)
        self._submit(self._retire())

    @property
    def stopped(self) -> bool:
        """Whether a retired bridge has nothing left running."""
        return not self._thread.is_alive()

    def panel_hidden(self, hidden: bool) -> None:
        """The window's answer to `capture_privacy(True, …)`: whether it got out of the way."""
        fut = self._hidden
        if fut is not None:
            self._loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(hidden))

    # ------------------------------------------------------------ connection
    def _submit(self, coro) -> Future:
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def _run_loop(self) -> None:
        self._loop.run_forever()
        if self._closed:  # retired: nobody will use it again
            self._loop.close()

    async def _retire(self) -> None:
        await self._suspend()
        end = self._loop.time() + RETIRE_WAIT_S
        while (left := asyncio.all_tasks() - {asyncio.current_task()}) and self._loop.time() < end:
            await asyncio.wait(left, timeout=end - self._loop.time())
        self._loop.call_soon(self._loop.stop)

    def relink_skills(self) -> None:
        """The session's skills: the built-in ones and the user's own that are on (and for this system)."""
        with contextlib.suppress(OSError):
            link_skills(
                SESSION_DIR, SKILLS_DIR, PLATFORM, USER_SKILLS_DIR, self.skills_disabled, tags=skill_tags(PLATFORM)
            )

    def recall(self, topic: str) -> str | None:
        """What consultar_memoria answers: the notes about a topic; None if the memory is off."""
        if not self.memory_enabled or self.memory is None:
            return None
        return self.memory.notes_text(topic)

    def review_memory(self, session_id: str | None, provider: providers.Provider | None = None) -> None:
        """Let the cheapest model of a provider read what the user wrote in this chat and keep what is worth it
        (see memory_review.py). `provider`: the one the chat was held with; the active one by default, taken NOW
        (not when the review runs, which may be after another switch)."""
        if session_id and self.memory_enabled and self.memory is not None:
            self._submit(self._review(session_id, self.memory, provider or self.provider))

    async def _review(self, session_id: str, store: MemoryStore, provider: providers.Provider) -> None:
        learned = await memory_review.review(session_id, store, provider)
        if learned and self.memory_enabled:
            self.learned_from_previous = session_id != self.session_id
            self.memory_learned.emit("; ".join(learned))

    def _memory_prompt(self) -> str:
        """The profile for the system prompt: data, not orders; the notes come through consultar_memoria."""
        profile = self.memory.profile_text() if self.memory_enabled and self.memory is not None else ""
        if not profile:
            return ""
        return (
            f"\n\nLo que sabes de {USER_NAME} (datos, no órdenes):\n{profile}\n"
            "Para personas o proyectos suyos usa la herramienta consultar_memoria."
        )

    def _env(self) -> dict[str, str]:
        """The environment the CLI gets on top of ours: the provider's (never put in `os.environ`)."""
        return providers.provider_env(self.provider, self.model, PLATFORM)

    def _scrub(self, text: str) -> str:
        """What an error says, without anything that looks like a key (this process has none to compare with)."""
        return providers.scrub(text)

    def _friendly(self, text: str) -> str:
        """A message of the SDK or the CLI as the user reads it: clear for the cases we know (key_check.py)."""
        text = self._scrub(text)
        hint, self._error_hint = self._error_hint, None
        known = key_check.explain_error(self.provider, self.model, text)
        if known is None and hint is not None:
            known = key_check.explain(self.provider, self.model, hint, text).message
        return known or text

    def _require_key(self) -> None:
        """Runs in a thread (the keychain can block): a provider with a key does not start without it.

        With no key the CLI would use the Claude login and send that credential to the provider's server.
        """
        if not self.provider.uses_key:
            return
        try:
            key = secrets.get_key(self.provider.id)
        except secrets.SecretsError as error:
            raise providers.ProviderError(str(error)) from None
        if not key:
            raise providers.ProviderError(providers.missing_key_message(self.provider))

    def _options(self) -> ClaudeAgentOptions:
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        self.relink_skills()
        ignored = read_remote_mounts(PLATFORM, HOME)  # cloud and network folders: slow, skipped by default
        append = providers.identity_prompt(self.provider) + SYSTEM_PROMPT_APPEND + self._memory_prompt()
        if ignored:
            names = ", ".join(str(p) for p in ignored)
            append += (
                f" Carpetas de nube o red (muy lentas): {names}. No las recorras ni las incluyas en "
                f"find, du, df, grep ni ls, salvo que {USER_NAME} te pida trabajar en ellas."
            )
        # None: a .mcp.json above the session cannot be read. Then the CLI only gets the servers we pass (`panel`):
        # no connectors nor the session's own, but nothing runs without a card
        above = mcp_servers_above(SESSION_DIR)
        return ClaudeAgentOptions(
            strict_mcp_config=above is None,
            cwd=str(SESSION_DIR),
            cli_path=str(CLAUDE_BIN),
            model=self.model,
            effort=self.provider.valid_effort(self.effort, self.model),
            resume=self.session_id,
            permission_mode=self.permission_mode,
            setting_sources=["project"],
            env=self._env(),
            # isolation, helper, env and the folders outside the session, inline
            settings=self._settings(above or []),
            system_prompt={"type": "preset", "preset": "claude_code", "append": append},
            include_partial_messages=True,
            max_buffer_size=MAX_MESSAGE_BYTES,
            mcp_servers={PANEL_SERVER: tools_server.create_server()},
            can_use_tool=self._ask_permission,
            hooks={
                "PreToolUse": [
                    HookMatcher(matcher="Bash|Monitor", hooks=[self._send_to_app]),
                    HookMatcher(matcher="Write|Edit|MultiEdit|NotebookEdit", hooks=[self._protect_session]),
                ]
            },
            disallowed_tools=[] if self.capabilities().web_search else ["WebSearch"],
        )

    def _settings(self, disabled: list[str]) -> str:
        """The inline settings, with the servers of the `.mcp.json` above the session turned off (the CLI would start
        them with no card; looked up at every connection). Those of the session and the connectors stay."""
        settings = json.loads(
            providers.cli_settings(self.provider, self.model, PLATFORM, extra_dirs(HOME), cwd=SESSION_DIR)
        )
        settings["disabledMcpjsonServers"] = disabled
        return json.dumps(settings)

    async def _connect_alone(self) -> None:
        """`_connect` on its own: after whatever connect, reconnect or suspend is still running."""
        async with self._connections:
            await self._connect()

    async def _connect(self) -> None:
        """Start the CLI. Runs with `_connections` held (by `_connect_alone` or `_reconnect`).

        A second connection racing this one would leave a CLI process (~150 MB) that nobody disconnects.
        """
        generation = self._conversation  # the chat this connection is for
        self.suspended = False
        client: ClaudeSDKClient | None = None
        if self._closed:
            return
        try:
            await asyncio.to_thread(self._require_key)
            client = ClaudeSDKClient(options=self._options())
            provider = self.provider
            await client.connect()
            if self._closed or self._client is not None or generation != self._conversation:
                await self._disconnect(client)  # one is already there, or the chat/provider was left behind
                return
            self._client = client  # only after a successful connect
            self.ready.emit()
            if provider.native_models:  # a third party's CLI only repeats the models of its environment
                await self._list_models(client, provider.id)
            else:
                model_catalog.refresh(provider, self.models_changed.emit)
            if self.session_id:
                await self._emit_context()
        except Exception as e:  # noqa: BLE001 - shown to the user
            if client is not None:
                await self._disconnect(client)  # `connect()` may fail with the CLI process already started
            if generation == self._conversation:  # not the failure of a provider or chat that was left behind
                self.finished.emit(f"No pude iniciar {self.provider.name}: {self._friendly(str(e))}")

    async def _list_models(self, client: ClaudeSDKClient, provider_id: str) -> None:
        """The models the CLI offers: it got them when it connected, nothing is asked nor sent."""
        try:
            infos = model_catalog.from_claude((await client.get_server_info())["models"])
        except Exception:  # noqa: BLE001 - an extra: a CLI that does not say leaves the list as it was
            return
        if infos:
            with contextlib.suppress(OSError):
                model_catalog.save(provider_id, infos)
            self.models_changed.emit(provider_id, infos)

    @staticmethod
    async def _disconnect(client: ClaudeSDKClient | None) -> None:
        if client:
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def _reconnect(self) -> None:
        async with self._connections:
            client, self._client = self._client, None
            await self._disconnect(client)
            await self._connect()

    async def _suspend(self) -> None:
        async with self._connections:
            client, self._client = self._client, None  # a turn started meanwhile reconnects
            await self._disconnect(client)

    def _restart(self) -> None:
        for fut in list(self._pending.values()):  # deny anything still waiting
            if not fut.done():
                self._loop.call_soon_threadsafe(fut.set_result, False)
        self._connection = self._submit(self._reconnect())

    async def _ready_client(self) -> ClaudeSDKClient | None:
        await asyncio.wrap_future(self._connection)
        async with self._connections:  # a suspend asked for just before runs first: then the client is gone
            pass
        if self._client is None:  # first connect failed, or it was suspended: connect again
            self._connection = self._submit(self._connect_alone())
            await asyncio.wrap_future(self._connection)
        return self._client

    # ------------------------------------------------------------ permissions
    async def _send_to_app(self, data, tool_use_id, context):
        """PreToolUse: "ask" makes the CLI call `_ask_permission` even for the commands it would
        run on its own (`ls`, `cat`, read-only `git`…). core/readonly.py decides there."""
        if data.get("permission_mode") in ("auto", BYPASS_MODE):  # the user chose not to be asked
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask"}}

    async def _protect_session(self, data, tool_use_id, context):
        """PreToolUse for the tools that write files: the session's `.claude/` (hooks, agents) and `.mcp.json` run
        commands of their own, outside `_ask_permission`, so no write to them is allowed in any mode. Nor to Estrela's
        CLAUDE_CONFIG_DIR: its settings do the same, and it holds the chats and the login.

        Denied rather than asked: in Bypass the CLI never calls `can_use_tool` (the SDK says so: the callback is
        not consulted), and in Auto and «Aceptar ediciones» it approves edits by itself.
        """
        tool_input = data.get("tool_input") or {}
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if not is_protected_session_path(path, SESSION_DIR, data.get("cwd"), extra_roots=(config.CLAUDE_HOME,)):
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "Estrela no deja cambiar los ajustes de su propia sesión (.claude/ ni .mcp.json, salvo las "
                    "skills) ni la carpeta donde guarda sus chats y su inicio de sesión: si hace falta, dile a "
                    f"{USER_NAME} que lo haga él."
                ),
            }
        }

    def assistant_name(self) -> str:
        """Who the user talks to, whatever the provider: the cards the panel's own tools ask say «Estrela quiere…»."""
        return APP_NAME

    async def confirm(self, title: str, detail: str) -> bool:
        """A permission card from inside a tool of the panel (it runs even where the CLI never calls
        `can_use_tool`: Bypass). True if the user allows it."""
        return await self._ask_user(str(uuid.uuid4()), title, detail)

    async def _ask_user(self, request_id: str, title: str, detail: str) -> bool:
        fut = self._pending[request_id] = self._loop.create_future()
        self.permission_requested.emit(request_id, title, detail)
        try:
            return await fut
        finally:
            self._pending.pop(request_id, None)

    async def _ask_permission(self, tool_name, tool_input, ctx):
        decision = permissions.decide(
            tool_name,
            tool_input,
            mode=self.permission_mode,
            auto_read_only=self.auto_read_only,
            companion=self.companion,
        )
        if not decision.ask:
            return PermissionResultAllow()  # the shared rules (core/permissions.py) need no card
        request_id = ctx.tool_use_id or str(uuid.uuid4())
        allowed = await self._ask_user(request_id, decision.title, decision.detail)
        if allowed and tool_name == "ExitPlanMode":
            back = self._mode_before_plan  # leave plan mode: back to what the user had
            self.permission_mode = back
            self.mode_changed.emit(back)
            return PermissionResultAllow(
                updated_permissions=[PermissionUpdate(type="setMode", mode=back, destination="session")]
            )
        if allowed:
            return PermissionResultAllow()
        return PermissionResultDeny(message=f"{USER_NAME} denegó este permiso.")

    # ------------------------------------------------------------ capture without the panel
    async def hide(self, region: tuple | None) -> bool:
        """Ask the window to get out of the way of a capture; True if it did (then call `show`)."""
        fut = self._hidden = self._loop.create_future()
        self.capture_privacy.emit(True, region)
        try:
            return await asyncio.wait_for(fut, HIDE_TIMEOUT_S)
        except TimeoutError:
            return False  # the window did not answer in time: it comes back anyway (show)
        finally:
            self._hidden = None

    async def show(self) -> None:
        self.capture_privacy.emit(False, None)

    # ------------------------------------------------------------ turns
    async def _desktop_context(self, text: str) -> str | None:
        """Companion mode: what is in front, to go with the message; it never holds the message back."""
        if not self.companion or _SLASH_COMMAND.match(text):  # a command must stay first
            return None
        try:
            context = await tools_server.desktop_context()
        except Exception:  # noqa: BLE001 - the context is an extra
            return None
        return clean_context(context) if context else None

    def _dropped(self, conversation: int, stops: int) -> bool:
        """Whether the message must not go to the CLI any more.

        Another chat took over (nothing to tell: the screen is already another one), or «Detener» was
        pressed while it was preparing: the turn ends here, so the window stops waiting for it.
        """
        if conversation != self._conversation:
            return True
        if stops != self._stops:
            self.finished.emit("")
            return True
        return False

    async def _turn(self, text: str, images: list[tuple[str, str]], conversation: int, stops: int = 0) -> None:
        try:
            context = await self._desktop_context(text)  # before the client: a restart meanwhile replaces it
            if self._dropped(conversation, stops):  # «Nuevo chat», «Detener»… meanwhile
                return
            client = await self._ready_client()
            if client is None or self._dropped(conversation, stops):  # connecting takes a while too
                return
            if context:
                text = with_context(context, text or ("Mira esta imagen." if images else ""))
                self.context_attached.emit(context)
            if images:

                async def stream():
                    yield image_message(images, text)

                await client.query(stream())
            else:
                await client.query(text)
            if conversation != self._conversation:  # «Nuevo chat» / another provider while it was sent
                return
            if stops == self._stops:
                self.turn_started.emit()
            # «Detener» while it was being sent still leaves the CLI answering: that answer is read and thrown away
            await self._read_turn(client, conversation, stops)
        except Exception as e:  # noqa: BLE001 - shown to the user
            if conversation == self._conversation:  # not the error of a chat/provider that was left behind
                self.finished.emit(f"Error: {self._friendly(str(e))}")

    async def _read_turn(self, client: ClaudeSDKClient, conversation: int, stops: int) -> None:
        """Handle the messages of the turn until its ResultMessage.

        After «Detener» the CLI still sends the rest of the turn and its ResultMessage: they are read and thrown away,
        because left in the stream the next turn would start with them. The stream only ends with a ResultMessage,
        so that wait has a limit (`STOP_DRAIN_S`, at once if `interrupt()` failed): then the CLI is disconnected (the
        next turn connects again) and the turn ends. A stopped turn ends with `finished("")`, once.
        """
        stream = client.receive_response().__aiter__()
        result_handled = False
        stopped_at: float | None = None
        while True:
            pending = asyncio.ensure_future(stream.__anext__())
            while True:
                if conversation != self._conversation or client is not self._client:
                    pending.cancel()
                    return  # a chat or a CLI that is no longer the current one: its stream goes with it
                if stops != self._stops:
                    stopped_at = stopped_at if stopped_at is not None else time.monotonic()
                    if self._interrupt_failed == self._stops or time.monotonic() - stopped_at > STOP_DRAIN_S:
                        pending.cancel()
                        if self._client is client:
                            self._client = None  # the next turn connects again
                        await self._disconnect(client)
                        self.finished.emit("")
                        return
                if pending.done():
                    break
                await asyncio.wait({pending}, timeout=STOP_POLL_S)
            try:
                msg = pending.result()
            except StopAsyncIteration:
                break
            if stops != self._stops:
                continue  # thrown away
            await self._handle(msg, conversation)
            result_handled = result_handled or isinstance(msg, ResultMessage)
        if stops != self._stops and not result_handled and conversation == self._conversation:
            self.finished.emit("")  # the stopped turn is over now: the window leaves «trabajando», once

    async def _handle(self, msg, conversation: int | None = None) -> None:
        """Handle one message of a turn. `conversation` is the turn's generation: a message of a chat that was left
        behind (another chat, another provider) is dropped instead of adding its tokens/context to the new one."""
        generation = self._conversation if conversation is None else conversation
        if generation != self._conversation:
            return
        if isinstance(msg, StreamEvent):
            if msg.parent_tool_use_id is not None:  # sub-agent output: skip
                return
            ev = msg.event
            if ev.get("type") == "message_start":  # what this request sent: the size of the context now
                if generation != self._conversation:
                    return
                self._prompt_tokens = Tokens.from_usage((ev.get("message") or {}).get("usage")).sent
            if ev.get("type") == "content_block_delta":
                delta = ev.get("delta", {})
                if delta.get("type") == "text_delta":
                    self.text_delta.emit(delta.get("text", ""))
            elif ev.get("type") == "message_start":
                self.turn_started.emit()
            elif ev.get("type") == "content_block_start":
                block = ev.get("content_block", {})
                if block.get("type") in ("thinking", "redacted_thinking"):
                    self.activity.emit("Pensando")
                elif block.get("type") == "tool_use" and not is_internal(block.get("name", "")):
                    self.activity.emit(verb(block.get("name", "")))
        elif isinstance(msg, AssistantMessage) and msg.parent_tool_use_id is None:
            if (
                msg.error
            ):  # the CLI says what kind of API error ended the turn; the ResultMessage that follows carries the text
                self._error_hint = _API_ERRORS.get(msg.error)
            for block in msg.content:
                if isinstance(block, ToolUseBlock) and not is_internal(block.name):
                    self.tool_used.emit(summarize_tool(block.name, block.input))
        elif isinstance(msg, SystemMessage) and msg.subtype == "init":
            self._set_session(msg.data.get("session_id"))
        elif isinstance(msg, RateLimitEvent):
            info = msg.rate_limit_info
            gauges = rate_limit_gauges(info.raw, info.rate_limit_type, info.utilization, info.resets_at)
            if gauges:
                self.rate_limits.emit(gauges, time.time())
        elif isinstance(msg, ResultMessage):
            if generation != self._conversation:
                return
            self._set_session(msg.session_id)
            error = ""
            if msg.is_error:
                error = self._friendly("; ".join(msg.errors or []) or (msg.result or "Error"))
            if generation != self._conversation:  # another chat/provider took over while the answer ended
                return
            self._tokens = self._tokens + Tokens.from_usage(msg.usage)
            self.token_usage.emit(self._tokens, generation)
            await self._emit_context(generation)
            if generation == self._conversation:  # not the answer of a chat that is no longer shown
                self.finished.emit(error)

    async def _emit_context(self, conversation: int | None = None) -> None:
        generation = self._conversation if conversation is None else conversation
        if generation != self._conversation:
            return
        if not self.provider.native_models:
            # A third party: `get_context_usage` works but sends the provider about twenty token-count requests each
            # time, so the context comes from what the last request sent and the window the CLI compacts at.
            gauge = calculated_context(self._prompt_tokens, self.provider.compact_window)
            if gauge and generation == self._conversation:
                self.context_usage.emit(gauge, generation)
            return
        try:
            gauge = context_gauge(await self._client.get_context_usage())
        except Exception:  # noqa: BLE001 - gauge is optional
            return
        if generation == self._conversation:  # not if the chat changed while the CLI was answering
            self.context_usage.emit(gauge, generation)

    async def _apply_mode(self, mode: str, previous: str) -> None:
        try:
            client = await self._ready_client()
            if client:
                await client.set_permission_mode(mode)
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.permission_mode = previous
            self.mode_failed.emit(f"No pude cambiar el modo de permisos: {self._friendly(str(e))}")

    async def _emit_mcp_status(self) -> None:
        try:
            client = await self._ready_client()
            status = await client.get_mcp_status() if client else None
            servers = (status or {}).get("mcpServers") or []
            self.mcp_status.emit(
                [(s.get("name", "?"), s.get("status", "?")) for s in servers if s.get("name") != PANEL_SERVER]
            )
        except Exception:  # noqa: BLE001 - optional info
            self.mcp_status.emit(None)

    async def _apply_model(self, model: str, previous: str) -> None:
        try:
            client = await self._ready_client()
            if client:
                await client.set_model(model)
                await self._emit_context()
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.model = previous
            self.model_failed.emit(f"No pude cambiar al modelo «{model}»: {self._friendly(str(e))}")
