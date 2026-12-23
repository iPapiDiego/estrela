"""The window on GNOME, Hyprland and the rest: it hides and comes back without KWin, and says what it cannot do."""

import os
import subprocess
import sys

import pytest
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication, QLabel

import test_menu_bar
from claude_panel import config
from claude_panel.core.account import AccountStatus
from claude_panel.core.text import soft_breaks
from claude_panel.system import kwin_watch
from claude_panel.ui import window
from conftest import program, settle, wait_for
from linux_app_fakes import NOT_KDE, FakeBackend, FakeBus, install_backend, use_desktop

make_window = test_menu_bar.make_window  # the fixture of the window, with everything outside it faked


@pytest.fixture
def no_kwin(monkeypatch):
    asked = []
    monkeypatch.setattr(kwin_watch, "run_once", lambda source: asked.append(source) or False)
    monkeypatch.setattr(kwin_watch, "start", lambda *_: asked.append("start") or False)
    return asked


@pytest.fixture(params=NOT_KDE)
def desk(request, make_window, monkeypatch, tmp_path, no_kwin):
    """A Linux window in front, on a desktop that is not KDE (with nothing there to help it)."""
    FakeBus(monkeypatch, extension=False)
    use_desktop(monkeypatch, request.param, tmp_path)
    main = make_window("linux")
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: main.isVisible())
    yield main
    assert no_kwin == []


def put_away(main):
    assert not main.isVisible() and not main.isMinimized()  # hidden: minimizing does nothing on Hyprland


def command(main, name):
    main.window_dbus.Command(name)  # scripts/toggle.sh, which is what Super+C runs


@pytest.mark.parametrize("how", ["dismiss", "button", "icon", "shortcut"])
def test_every_way_of_hiding_it(desk, how):
    if how == "dismiss":
        desk.dismiss()
    elif how == "button":
        desk.header.close_button.click()
    elif how == "icon":
        desk.tray.toggle_requested.emit()
    else:
        command(desk, "toggle")
    put_away(desk)


@pytest.mark.parametrize("how", ["icon", "open", "shortcut", "notification", "settings"])
def test_every_way_of_bringing_it_back(desk, how):
    desk.dismiss()
    put_away(desk)
    if how == "icon":
        desk.tray.toggle_requested.emit()
    elif how == "open":
        desk.tray.open_requested.emit()
    elif how == "shortcut":
        command(desk, "toggle")
    elif how == "notification":
        desk.tray.message_clicked.emit()
    else:
        command(desk, "settings")
    assert desk.isVisible() and not desk.isMinimized()


def test_super_c_twice_in_a_row(desk):
    for _ in range(3):
        command(desk, "toggle")
        put_away(desk)
        command(desk, "toggle")
        assert desk.isVisible()


def test_behind_another_window_it_comes_forward_instead_of_hiding(desk, monkeypatch):
    monkeypatch.setattr(desk, "isActiveWindow", lambda: False)
    command(desk, "toggle")
    assert desk.isVisible()


def test_an_unknown_command_does_nothing(desk):
    command(desk, "toggle; rm -rf ~")
    command(desk, "TOGGLE")
    assert desk.isVisible()


def test_hidden_it_still_notifies_and_the_click_opens_it_through_toggle(desk, monkeypatch):
    posted = []
    monkeypatch.setattr(window, "notify", lambda *args, **kwargs: posted.append((args, kwargs)))
    desk.dismiss()
    desk._notify("Estrela terminó", "listo")
    [(args, kwargs)] = posted
    assert args[0] == "Estrela terminó" and kwargs["on_open"] == config.TOGGLE_SCRIPT


def test_a_zone_capture_is_taken_with_the_panel_gone(desk, monkeypatch):
    seen = []
    monkeypatch.setattr(desk.capture, "start", lambda: seen.append(desk.isVisible()))
    desk.start_capture()
    assert wait_for(lambda: seen)
    assert seen == [False]
    image = QImage(4, 4, QImage.Format_RGB32)
    image.fill(0)
    desk._capture_done(image)
    assert desk.isVisible() and desk.composer.has_draft()


