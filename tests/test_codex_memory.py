"""«Memoria en GPT» seen from the bridge and from the window: `CodexBridge.review_memory`, the `consultar_memoria`
of GPT and Ajustes › Memoria, against the fake app-server. The criteria (C1…C10) and the contract are in
.pipeline/features/memoria-gpt.md.
"""

import asyncio
import json
import re
import subprocess
import sys
import threading

import pytest

from claude_panel import config
from claude_panel.core import chat_providers, codex_bridge, codex_review, memory_review, providers
from claude_panel.core.codex_bridge import CodexBridge
from claude_panel.core.memory import MemoryStore
from claude_panel.core.tools import CONSULT_MEMORY, describe_tool, permission_title
from codex_harness import FAKE, Fake, stop_bridge, user_item, wait_until
from conftest import program, wait_for
from fake_codex import ACCOUNT
from test_codex_review import overrides
from test_codex_review_closing import Refusals
from test_memory_window import MemoryBridge, make_window, notes  # noqa: F401 - the fixture

CHAT = "0199bbbb-2222-7000-8000-000000000002"
OTHER_CHAT = "0199cccc-3333-7000-8000-000000000003"
KEY = "sk-test-0123456789"
MODES = [value for _label, value, _help in config.PERMISSION_MODES]
BYPASS = config.BYPASS_MODE
ASKED = "Recuerda que soy diseñador"
OPS = [{"key": "trabajo", "category": "trabajo", "text": "Es diseñador", "explicit": True}]
NOTE = "Ana es su jefa"


