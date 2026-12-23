"""Companion mode in the window: the eye, the note with what was sent, and Ajustes > Ver y actuar."""

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QLabel

from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import codex_bridge
from claude_panel.core.text import strip_soft_breaks
from claude_panel.theme import palette
from claude_panel.theme.palette import MUTED
from claude_panel.ui import window
from conftest import wait_for


class FakeBridge(QObject):
    """The signals and methods the window uses; no SDK, no CLI."""

    ready = Signal()
    turn_started = Signal()
    text_delta = Signal(str)
    activity = Signal(str)
    tool_used = Signal(str)
    permission_requested = Signal(str, str, str)
    finished = Signal(str)
    context_usage = Signal(object, int)
    token_usage = Signal(object, int)
    rate_limits = Signal(dict, float)
    chatgpt_status_changed = Signal(object, int)
    chatgpt_limits = Signal(object, int)
    chatgpt_browser = Signal(str, str, int)
    chatgpt_reset = Signal(int)
    chatgpt_rejected = Signal(int)
    warning = Signal(str)
    model_failed = Signal(str)
    mode_changed = Signal(str)
    mode_failed = Signal(str)
    mcp_status = Signal(object)
    session_changed = Signal(str)
    context_attached = Signal(str)
    capture_privacy = Signal(bool, object)
    memory_learned = Signal(str)
    models_changed = Signal(str, object)

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.hidden_answers = []
        self.companion = False
        self.auto_read_only = True
        self.suspended = False
        self.sent = []
        self.usage_generation = 0
        self.chatgpt_status = window.codex_auth.ChatGPTStatus()
        self.chatgpt_generation = 0

    def permission_current(self, _request_id):
        return True

    def send(self, text, images):
        self.sent.append(text)

    def new_session(self):
        self.usage_generation += 1

    def resume(self, session_id):
        self.usage_generation += 1

    def set_provider(self, provider, model, effort):
        self.usage_generation += 1

    def update_provider(self, provider):
        pass

    def panel_hidden(self, hidden):
        self.hidden_answers.append(hidden)

    def suspend(self):
        self.suspended = True

    def wake(self):
        self.suspended = False

    def close(self):
        pass

    stopped = False

    def retire(self):  # the window lets go of it when the next provider runs on the other engine
        self.stopped = True


@pytest.fixture
def make_window(qapp, monkeypatch):
    made, saved, opened = [], {}, []
    access = {"granted": False, "accessibility": False, "typing": False}

    class FakeDBus(QObject):
        position_changed = Signal(str)
        command_requested = Signal(str)

    monkeypatch.setattr(window, "WindowDBus", FakeDBus)
    monkeypatch.setattr(window.prefs, "save", lambda data: saved.update(data))
    monkeypatch.setattr(window.ClaudeAuth, "check", lambda _: None)  # no CLI
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", lambda _: None)
    monkeypatch.setattr(window.Tray, "available", staticmethod(lambda: False))
    monkeypatch.setattr(window.macos, "own_the_edges", lambda _: None)
    monkeypatch.setattr(window.active_window, "screen_access", lambda: access["granted"])
    monkeypatch.setattr(window.active_window, "request_screen_access", lambda: opened.append("ask") or False)
    monkeypatch.setattr(window.active_window, "open_screen_settings", lambda: opened.append("open"))
    monkeypatch.setattr(window.desktop_actions, "accessibility_access", lambda: access["accessibility"])
    monkeypatch.setattr(window.desktop_actions, "typing_ready", lambda: access["typing"])
    monkeypatch.setattr(window.desktop_actions, "request_accessibility", lambda: opened.append("ask-ax") or False)
    monkeypatch.setattr(window.desktop_actions, "open_accessibility_settings", lambda: opened.append("open-ax"))
    monkeypatch.setattr(window.desktop_actions, "reset_permissions", lambda: opened.append("reset") or True)
    monkeypatch.setattr(window.last_session, "save", lambda _: None)
    monkeypatch.setattr(bridge_mod, "ClaudeBridge", FakeBridge)
    monkeypatch.setattr(codex_bridge, "CodexBridge", FakeBridge)  # never the Codex of whoever runs the tests

    def make(prefs=None, platform="macos"):
        monkeypatch.setattr(config, "PLATFORM", platform)
        monkeypatch.setattr(config, "APP_BUNDLE", None)
        monkeypatch.setattr(window.prefs, "load", lambda: dict(prefs or {}))
        made.append(window.MainWindow())
        return made[-1]

    make.saved, make.opened, make.access = saved, opened, access
    yield make
    for main in made:
        main.hide()
        shiboken6.delete(main)


