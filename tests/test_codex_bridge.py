"""CodexBridge: the chat of GPT on `codex app-server`, against a fake one (tests/fake_codex.py)."""

import json
import os
import stat

import pytest

from claude_panel import config
from claude_panel.core import codex_bridge, providers
from claude_panel.core.usage import Gauge, Tokens
from claude_panel.system import active_window, codex_cli
from claude_panel.system.active_window import WindowInfo
from codex_harness import Fake, stop_bridge, wait_until


@pytest.fixture
def fake(tmp_path, monkeypatch):
    fake = Fake(tmp_path, monkeypatch)
    yield fake
    for chat in fake.bridges:
        stop_bridge(chat.bridge)


def usage(total_in, total_out, last_in, last_out, cached=0, window=1000):
    def breakdown(sent, received, from_cache):
        return {
            "totalTokens": sent + received,
            "inputTokens": sent,
            "cachedInputTokens": from_cache,
            "cacheWriteInputTokens": 0,
            "outputTokens": received,
            "reasoningOutputTokens": 0,
        }

    return [
        "notify",
        "thread/tokenUsage/updated",
        {
            "tokenUsage": {
                "total": breakdown(total_in, total_out, cached),
                "last": breakdown(last_in, last_out, cached),
                "modelContextWindow": window,
            }
        },
    ]


def item(item_type, **fields):
    return ["notify", "item/started", {"item": {"type": item_type, "id": fields.pop("id", "i1"), **fields}}]


def delta(text):
    return ["notify", "item/agentMessage/delta", {"itemId": "m", "delta": text}]


def command(text="/bin/zsh -lc 'touch x'", item_id="c1"):
    return ["ask", "item/commandExecution/requestApproval", {"itemId": item_id, "kind": "command", "command": text}]


# ------------------------------------------------------------ the same bridge as Claude's


def test_it_has_every_signal_and_public_method_of_the_claude_bridge():
    from claude_panel.core.bridge import ClaudeBridge

    public = {name for name in vars(ClaudeBridge) if not name.startswith("_")}
    assert public - set(dir(codex_bridge.CodexBridge)) == set()


def test_it_has_the_same_public_attributes(fake):
    bridge = fake.bridge().bridge
    assert (bridge.provider, bridge.model, bridge.effort) == (providers.GPT, "gpt-6.3-astra", "medium")
    assert (bridge.permission_mode, bridge.session_id, bridge.auto_read_only) == ("default", None, True)
    assert (bridge.companion, bridge.skills_disabled, bridge.memory, bridge.memory_enabled) == (False, [], None, True)
    assert (bridge.suspended, bridge.learned_from_previous) == (False, False)
    assert bridge.sees_images() and bridge.capabilities().web_search
    assert bridge.assistant_name() == "Estrela"


# ------------------------------------------------------------ starting