@pytest.fixture
def fake(tmp_path, monkeypatch, keychain):
    fake = Fake(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.179.0")
    keychain.put("gpt-api", KEY)
    fake.play()
    fake.set(review={"answer": json.dumps(OPS)})
    for chat_id in (CHAT, OTHER_CHAT):
        fake.history(chat_id, [user_item(ASKED)])
    yield fake
    for chat in fake.bridges:
        stop_bridge(chat.bridge)


@pytest.fixture
def store(tmp_path):
    store = MemoryStore(tmp_path / "memoria.json")
    store.apply([{"key": "ana", "category": "personas", "text": NOTE}])
    return store


def signed_in(fake, store, **kwargs):
    """A bridge of GPT by subscription, connected and with its account known."""
    chat = fake.bridge(**kwargs)
    chat.bridge.memory = store
    chat.wait("ready")
    if chat.bridge.provider.chatgpt_login:
        wait_until(lambda: chat.bridge.chatgpt_status.signed_in)
    return chat


def reviewed(fake, store, chat_id: str = CHAT) -> None:
    """Wait for the review of this chat to end well, and for its Codex to be gone."""
    wait_until(lambda: store.reviewed_count(chat_id) == 1, 30)
    wait_until(lambda: all(p["pid"] not in fake.alive() for p in fake.reviewers() if turn_sent(p)))


def sent(process, method: str) -> list[dict]:
    return [m.get("params") or {} for m in process["messages"] if m.get("method") == method]


def turn_sent(process) -> bool:
    return bool(sent(process, "turn/start"))


def of_the_chat(seen: list[tuple]) -> list[str]:
    """The signals a review must not emit; the plan limits of the open chat arrive whenever Codex answers."""
    return [name for name, _ in seen if name != "chatgpt_limits"]


def review_turns(fake) -> list[dict]:
    """The turns of the reviews (those of a chat are not counted)."""
    return [p for p in fake.received("turn/start") if p["threadId"].startswith("review-")]


# ------------------------------------------------------------ CodexBridge.review_memory


@pytest.mark.parametrize("provider", ["gpt", "gpt-api"])
def test_c1_the_bridge_reviews_a_chat_and_says_what_it_learned(fake, store, provider):
    chat = signed_in(fake, store, provider=provider)
    chat.bridge.review_memory(CHAT)
    assert chat.wait("memory_learned") == [("Es diseñador",)]
    assert chat.bridge.learned_from_previous is True  # not the chat that is open
    reviewed(fake, store)


def test_c1_what_is_learned_from_the_open_chat_is_not_from_a_previous_one(fake, store):
    chat = signed_in(fake, store)
    assert chat.turn(ASKED) == ""
    open_chat = chat.bridge.session_id
    fake.history(open_chat, [user_item(ASKED)])
    chat.bridge.review_memory(open_chat)
    chat.wait("memory_learned")
    assert chat.bridge.learned_from_previous is False and chat.bridge.session_id == open_chat


def test_c1_a_review_that_adds_nothing_to_the_profile_says_nothing(fake, store):
    ops = [{"key": "trabajo", "category": "trabajo", "text": "Es diseñador"}]
    fake.set(review={"answer": json.dumps(ops)})
    chat = signed_in(fake, store)
    chat.bridge.review_memory(CHAT)
    reviewed(fake, store)
    chat.settle()
    assert chat.of("memory_learned") == []


@pytest.mark.parametrize("provider", ["gpt", "gpt-api"])
def test_c1_it_reviews_with_codex_suspended_and_leaves_it_so(fake, store, provider):
    chat = signed_in(fake, store, provider=provider)
    assert chat.turn(ASKED) == ""
    open_chat = chat.bridge.session_id
    fake.history(open_chat, [user_item(ASKED)])
    chat.bridge.suspend()
    wait_until(lambda: not fake.alive())
    chat.bridge.review_memory(open_chat)
    chat.wait("memory_learned")
    reviewed(fake, store, open_chat)
    wait_until(lambda: not fake.alive())  # C6 and C10: nothing stays
    assert chat.bridge.suspended


def test_c3_the_review_touches_nothing_of_the_open_chat(fake, store):
    chat = signed_in(fake, store)
    assert chat.turn("hola") == ""
    open_chat, before = chat.bridge.session_id, len(chat.seen)
    chat.bridge.review_memory(CHAT)
    chat.wait("memory_learned")
    reviewed(fake, store)
    chat.settle()
    assert of_the_chat(chat.seen[before:]) == ["memory_learned"]
    assert chat.bridge.session_id == open_chat and not chat.bridge.suspended
    assert len(fake.alive()) == 1  # the one of the chat


def test_c3_the_open_chat_goes_on_while_a_review_runs(fake, store, tmp_path):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(release)]]})
    fake.play(["notify", "item/agentMessage/delta", {"itemId": "m", "delta": "hola"}])
    chat = signed_in(fake, store)
    chat.bridge.review_memory(CHAT)
    wait_until(lambda: review_turns(fake))
    assert chat.turn("mientras tanto") == ""
    assert [a[0] for a in chat.of("text_delta")] == ["hola"]  # not a word of the review
    assert store.reviewed_count(CHAT) == 0
    release.touch()
    reviewed(fake, store)


@pytest.mark.parametrize("mode", [BYPASS, "default", "acceptEdits"])
def test_c3_a_request_during_the_review_is_denied_without_a_card_in_every_mode(fake, store, mode):
    """The bridge of the chat accepts everything in Bypass: the review must not go through it."""
    command = {"itemId": "c", "kind": "command", "command": "/bin/sh -lc 'touch x'"}
    step = ["ask", "item/commandExecution/requestApproval", command]
    fake.set(review={"answer": json.dumps(OPS), "steps": [step]})
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode(mode)
    chat.answer = True
    before = len(chat.seen)
    chat.bridge.review_memory(CHAT)
    wait_until(lambda: review_turns(fake))
    wait_until(lambda: all(p["pid"] not in fake.alive() for p in fake.reviewers() if turn_sent(p)))
    chat.settle()
    assert not [
        m for p in fake.reviewers() for m in p["messages"] if (m.get("result") or {}).get("decision") == "accept"
    ]
    assert of_the_chat(chat.seen[before:]) == []  # no card, no warning, no error: nothing
    assert store.reviewed_count(CHAT) == 0