def test_a_cancelled_zone_capture_brings_the_panel_back(desk, monkeypatch):
    monkeypatch.setattr(desk.capture, "start", lambda: None)
    desk.start_capture()
    desk._capture_done(QImage())
    assert desk.isVisible() and not desk.composer.has_draft()


def test_a_capture_by_the_assistant_is_answered_only_once_the_panel_is_gone(desk):
    seen = []
    desk.capture_cover.hidden.connect(lambda away: seen.append((away, desk.isVisible())))
    desk.capture_cover.handle(True, None)
    assert wait_for(lambda: seen)
    assert seen == [(True, False)]
    desk.capture_cover.handle(False, None)
    assert desk.isVisible()
    assert not desk.testAttribute(Qt.WA_ShowWithoutActivating)


# ------------------------------------------------------------ closed by the desktop (G2): Alt+F4, killactive
def noting_the_end(main, make_window, monkeypatch) -> list:
    """What happens from here: «shutdown» and «quit», in order."""
    ends = make_window.calls
    ends.clear()
    shutdown = main.shutdown
    monkeypatch.setattr(main, "shutdown", lambda: (ends.append("shutdown"), shutdown()))
    return ends


def test_a_close_by_the_desktop_ends_the_app(desk, make_window, monkeypatch):
    """With the chat already shut down, an app left alive by its tray icon would answer nothing."""
    ends = noting_the_end(desk, make_window, monkeypatch)
    desk.close()
    settle()
    assert "quit" in ends and ends.index("shutdown") < ends.index("quit"), ends


@pytest.mark.parametrize("how", ["dismiss", "button", "shortcut"])
def test_our_own_ways_of_hiding_do_not_end_it(desk, make_window, monkeypatch, how):
    ends = noting_the_end(desk, make_window, monkeypatch)
    if how == "dismiss":
        desk.dismiss()
    elif how == "button":
        desk.header.close_button.click()
    else:
        command(desk, "toggle")
    assert "quit" not in ends and "shutdown" not in ends, ends


@pytest.mark.parametrize("platform", ["linux", "macos"])  # KDE (the desktop of the tests) and macOS: as today
def test_closing_on_kde_and_macos_asks_nothing_new(make_window, monkeypatch, no_kwin, platform):
    main = make_window(platform)
    main.show()
    make_window.calls.clear()
    main.close()
    settle()
    assert "quit" not in make_window.calls


# ------------------------------------------------------------ asked for without the focus (G9)
class Seen(QObject):
    """The shows and hides a window goes through."""

    def __init__(self, widget):
        super().__init__()
        self.events: list[str] = []
        widget.installEventFilter(self)

    def eventFilter(self, _object, event):  # noqa: N802
        if event.type() in (QEvent.Hide, QEvent.Show) and not event.spontaneous():
            self.events.append("hide" if event.type() == QEvent.Hide else "show")
        return False


@pytest.mark.parametrize("desktop", ["other", "gnome"])  # «other» on Wayland, and GNOME without the extension
@pytest.mark.parametrize("how", ["shortcut", "open", "icon"])
def test_behind_another_window_wayland_gets_it_as_a_new_one(make_window, monkeypatch, tmp_path, no_kwin, desktop, how):
    FakeBus(monkeypatch, extension=False)
    use_desktop(monkeypatch, desktop, tmp_path)
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "wayland"))
    main = make_window("linux")
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: False)
    seen = Seen(main)
    if how == "shortcut":
        command(main, "toggle")
    elif how == "open":
        main.tray.open_requested.emit()
    else:
        main.tray.toggle_requested.emit()
    assert seen.events == ["hide", "show"] and main.isVisible()  # a new window: the desktop brings it forward