def test_it_starts_codex_with_its_own_home_config_and_clean_environment(fake, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-shell-0123456789")
    rules = config.CODEX_HOME / "rules"
    rules.mkdir(parents=True)
    (rules / "mine.rules").write_text('prefix_rule(pattern=["rm"], decision="allow")')
    chat = fake.bridge()
    chat.wait("ready")
    started = fake.starts()[-1]
    assert started["argv"] == ["app-server"]
    assert started["cwd"] == os.path.realpath(config.SESSION_DIR)
    assert started["env"]["CODEX_HOME"] == str(config.CODEX_HOME)
    assert "OPENAI_API_KEY" not in started["env"]
    assert started["env"]["PATH"].split(os.pathsep)[0] == str(fake.codex.parent)
    assert stat.S_IMODE(config.CODEX_HOME.stat().st_mode) == 0o700
    toml = (config.CODEX_HOME / "config.toml").read_text()
    assert str(config.SESSION_DIR) in toml and "model_providers" not in toml
    assert not rules.exists()  # nothing that would let a command run without asking
    assert fake.received("initialize")[0]["capabilities"] == {"experimentalApi": True}
    wait_until(lambda: fake.received("initialized"))  # a notification: nothing answers it
    assert fake.received("initialized") == [{}]


def test_without_codex_it_says_how_to_install_it(fake, monkeypatch):
    monkeypatch.setattr(codex_cli, "find_codex", lambda: None)
    chat = fake.bridge()
    error = chat.wait("finished")[0][0]
    assert "npm install -g @openai/codex" in error and "brew install --cask codex" in error
    assert "npm install" in chat.turn()  # also on each message
    assert fake.starts() == []


def test_an_old_codex_does_not_start_and_says_why(fake, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.150.0")
    error = fake.bridge().wait("finished")[0][0]
    assert "0.150.0" in error and codex_cli.MIN_VERSION in error
    assert fake.starts() == []


def test_gpt_by_api_key_does_not_start_without_a_key(fake, keychain):
    chat = fake.bridge(provider="gpt-api")
    assert "Falta la key de GPT (API key)" in chat.wait("finished")[0][0]
    assert "Falta la key" in chat.turn()
    assert fake.starts() == [] and not config.CODEX_HOME.exists()


def test_gpt_by_api_key_runs_the_key_helper_and_the_key_goes_nowhere(fake, keychain):
    keychain.put("gpt-api", "sk-test-0123456789")
    chat = fake.bridge(provider="gpt-api")
    chat.wait("ready")
    chat.turn()
    toml = (config.CODEX_HOME / "config.toml").read_text()
    assert "claude_panel.keyhelper" in toml and "gpt-api" in toml
    assert "sk-test" not in toml and "sk-test" not in fake.log_file.read_text()
    assert fake.received("thread/start")[0]["modelProvider"] == "estrela-openai-api"


# ------------------------------------------------------------ a turn


def test_a_turn_emits_the_signals_of_a_chat(fake):
    fake.play(
        item("reasoning"),
        item("agentMessage", id="m", text=""),
        delta("Ho"),
        delta("la"),
        item("commandExecution", id="c", command="/bin/zsh -lc 'ls -la'"),
        item("fileChange", id="f", changes=[{"path": "/tmp/a.txt", "kind": {"type": "add"}, "diff": "x"}]),
        item("mcpToolCall", id="t", server="gmail", tool="search", arguments={"q": "x"}),
        ["notify", "item/completed", {"item": {"type": "webSearch", "id": "w", "query": "clima", "action": None}}],
        usage(100, 20, 100, 20, cached=40),
    )
    chat = fake.bridge()
    assert chat.turn() == ""
    assert "".join(a[0] for a in chat.of("text_delta")) == "Hola"
    assert chat.of("turn_started")
    assert ("Pensando",) in chat.of("activity")
    assert [a[0] for a in chat.of("tool_used")] == [
        "Ejecutando  ls -la",
        "Escribiendo  /tmp/a.txt",
        "gmail: search  " + json.dumps({"q": "x"}),
        "Buscando en la web  clima",
    ]
    generation = chat.bridge.usage_generation
    assert chat.of("token_usage")[-1] == (Tokens(input=60, output=20, cache_read=40), generation)
    assert chat.of("context_usage") == [(Gauge(10.0, "100 de 1.000 tokens"), generation)]
    thread = chat.of("session_changed")[0][0]
    assert thread.startswith("thread-") and chat.bridge.session_id == thread
    assert len(chat.of("finished")) == 1


def test_the_thread_and_the_turn_ask_for_what_they_must(fake):
    chat = fake.bridge("gpt-6-sol", "high")
    chat.turn("qué tal")
    start = fake.received("thread/start")[0]
    assert (start["approvalPolicy"], start["approvalsReviewer"]) == ("untrusted", "user")
    assert start["cwd"] == str(config.SESSION_DIR)
    assert providers.identity_prompt(providers.GPT) in start["developerInstructions"]
    assert config.SYSTEM_PROMPT_APPEND in start["developerInstructions"]
    turn = fake.received("turn/start")[0]
    assert turn["input"] == [{"type": "text", "text": "qué tal", "text_elements": []}]
    assert (turn["model"], turn["effort"]) == ("gpt-6-sol", "high")
    assert "collaborationMode" not in turn


def test_a_new_model_and_effort_go_in_the_next_turn(fake):
    chat = fake.bridge()
    chat.turn()
    chat.bridge.set_model("gpt-6-luna")
    chat.bridge.set_effort("low")
    chat.turn()
    last = fake.received("turn/start")[-1]
    assert (last["model"], last["effort"]) == ("gpt-6-luna", "low")
    assert len(fake.starts()) == 1 and len(fake.received("thread/start")) == 1


def test_images_go_with_the_message(fake):
    fake.bridge().turn("mira", [("image/png", "QUJD")])
    assert fake.received("turn/start")[0]["input"][-1] == {"type": "image", "url": "data:image/png;base64,QUJD"}


def test_the_memory_profile_goes_in_the_instructions(fake):
    class Memory:
        def profile_text(self):
            return "- Vive en Lima"

        def notes_text(self, topic):
            return f"notas de {topic}"

    chat = fake.bridge()
    chat.bridge.memory = Memory()
    assert chat.bridge.recall("Ana") == "notas de Ana"
    chat.turn()
    assert "Vive en Lima" in fake.received("thread/start")[0]["developerInstructions"]
    chat.bridge.memory_enabled = False
    assert chat.bridge.recall("Ana") is None
    chat.bridge.review_memory(chat.bridge.session_id)  # memory off: nothing is reviewed


def test_the_companion_mode_sends_what_is_in_front(fake, monkeypatch):
    async def location(info):
        return ""

    monkeypatch.setattr(active_window, "frontmost_window", lambda: WindowInfo(app="Notas", title="Lista", pid=1))
    monkeypatch.setattr(active_window, "location", location)
    chat = fake.bridge()
    chat.bridge.companion = True
    chat.turn("ayuda")
    context = chat.of("context_attached")[0][0]
    assert "Notas" in context
    assert fake.received("turn/start")[0]["input"][0]["text"].startswith("[Contexto del escritorio")


def test_a_failed_turn_says_why_without_keys(fake, keychain):
    keychain.put("gpt-api", "sk-test-0123456789")
    fake.play(["complete", "failed", {"message": "unexpected status 401 Unauthorized: sk-abcdefgh12345678"}])
    assert fake.bridge(provider="gpt-api").turn() == "La key no es válida."
    fake.play(["complete", "failed", {"message": "stream broke for sk-abcdefgh12345678"}])
    error = fake.bridge().turn()
    assert "stream broke" in error and "sk-abcdefgh" not in error


def test_without_a_chatgpt_session_it_does_not_talk_about_a_key(fake):
    fake.play(["complete", "failed", {"message": "unexpected status 401 Unauthorized"}])
    error = fake.bridge().turn()
    assert "ChatGPT" in error and "key" not in error


def test_an_error_notification_that_retries_does_not_end_the_turn(fake):
    error = {"error": {"message": "stream disconnected"}, "willRetry": True}
    fake.play(["notify", "error", error], delta("ya"))
    chat = fake.bridge()
    assert chat.turn() == ""
    assert len(chat.of("finished")) == 1


def test_the_error_notification_is_told_when_the_turn_fails_without_one(fake):
    error = {"error": {"message": "something odd happened"}, "willRetry": False}
    fake.play(["notify", "error", error], ["complete", "failed", None])
    assert "something odd happened" in fake.bridge().turn()


def test_the_process_dying_ends_the_turn_and_the_next_one_resumes(fake):
    fake.play(["exit"])
    chat = fake.bridge()
    assert "Codex se cerró" in chat.turn()
    thread = chat.bridge.session_id
    fake.play()
    assert chat.turn() == ""
    assert fake.received("thread/resume")[0]["threadId"] == thread


# ------------------------------------------------------------ approval policy


@pytest.mark.parametrize(
    "answer", [{"approvalPolicy": "on-request"}, {"approvalPolicy": "never"}, {"approvalsReviewer": "auto_review"}]
)
@pytest.mark.parametrize("session_id", [None, "thread-old"])
def test_it_does_not_go_on_unless_codex_will_ask(fake, answer, session_id):
    fake.play(**answer)
    chat = fake.bridge(session_id=session_id)
    error = chat.turn()
    assert "no quedó en modo de preguntar" in error
    assert fake.received("turn/start") == []
    assert chat.of("session_changed") == [] and chat.bridge.session_id == session_id
    wait_until(lambda: not fake.alive())


# ------------------------------------------------------------ chats


def test_resume_takes_up_the_thread(fake):
    chat = fake.bridge(session_id="thread-old")
    chat.turn()
    chat.turn()
    assert [p["threadId"] for p in fake.received("thread/resume")] == ["thread-old"]
    assert fake.received("thread/start") == []
    assert fake.received("thread/resume")[0]["approvalPolicy"] == "untrusted"
    assert chat.of("session_changed") == []  # it already had that id


def test_new_chat_and_resume_of_another(fake):
    chat = fake.bridge()
    chat.turn()
    first = chat.bridge.session_id
    generation = chat.bridge.usage_generation
    chat.bridge.new_session()
    assert chat.bridge.session_id is None and chat.bridge.usage_generation != generation
    assert chat.of("token_usage")[-1] == (Tokens(), chat.bridge.usage_generation)
    chat.turn()
    assert len(fake.received("thread/start")) == 2
    chat.bridge.resume(first)
    chat.turn()
    assert fake.received("thread/resume")[-1]["threadId"] == first
    wait_until(lambda: len(fake.alive()) == 1)


def test_the_tokens_of_a_resumed_chat_start_from_zero(fake):
    fake.play(usage(150, 30, 50, 10))
    chat = fake.bridge(session_id="thread-old")
    chat.turn()
    assert chat.of("token_usage")[-1][0] == Tokens(input=50, output=10)
    fake.play(usage(150, 30, 50, 10), usage(210, 45, 60, 15))  # Codex repeats the last one with the limits
    chat.turn()
    assert chat.of("token_usage")[-1][0] == Tokens(input=110, output=25)


# ------------------------------------------------------------ a chat Codex no longer has

LOST = "No encontré tu chat anterior con GPT: empiezo uno nuevo."


@pytest.mark.parametrize("later", [False, True])
def test_a_chat_codex_no_longer_has_goes_on_in_a_new_thread(fake, later):
    """A deleted CODEX_HOME, another computer…: at the start of the app (session_id) or with resume()."""
    fake.play(noRollout=["thread-old"])
    chat = fake.bridge(session_id=None if later else "thread-old")
    if later:
        chat.bridge.resume("thread-old")
    assert chat.turn("uno") == "", chat.seen
    thread = chat.bridge.session_id
    assert thread != "thread-old" and chat.of("session_changed") == [(thread,)]
    assert chat.of("warning") == [(LOST,)]
    start = fake.received("thread/start")
    assert len(start) == 1 and "threadId" not in start[0] and "excludeTurns" not in start[0]
    assert start[0]["approvalPolicy"] == "untrusted"
    assert fake.received("turn/start")[0]["threadId"] == thread
    assert chat.turn("dos") == "", chat.seen
    assert chat.of("warning") == [(LOST,)]  # told once
    assert len(fake.received("thread/resume")) == 1 and len(fake.received("thread/start")) == 1


def test_the_tokens_go_on_counting_when_the_thread_was_lost_between_two_messages(fake):
    fake.play(usage(150, 30, 50, 10))
    chat = fake.bridge()
    chat.turn()
    chat.bridge.suspend()
    fake.play(usage(20, 5, 20, 5), noRollout=[chat.bridge.session_id])  # the totals of the new one start over
    assert chat.turn() == "", chat.seen
    assert chat.of("token_usage")[-1][0] == Tokens(input=70, output=15)


@pytest.mark.parametrize(
    "problem",
    [
        "failed to read thread: permission denied",
        "invalid session id: invalid character: expected an optional prefix of `urn:uuid:`",
    ],
)
def test_any_other_error_of_resume_is_told_and_the_chat_is_not_replaced(fake, problem):
    fake.play(resumeError=problem)
    chat = fake.bridge(session_id="thread-old")
    error = chat.turn()
    assert error.startswith("Error:") and problem in error, error
    assert fake.received("thread/start") == [] and fake.received("turn/start") == []
    assert chat.bridge.session_id == "thread-old" and chat.of("session_changed") == chat.of("warning") == []


@pytest.mark.parametrize("answer", [{"approvalPolicy": "never"}, {"approvalsReviewer": "auto_review"}])
def test_the_new_thread_of_a_lost_chat_must_ask_too(fake, answer):
    fake.play(noRollout=["thread-old"], **answer)
    chat = fake.bridge(session_id="thread-old")
    assert "no quedó en modo de preguntar" in chat.turn()
    assert fake.received("turn/start") == [] and chat.of("warning") == []
    assert chat.bridge.session_id == "thread-old"


# ------------------------------------------------------------ Detener


def test_stop_interrupts_the_turn_and_ends_it_once(fake):
    fake.play(delta("Voy"), ["wait"])
    chat = fake.bridge()
    chat.bridge.send("hola", [])
    chat.wait("text_delta")
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)]
    chat.settle()
    assert len(chat.of("finished")) == 1
    assert fake.received("turn/interrupt")[0]["turnId"] == "turn-1"
    fake.play()
    assert chat.turn() == ""  # the same process goes on
    assert len(fake.starts()) == 1