def test_c6_a_review_that_fails_says_nothing_in_the_chat(fake, store):
    fake.set(review={"steps": [["complete", "failed", {"message": "no network"}]]})
    chat = signed_in(fake, store, provider="gpt-api")
    before = len(chat.seen)
    chat.bridge.review_memory(CHAT)
    wait_until(lambda: store.pending == [CHAT], 30)
    wait_until(lambda: len(fake.alive()) == 1)
    chat.settle()
    assert chat.seen[before:] == []


class Watched(asyncio.Lock):
    """The lock of a bridge that notes that somebody had to wait for it."""

    contended = False

    async def acquire(self):
        self.contended = self.contended or self.locked()
        return await super().acquire()


def test_c1_reviews_go_one_at_a_time(fake, store, tmp_path, monkeypatch):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(release)]]})
    everyone = Refusals(threading.Lock())
    monkeypatch.setattr(codex_review, "_one_at_a_time", everyone)
    chat = signed_in(fake, store)
    chat.bridge._review_lock = own = Watched()
    chat.bridge.review_memory(CHAT)
    chat.bridge.review_memory(OTHER_CHAT)
    wait_until(lambda: review_turns(fake))
    # until the second one is seen waiting for a lock, or (with none) sends its turn: no matter how long it takes
    wait_until(lambda: own.contended or everyone.refused or len(review_turns(fake)) > 1, 30)
    assert len(review_turns(fake)) == 1 and len(fake.alive()) == 2  # the chat and one review
    release.touch()
    reviewed(fake, store, CHAT)
    reviewed(fake, store, OTHER_CHAT)
    assert len(review_turns(fake)) == 2


def test_c6_close_ends_the_review_and_leaves_no_process(fake, store, tmp_path):
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(tmp_path / "never")]]})
    chat = signed_in(fake, store, provider="gpt-api")
    chat.bridge.review_memory(CHAT)
    wait_until(lambda: review_turns(fake))
    chat.bridge.close()
    wait_until(lambda: not fake.alive())
    assert store.reviewed_count(CHAT) == 0 and [f.key for f in store.facts] == ["ana"]


def test_c1_a_retired_bridge_lets_its_review_end(fake, store, tmp_path):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(release)]]})
    chat = signed_in(fake, store)
    chat.bridge.review_memory(CHAT)
    wait_until(lambda: review_turns(fake))
    fake.bridges.remove(chat)  # retired: its loop ends by itself
    try:
        chat.bridge.retire()
        wait_until(lambda: len(fake.alive()) == 1)  # the Codex of the chat is closed, the review goes on
        assert not chat.bridge.stopped
    finally:
        release.touch()
        wait_until(lambda: chat.bridge.stopped, 30)
    assert store.reviewed_count(CHAT) == 1 and chat.of("memory_learned") == [("Es diseñador",)]
    wait_until(lambda: not fake.alive())


def test_c1_a_retired_bridge_waits_at_least_as_long_as_a_review_may_take():
    assert codex_bridge.RETIRE_WAIT_S >= memory_review.REVIEW_TIMEOUT_S


@pytest.mark.parametrize("named", [True, False], ids=["given", "the active one"])
def test_c4_the_provider_and_the_owner_are_those_of_the_call(fake, store, named):
    """Switching provider right after asking does not move the review: not to another account, not to the API."""
    chat = signed_in(fake, store)
    chat.bridge.review_memory(CHAT, providers.GPT if named else None)
    chat.bridge.set_provider("gpt-api", "gpt-6.3-astra", "medium")
    reviewed(fake, store)
    (process,) = [p for p in fake.reviewers() if turn_sent(p)]
    assert sent(process, "account/read")  # it went by the subscription
    where = sent(process, "thread/start")[0].get("modelProvider") or overrides(process["argv"]).get("model_provider")
    assert where == "openai"  # config.toml says the API by now: what goes with the process wins
    chat.wait("memory_learned")


