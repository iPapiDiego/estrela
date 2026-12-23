"""Las correcciones R1 a R6 de «Memoria en GPT» (.pipeline/logs/correcciones-v2.md): el interruptor que frena todo,
un repaso a la vez de cada chat, los pendientes con tope, el Codex antiguo y el cierre de la app.

El contrato: `MemoryStore.enabled` (lo pone la ventana), `claim`/`release`, `clear()` descarta los repasos en curso,
`memory.MAX_PENDING` y `codex_review.stop_reviews(wait_s)`. Contra el app-server falso y con `query` simulado.
"""

# ruff: noqa: F811 - the tests take the fixtures imported from the others
import asyncio
import contextlib
import json
import sys
import threading
import time

import pytest
from claude_agent_sdk import AssistantMessage, TextBlock
from PySide6.QtWidgets import QLabel

from claude_panel.core import bridge as claude_bridge
from claude_panel.core import codex_review, memory, memory_review, providers
from claude_panel.core.codex_client import CodexClient
from claude_panel.core.history import TranscriptItem
from claude_panel.core.memory import MemoryStore
from claude_panel.core.text import strip_soft_breaks
from claude_panel.system import codex_cli
from codex_harness import FAKE, wait_until
from conftest import program
from test_codex_memory import CHAT, OPS, OTHER_CHAT, fake, review_turns, signed_in  # noqa: F401 - the fixture
from test_codex_review import OWNER
from test_memory_window import make_window  # noqa: F401 - the fixture

PROVIDERS = [(providers.GPT, OWNER), (providers.GPT_API, None)]
IDS = ["gpt", "gpt-api"]
NEEDED = "Para aprender de tus chats, actualiza Codex (el programa que usa GPT) a la versión 0.179.0 o más nueva."
DOUBLE = [{"key": "programas", "category": "programas", "text": "Usa Figma"}]  # in the profile only if seen twice


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memoria.json")


class Model:
    """The `query` of the SDK. With `hold`, the first question is not answered until `release` is set."""

    def __init__(self):
        self.prompts: list[str] = []
        self.answer = json.dumps(OPS)
        self.hold = False
        self.release = threading.Event()
        self.on_ask = None
        self.fail = None

    async def query(self, *, prompt, options=None, transport=None):
        first = not self.prompts
        self.prompts.append(prompt)
        if self.on_ask:
            self.on_ask()
        while first and self.hold and not self.release.is_set():
            await asyncio.sleep(0.01)
        if self.fail:
            raise self.fail
        yield AssistantMessage(content=[TextBlock(text=self.answer)], model="haiku")


@pytest.fixture
def claude(monkeypatch):
    """Claude's side of a review: a chat with one message of the user, and the model."""
    model = Model()
    items = [TranscriptItem("user", "Recuerda que soy diseñador y que uso Figma")]
    monkeypatch.setattr(memory_review.history, "load_transcript", lambda *_: items)
    monkeypatch.setattr(memory_review, "query", model.query)
    yield model
    model.release.set()


@pytest.fixture
def claude_engine(monkeypatch):
    """A ClaudeBridge that only reviews (no CLI); retired at the end."""

    async def no_connect(self):
        return None

    monkeypatch.setattr(claude_bridge.ClaudeBridge, "_connect", no_connect)
    bridge = claude_bridge.ClaudeBridge("opus", "high", "default")
    yield bridge
    bridge.retire()
    wait_until(lambda: bridge.stopped, 30)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 90))


def codex(store, provider, owner, chat_id=CHAT) -> list[str]:
    return run(codex_review.review(chat_id, store, provider, owner=owner))


def after(monkeypatch, method: str, act) -> None:
    """Do `act` once the app-server has answered this request of the review."""
    asked = CodexClient.request

    async def request(self, name, *args, **kwargs):
        result = await asked(self, name, *args, **kwargs)
        if name == method:
            act()
        return result

    monkeypatch.setattr(CodexClient, "request", request)


def drain(fake, chat) -> None:
    """Retire a bridge of GPT and wait for everything queued on it to end."""
    if chat in fake.bridges:
        fake.bridges.remove(chat)
    chat.bridge.retire()
    wait_until(lambda: chat.bridge.stopped, 30)


# ------------------------------------------------------------ R1: the switch stops everything


def test_r1_the_switch_is_on_from_the_factory_and_is_not_saved(store):
    assert store.enabled is True
    store.enabled = False
    store.add_pending(CHAT)  # saves
    assert "enabled" not in json.loads(store.path.read_text(encoding="utf-8"))
    assert MemoryStore(store.path).enabled is True