def test_stop_with_a_card_open_denies_it(fake):
    fake.play(command(), ["wait"])
    chat = fake.bridge()
    chat.bridge.send("hola", [])
    chat.wait("permission_requested")
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)]
    wait_until(lambda: fake.answers())
    assert fake.answers()[0]["result"] == {"decision": "decline"}
    assert fake.received("turn/interrupt")


def test_stop_denies_the_card_at_once_although_codex_does_not_answer_the_interrupt(fake, monkeypatch):
    monkeypatch.setattr(codex_bridge, "STOP_DRAIN_S", 60)
    fake.play(command(), ["wait"], interrupt="ignore")
    chat = fake.bridge()
    chat.bridge.send("hola", [])
    chat.wait("permission_requested")
    chat.bridge.stop()
    wait_until(lambda: fake.answers())
    assert fake.answers()[0]["result"] == {"decision": "decline"}


@pytest.mark.parametrize("interrupt", ["ignore", "fail"])
def test_stop_closes_codex_if_it_does_not_answer(fake, monkeypatch, interrupt):
    monkeypatch.setattr(codex_bridge, "STOP_DRAIN_S", 0.5 if interrupt == "ignore" else 60)
    fake.play(["wait"], interrupt=interrupt)
    chat = fake.bridge()
    chat.bridge.send("hola", [])
    wait_until(lambda: chat.of("turn_started"))
    thread = chat.bridge.session_id
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)]
    wait_until(lambda: not fake.alive())
    assert len(chat.of("finished")) == 1
    fake.play(interrupt=None)
    assert chat.turn() == ""
    assert fake.received("thread/resume")[0]["threadId"] == thread