def test_c4_another_chatgpt_account_than_that_of_the_chat_gets_nothing(fake, store):
    chat = signed_in(fake, store)
    fake.set(account={**ACCOUNT, "userId": "someone-else"})  # changed outside: the open Codex has not said so
    store.add_pending(CHAT)
    chat.bridge.review_memory(CHAT, providers.GPT)
    wait_until(lambda: store.pending == [], 30)
    wait_until(lambda: len(fake.alive()) == 1)
    assert review_turns(fake) == [] and fake.received("thread/turns/list") == []
    assert store.reviewed_count(CHAT) == 0


def test_c4_without_a_chatgpt_owner_a_chat_of_the_subscription_is_dropped(fake, store):
    chat = signed_in(fake, store, provider="gpt-api")
    store.add_pending(CHAT)
    chat.bridge.review_memory(CHAT, providers.GPT)
    wait_until(lambda: store.pending == [], 30)
    chat.bridge.review_memory(OTHER_CHAT, providers.GPT_API)  # a chat that can be read, to know the first one ended
    reviewed(fake, store, OTHER_CHAT)
    assert len(review_turns(fake)) == 1
    assert [p["threadId"] for p in fake.received("thread/turns/list")] == [OTHER_CHAT]


def test_c5_a_chat_of_claude_is_reviewed_by_the_codex_bridge_too(fake, store, monkeypatch):
    asked = []

    async def claude_review(session_id, memory, provider=None, owner=None):
        asked.append((session_id, memory, provider))
        return ["Usa Figma"]

    monkeypatch.setattr(memory_review, "review", claude_review)
    chat = signed_in(fake, store)
    chat.bridge.review_memory(CHAT, providers.CLAUDE)
    assert chat.wait("memory_learned") == [("Usa Figma",)]
    assert asked == [(CHAT, store, providers.CLAUDE)]
    assert review_turns(fake) == []  # nothing went to OpenAI


def test_c8_with_the_memory_off_nothing_is_reviewed(fake, store):
    chat = signed_in(fake, store)
    chat.bridge.memory_enabled = False
    chat.bridge.review_memory(CHAT)
    chat.settle()
    assert len(fake.starts()) == 1
    chat.bridge.memory_enabled = True
    chat.bridge.review_memory(CHAT)
    reviewed(fake, store)
    assert len(fake.starts()) == 2


IN_A_PROCESS_OF_ITS_OWN = """
import sys, time
from pathlib import Path

import keyring
from keyring.backend import KeyringBackend


class Keychain(KeyringBackend):
    priority = 1

    def get_password(self, service, username):
        return "sk-test-0123456789"

    def set_password(self, *args):
        pass

    def delete_password(self, *args):
        pass


keyring.set_keyring(Keychain())  # never the real one

from claude_panel import config
from claude_panel.core import providers
from claude_panel.core.codex_bridge import CodexBridge
from claude_panel.core.memory import MemoryStore
from claude_panel.system import codex_cli

tmp, codex, chat = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
config.SESSION_DIR, config.CODEX_HOME, config.CACHE_DIR = tmp / "session", tmp / "codex-home", tmp / "cache"
codex_cli.find_codex = lambda: codex
bridge = CodexBridge("gpt-6-luna", "low", provider="gpt-api")
bridge.memory = MemoryStore(tmp / "own-process-memory.json")
bridge.review_memory(chat, providers.GPT_API)
end = time.monotonic() + 40
while not bridge.memory.reviewed_count(chat) and time.monotonic() < end:
    time.sleep(0.02)
bridge.close()
print(bridge.memory.reviewed_count(chat), "claude_agent_sdk" in sys.modules)
"""


def test_c10_reviewing_a_chat_of_gpt_does_not_import_the_claude_sdk(fake, tmp_path):
    assert FAKE.is_file()
    codex = program(tmp_path / "bin" / "codex-own", f'exec "{sys.executable}" "{FAKE}" "$@"')
    argv = [sys.executable, "-c", IN_A_PROCESS_OF_ITS_OWN, str(tmp_path), codex, CHAT]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=90)
    assert done.stdout.split() == ["1", "False"], done.stdout + done.stderr


# ------------------------------------------------------------ C7: consultar_memoria