@pytest.mark.parametrize(("provider", "owner"), PROVIDERS, ids=IDS)
def test_r1_codex_with_the_switch_off_sends_nothing(fake, store, provider, owner):
    store.add_pending(CHAT)
    store.enabled = False
    assert codex(store, provider, owner) == []
    assert review_turns(fake) == [] and fake.alive() == []
    assert store.reviewed_count(CHAT) == 0 and store.facts == []
    assert store.pending == [CHAT]  # it waits for the memory to be on again


@pytest.mark.parametrize(("provider", "owner"), PROVIDERS, ids=IDS)
def test_r1_codex_turned_off_while_the_chat_is_read_sends_nothing_to_the_model(
    fake,
    store,
    monkeypatch,
    provider,
    owner,
):
    after(monkeypatch, "thread/turns/list", lambda: setattr(store, "enabled", False))
    assert codex(store, provider, owner) == []
    assert fake.received("thread/turns/list")  # it got that far
    assert review_turns(fake) == [] and fake.alive() == []
    assert store.reviewed_count(CHAT) == 0 and store.facts == []


@pytest.mark.parametrize(("provider", "owner"), PROVIDERS, ids=IDS)
def test_r1_codex_turned_off_while_the_model_answers_keeps_nothing(
    fake,
    store,
    monkeypatch,
    provider,
    owner,
):
    after(monkeypatch, "turn/start", lambda: setattr(store, "enabled", False))
    assert codex(store, provider, owner) == []
    assert len(review_turns(fake)) == 1
    assert store.facts == [] and store.reviewed_count(CHAT) == 0


def test_r1_claude_with_the_switch_off_asks_nothing(claude, store):
    store.add_pending("s1")
    store.enabled = False
    assert run(memory_review.review("s1", store)) == []
    assert claude.prompts == [] and store.reviewed_count("s1") == 0 and store.pending == ["s1"]


def test_r1_claude_turned_off_while_the_chat_is_read_asks_nothing(claude, store, monkeypatch):
    def load(*_):
        store.enabled = False
        return [TranscriptItem("user", "uso Figma")]

    monkeypatch.setattr(memory_review.history, "load_transcript", load)
    assert run(memory_review.review("s1", store)) == []
    assert claude.prompts == [] and store.reviewed_count("s1") == 0


def test_r1_claude_turned_off_while_the_model_answers_keeps_nothing(claude, store):
    store.add_pending("s1")
    claude.on_ask = lambda: setattr(store, "enabled", False)
    assert run(memory_review.review("s1", store)) == []
    assert store.facts == [] and store.reviewed_count("s1") == 0 and store.pending == ["s1"]


def test_r1_a_chat_left_unread_by_the_switch_is_read_when_it_is_on_again(claude, store):
    claude.on_ask = lambda: setattr(store, "enabled", False)
    assert run(memory_review.review("s1", store)) == []
    claude.on_ask, store.enabled = None, True
    assert run(memory_review.review("s1", store)) == ["Es diseñador"]
    assert store.reviewed_count("s1") == 1


def test_r1_forgetting_everything_during_a_review_of_claude_discards_its_result(claude, store):
    store.apply([{"key": "vieja", "category": "trabajo", "text": "Es contable", "explicit": True}])
    claude.on_ask = store.clear
    assert run(memory_review.review("s1", store)) == []
    assert store.facts == [] and MemoryStore(store.path).facts == []
    claude.on_ask = None
    assert run(memory_review.review("s2", store)) == ["Es diseñador"]  # the next ones learn as always


@pytest.mark.parametrize(("provider", "owner"), PROVIDERS, ids=IDS)
def test_r1_forgetting_everything_during_a_review_of_codex_discards_its_result(
    fake,
    store,
    monkeypatch,
    provider,
    owner,
):
    after(monkeypatch, "turn/start", store.clear)
    assert codex(store, provider, owner) == []
    assert len(review_turns(fake)) == 1
    assert store.facts == [] and MemoryStore(store.path).facts == []


def test_r1_the_switch_stops_the_reviews_of_gpt_queued_on_a_claude_bridge(
    fake,
    store,
    claude_engine,
    tmp_path,
):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(release)]]})
    claude_engine.memory = store
    claude_engine.review_memory(CHAT, providers.GPT_API)
    claude_engine.review_memory(OTHER_CHAT, providers.GPT_API)
    wait_until(lambda: review_turns(fake), 30)
    store.enabled = False  # the window only tells the store
    release.touch()
    claude_engine.retire()
    wait_until(lambda: claude_engine.stopped, 30)
    assert len(review_turns(fake)) == 1
    assert store.facts == [] and store.reviewed_count(CHAT) == store.reviewed_count(OTHER_CHAT) == 0