def labels(widget):
    return [strip_soft_breaks(label.text()) for label in widget.findChildren(QLabel)]


def context_notes(main):
    return [text for text in labels(main.chat) if text.startswith("👁")]


def icon_colors(button):
    image = button.icon().pixmap(18, 18).toImage()
    pixels = (image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height()))
    return {color.name() for color in pixels if color.alpha() == 255}


# ------------------------------------------------------------ the eye
def test_the_eye_is_off_by_default_and_sits_before_history(make_window):
    main = make_window()
    header = main.header
    assert header.companion.isCheckable() and not header.companion.isChecked()
    assert header.companion.toolTip() == "Modo acompañar: Estrela sabe qué app tienes delante y puede mirarla"
    layout = header.layout()
    assert layout.indexOf(header.companion) == layout.indexOf(header.history) - 1
    assert icon_colors(header.companion) == {MUTED}
    assert main.bridge.companion is False


def test_the_eye_takes_the_accent_while_on(make_window):
    main = make_window()
    main.header.companion.click()
    assert icon_colors(main.header.companion) == {palette.ACCENT}
    main.header.companion.click()
    assert icon_colors(main.header.companion) == {MUTED}


def test_the_eye_is_remembered_and_reaches_the_bridge(make_window):
    main = make_window()
    bridge = main.bridge
    main.header.companion.click()
    assert make_window.saved["companion"] is True and bridge.companion is True
    main.header.companion.click()
    assert make_window.saved["companion"] is False and bridge.companion is False


def test_a_remembered_eye_starts_on_and_the_bridge_gets_it_when_created(make_window):
    main = make_window(prefs={"companion": True})
    assert main.header.companion.isChecked() and icon_colors(main.header.companion) == {palette.ACCENT}
    assert main._bridge is None  # reading the preference starts no CLI
    assert main.bridge.companion is True


def test_the_eye_clicked_before_the_bridge_exists(make_window):
    main = make_window()
    main.header.companion.click()
    assert main._bridge is None
    assert main.bridge.companion is True


@pytest.mark.parametrize("junk", ["false", 1, [], None])
def test_only_a_true_preference_turns_it_on(make_window, junk):
    main = make_window(prefs={"companion": junk})  # it lets captures run without asking
    assert not main.header.companion.isChecked() and main.bridge.companion is False


def test_the_eye_stays_usable_while_claude_works(make_window):
    main = make_window()
    main.set_busy(True)
    assert not main.header.history.isEnabled() and main.header.companion.isEnabled()
    main.header.companion.click()
    assert main.bridge.companion is True


# ------------------------------------------------------------ what was sent
def test_the_context_shows_under_your_message(make_window):
    main = make_window(prefs={"companion": True})
    main.send("¿en qué estoy?", [])
    main.bridge.context_attached.emit("Visual Studio Code — main.py")
    assert context_notes(main) == ["👁 Visual Studio Code — main.py"]
    message = main.chat._user_messages[-1]
    assert message.bubble.text() == "¿en qué estoy?"  # only what you wrote
    note = message.context
    assert note.objectName() == "muted" and note.parentWidget() is message
    layout = message.layout()
    assert layout.indexOf(note) == 1  # right after the bubble, before the copy button


def test_window_titles_are_shown_as_plain_text(make_window):
    main = make_window()
    main.send("hola", [])
    main.bridge.context_attached.emit('Safari — <img src="x"> · URL: https://example.com/' + "a/" * 60)
    note = main.chat._user_messages[-1].context
    assert note.textFormat() == Qt.PlainText and note.wordWrap()
    assert '<img src="x">' in strip_soft_breaks(note.text())


def test_a_context_that_arrives_after_a_new_chat_is_dropped(make_window):
    main = make_window()
    main.send("hola", [])
    bridge = main.bridge
    main.new_chat()
    bridge.context_attached.emit("Finder — Descargas")
    assert context_notes(main) == []


# ------------------------------------------------------------ Ajustes > Ver la pantalla
def open_settings(main):
    main.header.settings.setChecked(True)


def test_settings_say_whether_macos_lets_it_see_the_screen(make_window):
    main = make_window()
    open_settings(main)
    assert "Ver y actuar" in labels(main.settings)
    assert main.settings.screen_status.text() == "falta permiso"
    make_window.access["granted"] = True
    main.header.settings.setChecked(False)
    open_settings(main)
    assert main.settings.screen_status.text() == "concedido"
    assert any("volver a pedir" in text for text in labels(main.settings))


def test_settings_refresh_the_permission_when_you_come_back(make_window, monkeypatch):
    main = make_window()
    open_settings(main)
    make_window.access["granted"] = True  # granted in System Settings meanwhile
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    main.changeEvent(QEvent(QEvent.ActivationChange))
    assert main.settings.screen_status.text() == "concedido"