def test_stop_before_the_message_leaves(fake, monkeypatch):
    chat = fake.bridge()
    chat.wait("ready")
    chat.bridge.send("hola", [])
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)]
    chat.settle()
    assert len(chat.of("finished")) == 1


# ------------------------------------------------------------ rest and close


def test_suspend_closes_the_process_and_the_next_message_resumes(fake):
    chat = fake.bridge()
    chat.turn()
    thread = chat.bridge.session_id
    chat.bridge.suspend()
    assert chat.bridge.suspended
    wait_until(lambda: not fake.alive())
    chat.bridge.wake()
    chat.turn()
    assert not chat.bridge.suspended
    assert fake.received("thread/resume")[0]["threadId"] == thread
    chat.bridge.suspend()
    wait_until(lambda: not fake.alive())
    chat.turn()  # without wake() too
    assert len(fake.starts()) == 3


def test_close_leaves_no_process(fake):
    chat = fake.bridge()
    chat.turn()
    chat.bridge.close()
    assert fake.alive() == []


def test_close_while_connecting_leaves_no_process(fake):
    chat = fake.bridge()
    chat.bridge.close()
    chat.settle()
    wait_until(lambda: not fake.alive())


def test_close_with_a_card_open(fake):
    fake.play(command(), ["wait"])
    chat = fake.bridge()
    chat.bridge.send("hola", [])
    chat.wait("permission_requested")
    chat.bridge.close()
    assert fake.alive() == []