def test_r1_the_switch_stops_the_queue_of_a_retired_bridge_of_gpt(fake, store, tmp_path):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(release)]]})
    chat = signed_in(fake, store, provider="gpt-api")
    chat.bridge.review_memory(CHAT)
    chat.bridge.review_memory(OTHER_CHAT)
    wait_until(lambda: review_turns(fake), 30)
    fake.bridges.remove(chat)
    chat.bridge.retire()  # the window lets go of it: only the store is left to tell
    store.enabled = False
    release.touch()
    wait_until(lambda: chat.bridge.stopped, 30)
    assert len(review_turns(fake)) == 1
    assert store.facts == [] and store.reviewed_count(CHAT) == store.reviewed_count(OTHER_CHAT) == 0
    assert chat.of("memory_learned") == []


def test_r1_the_switch_stops_the_reviews_of_claude_queued_on_a_bridge_of_gpt(fake, store, claude):
    claude.hold = True
    chat = signed_in(fake, store)
    chat.bridge.review_memory("s1", providers.CLAUDE)
    chat.bridge.review_memory("s2", providers.CLAUDE)
    wait_until(lambda: claude.prompts)
    store.enabled = False
    claude.release.set()
    drain(fake, chat)
    assert len(claude.prompts) == 1
    assert store.facts == [] and store.reviewed_count("s1") == store.reviewed_count("s2") == 0


@pytest.mark.parametrize("on", [True, False])
def test_r1_the_window_sets_the_switch_of_the_store_at_the_start(make_window, on):
    win = make_window({"memory_enabled": on})
    assert win.memory.enabled is on


def test_r1_the_window_sets_the_switch_of_the_store_when_the_user_changes_it(make_window):
    win = make_window()
    win._set_memory_enabled(False)
    assert win.memory.enabled is False
    win._set_memory_enabled(True)
    assert win.memory.enabled is True


# ------------------------------------------------------------ R2: a chat is never reviewed twice at once


def test_r2_a_chat_is_claimed_once_until_it_is_released(store):
    assert store.claim("a") is True and store.claim("a") is False
    assert store.claim("b") is True
    store.release("a")
    assert store.claim("a") is True and store.claim("b") is False
    store.release("nobody")  # no error


def test_r2_a_second_review_of_claude_does_nothing_and_nothing_goes_up_to_the_profile(claude, store):
    claude.answer, claude.hold = json.dumps(DOUBLE), True

    async def both():
        first = asyncio.create_task(memory_review.review("s1", store))
        while not claude.prompts:
            await asyncio.sleep(0.01)
        second = await memory_review.review("s1", store)
        claude.release.set()
        return await first, second

    assert run(both()) == ([], [])
    assert len(claude.prompts) == 1
    assert [(f.count, f.in_profile) for f in store.facts] == [(1, False)]


@pytest.mark.parametrize(("provider", "owner"), PROVIDERS, ids=IDS)
def test_r2_a_second_review_of_codex_does_not_even_wait_for_the_first(
    fake,
    store,
    tmp_path,
    provider,
    owner,
):
    release = tmp_path / "release"
    fake.set(review={"answer": json.dumps(DOUBLE), "steps": [["hold", str(release)]]})

    async def both():
        first = asyncio.create_task(codex_review.review(CHAT, store, provider, owner=owner))
        while not review_turns(fake):
            await asyncio.sleep(0.01)
        second = asyncio.create_task(codex_review.review(CHAT, store, provider, owner=owner))
        done, _ = await asyncio.wait({second}, timeout=20)  # the first one ends only when released
        release.touch()
        await asyncio.gather(first, second)
        assert done, "el segundo repaso se quedó esperando al primero"

    run(both())
    assert len(review_turns(fake)) == 1
    assert [(f.count, f.in_profile) for f in store.facts] == [(1, False)]


def test_r2_two_bridges_do_not_review_the_same_chat_at_once(fake, store, claude, claude_engine):
    """A pending chat of Claude being read, the user switches to GPT and the new bridge asks for it again."""
    claude.answer, claude.hold = json.dumps(DOUBLE), True
    chat = signed_in(fake, store)
    chat.bridge.review_memory("s1", providers.CLAUDE)
    wait_until(lambda: claude.prompts)
    claude_engine.memory = store
    claude_engine.review_memory("s1", providers.CLAUDE)
    claude_engine.retire()  # its loop ends once its review has
    wait_until(lambda: claude_engine.stopped, 30)
    claude.release.set()
    drain(fake, chat)
    assert len(claude.prompts) == 1
    assert [(f.count, f.in_profile) for f in store.facts] == [(1, False)]


