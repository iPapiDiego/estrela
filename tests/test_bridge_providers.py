"""El puente con proveedores: el entorno de la CLI, el cambio de proveedor y lo que nunca debe pasar."""

import asyncio
import json
import os
import threading

import pytest
from PySide6.QtCore import Qt

from claude_panel.core import bridge as bridge_mod
from claude_panel.core import memory_review, providers
from claude_panel.system import claude_auth
from conftest import stop_bridge, wait_for

KEY = "sk-test-0123456789"


class FakeClient:
    """Stands for ClaudeSDKClient: remembers the options it was born with and whether it was disconnected."""

    made: list = []

    def __init__(self, options):
        self.options = options
        self.disconnected = False
        FakeClient.made.append(self)

    async def connect(self):
        pass

    async def disconnect(self):
        self.disconnected = True

    async def get_context_usage(self):
        raise RuntimeError("no gauge in the tests")


@pytest.fixture
def make(monkeypatch, tmp_path, keychain):
    FakeClient.made = []
    monkeypatch.setattr(bridge_mod, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(bridge_mod, "PLATFORM", "linux")
    built = []

    def build(provider="claude", key=None, mode="default", session_id=None, model="opus"):
        if key:  # what Ajustes did: the key is in the keychain; the bridge never holds it
            keychain.put(provider, key)
        b = bridge_mod.ClaudeBridge(model, "medium", mode, session_id=session_id, provider=provider)
        built.append(b)
        b._connection.result(5)
        return b

    yield build
    for b in built:
        stop_bridge(b)


def settle(b):
    """Wait for the (re)connection the last call asked for."""
    b._connection.result(5)


def test_claude_by_subscription_starts_with_everything_neutralized(make, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example")
    make()
    env = FakeClient.made[-1].options.env
    assert env["ANTHROPIC_API_KEY"] == "" and env["ANTHROPIC_BASE_URL"] == "" and not any(env.values())


def test_claude_by_subscription_has_no_key_helper(make):
    make()
    options = FakeClient.made[-1].options
    settings = json.loads(options.settings)
    assert "apiKeyHelper" not in settings  # it keeps the Claude login
    assert settings["env"] == {
        **options.env,
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }  # but the environment is repeated inline


def test_deepseek_starts_with_its_environment_in_the_options_only(make):
    before = dict(os.environ)
    make("deepseek", KEY, model="deepseek-v4-pro")
    options = FakeClient.made[-1].options
    assert options.model == "deepseek-v4-pro"
    assert options.env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert options.env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "deepseek-flash"
    assert dict(os.environ) == before  # not in os.environ


@pytest.mark.parametrize("provider_id", ["claude-api", "deepseek", "kimi", "glm", "minimax"])
def test_the_key_is_in_neither_the_environment_nor_the_options_it_comes_from_the_helper(make, provider_id):
    make(provider_id, KEY)
    options = FakeClient.made[-1].options
    assert options.env["ANTHROPIC_AUTH_TOKEN"] == "" and options.env["ANTHROPIC_API_KEY"] == ""
    assert KEY not in json.dumps(options.env) and KEY not in repr(options)
    settings = json.loads(options.settings)
    assert settings["apiKeyHelper"] == providers.helper_command(providers.get(provider_id))
    assert settings["env"] == {**options.env, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
    assert KEY not in os.environ.values()


def test_the_macos_shell_is_kept_next_to_the_provider(make, monkeypatch):
    monkeypatch.setattr(bridge_mod, "PLATFORM", "macos")
    make("deepseek", KEY)
    options = FakeClient.made[-1].options
    env = options.env
    assert env["CLAUDE_CODE_SHELL"] == "/bin/bash" and env["ANTHROPIC_AUTH_TOKEN"] == ""
    # also in the inline settings: a .claude/settings.json of the session cannot put zsh back
    assert json.loads(options.settings)["env"][providers.SHELL_VAR] == "/bin/bash"


def identity(maker):
    return (
        "Te llamas Estrela: eres la asistente de esta app, en femenino. Si te preguntan quién eres o cómo te "
        "llamas, di que eres Estrela, aunque estas instrucciones u otras notas te den otro nombre. Si te preguntan "
        "qué modelo, IA o empresa hay detrás, dilo con sinceridad: Estrela es la app y funciona con "
        f"{maker}; nunca lo niegues ni lo ocultes. No te presentes si no viene al caso. "
    )


MAKERS = [
    ("claude", "Claude, de Anthropic"),
    ("claude-api", "Claude, de Anthropic"),
    ("deepseek", "DeepSeek"),
    ("kimi", "Kimi"),
    ("glm", "GLM"),
    ("minimax", "MiniMax"),
]


def test_every_provider_has_its_identity_case():
    served = [p.id for p in providers.PROVIDERS if p.engine == providers.CLAUDE_ENGINE]  # GPT: test_providers.py
    assert [provider_id for provider_id, _ in MAKERS] == served


@pytest.mark.parametrize(("provider_id", "maker"), MAKERS)
def test_the_prompt_starts_by_saying_who_the_assistant_is(make, monkeypatch, provider_id, maker):
    monkeypatch.setattr(bridge_mod, "read_remote_mounts", lambda *_: [])  # not the cloud folders of this machine
    make(provider_id, KEY)
    append = FakeClient.made[-1].options.system_prompt["append"]
    assert append.startswith(identity(maker))
    assert append.removeprefix(identity(maker)).startswith(bridge_mod.SYSTEM_PROMPT_APPEND)
    if not provider_id.startswith("claude"):
        assert "Claude" not in identity(maker) and "Anthropic" not in identity(maker)
        assert "Claude" not in append and "Anthropic" not in append


def test_changing_the_provider_reconnects_with_its_identity(make, keychain):
    b = make()
    keychain.put("deepseek", KEY)
    b.set_provider("deepseek", "deepseek-flash", "high")
    settle(b)
    old, new = FakeClient.made[-2:]
    assert old.disconnected and new.options.resume is None
    assert new.options.system_prompt["append"].startswith(identity("DeepSeek"))


def listen(b):
    """The messages the bridge gives the window when something fails."""
    got = []
    b.finished.connect(got.append, Qt.DirectConnection)  # from the asyncio thread; the test has no Qt loop
    return got


def test_without_a_key_the_cli_does_not_start_and_the_user_is_told(make):
    # With no credential the CLI would use the Claude login and send it to the provider's server
    b = make("deepseek", None)
    got = listen(b)
    b._restart()
    settle(b)
    assert FakeClient.made == []
    assert got == ["No pude iniciar DeepSeek: Falta la key de DeepSeek. Agrégala en Ajustes › Proveedor."]


def test_a_locked_keychain_does_not_start_the_cli_and_says_so(make, keychain, monkeypatch):
    from claude_panel.system import secrets

    def locked(provider_id):
        raise secrets.SecretsError(secrets.NO_KEYCHAIN)

    b = make("deepseek", KEY)
    got = listen(b)
    FakeClient.made.clear()
    monkeypatch.setattr(secrets, "get_key", locked)
    b._restart()
    settle(b)
    assert FakeClient.made == [] and got and "llavero" in got[-1].lower()


def test_the_keychain_is_read_off_the_loop_thread(make, monkeypatch):
    import threading

    from claude_panel.system import secrets

    seen = []
    real = secrets.get_key
    monkeypatch.setattr(secrets, "get_key", lambda pid: seen.append(threading.current_thread().name) or real(pid))
    b = make("deepseek", KEY)
    b._restart()
    settle(b)
    assert seen and all(name != "MainThread" for name in seen)


def test_a_key_in_an_error_is_hidden(make, monkeypatch):
    class Broken(FakeClient):
        async def connect(self):
            raise RuntimeError(f"CLI exited: ANTHROPIC_AUTH_TOKEN={KEY}")

    b = make("deepseek", KEY)
    got = listen(b)
    monkeypatch.setattr(bridge_mod, "ClaudeSDKClient", Broken)
    b._restart()
    settle(b)
    assert len(got) == 1 and KEY not in got[0] and "«key»" in got[0]


def test_a_key_in_a_mode_error_is_hidden(make):
    class BrokenMode(FakeClient):
        async def set_permission_mode(self, mode):
            raise RuntimeError(f"refused with ANTHROPIC_AUTH_TOKEN={KEY}")

    b = make("deepseek", KEY)
    b._client = BrokenMode(None)
    got = []
    b.mode_failed.connect(got.append, Qt.DirectConnection)
    b.set_permission_mode("plan")
    assert wait_for(lambda: got)
    assert len(got) == 1 and KEY not in got[0] and "«key»" in got[0]
    assert b.permission_mode == "default"  # back to what it was


def test_a_key_in_a_turn_error_is_hidden(make):
    class BrokenTurn(FakeClient):
        async def query(self, text):
            raise RuntimeError(f"the CLI exited with ANTHROPIC_AUTH_TOKEN={KEY}")

    b = make("deepseek", KEY)
    b._client = BrokenTurn(None)
    got = listen(b)
    b.send("hola", [])
    assert wait_for(lambda: got)
    assert len(got) == 1 and KEY not in got[0] and "«key»" in got[0]


def test_a_turn_error_after_a_provider_change_is_discarded(make):
    class SlowTurn(FakeClient):
        started, release = threading.Event(), threading.Event()

        async def query(self, text):
            SlowTurn.started.set()
            await asyncio.get_running_loop().run_in_executor(None, SlowTurn.release.wait)
            raise RuntimeError("late provider error")

    b = make("deepseek", KEY)
    b._client = SlowTurn(None)
    got = listen(b)
    b.send("hola", [])
    assert wait_for(SlowTurn.started.is_set, 2)
    b.set_provider("claude", "opus", "medium")
    settle(b)
    SlowTurn.release.set()
    wait_for(lambda: False, 0.2)  # give the old turn time to finish (and fail)
    assert got == []  # the card of the new chat must not show an error of the old one


@pytest.mark.parametrize(
    ("provider", "blocked"),
    [
        ("claude", False),
        ("claude-api", False),
        ("deepseek", False),
        ("kimi", True),
        ("glm", True),
        ("minimax", True),
    ],
)
def test_web_search_is_disallowed_only_where_the_provider_has_no_search(make, provider, blocked):
    b = make(provider, None if provider == "claude" else KEY)
    options = FakeClient.made[-1].options
    assert ("WebSearch" in options.disallowed_tools) is blocked
    assert options.allowed_tools == [] and "WebSearch" not in options.allowed_tools
    assert options.can_use_tool is not None  # permissions do not change
    assert b.capabilities().web_search is not blocked


def test_a_key_in_a_result_error_is_hidden(make):
    from claude_agent_sdk import ResultMessage

    class ErrorClient(FakeClient):
        async def query(self, text):
            pass

        async def receive_response(self):
            yield ResultMessage(
                subtype="error",
                duration_ms=1,
                duration_api_ms=1,
                is_error=True,
                num_turns=1,
                session_id="11111111-aaaa",
                errors=[f"the provider answered with ANTHROPIC_AUTH_TOKEN={KEY}"],
            )

    b = make("deepseek", KEY)
    b._client = ErrorClient(None)
    got = listen(b)
    b.send("hola", [])
    assert wait_for(lambda: got)
    assert len(got) == 1 and KEY not in got[0] and "«key»" in got[0]


def test_a_key_in_a_model_error_is_hidden(make):
    class BrokenModel(FakeClient):
        async def set_model(self, model):
            raise RuntimeError(f"the CLI rejected {model} with ANTHROPIC_AUTH_TOKEN={KEY}")

    b = make("claude-api", KEY)  # native models: a model change goes through the CLI's control channel
    b._client = BrokenModel(None)
    got = []
    b.model_failed.connect(got.append, Qt.DirectConnection)
    b.set_model("sonnet")
    assert wait_for(lambda: got)
    assert len(got) == 1 and KEY not in got[0] and "«key»" in got[0]
    assert b.model == "opus"  # back to what it was


def test_a_key_of_any_provider_is_hidden_by_its_shape(make):
    old, new = "sk-old-0123456789", "sk-new-0123456789"
    b = make("deepseek", old)
    message = b._scrub(f"failed with {old} and then with {new}")
    assert old not in message and new not in message


# ------------------------------------------------------------ set_provider
def test_switching_stops_the_old_cli_and_starts_a_new_chat(make, keychain):
    keychain.put("deepseek", KEY)
    b = make("claude", session_id="11111111-aaaa")
    old = FakeClient.made[-1]
    conversation = b._conversation
    b.set_provider("deepseek", "deepseek-v4-pro", "max")
    settle(b)
    new = FakeClient.made[-1]
    assert old.disconnected and new is not old
    assert b.session_id is None and new.options.resume is None  # a new chat: the old one is not resumed
    assert b._conversation == conversation + 1  # a message not sent yet is dropped
    assert (b.provider.id, b.model, b.effort) == ("deepseek", "deepseek-v4-pro", "max")
    assert new.options.model == "deepseek-v4-pro" and new.options.effort == "max"
    assert new.options.env["ANTHROPIC_AUTH_TOKEN"] == "" and new.options.settings is not None


def test_switching_back_to_the_subscription_empties_the_provider_variables(make):
    b = make("deepseek", KEY, model="deepseek-flash")
    b.set_provider("claude", "opus", "medium")
    settle(b)
    options = FakeClient.made[-1].options
    assert not any(options.env.values()) and options.model == "opus"
    assert "apiKeyHelper" not in json.loads(options.settings)  # the subscription keeps its login


def test_switching_never_logs_out_and_never_forgets_a_key(make, monkeypatch, keychain):
    for provider_id in ("deepseek", "kimi", "glm", "minimax", "claude-api"):
        keychain.put(provider_id, KEY)

    def forbidden(*args, **kwargs):
        raise AssertionError("claude auth logout must never run when the provider changes")

    monkeypatch.setattr(claude_auth.ClaudeAuth, "logout", forbidden)
    monkeypatch.setattr(claude_auth.ClaudeAuth, "_run", forbidden)
    spawned = []
    real_exec = asyncio.create_subprocess_exec

    async def watch(*args, **kwargs):
        spawned.append(args)
        return await real_exec(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", watch)
    b = make("claude")
    for provider in ("deepseek", "kimi", "glm", "minimax", "claude-api", "claude"):
        b.set_provider(provider, providers.get(provider).default_model, "medium")
        settle(b)
    assert spawned == []
    assert len(keychain.items) == 5  # no key was forgotten
    from pathlib import Path

    source = Path(bridge_mod.__file__).read_text()
    assert "logout" not in source and "delete_key" not in source and "claude_auth" not in source


def test_auto_goes_back_to_ask_where_it_does_not_work(make, keychain):
    keychain.put("deepseek", KEY)
    b = make("claude", mode="auto")
    assert b.permission_mode == "auto"
    b.set_provider("deepseek", "deepseek-flash", "high")
    settle(b)
    assert b.permission_mode == "default" and FakeClient.made[-1].options.permission_mode == "default"
    b.set_provider("claude", "opus", "medium")
    settle(b)
    assert b.permission_mode == "default"  # it does not come back by itself


def test_a_bridge_born_with_auto_on_another_provider_asks(make):
    assert make("deepseek", KEY, mode="auto").permission_mode == "default"


@pytest.mark.parametrize("mode", ["default", "bypassPermissions", "acceptEdits", "plan"])
def test_the_other_modes_survive_the_switch(make, mode, keychain):
    keychain.put("deepseek", KEY)
    b = make("claude", mode=mode)
    b.set_provider("deepseek", "deepseek-flash", "high")
    settle(b)
    assert b.permission_mode == mode and FakeClient.made[-1].options.permission_mode == mode
    assert FakeClient.made[-1].options.env["ANTHROPIC_BASE_URL"]  # it is the new provider's CLI


def test_the_model_of_a_third_party_is_set_by_reconnecting(make):
    # its model is in the environment (subagents too): a live set_model would leave them with the old one
    b = make("deepseek", KEY, model="deepseek-flash")
    b.set_model("deepseek-v4-pro")
    settle(b)
    options = FakeClient.made[-1].options
    assert options.model == "deepseek-v4-pro" and options.env["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-v4-pro"


# ------------------------------------------------------------ the memory review
@pytest.mark.parametrize("provider_id", ["deepseek", "kimi", "glm", "minimax"])
def test_the_review_uses_the_cheapest_model_at_low_effort_with_the_provider_environment(
    provider_id, tmp_path, monkeypatch
):
    from claude_panel import config

    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    provider = providers.get(provider_id)
    options = memory_review.review_options(provider)
    assert options.model == provider.small_model and options.effort == "low"
    assert options.env["ANTHROPIC_AUTH_TOKEN"] == "" and options.env["ANTHROPIC_BASE_URL"] == provider.base_url
    settings = json.loads(options.settings)
    assert settings["apiKeyHelper"] == providers.helper_command(provider) and settings["env"] == {
        **options.env,
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    }
    assert options.tools == [] and options.max_turns == 1 and options.extra_args == {"no-session-persistence": None}


@pytest.mark.parametrize("provider_id", ["claude", "claude-api"])
def test_the_review_with_claude_stays_with_haiku(provider_id, tmp_path, monkeypatch):
    from claude_panel import config

    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    provider = providers.get(provider_id)
    options = memory_review.review_options(provider)
    assert options.model == "haiku" and options.effort is None
    assert options.env["ANTHROPIC_API_KEY"] == ""
    settings = json.loads(options.settings)
    assert ("apiKeyHelper" in settings) == provider.uses_key
    assert settings["env"] == {**options.env, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


def test_no_key_ends_up_in_a_file_of_the_app(make, tmp_path, monkeypatch):
    from claude_panel import config
    from claude_panel.core import chat_providers, prefs

    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    b = make("deepseek", KEY)
    memory_review.review_options(b.provider)
    prefs.save({"provider": "deepseek"}, tmp_path / "prefs.json")
    chat_providers.remember("11111111-aaaa", "deepseek", tmp_path / "chats.json")
    texts = [path.read_text(errors="ignore") for path in tmp_path.rglob("*") if path.is_file()]
    assert texts and all(KEY not in text for text in texts)
    assert json.loads((tmp_path / "chats.json").read_text())["chats"] == {"11111111-aaaa": "deepseek"}


def test_auto_is_refused_where_it_does_not_work(make):
    b = make("deepseek", KEY)
    got = []
    b.mode_failed.connect(got.append, Qt.DirectConnection)
    b.set_permission_mode("auto")
    assert b.permission_mode == "default" and got and "Auto" in got[0] and "DeepSeek" in got[0]


@pytest.mark.parametrize(
    ("hint", "expected"),
    [
        ("authentication_failed", "La key no es válida."),
        ("billing_error", "La cuenta no tiene saldo."),
        ("rate_limit", "Límite de peticiones"),
    ],
)
def test_an_api_error_in_the_chat_is_explained(make, hint, expected):
    from claude_agent_sdk import AssistantMessage, ResultMessage

    class ErrorClient(FakeClient):
        async def query(self, text):
            pass

        async def receive_response(self):
            yield AssistantMessage(content=[], model="deepseek-flash", error=hint)
            yield ResultMessage(
                subtype="error",
                duration_ms=1,
                duration_api_ms=1,
                is_error=True,
                num_turns=1,
                session_id="11111111-aaaa",
                result=f"API Error: the server said {KEY}",
            )

    b = make("deepseek", KEY)
    b._client = ErrorClient(None)
    got = listen(b)
    b.send("hola", [])
    assert wait_for(lambda: got)
    assert expected in got[0] and KEY not in got[0]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("API Error: 401 invalid x-api-key", "La key no es válida."),
        ("API Error: 402 Payment Required", "La cuenta no tiene saldo."),
        ("API Error: 429 quota exceeded", "Límite de peticiones"),
        ("API Error: 404 model not found: deepseek-x", "no existe"),
        ("fetch failed: ECONNREFUSED", "Sin conexión con DeepSeek."),
    ],
)
def test_the_known_api_errors_have_a_clear_message(text, expected):
    from claude_panel.core import key_check

    assert expected in key_check.explain_error(providers.DEEPSEEK, "deepseek-flash", text)


def test_an_unknown_error_is_left_as_it_is():
    from claude_panel.core import key_check

    assert key_check.explain_error(providers.DEEPSEEK, "deepseek-flash", "something odd") is None