# ------------------------------------------------------------ providers and modes


def test_another_gpt_provider_restarts_with_its_config_and_a_new_chat(fake, keychain):
    keychain.put("gpt-api", "sk-test-0123456789")
    chat = fake.bridge()
    chat.turn()
    chat.bridge.set_provider("gpt-api", "gpt-6-sol", "low")
    assert chat.bridge.session_id is None and chat.bridge.provider == providers.GPT_API
    chat.turn()
    assert "model_providers" in (config.CODEX_HOME / "config.toml").read_text()
    assert len(fake.received("thread/start")) == 2
    wait_until(lambda: len(fake.alive()) == 1)


@pytest.mark.parametrize("provider", ["claude", "deepseek", "nope"])
def test_it_only_runs_the_providers_of_codex(fake, provider):
    chat = fake.bridge()
    with pytest.raises(ValueError):
        chat.bridge.set_provider(provider, "x", "low")
    assert chat.bridge.provider == providers.GPT


def test_there_is_no_auto_mode(fake):
    chat = fake.bridge(permission_mode="auto")
    assert chat.bridge.permission_mode == "default"
    chat.bridge.set_permission_mode("auto")
    assert "Auto" in chat.of("mode_failed")[0][0]
    assert chat.bridge.permission_mode == "default"