def call(tool: str = "consultar_memoria", arguments=None, **fields):
    params = {"callId": "t1", "namespace": None, "tool": tool, "arguments": arguments or {}, **fields}
    return ["ask", "item/tool/call", params]


def answered(fake, chat, *steps, answer=None):
    """One turn with these calls: (what the bridge answered to each, the cards it showed)."""
    fake.log_file.write_text("")
    cards = len(chat.of("permission_requested"))
    chat.answer = answer
    fake.play(*steps)
    assert chat.turn() == ""
    wait_until(lambda: len(fake.answers()) == len(steps))
    return [reply["result"] for reply in fake.answers()], chat.of("permission_requested")[cards:]


def said(result: dict) -> str:
    assert all(item["type"] == "inputText" for item in result["contentItems"])
    return "\n".join(item["text"] for item in result["contentItems"])


def test_c7_a_new_chat_declares_the_tool_and_a_resumed_one_cannot(fake, store):
    chat = signed_in(fake, store)
    assert chat.turn("uno") == ""
    (start,) = fake.received("thread/start")
    (tool,) = start["dynamicTools"]
    assert (tool["type"], tool["name"]) == ("function", "consultar_memoria") and tool["description"]
    assert tool["inputSchema"]["type"] == "object" and tool["inputSchema"]["properties"]["tema"]["type"] == "string"
    assert not start.get("isolatedDynamicTools") and not start.get("ephemeral")
    assert start["approvalPolicy"] == "untrusted"  # C10
    chat.bridge.suspend()
    assert chat.turn("dos") == ""
    (resume,) = fake.received("thread/resume")
    assert "dynamicTools" not in resume  # Codex keeps the one of thread/start and takes no other


@pytest.mark.parametrize("mode", MODES)
def test_c7_with_read_only_on_it_runs_without_a_card_in_every_mode(fake, store, mode):
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode(mode)
    (result,), cards = answered(fake, chat, call(arguments={"tema": "ana"}), answer=False)
    assert result["success"] is True and NOTE in said(result) and cards == []


@pytest.mark.parametrize("allowed", [False, True])
@pytest.mark.parametrize("mode", ["default", "acceptEdits"])
def test_c7_with_read_only_off_it_shows_a_card(fake, store, mode, allowed):
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode(mode)
    chat.bridge.auto_read_only = False
    (result,), cards = answered(fake, chat, call(arguments={"tema": "ana"}), answer=allowed)
    (card,) = cards
    expected = (permission_title(CONSULT_MEMORY, "Estrela"), describe_tool(CONSULT_MEMORY, {"tema": "ana"}))
    assert card[1:] == expected
    assert result["success"] is allowed and (NOTE in said(result)) is allowed


def test_c7_in_plan_with_read_only_off_nothing_is_read_without_a_yes(fake, store):
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode("plan")
    chat.bridge.auto_read_only = False
    (result,), _cards = answered(fake, chat, call(), answer=False)
    assert result["success"] is False and NOTE not in said(result)
    chat.bridge.auto_read_only = True
    (result,), cards = answered(fake, chat, call(), answer=False)
    assert result["success"] is True and NOTE in said(result) and cards == []


def test_c7_in_bypass_with_read_only_off_it_runs_without_a_card(fake, store):
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode(BYPASS)
    chat.bridge.auto_read_only = False
    (result,), cards = answered(fake, chat, call(), answer=False)
    assert result["success"] is True and NOTE in said(result) and cards == []


@pytest.mark.parametrize("arguments", [{}, {"tema": 7}, {"tema": "nada-de-esto"}])
def test_c7_odd_arguments_are_answered_too(fake, store, arguments):
    chat = signed_in(fake, store)
    (result,), _cards = answered(fake, chat, call(arguments=arguments))
    assert result["success"] is True and said(result)


@pytest.mark.parametrize("off", ["switched off", "no store"])
def test_c7_c8_with_the_memory_off_it_says_so_and_gives_nothing(fake, store, off):
    chat = signed_in(fake, store)
    if off == "no store":
        chat.bridge.memory = None
    else:
        chat.bridge.memory_enabled = False
    (result,), cards = answered(fake, chat, call(arguments={"tema": "ana"}))
    assert "memoria apagada" in said(result).lower() and NOTE not in said(result) and cards == []