def test_r2_a_review_that_failed_lets_the_chat_be_reviewed_again(claude, store):
    claude.fail = RuntimeError("sin red")
    assert run(memory_review.review("s1", store)) == []
    claude.fail = None
    assert run(memory_review.review("s1", store)) == ["Es diseñador"]


def test_r2_a_cancelled_review_lets_the_chat_be_reviewed_again(claude, store):
    claude.hold = True

    async def cancel_then_again():
        first = asyncio.create_task(memory_review.review("s1", store))
        while not claude.prompts:
            await asyncio.sleep(0.01)
        first.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await first
        return await memory_review.review("s1", store)

    assert run(cancel_then_again()) == ["Es diseñador"]


def test_r2_a_failed_review_of_codex_lets_the_chat_be_reviewed_again(fake, store):
    fake.set(review={"answer": "no es json"})
    assert codex(store, providers.GPT_API, None) == []
    fake.set(review={"answer": json.dumps(OPS)})
    assert codex(store, providers.GPT_API, None) == ["Es diseñador"]


# ------------------------------------------------------------ R3: an old Codex, and the pending chats


def chats(count: int) -> list[str]:
    return [f"0199dddd-4444-7000-8000-{n:012d}" for n in range(count)]


def test_r3_the_pending_list_keeps_only_the_newest_fifty(store):
    assert memory.MAX_PENDING == 50
    for chat_id in chats(60):
        store.add_pending(chat_id)
    assert store.pending == chats(60)[-50:]
    assert MemoryStore(store.path).pending == chats(60)[-50:]


def test_r3_a_longer_list_of_an_earlier_version_is_cut_when_read(tmp_path):
    path = tmp_path / "vieja.json"
    path.write_text(json.dumps({"version": 1, "facts": [], "reviewed": {}, "pending": chats(80)}))
    assert MemoryStore(path).pending == chats(80)[-50:]


@pytest.fixture
def versions(monkeypatch):
    """Every time the version of a Codex is asked for."""
    asked = []
    real = codex_cli.version

    def version(path):
        asked.append(path)
        return real(path)

    monkeypatch.setattr(codex_cli, "version", version)
    return asked


def test_r3_the_version_is_not_asked_once_per_pending_chat(fake, store, monkeypatch, versions):
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.178.0")
    for chat_id in chats(5):
        store.add_pending(chat_id)
    for chat_id in chats(5):
        assert codex(store, providers.GPT_API, None, chat_id) == []
    assert len(versions) == 1, f"«codex --version» se pidió {len(versions)} veces"
    assert store.pending == chats(5) and review_turns(fake) == []


def test_r3_another_codex_is_asked_its_version_again(fake, store, monkeypatch, versions, tmp_path):
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.178.0")
    assert codex(store, providers.GPT_API, None) == []
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.179.0")  # the user installed a new one
    (tmp_path / "new").mkdir()
    newer = program(tmp_path / "new" / "codex", f'exec "{sys.executable}" "{FAKE}" "$@"')
    monkeypatch.setattr(codex_cli, "find_codex", lambda: type(fake.codex)(newer))
    assert codex(store, providers.GPT_API, None) == ["Es diseñador"]


def needed_is_shown(win) -> bool:
    section = win.memory_section
    return any(
        NEEDED in strip_soft_breaks(label.text()) and label.isVisibleTo(section)
        for label in section.findChildren(QLabel)
    )


@pytest.mark.parametrize("memory_on", [True, False])
@pytest.mark.parametrize("provider_id", ["gpt", "gpt-api"])
def test_r3_ajustes_says_with_gpt_which_codex_the_memory_needs(make_window, provider_id, memory_on):
    win = make_window({"provider": provider_id, "memory_enabled": memory_on})
    assert needed_is_shown(win)


@pytest.mark.parametrize("provider_id", ["claude", "deepseek"])
def test_r3_ajustes_says_nothing_of_codex_with_the_other_providers(make_window, provider_id):
    win = make_window({"provider": provider_id})
    assert not needed_is_shown(win)


def test_r3_the_sentence_follows_the_change_of_provider(make_window):
    win = make_window({"provider": "claude"})
    win._ensure_bridge()
    win._switch_provider("gpt-api")
    assert needed_is_shown(win)
    win._switch_provider("claude")
    assert not needed_is_shown(win)