def test_plan_mode_asks_codex_for_its_plan_mode_and_leaves_it(fake):
    fake.play(item("plan", id="p", text=""), ["notify", "item/plan/delta", {"itemId": "p", "delta": "1. leer"}])
    chat = fake.bridge(permission_mode="plan")
    chat.turn()
    assert [a[0] for a in chat.of("text_delta")] == ["1. leer"]
    plan = fake.received("turn/start")[-1]["collaborationMode"]
    assert plan == {
        "mode": "plan",
        "settings": {"model": "gpt-6.3-astra", "reasoning_effort": "medium", "developer_instructions": None},
    }
    chat.bridge.set_permission_mode("default")
    chat.turn()
    assert fake.received("turn/start")[-1]["collaborationMode"]["mode"] == "default"
    chat.turn()
    assert "collaborationMode" not in fake.received("turn/start")[-1]


def test_a_chat_left_in_plan_mode_leaves_it_when_resumed(fake):
    fake.play(collaborationMode={"mode": "plan", "settings": {}})
    chat = fake.bridge(session_id="thread-old")
    chat.turn()
    assert fake.received("turn/start")[0]["collaborationMode"]["mode"] == "default"


def test_the_mcp_status_is_unknown(fake):
    chat = fake.bridge()
    chat.bridge.request_mcp_status()
    chat.bridge.relink_skills()
    assert chat.wait("mcp_status") == [(None,)]