def test_the_button_opens_the_system_settings(make_window):
    main = make_window()
    open_settings(main)
    assert main.settings.screen_button.text() == "Abrir Ajustes"
    assert make_window.opened == []  # looking at Ajustes asks macOS for nothing
    main.settings.screen_button.click()
    # asking first is what puts the app in the list of «Grabación de pantalla»
    assert make_window.opened == ["ask", "open"]


def test_linux_has_no_screen_permission(make_window, monkeypatch):
    main = make_window(platform="linux")
    monkeypatch.setattr(window.active_window, "screen_access", lambda: pytest.fail("asked macOS"))
    open_settings(main)
    assert "Grabación de pantalla:" not in labels(main.settings)  # nothing to grant to see the screen


# ------------------------------------------------------------ Ajustes > Ver y actuar: Accesibilidad (macOS)
def test_settings_say_whether_macos_lets_it_press_keys(make_window):
    main = make_window()
    open_settings(main)
    assert main.settings.accessibility_status.text() == "falta permiso"
    make_window.access["accessibility"] = True
    main.header.settings.setChecked(False)
    open_settings(main)
    assert main.settings.accessibility_status.text() == "concedido"


def test_the_accessibility_button_asks_first_and_then_opens_the_settings(make_window):
    main = make_window()
    open_settings(main)
    assert main.settings.accessibility_button.text() == "Abrir Ajustes"
    assert make_window.opened == []  # looking at Ajustes asks macOS for nothing
    main.settings.accessibility_button.click()
    assert make_window.opened == ["ask-ax", "open-ax"]


def test_resetting_the_permissions_needs_two_clicks_and_asks_for_both_again(make_window):
    main = make_window()
    open_settings(main)
    main.settings.reset_button.click()
    assert main.settings.reset_button.text() == "¿Seguro? Confirmar" and make_window.opened == []
    main.settings.reset_button.click()
    assert make_window.opened == ["reset", "ask", "ask-ax"]  # forgotten, then asked again
    assert main.settings.reset_button.text() == "Restablecer permisos"


# ------------------------------------------------------------ Ajustes > Ver y actuar: ydotool (Linux)
def test_linux_settings_say_whether_typing_in_other_apps_is_ready(make_window):
    main = make_window(platform="linux")
    open_settings(main)
    assert "Ver y actuar" in labels(main.settings) and "Escribir en otras apps:" in labels(main.settings)
    assert main.settings.typing_status.text() == "sin activar"
    assert main.settings.typing_button.text() == "Activar"
    make_window.access["typing"] = True
    main.header.settings.setChecked(False)
    open_settings(main)
    assert main.settings.typing_status.text() == "listo"


def test_the_activate_button_runs_the_pkexec_setup_once(make_window, monkeypatch):
    main = make_window(platform="linux")
    open_settings(main)
    started = []
    monkeypatch.setattr(window.desktop_actions, "start_activation", lambda done: started.append(done) or object())
    main.settings.typing_button.click()
    main.settings.typing_button.click()  # disabled while the password window is open
    assert len(started) == 1
    assert main.settings.typing_status.text() == "activando…" and not main.settings.typing_button.isEnabled()
    make_window.access["typing"] = True
    started[0](True, "")
    assert main.settings.typing_status.text() == "listo" and main.settings.typing_button.isEnabled()


def test_a_failed_setup_says_why(make_window, monkeypatch):
    main = make_window(platform="linux")
    open_settings(main)
    started = []
    monkeypatch.setattr(window.desktop_actions, "start_activation", lambda done: started.append(done) or object())
    main.settings.typing_button.click()
    started[0](False, "ydotoold no creó su socket")
    assert main.settings.typing_status.text() == "sin activar"
    assert "ydotoold no creó su socket" in labels(main.settings)
    assert main.settings.typing_button.isEnabled()


def test_macos_has_no_ydotool_row(make_window):
    main = make_window()
    open_settings(main)
    assert "Escribir en otras apps:" not in labels(main.settings)


# ------------------------------------------------------------ captures without the panel
def test_the_window_hides_for_a_capture_and_comes_back(make_window, monkeypatch):
    from claude_panel.ui import capture_cover

    monkeypatch.setattr(capture_cover, "HIDE_SETTLE_MS", 10)
    main = make_window()
    bridge = main.bridge
    main.show()
    bridge.capture_privacy.emit(True, None)  # queued, as from the asyncio thread
    assert wait_for(lambda: bridge.hidden_answers == [True])
    assert not main.isVisible()
    bridge.capture_privacy.emit(False, None)
    assert wait_for(main.isVisible)