@pytest.mark.parametrize("desktop", ["other", "gnome"])
def test_with_the_focus_it_is_only_hidden_and_on_x11_never_made_anew(
    make_window, monkeypatch, tmp_path, no_kwin, desktop
):
    FakeBus(monkeypatch, extension=False)
    use_desktop(monkeypatch, desktop, tmp_path)
    platform = ["wayland"]
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: platform[0]))
    main = make_window("linux")
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: main.isVisible())
    seen = Seen(main)
    command(main, "toggle")
    assert seen.events == ["hide"]  # in front: hidden, not shown again
    platform[0] = "xcb"
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: False)
    seen.events.clear()
    command(main, "toggle")
    assert "hide" not in seen.events and main.isVisible()  # X11 can raise it as it is


@pytest.mark.parametrize("desktop", ["GNOME", "Hyprland"])
def test_a_desktop_that_can_raise_it_is_not_given_a_new_window(make_window, monkeypatch, tmp_path, no_kwin, desktop):
    """With the extension (and on Hyprland) the backend focuses it: hiding it would lose its place."""
    FakeBus(monkeypatch, extension=True)
    use_desktop(monkeypatch, desktop.lower(), tmp_path)
    monkeypatch.setattr(QGuiApplication, "platformName", staticmethod(lambda: "wayland"))
    main = make_window("linux")
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: False)
    seen = Seen(main)
    command(main, "toggle")
    assert "hide" not in seen.events and main.isVisible()


# ------------------------------------------------------------ what the window asks its backend
@pytest.fixture
def noted(make_window, monkeypatch, no_kwin):
    """`make(prefs=, **backend)`: a window whose backend only takes notes."""

    def make(prefs=None, **options):
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
        backend = install_backend(monkeypatch, FakeBackend(**options))
        main = make_window("linux", prefs=prefs)
        monkeypatch.setattr(main, "isActiveWindow", lambda: main.isVisible())
        return main, backend

    yield make
    assert no_kwin == []


def test_showing_places_it_where_it_was_left(noted):
    main, backend = noted(prefs={"window_pos": [40, 50]})
    main.show_window()
    assert main.isVisible() and "show_own" in backend.names()
    assert backend.args("place_own")[-1] == ((40, 50),)


@pytest.mark.parametrize("bad", ["x", [1], None, ["a", "b"]])
def test_a_useless_saved_position_is_not_passed_on(noted, bad):
    main, backend = noted(prefs={"window_pos": bad})
    main.show_window()
    assert backend.args("place_own")[-1] == (None,)


def test_where_it_was_is_kept_when_hiding(noted, make_window):
    main, backend = noted(position=(123, 45))
    main.show_window()
    main.dismiss()
    assert "hide_own" in backend.names()
    assert make_window.saved.get("window_pos") == [123, 45]


def test_an_unknown_position_does_not_forget_the_saved_one(noted, make_window):
    main, backend = noted(prefs={"window_pos": [40, 50]}, position=None)
    main.show_window()
    main.dismiss()
    main.shutdown()
    assert "window_pos" not in make_window.saved


def test_where_it_is_is_kept_when_quitting(noted, make_window):
    main, _backend = noted(position=(7, 8))
    main.show_window()
    main.shutdown()
    assert make_window.saved.get("window_pos") == [7, 8]


def test_a_backend_that_can_cover_it_leaves_it_there(noted):
    main, backend = noted(covers=True)
    main.show_window()
    answers = []
    main.capture_cover.hidden.connect(answers.append)
    main.capture_cover.handle(True, None)
    assert wait_for(lambda: answers == [True])
    assert main.isVisible() and "hide_own" not in backend.names()
    main.capture_cover.handle(False, None)
    assert backend.names().count("uncover_own") == 1 and main.isVisible()


def test_a_backend_that_cannot_cover_it_hides_it(noted):
    main, backend = noted(covers=False)
    main.show_window()
    seen = []
    main.capture_cover.hidden.connect(lambda _away: seen.append(main.isVisible()))
    main.capture_cover.handle(True, None)
    assert wait_for(lambda: seen)
    assert seen == [False]
    main.capture_cover.handle(False, None)
    assert main.isVisible()


def test_on_macos_no_backend_is_asked(make_window, monkeypatch):
    from claude_panel.system import window_backend

    monkeypatch.setattr(window_backend, "backend", lambda env=None: pytest.fail("a Linux backend on macOS"))
    main = make_window("macos")
    main.show_window()
    main.dismiss()