def test_c8_turning_the_memory_off_with_the_card_open_gives_nothing(fake, store):
    chat = signed_in(fake, store)
    chat.bridge.auto_read_only = False
    fake.play(call())
    chat.bridge.send("¿quién es Ana?", [])
    ((request_id, _title, _detail),) = chat.wait("permission_requested")
    chat.bridge.memory_enabled = False
    chat.bridge.answer_permission(request_id, True)
    assert chat.wait("finished") == [("",)]
    wait_until(lambda: fake.answers())
    (reply,) = fake.answers()
    assert "memoria apagada" in said(reply["result"]).lower() and NOTE not in said(reply["result"])


@pytest.mark.parametrize(
    "unknown",
    [
        call("whatsapp_send"),
        call("crear_skill"),
        call("look_at_screen"),
        call(CONSULT_MEMORY),
        call("consultar_memoria", namespace="otro"),
        call(threadId="another-thread"),
    ],
    ids=["whatsapp_send", "crear_skill", "look_at_screen", "with its MCP name", "a namespace", "another thread"],
)
def test_c7_any_other_call_is_refused_even_in_bypass(fake, store, unknown):
    chat = signed_in(fake, store)
    chat.bridge.set_permission_mode(BYPASS)
    (refused, ours), cards = answered(fake, chat, unknown, call(), answer=True)
    assert refused["success"] is False and NOTE not in json.dumps(refused, ensure_ascii=False) and cards == []
    assert ours["success"] is True and NOTE in said(ours)


def test_c7_after_detener_the_call_is_refused(fake, store):
    chat = signed_in(fake, store)
    chat.bridge.auto_read_only = False
    fake.play(call())
    chat.bridge.send("¿quién es Ana?", [])
    chat.wait("permission_requested")
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)]
    wait_until(lambda: fake.answers())
    (reply,) = fake.answers()
    assert reply["result"]["success"] is False and NOTE not in json.dumps(reply, ensure_ascii=False)


# ------------------------------------------------------------ C9: the instructions


def test_c9_the_instructions_no_longer_say_gpt_lacks_consultar_memoria(fake, store):
    chat = signed_in(fake, store)
    assert chat.turn("hola") == ""
    (start,) = fake.received("thread/start")
    instructions = start["developerInstructions"]
    denials = [s for s in re.split(r"(?<=\.)\s+", instructions) if "no tienes" in s.lower()]
    assert any("look_at_screen" in s for s in denials)  # the rest of the panel is still missing
    assert not any("consultar_memoria" in s for s in denials), denials


# ------------------------------------------------------------ the window


@pytest.fixture
def gpt_window(fake, make_window, monkeypatch):  # noqa: F811
    """A window whose bridge of GPT is the real one, against the fake, noting what it is asked to review."""
    made = []

    class Noted(CodexBridge):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.reviews = []
            made.append(self)

        def review_memory(self, session_id, provider=None):
            self.reviews.append((session_id, provider.id if provider else None))

    monkeypatch.setattr(codex_bridge, "CodexBridge", Noted)

    def make(prefs):
        win = make_window(prefs)
        bridge = win._ensure_bridge()
        bridge._connection.result(20)
        return win, bridge

    yield make
    for bridge in made:
        bridge.retire()
        wait_until(lambda bridge=bridge: bridge.stopped)


def open_chat(win, bridge, provider_id: str) -> None:
    chat_providers.remember(CHAT, provider_id)
    bridge.session_id = CHAT


@pytest.mark.parametrize("provider_id", ["gpt", "gpt-api"])
def test_c1_a_new_chat_asks_to_review_the_chat_of_gpt_that_ends(gpt_window, provider_id):
    win, bridge = gpt_window({"provider": provider_id})
    open_chat(win, bridge, provider_id)
    win.new_chat()
    assert bridge.reviews == [(CHAT, provider_id)]


