"""The window with two engines: changing between Claude and GPT swaps the bridge, and nothing of the old one stays.

The Claude side is the fake bridge of the other window tests; the GPT side is the real CodexBridge against
tests/fake_codex.py.
"""

import threading
from datetime import datetime
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLabel

from claude_panel.core import chat_providers, providers
from claude_panel.core.codex_bridge import CodexBridge
from claude_panel.core.history import SessionEntry
from claude_panel.core.text import strip_soft_breaks
from claude_panel.core.usage import FIVE_HOUR, SEVEN_DAY, Gauge, Tokens
from claude_panel.system import codex_auth, secrets
from claude_panel.ui import window
from claude_panel.ui.components import limitations_dialog
from claude_panel.ui.views.welcome import Welcome
from codex_harness import Fake, wait_until
from conftest import settle, wait_for
from fake_codex import ACCOUNT, AUTH_URL
from test_codex_auth import notify, snapshot
from test_codex_auth import window as usage_window
from test_memory_window import MemoryBridge, make_window, notes  # noqa: F401 - the fixture

KEY = "sk-test-0123456789"
CHAT = "11111111-aaaa"
RESTORE_LAST_CHAT = window.MainWindow._restore_last_chat  # before the fixture of the window turns it off


def repeating(win) -> list:
    """Timers of the window that tick on their own: nothing is polled for the limits."""
    return [t.interval() for t in win.findChildren(QTimer) if t.isActive() and not t.isSingleShot()]


@pytest.fixture
def codex(tmp_path, monkeypatch, keychain):
    """The `codex` the window's CodexBridge finds, with the key of GPT in the keychain."""
    fake = Fake(tmp_path, monkeypatch)
    fake.play()
    keychain.put("gpt-api", KEY)
    return fake


@pytest.fixture
def engines(codex, make_window, monkeypatch):  # noqa: F811
    """A window and every bridge it makes; the ones of Codex are shut down after the test."""
    made = []

    class Retirable(MemoryBridge):
        retired = False

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

        def retire(self):
            super().retire()
            self.retired = True

    from claude_panel.core import bridge as bridge_mod
    from claude_panel.core import codex_bridge

    class Recorded(CodexBridge):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(bridge_mod, "ClaudeBridge", Retirable)
    monkeypatch.setattr(codex_bridge, "CodexBridge", Recorded)

    def make(prefs=None):
        return make_window(prefs)

    make.made, make.disk = made, make_window.disk
    yield make
    for bridge in made:
        if isinstance(bridge, CodexBridge):
            bridge.retire()  # nothing if the window already did
            wait_until(lambda bridge=bridge: bridge.stopped)


def key_known(win):
    """The keychain is asked in a thread: until it answers, the window sends nothing."""
    assert wait_for(lambda: win._key_state is True)


def gpt(win):
    """Switch to GPT and wait for its Codex to be up."""
    win._switch_provider("gpt-api")
    bridge = win._bridge
    assert isinstance(bridge, CodexBridge)
    bridge._connection.result(20)
    return bridge