# ------------------------------------------------------------ saying what it cannot do
def said(widget) -> str:
    return " ".join(label.text() for label in widget.findChildren(QLabel)).replace("\u200b", "").lower()


@pytest.mark.parametrize("desktop", NOT_KDE)
def test_settings_say_what_this_desktop_cannot_do(make_window, monkeypatch, tmp_path, no_kwin, desktop):
    FakeBus(monkeypatch, extension=False)
    use_desktop(monkeypatch, desktop, tmp_path)
    missing = ("no puedo traer otras apps al frente", "no puedo dejar la ventana encima")
    install_backend(monkeypatch, FakeBackend(desktop, missing=missing))
    main = make_window("linux")
    main.header.settings.setChecked(True)
    for text in missing:
        assert soft_breaks(text).replace("\u200b", "").lower() in said(main.settings)


def test_the_real_backend_of_a_bare_desktop_is_told_in_settings(make_window, monkeypatch, tmp_path, no_kwin):
    backend = use_desktop(monkeypatch, "other", tmp_path)
    main = make_window("linux")
    main.header.settings.setChecked(True)
    assert backend.missing
    for text in backend.missing:
        assert text.lower().rstrip(".") in said(main.settings)


def test_x11_keeps_the_window_above_without_kwin(make_window, monkeypatch, tmp_path, no_kwin):
    use_desktop(monkeypatch, "other", tmp_path)
    for cls in (QGuiApplication, QApplication):
        monkeypatch.setattr(cls, "platformName", staticmethod(lambda: "xcb"))
    main = make_window("linux", prefs={"window_pos": [60, 70]})
    main.show_window()
    assert main.windowFlags() & Qt.WindowStaysOnTopHint and (main.x(), main.y()) == (60, 70)


# ------------------------------------------------------------ signing in without a terminal
def test_without_a_terminal_the_chat_says_what_to_type(make_window, monkeypatch, tmp_path, no_kwin):
    use_desktop(monkeypatch, "gnome", tmp_path)
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    main = make_window("linux")
    main.show_window()

    def check(auth):  # as the real one: the status comes back later, still signed out
        window.QTimer.singleShot(0, lambda: auth.status_ready.emit(AccountStatus(False)))

    monkeypatch.setattr(window.ClaudeAuth, "check", check)
    main._on_account(AccountStatus(False))
    card = main._login_card
    card.button.click()
    settle(0.3)
    assert "auth login" in said(main.chat)
    assert card.button.isEnabled()


# ------------------------------------------------------------ app.main
def start_app_that_notes(monkeypatch, argv, tray=True):
    from claude_panel import app

    calls = []

    class Signal:
        def connect(self, slot):
            pass

    class FakeApp:
        aboutToQuit = Signal()

        def __init__(self, argv):
            pass

        def __getattr__(self, name):
            return lambda *args: 0

    class FakeWindow:
        window_dbus = object()

        def __init__(self):
            self.tray = object() if tray else None

        def shutdown(self):
            pass

        def __getattr__(self, name):
            def call(*args):
                calls.append(name)

            return call

    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(app, "QApplication", FakeApp)
    monkeypatch.setattr(window, "MainWindow", FakeWindow)
    monkeypatch.setattr(app, "write_file_assets", lambda _: {"chevron": None})
    monkeypatch.setattr(app.style, "install", lambda *_: None)
    monkeypatch.setattr(app.fonts, "load", lambda: None)
    monkeypatch.setattr(app.fonts, "ui", lambda: None)
    monkeypatch.setattr(app.claude_home, "prepare", lambda: None)
    with pytest.raises(SystemExit):
        app.main()
    return calls


@pytest.mark.parametrize("desktop", NOT_KDE)
def test_a_hidden_start_does_not_show_the_window(monkeypatch, no_kwin, desktop):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    backend = install_backend(monkeypatch, FakeBackend(desktop))
    calls = start_app_that_notes(monkeypatch, ["claude-panel", "--hidden"])
    assert not {"show", "showNormal", "showMinimized", "show_window"} & set(calls)
    assert "start" in backend.names() and no_kwin == []