@pytest.mark.parametrize("provider_id", ["gpt", "gpt-api"])
def test_c1_ten_minutes_without_use_reviews_the_chat_of_gpt_also_suspended(gpt_window, provider_id):
    win, bridge = gpt_window({"provider": provider_id})
    if provider_id == "gpt":
        wait_until(lambda: bridge.chatgpt_status.signed_in)  # while the account is checked it does not suspend
    open_chat(win, bridge, provider_id)
    win._on_idle()  # five minutes: Codex is suspended
    assert bridge.suspended
    win._on_memory_idle()
    assert bridge.reviews == [(CHAT, provider_id)]


def test_c8_with_the_memory_off_the_window_asks_gpt_for_no_review(gpt_window):
    win, bridge = gpt_window({"provider": "gpt-api", "memory_enabled": False})
    open_chat(win, bridge, "gpt-api")
    win._on_memory_idle()
    win._review_pending()
    assert bridge.reviews == [] and bridge.memory_enabled is False
    win._set_memory_enabled(True)
    win._on_memory_idle()
    assert bridge.reviews == [(CHAT, "gpt-api")]


@pytest.mark.parametrize(("provider_id", "pending"), [("gpt-api", [CHAT]), ("gpt", [])])
def test_c5_closing_the_app_leaves_pending_only_the_chat_of_gpt_by_api(gpt_window, provider_id, pending):
    win, bridge = gpt_window({"provider": provider_id})
    open_chat(win, bridge, provider_id)
    win.shutdown()
    assert win.memory.pending == pending and MemoryStore(win.memory.path).pending == pending
    assert bridge.reviews == []  # not now: at the next start


@pytest.mark.parametrize("active", ["gpt", "gpt-api"])
def test_c5_with_gpt_the_next_start_reviews_the_pending_chats_of_every_engine(gpt_window, active):
    win, bridge = gpt_window({"provider": active})
    chat_providers.remember(CHAT, "claude")
    chat_providers.remember(OTHER_CHAT, "gpt-api")
    win.memory.add_pending(CHAT)
    win.memory.add_pending(OTHER_CHAT)
    win._review_pending()
    assert bridge.reviews == [(CHAT, "claude"), (OTHER_CHAT, "gpt-api")]


def test_c5_a_pending_chat_of_gpt_by_api_is_reviewed_with_claude_active(make_window):  # noqa: F811
    win = make_window()
    bridge = win._ensure_bridge()
    assert isinstance(bridge, MemoryBridge)
    chat_providers.remember(CHAT, "gpt-api")
    win.memory.add_pending(CHAT)
    win._review_pending()
    assert bridge.reviews == [CHAT] and bridge.review_providers == ["gpt-api"]
    assert win.memory.pending == [CHAT]  # until it is really read


def test_c1_from_gpt_the_window_says_what_was_learned(fake, make_window, monkeypatch):  # noqa: F811
    """The whole way: a new chat in the window, the review in Codex and the note «Aprendí…»."""
    win = make_window({"provider": "gpt-api"})
    monkeypatch.setattr(codex_bridge, "CodexBridge", CodexBridge)  # make_window puts a fake one
    bridge = win._ensure_bridge()
    try:
        bridge._connection.result(20)
        open_chat(win, bridge, "gpt-api")
        win.new_chat()
        assert wait_for(lambda: "Aprendí del chat anterior: Es diseñador" in notes(win), 30)
    finally:
        bridge.retire()
        assert wait_for(lambda: bridge.stopped, 30)


@pytest.mark.parametrize("provider_id", ["gpt", "gpt-api"])
def test_c9_ajustes_says_of_gpt_what_it_says_of_the_others(gpt_window, provider_id):
    win, _bridge = gpt_window({"provider": provider_id})
    said_now = win.memory_section._intro.text()
    name = providers.get(provider_id).name
    assert said_now.startswith(f"Al terminar un chat, {name} lee solo lo que tú escribiste")
    win.memory_section.set_provider_name("Claude")
    assert said_now == win.memory_section._intro.text().replace("Claude", name)