def test_chatgpt_settings_login_send_and_sign_out_with_the_same_codex(engines, codex, keychain, monkeypatch):
    codex.play(
        account=None,
        accountLimits={"rateLimits": snapshot(primary=usage_window(10080, 16), secondary=usage_window(300, 42))},
    )
    opened = []
    monkeypatch.setattr(window.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    win = engines()
    section = win.provider_section
    win.provider_flow._confirm = lambda *_: True
    win.header.settings.setChecked(True)
    section.openai_access.setCurrentIndex(section.openai_access.findData("gpt"))
    section.radios["gpt"].click()
    assert section.selected() == "gpt" and section.active == "claude"
    section.use.click()
    assert wait_for(lambda: section.chatgpt.buttons["login"].isVisibleTo(section))
    bridge = win._bridge
    assert section.active == "gpt" and not section.key_field.isVisibleTo(section)
    assert not win.settings._account_section.isVisibleTo(win.settings)
    assert win.usage.subscription and not repeating(win)
    assert opened == []

    win.composer.input.setPlainText("Mi borrador")
    win.composer.submit()
    assert win.composer.input.toPlainText() == "Mi borrador" and codex.received("turn/start") == []
    section.chatgpt.buttons["login"].click()
    assert wait_for(lambda: opened == [AUTH_URL])
    codex.play(account=ACCOUNT)
    notify(bridge, "account/login/completed", loginId="login-1", success=True)
    assert wait_for(lambda: "Plan Plus" in section.chatgpt.status.text())
    assert wait_for(lambda: win.usage.bars[FIVE_HOUR].value == 42 and win.usage.bars[SEVEN_DAY].value == 16)
    assert win.composer.input.toPlainText() == "Mi borrador" and win._chatgpt_card is None
    win.composer.submit()
    assert wait_for(lambda: bool(codex.received("turn/start")) and not win.composer.busy)
    assert codex.received("turn/start")[0]["input"][0]["text"] == "Mi borrador"
    win.header.settings.setChecked(True)
    section.chatgpt.buttons["logout"].click()
    assert wait_for(lambda: "Sesión de ChatGPT cerrada" in section.chatgpt.status.text())
    assert win._bridge is bridge and len(codex.starts()) == 1 and bridge.session_id is None
    assert win.usage.bars[FIVE_HOUR].value is None
    assert keychain.get_password("claude-panel", "gpt-api") == KEY and codex.received("account/logout") == [{}]


def test_a_late_keychain_error_does_not_reach_the_chatgpt_account(engines, codex):
    codex.play(account=ACCOUNT)
    win = engines()
    win.header.settings.setChecked(True)
    section = win.provider_section
    started, release = threading.Event(), threading.Event()
    answers = []
    win.provider_flow.key_known.connect(lambda *answer: answers.append(answer))

    def broken(provider_id):
        started.set()
        release.wait()
        raise RuntimeError(KEY)

    win.provider_flow._store = SimpleNamespace(available=lambda: True, get_key=broken)
    section.radios["deepseek"].click()
    try:
        assert wait_for(started.is_set)
        win._switch_provider("gpt")
        assert wait_for(lambda: "Plan Plus" in section.chatgpt.status.text())
        bridge = win._bridge
        account = bridge.chatgpt_status.account
        status_text = section.chatgpt.status.text()
    finally:
        release.set()

    assert wait_for(lambda: any(answer[0] == "deepseek" for answer in answers))
    assert ("deepseek", None, secrets.NO_KEYCHAIN) in answers
    assert section.message.text() == "" and section.message.isHidden()
    assert win._key_state is True and win._key_problem == ""
    assert win._bridge is bridge and bridge.chatgpt_status.account == account
    assert section.chatgpt.isVisibleTo(section)
    assert section.chatgpt.status.text() == status_text


def test_chatgpt_browser_failure_cancels_and_allows_another_attempt(engines, codex, monkeypatch):
    codex.play(account=None)
    monkeypatch.setattr(window.QDesktopServices, "openUrl", lambda _: False)
    win = engines({"provider": "gpt"})
    win._ensure_bridge()
    assert wait_for(lambda: win._chatgpt_card is not None)
    win._chatgpt_card.buttons["login"].click()
    assert wait_for(lambda: win._chatgpt_card.status.text() == codex_auth.BROWSER)
    assert codex.received("account/login/cancel") == [{"loginId": "login-1"}]
    assert not win._chatgpt_card.buttons["login"].isHidden()


def test_leaving_chatgpt_discards_the_browser_request_already_queued_in_qt(engines, codex, monkeypatch):
    codex.play(account=None)
    opened = []
    monkeypatch.setattr(window.QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    win = engines({"provider": "gpt"})
    bridge = win._ensure_bridge()
    assert wait_for(lambda: win._chatgpt_card is not None)
    win._chatgpt_card.buttons["login"].click()
    generation = bridge.chatgpt_generation
    wait_until(lambda: bridge.is_chatgpt_login_current("login-1", generation))
    win._switch_provider("claude")
    wait_until(lambda: bridge.stopped and not codex.alive())
    settle()
    assert opened == []
    assert codex.received("account/login/cancel") == [{"loginId": "login-1"}]
    assert codex.received("account/logout") == []


def test_chatgpt_shows_each_submission_once_across_reply_blocks(engines, codex):
    # The fake sends turn/started before the scripted reply blocks.
    codex.play(
        ["notify", "item/started", {"item": {"type": "agentMessage", "id": "m1", "text": ""}}],
        ["notify", "item/agentMessage/delta", {"itemId": "m1", "delta": "Primera parte"}],
        ["notify", "item/started", {"item": {"type": "agentMessage", "id": "m2", "text": ""}}],
        ["notify", "item/agentMessage/delta", {"itemId": "m2", "delta": "Segunda parte"}],
        account=ACCOUNT,
    )
    win = engines({"provider": "gpt"})
    bridge = win._ensure_bridge()
    assert wait_for(lambda: bridge.chatgpt_status.signed_in)

    for count in (1, 2):
        win.composer.input.setPlainText("hola")
        win.composer.submit()
        assert wait_for(lambda count=count: len(codex.received("turn/start")) >= count and not win.composer.busy, 20)
        turns = codex.received("turn/start")
        assert [turn["input"][0]["text"] for turn in turns] == ["hola"] * count
        assert [msg.text for msg in win.chat._user_messages] == ["hola"] * count
        assert [reply.raw for reply in win.chat._replies()] == ["Primera parte", "Segunda parte"] * count


def test_expired_chatgpt_recovers_the_message_and_attachment(engines, codex):
    codex.play(["complete", "failed", {"message": "unauthorized", "codexErrorInfo": "unauthorized"}])
    win = engines({"provider": "gpt"})
    bridge = win._ensure_bridge()
    assert wait_for(lambda: bridge.chatgpt_status.signed_in)
    win.composer.input.setPlainText("Describe esta imagen")
    picture = QImage(16, 16, QImage.Format.Format_RGB32)
    picture.fill(0xFF000000)
    win.composer.add_image(picture)
    win.composer.submit()
    assert wait_for(lambda: win._chatgpt_card is not None and win._chatgpt_card.status.text() == codex_auth.EXPIRED)
    assert win.composer.input.toPlainText() == "Describe esta imagen" and len(win.composer.attachments) == 1
    assert bridge.session_id is None and len(codex.received("turn/start")) == 1
    win.composer.submit()
    assert win.composer.input.toPlainText() == "Describe esta imagen" and len(win.composer.attachments) == 1
    assert len(codex.received("turn/start")) == 1


def test_chatgpt_suspend_clears_usage_and_validates_the_owner_before_resuming(engines, codex):
    codex.play(accountLimits={"rateLimits": snapshot(primary=usage_window(300, 63, 1900000000))})
    win = engines({"provider": "gpt"})
    bridge = win._ensure_bridge()
    bar = win.usage.bars[FIVE_HOUR]
    assert wait_for(lambda: bar.value == 63)
    assert "se reinicia" in bar.toolTip()
    win.send("conversación anterior", [])
    assert wait_for(lambda: bridge.session_id is not None and not win.composer.busy)
    bridge.suspend()
    assert wait_for(lambda: bar.value is None and not codex.alive())
    assert "sin datos todavía" in bar.toolTip()

    other = ACCOUNT | {"account": {"type": "chatgpt", "email": "bea@example.test", "planType": "free"}, "userId": "bea"}
    codex.play(account=other, accountLimits={"rateLimits": {}})
    bridge.wake()
    assert wait_for(lambda: "bea@example.test" in strip_soft_breaks(win.provider_section.chatgpt.status.text()))
    assert bridge.session_id is None and not win.chat._user_messages
    win.send("otro chat", [])
    assert wait_for(lambda: len(codex.received("turn/start")) == 2)
    assert len(codex.received("thread/start")) == 2 and codex.received("thread/resume") == []


def test_switch_from_chatgpt_to_api_and_back_drops_queued_account_usage(engines, codex):
    win = engines({"provider": "gpt"})
    section = win.provider_section
    win.header.settings.setChecked(True)
    bridge = win._ensure_bridge()
    assert section.openai_access.currentData() == section.active == "gpt"
    assert wait_for(lambda: bridge.chatgpt_status.signed_in)

    def queue_old_account_signals(provider, _parent):
        if provider is providers.GPT_API:
            generation = bridge.chatgpt_generation
            bridge.chatgpt_limits.emit({FIVE_HOUR: Gauge(99, "límite anterior")}, generation)
            bridge.warning.emit("aviso de la cuenta anterior")
        return True

    win.provider_flow._confirm = queue_old_account_signals
    section.openai_access.setCurrentIndex(section.openai_access.findData("gpt-api"))
    assert section.selected() == "gpt-api" and section.active == "gpt"
    assert section.key_field.isVisibleTo(section) and not section.chatgpt.isVisibleTo(section)
    assert wait_for(lambda: section.use.isVisibleTo(section))
    section.use.click()
    assert wait_for(lambda: section.active == "gpt-api")
    assert section.selected() == engines.disk["provider"] == "gpt-api"
    assert win._bridge is bridge and win.usage.tokens.isVisibleTo(win.usage)
    assert not win.provider_section.chatgpt.isVisibleTo(win.provider_section)
    assert wait_for(lambda: bridge._client is not None and bridge._connection.done())
    turns = len(codex.received("turn/start"))
    assert wait_for(lambda: win._key_state is True)
    win.send("por API", [])
    assert wait_for(lambda: len(codex.received("turn/start")) > turns and not win.composer.busy)
    codex.play(account=None)
    section.openai_access.setCurrentIndex(section.openai_access.findData("gpt"))
    assert section.selected() == "gpt" and section.active == "gpt-api"
    assert not section.key_field.isVisibleTo(section) and not section.chatgpt.isVisibleTo(section)
    section.use.click()
    assert wait_for(lambda: section.active == "gpt")
    assert section.selected() == engines.disk["provider"] == "gpt"
    assert wait_for(lambda: "Inicia sesión en ChatGPT" in win.provider_section.chatgpt.status.text())
    assert win._bridge is bridge and win.usage.bars[FIVE_HOUR].value is None and win.usage.subscription
    assert codex.received("account/logout") == []
    assert "aviso de la cuenta anterior" not in notes(win)


def test_missing_codex_reports_the_error_even_when_detection_is_immediate(engines, monkeypatch):
    from claude_panel.system import codex_cli

    monkeypatch.setattr(codex_cli, "find_codex", lambda: None)
    win = engines({"provider": "gpt-api"})
    monkeypatch.setattr(win, "_notify", lambda *_: None)
    connect = win._connect_bridge

    def connect_after_any_early_result():
        # Force any work started by the constructor to finish before the window can hear it.
        win._bridge._connection.result(20)
        connect()

    monkeypatch.setattr(win, "_connect_bridge", connect_after_any_early_result)
    bridge = win._ensure_bridge()
    bridge._connection.result(20)
    assert wait_for(lambda: any("brew install --cask codex" in note for note in notes(win)))


@pytest.mark.parametrize("provider_id", ["deepseek", "gpt-api"])  # the same engine, and the other one
def test_after_switching_the_provider_there_is_exactly_one_welcome(engines, keychain, provider_id):
    """What leaves the chat is only deleted on the next turn of the event loop (these passes of the events do not run
    it): until then the old welcome must not be painted over the new one."""
    keychain.put("deepseek", KEY)
    win = engines()
    win._ensure_bridge()

    win._switch_provider(provider_id)
    settle()

    assert len([welcome for welcome in win.chat.findChildren(Welcome) if welcome.isVisibleTo(win.chat)]) == 1


def test_switching_from_claude_to_gpt_retires_one_bridge_and_makes_the_other(engines, codex):
    win = engines({"permission_mode": "auto", "companion": True})
    claude = win._ensure_bridge()
    claude.session_id = CHAT
    chat_providers.remember(CHAT, "claude")
    win.chat.add_note("algo del chat anterior")

    bridge = gpt(win)

    assert claude.retired and claude.reviews == [CHAT]  # what was said in it is read, by who held it
    assert bridge.provider is providers.GPT_API and bridge.session_id is None
    assert len(codex.alive()) == 1 and len(engines.made) == 2
    assert bridge.memory is win.memory and bridge.memory_enabled and bridge.permission_mode == "default"
    assert notes(win) == ["Proveedor: GPT (API key) · chat nuevo"]  # the old chat left the screen
    assert engines.disk["provider"] == "gpt-api" and win.provider_section.active == "gpt-api"
    assert not win.settings._account_section.isVisibleTo(win.settings)
    assert not win.usage.subscription and not repeating(win)


def test_what_the_old_bridge_says_after_the_switch_is_ignored(engines, monkeypatch):
    saved = []
    monkeypatch.setattr(window.last_session, "save", saved.append)
    win = engines()
    claude = win._ensure_bridge()
    gpt(win)
    before, seen = notes(win), win.chat._list.count()
    saved.clear()

    claude.text_delta.emit("texto del chat viejo")
    claude.finished.emit("error del chat viejo")
    claude.warning.emit("aviso viejo")
    claude.session_changed.emit(CHAT)
    claude.permission_requested.emit("1", "Ejecutar", "rm -rf")
    claude.rate_limits.emit({}, 1.0)
    settle()

    assert notes(win) == before and win.chat._list.count() == seen
    assert saved == [] and chat_providers.load() == {}


def test_what_the_old_bridge_had_queued_before_the_switch_is_dropped(engines, monkeypatch):
    """A signal of its thread that was waiting in the queue is delivered after `disconnect()` too."""
    saved = []
    monkeypatch.setattr(window.last_session, "save", saved.append)
    win = engines()
    claude = win._ensure_bridge()

    def answer():
        claude.text_delta.emit("texto del chat viejo")
        claude.session_changed.emit(CHAT)
        claude.finished.emit("error del chat viejo")

    thread = threading.Thread(target=answer)
    thread.start()
    thread.join()
    gpt(win)
    saved.clear()
    before = win.chat._list.count()
    settle()
    assert notes(win) == ["Proveedor: GPT (API key) · chat nuevo"] and win.chat._list.count() == before
    assert saved == [] and chat_providers.load() == {}


def test_what_was_learned_from_the_chat_that_was_left_is_still_told(engines):
    win = engines()
    claude = win._ensure_bridge()
    gpt(win)
    claude.learned_from_previous = True
    claude.memory_learned.emit("Es diseñador")
    assert wait_for(lambda: "Aprendí del chat anterior: Es diseñador" in notes(win))


def test_going_back_to_claude_stops_codex_and_its_thread(engines, codex):
    win = engines()
    win._ensure_bridge()
    bridge = gpt(win)
    bridge.send("hola", [])
    assert wait_for(lambda: codex.received("turn/start"))

    win._switch_provider("claude")

    claude = win._bridge
    assert isinstance(claude, MemoryBridge) and claude.born_with == {"provider": "claude"}
    assert claude.session_id is None
    wait_until(lambda: bridge.stopped and not codex.alive())
    assert win.settings._account_section.isVisibleTo(win.settings) and win.usage.subscription
    assert notes(win)[-1] == "Proveedor: Claude · chat nuevo"


def test_switching_back_before_codex_has_connected_leaves_no_process(engines, codex):
    win = engines()
    win._ensure_bridge()
    win._switch_provider("gpt-api")
    bridge = win._bridge
    win._switch_provider("claude")  # without waiting for Codex
    wait_until(lambda: bridge.stopped and not codex.alive())


def test_from_gpt_a_third_party_gets_a_claude_bridge_of_its_own(engines, keychain):
    keychain.put("deepseek", KEY)
    win = engines({"provider": "gpt-api"})
    first = win._ensure_bridge()
    assert isinstance(first, CodexBridge)
    win._switch_provider("deepseek")
    assert win._bridge.born_with == {"provider": "deepseek"}
    wait_until(lambda: first.stopped)


# ------------------------------------------------------------ what GPT cannot do yet
def test_with_gpt_the_eye_is_off_and_images_can_still_be_attached(engines):
    win = engines({"provider": "gpt-api", "companion": True})
    bridge = win._ensure_bridge()
    assert not win.header.companion.isEnabled() and bridge.companion is False
    assert "todavía no puede mirar tu pantalla" in win.header.companion.toolTip()
    assert win.composer._upload.isEnabled() and win.composer._capture.isEnabled()
    win._set_companion(True)
    assert bridge.companion is False
    hint = strip_soft_breaks(win.chat._welcome.hint.text())
    assert "captura" in hint and "ojo" not in hint
    assert "todavía no puede mirar la pantalla ni escribir" in win.settings._screen_off.text()
    assert not win.settings._screen_off.isHidden()


def test_back_in_claude_the_eye_and_its_hint_return(engines):
    win = engines({"provider": "gpt-api", "companion": True})
    win._ensure_bridge()
    win._switch_provider("claude")
    assert win.header.companion.isEnabled() and win._bridge.companion is True
    assert "ojo" in strip_soft_breaks(win.chat._welcome.hint.text())
    assert win.settings._screen_off.isHidden()


def test_ajustes_does_not_offer_gpt_the_connectors_and_says_its_chats_are_reviewed(engines):
    win = engines({"provider": "gpt-api"})
    win._ensure_bridge()
    assert "todavía no se usan conectores" in win.settings._mcp_note.text()
    win.settings.show_mcp(None)  # what CodexBridge answers
    assert win.settings._mcp.text() == "No hay conectores."
    intro = win.memory_section._intro.text()
    assert "Al terminar un chat, GPT (API key) lee" in intro and "todavía no se revisan" not in intro
    win._switch_provider("claude")
    win.settings.show_mcp(None)
    assert "No pude consultar" in win.settings._mcp.text()
    assert "Al terminar un chat, Claude lee" in win.memory_section._intro.text()


@pytest.mark.parametrize("provider", providers.CODEX_PROVIDERS, ids=[p.id for p in providers.CODEX_PROVIDERS])
def test_the_dialog_of_gpt_says_the_data_goes_to_openai(qapp, provider):
    dialog = limitations_dialog.LimitationsDialog(provider)
    labels = [label.text() for label in dialog.findChildren(QLabel)]
    privacy = limitations_dialog.privacy_text(provider)
    assert privacy in labels and "<b>OpenAI</b>" in privacy and provider.name not in privacy
    (items,) = [text for text in labels if "<li>" in text]
    assert items.startswith("<ul ") and "no</b> tendrás" not in items
    assert all(f"<li>{line}</li>" in items for line in dialog.limits)


# ------------------------------------------------------------ memory: the chats of GPT are reviewed too
def test_a_chat_of_gpt_is_reviewed_by_its_bridge_after_the_idle_time(engines):
    win = engines({"provider": "gpt-api"})
    bridge = win._ensure_bridge()
    asked = []
    bridge.review_memory = lambda chat_id, provider=None: asked.append((chat_id, provider))
    chat_providers.remember(CHAT, "gpt-api")
    bridge.session_id = CHAT
    win.memory.add_pending(CHAT)
    win._on_memory_idle()
    assert asked == [(CHAT, providers.GPT_API)] and win.memory.pending == [CHAT]  # until it is really read


def test_pending_chats_of_gpt_by_api_and_the_others_are_reviewed(engines):
    win = engines()
    claude = win._ensure_bridge()
    chat_providers.remember(CHAT, "claude")
    chat_providers.remember("22222222-bbbb", "gpt-api")
    win.memory.add_pending(CHAT)
    win.memory.add_pending("22222222-bbbb")
    win._review_pending()
    assert claude.reviews == [CHAT, "22222222-bbbb"] and claude.review_providers == ["claude", "gpt-api"]
    assert win.memory.pending == [CHAT, "22222222-bbbb"]


def test_leaving_a_chat_of_gpt_asks_its_own_bridge_to_read_it(engines, codex):
    win = engines({"provider": "gpt-api"})
    bridge = win._ensure_bridge()
    asked = []
    bridge.review_memory = lambda chat_id, provider=None: asked.append((chat_id, provider))
    chat_providers.remember(CHAT, "gpt-api")
    bridge.session_id = CHAT
    win._switch_provider("claude")
    assert asked == [(CHAT, providers.GPT_API)] and win._bridge.reviews == []


@pytest.mark.parametrize(("provider_id", "pending"), [("gpt-api", [CHAT]), ("gpt", [])])
def test_closing_the_app_on_a_chat_of_gpt_leaves_pending_only_the_one_by_api(engines, codex, provider_id, pending):
    win = engines({"provider": provider_id})
    bridge = win._ensure_bridge()
    chat_providers.remember(CHAT, provider_id)
    bridge.session_id = CHAT
    win.shutdown()
    assert win.memory.pending == pending


# ------------------------------------------------------------ the chats of GPT
def test_a_message_to_gpt_is_answered_and_its_chat_noted_with_its_provider(engines, codex):
    codex.play(["notify", "item/agentMessage/delta", {"itemId": "m", "delta": "hola desde GPT"}])
    win = engines({"provider": "gpt-api"})
    bridge = win._ensure_bridge()
    bridge._connection.result(20)
    key_known(win)
    win.send("hola", [])
    assert wait_for(lambda: not win.composer.busy and codex.received("turn/start"), 20)
    bridge._set_session(CHAT)  # the fake's ids are not UUIDs, as Codex's are: the window ignores them
    assert wait_for(lambda: chat_providers.load() == {CHAT: "gpt-api"})


def test_the_last_chat_of_gpt_is_taken_up_again(engines, codex, monkeypatch):
    chat_providers.remember(CHAT, "gpt-api")
    monkeypatch.setattr(window.last_session, "load", lambda: CHAT)
    saved = []
    monkeypatch.setattr(window.last_session, "save", saved.append)
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", RESTORE_LAST_CHAT)
    win = engines({"provider": "gpt-api"})

    win._restore_last_chat()

    bridge = win._bridge
    assert bridge.session_id == CHAT and None not in saved
    assert any("Sigues en tu último chat" in note for note in notes(win))
    bridge._connection.result(20)
    key_known(win)
    win.send("¿seguimos?", [])
    assert wait_for(lambda: codex.received("thread/resume"))
    assert codex.received("thread/resume")[0]["threadId"] == CHAT and not codex.received("thread/start")
    assert wait_for(lambda: not win.composer.busy)


def test_the_history_of_claude_is_not_resumed_in_gpt(engines, monkeypatch):
    win = engines({"provider": "gpt-api"})
    recent = datetime.fromtimestamp(chat_providers.since() + 86400)
    monkeypatch.setattr(window.history, "list_entries", lambda *_: [SessionEntry(CHAT, "chat", recent)])
    bridge = win._ensure_bridge()
    win.toggle_history(True)
    win.open_session(CHAT)  # no record: the list is of Claude's transcripts, GPT cannot take it up
    assert bridge.session_id is None
    assert any("no puedo retomarla con GPT (API key)" in note for note in notes(win))


def test_the_tokens_of_a_gpt_chat_are_shown_and_those_of_the_old_chat_are_not(engines):
    win = engines()
    claude = win._ensure_bridge()
    bridge = gpt(win)
    bridge.token_usage.emit(Tokens(10, 5, 0, 0), bridge.usage_generation)
    claude.token_usage.emit(Tokens(999, 999, 0, 0), claude.usage_generation)
    assert wait_for(lambda: win.usage.tokens.tokens == Tokens(10, 5, 0, 0))
    settle()
    assert win.usage.tokens.tokens == Tokens(10, 5, 0, 0)