# Run in a process of its own: whether the app stays alive is only seen with its real event loop.
APP = """
import sys
from claude_panel import config
config.PLATFORM = "linux"
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
from claude_panel.ui import window
from claude_panel.system import window_backend

TRAY = sys.argv[1] == "tray"
COMPOSITOR = sys.argv[2:] == ["compositor"]  # read now: sys.argv is replaced before app.main()
window.Tray.available = staticmethod(lambda: TRAY)
window.ClaudeAuth.check = lambda self: None
window.MainWindow._restore_last_chat = lambda self: None
window.MainWindow._ensure_bridge = lambda self: None
real = window_backend.backend()
asked = []
for name in ("start", "place_own"):
    def noted(*args, name=name, call=getattr(real, name)):
        asked.append((name, args[1:] if name == "place_own" else ()))
        return call(*args)
    setattr(real, name, noted)

def main_window():
    return next(w for w in QApplication.topLevelWidgets() if isinstance(w, window.MainWindow))

def close_it():
    main = main_window()
    print("opened", main.isVisible(), flush=True)
    print("asked", [name for name, _ in asked], [args for name, args in asked if name == "place_own"][-1:], flush=True)
    QTimer.singleShot(400, alive)
    if COMPOSITOR:
        main.windowHandle().close()  # Alt+F4, killactive: the window manager, not our ✕
        return
    main.header.close_button.click()
    dialog = QDialog()  # the last window on screen closing must not end an app that only hid
    dialog.show()
    dialog.close()

def alive():
    print("alive", main_window().isVisible(), flush=True)
    QApplication.exit(0)

class Probed(QApplication):
    def exec(self):
        QTimer.singleShot(100, close_it)
        return super().exec()

from claude_panel import app
app.QApplication = Probed
sys.argv = ["claude-panel"]
app.main()
"""


def run_app(tmp_path, desktop: str, tray: str, *how: str) -> str:
    folders = {name: tmp_path / name for name in ("state", "config", "cache", "runtime", "home")}
    for folder in folders.values():
        folder.mkdir(exist_ok=True)
    prefs = folders["config"] / "claude-panel" / "prefs.json"
    prefs.parent.mkdir(exist_ok=True)
    prefs.write_text('{"window_pos": [40, 50]}')
    env = {
        **os.environ,
        "HOME": str(folders["home"]),
        "XDG_STATE_HOME": str(folders["state"]),
        "XDG_CONFIG_HOME": str(folders["config"]),
        "XDG_CACHE_HOME": str(folders["cache"]),
        "XDG_RUNTIME_DIR": str(folders["runtime"]),
        "XDG_CURRENT_DESKTOP": desktop,
        "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/bus",  # never the bus of whoever runs the tests
        "QT_QPA_PLATFORM": "offscreen",
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
    }
    program(tmp_path / "notify-send", "exit 0")
    done = subprocess.run([sys.executable, "-c", APP, tray, *how], env=env, capture_output=True, text=True, timeout=90)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


@pytest.mark.parametrize("desktop", ["GNOME", "Hyprland", "X-Cinnamon"])
def test_with_a_tray_the_app_lives_on_with_the_window_hidden(tmp_path, desktop):
    out = run_app(tmp_path, desktop, "tray")
    assert "opened True" in out and "alive False" in out
    assert "'start'" in out and "[((40, 50),)]" in out  # watching, and placed where it was left


@pytest.mark.parametrize("desktop", ["GNOME", "Hyprland", "X-Cinnamon"])
def test_with_a_tray_a_close_by_the_desktop_leaves_no_process(tmp_path, desktop):
    out = run_app(tmp_path, desktop, "tray", "compositor")
    assert "opened True" in out and "alive" not in out


@pytest.mark.parametrize("desktop", ["GNOME", "Hyprland"])
def test_without_a_tray_closing_really_closes(tmp_path, desktop):
    out = run_app(tmp_path, desktop, "none")
    assert "opened True" in out and "alive" not in out  # no process left that nothing can reach