# ------------------------------------------------------------ R4: the tool only with a Codex that was checked


@pytest.mark.parametrize("version", ["0.177.4", "0.178.9"])
def test_r4_an_older_codex_is_not_given_the_dynamic_tool(fake, store, monkeypatch, version):
    monkeypatch.setenv("FAKE_CODEX_VERSION", version)
    chat = signed_in(fake, store)
    assert chat.turn("uno") == ""
    chat.bridge.new_session()
    assert chat.turn("dos") == ""
    starts = fake.received("thread/start")
    assert len(starts) == 2 and not any("dynamicTools" in start for start in starts)


@pytest.mark.parametrize("version", ["0.179.0", "0.180.1"])
def test_r4_a_checked_codex_gets_it_in_every_new_chat(fake, store, monkeypatch, version):
    monkeypatch.setenv("FAKE_CODEX_VERSION", version)
    chat = signed_in(fake, store)
    assert chat.turn("uno") == ""
    chat.bridge.new_session()
    assert chat.turn("dos") == ""
    starts = fake.received("thread/start")
    assert [[t["name"] for t in start.get("dynamicTools", [])] for start in starts] == [["consultar_memoria"]] * 2


# ------------------------------------------------------------ R5: closing, and what waits for the next start


@contextlib.contextmanager
def review_in_another_loop(fake, store, tmp_path):
    """A review under way that no bridge of the test owns, as that of a bridge the window let go."""
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(tmp_path / "never")]]})
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        running = asyncio.run_coroutine_threadsafe(codex_review.review(CHAT, store, providers.GPT_API), loop)
        wait_until(lambda: review_turns(fake), 30)
        yield running
    finally:
        codex_review.stop_reviews()
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)
        loop.close()


def test_r5_closing_the_window_ends_the_reviews_of_any_bridge(fake, store, make_window, tmp_path):
    win = make_window()
    win._ensure_bridge()
    with review_in_another_loop(fake, store, tmp_path) as running:
        win.shutdown()
        wait_until(running.done, 30)
        assert running.cancelled()
        wait_until(lambda: not fake.alive(), 30)


@pytest.mark.parametrize(("provider", "pending"), [("gpt-api", {CHAT, OTHER_CHAT}), ("gpt", set())])
def test_r5_closing_leaves_pending_the_reviews_it_cancels(fake, store, tmp_path, provider, pending):
    """The one under way and the one queued: by API they wait for the next start; those of ChatGPT cannot."""
    fake.set(review={"answer": json.dumps(OPS), "steps": [["hold", str(tmp_path / "never")]]})
    chat = signed_in(fake, store, provider=provider)
    chat.bridge.review_memory(CHAT)
    chat.bridge.review_memory(OTHER_CHAT)
    wait_until(lambda: review_turns(fake), 30)
    chat.bridge.close()
    wait_until(lambda: not fake.alive(), 30)
    assert set(store.pending) == pending and set(MemoryStore(store.path).pending) == pending


# ------------------------------------------------------------ R6: closing takes no longer than before


@pytest.mark.parametrize("closing", [0.0, 6.0, 8.0])
def test_r6_the_reviews_get_only_the_time_the_bridge_left(make_window, monkeypatch, closing):
    """Before: 2 + 6 s at worst (codex_bridge.CONNECT_WAIT_S and CLOSE_TIMEOUT_S). The clock is the test's."""
    win = make_window()
    bridge = win._ensure_bridge()
    given = []
    monkeypatch.setattr(codex_review, "stop_reviews", lambda wait_s=None: given.append(wait_s))
    now = [time.monotonic()]
    with monkeypatch.context() as clock:
        clock.setattr(time, "monotonic", lambda: now[0])
        clock.setattr(time, "perf_counter", lambda: now[0])
        clock.setattr(bridge, "close", lambda: now.__setitem__(0, now[0] + closing), raising=False)
        win.shutdown()
    (wait_s,) = given
    assert wait_s is not None, "stop_reviews no recibió el tiempo que queda"
    assert 0 <= wait_s <= 8.0 - closing + 0.01
    if not closing:
        assert wait_s > 0


def test_r6_with_no_time_left_the_reviews_are_cancelled_all_the_same(fake, store, tmp_path):
    with review_in_another_loop(fake, store, tmp_path) as running:
        codex_review.stop_reviews(0)
        wait_until(running.done, 30)
        assert running.cancelled()
        wait_until(lambda: not fake.alive(), 30)
