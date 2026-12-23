"""The window backends (system/window_backend.py): one per desktop, KDE as before, «other» without pretending."""

import hashlib
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from claude_panel.system import active_window, desktop_actions, kwin_watch
from claude_panel.system.active_window import WindowInfo
from linux_app_fakes import DESKTOPS, set_env

# What KWin receives today (sha256 of each script for pid 7): the KDE desktop must not change.
GOLDEN = {
    "watch": "9eaa23d1f953e48bf682886144c01dde167b5d2c3e38e9da33ecb85559828a82",
    "show": "f232a2de573f8a6bd3807f43a5acc831006a2ed086a8540e107872cf12757dfc",
    "fade": "8a2923f4756c0ace8a3e49ed2d81b140a0d537b9adca2192325ea2ca00297608",
    "back": "48908a627915d867c9395631e23747c9c5484a11beee08a28b7c3478dac8d4de",
    "unminimize": "5a8b104f6b067eb11c3603d798ad4183fcd548fc859aa63c9e7155b5f2c24373",
    "front": "dee8e9f41002b06c74b62984809d7c41ab44e9d5a810e01b8b80f95c0d58c72f",
}


def test_the_kde_scripts_are_byte_for_byte_those_of_before():
    scripts = {
        "watch": kwin_watch.script(),
        "show": kwin_watch.show_script(7),
        "fade": kwin_watch.opacity_script(7, 0),
        "back": kwin_watch.opacity_script(7, 1),
        "unminimize": kwin_watch.unminimize_script(7),
        "front": desktop_actions.kwin_front_script('Kate "x"'),
    }
    assert {name: hashlib.sha256(source.encode()).hexdigest() for name, source in scripts.items()} == GOLDEN


@pytest.fixture
def widget(qapp):
    made = QWidget()
    made.resize(300, 200)
    yield made
    made.hide()
    shiboken6.delete(made)


def backend_of(monkeypatch, desktop, tmp_path):
    from claude_panel.system import window_backend

    env = set_env(monkeypatch, desktop)
    env["XDG_RUNTIME_DIR"] = str(tmp_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return window_backend.backend(env)


@pytest.mark.parametrize("desktop", list(DESKTOPS))
def test_the_backend_of_each_desktop(monkeypatch, tmp_path, desktop):
    assert backend_of(monkeypatch, desktop, tmp_path).kind == desktop


def test_there_is_one_backend_for_the_app():
    from claude_panel.system import window_backend

    assert window_backend.backend() is window_backend.backend()


@pytest.fixture
def kde(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(kwin_watch, "run_once", lambda source: ran.append(source) or True)
    return SimpleNamespace(backend=backend_of(monkeypatch, "kde", tmp_path), ran=ran)


def test_kde_shows_and_hides_as_before(kde, widget, monkeypatch):
    minimized = []
    monkeypatch.setattr(widget, "showMinimized", lambda: minimized.append(True))
    kde.backend.show_own(widget)
    assert widget.isVisible() and kde.ran == [kwin_watch.show_script(os.getpid())]
    kde.backend.hide_own(widget)
    assert minimized and len(kde.ran) == 1  # KDE is minimized, not hidden
    assert kde.backend.missing == ()


def test_kde_covers_with_kwin_opacity(kde, widget):
    assert kde.backend.cover_own(widget) is True
    kde.backend.uncover_own(widget)
    assert kde.ran == [kwin_watch.opacity_script(os.getpid(), 0), kwin_watch.opacity_script(os.getpid(), 1)]


def test_kde_without_an_answer_from_kwin_says_it_did_not_cover(kde, widget, monkeypatch):
    monkeypatch.setattr(kwin_watch, "run_once", lambda source: False)
    assert kde.backend.cover_own(widget) is False
    assert kde.backend.activate_app("kate") is False


def test_kde_brings_an_app_forward_with_the_same_script(kde):
    hostile = 'x"; workspace.activeWindow = null; //\n'
    assert kde.backend.activate_app(hostile) is True
    assert kde.ran == [desktop_actions.kwin_front_script(hostile)]


def test_kde_leaves_the_position_to_the_kwin_script_of_toggle(kde, widget):
    kde.backend.place_own(widget, (5, 6))
    kde.backend.refresh_front()
    assert kde.backend.own_position() is None and kde.ran == []


def test_kde_watches_with_the_resident_script(kde, monkeypatch):
    started = []
    monkeypatch.setattr(kwin_watch, "start", lambda app, endpoint: started.append((app, endpoint)) or True)
    app, endpoint = object(), object()
    assert kde.backend.start(app, endpoint) is True and started == [(app, endpoint)]


# ------------------------------------------------------------ «other»: it does what it can and says what it cannot
@pytest.fixture
def other(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(kwin_watch, "run_once", lambda source: ran.append(source) or True)
    return SimpleNamespace(backend=backend_of(monkeypatch, "other", tmp_path), ran=ran)


def test_other_hides_and_shows_without_minimizing(other, widget):
    other.backend.show_own(widget)
    assert widget.isVisible() and not other.backend.is_own_hidden(widget)
    other.backend.hide_own(widget)
    assert not widget.isVisible() and not widget.isMinimized() and other.backend.is_own_hidden(widget)
    other.backend.show_own(widget)
    assert widget.isVisible()
    assert other.ran == []


def test_other_pretends_nothing(other, widget):
    widget.show()
    assert other.backend.activate_app("kate") is False
    assert other.backend.cover_own(widget) is False
    other.backend.uncover_own(widget)
    other.backend.refresh_front()
    assert other.backend.start(QApplication.instance(), SimpleNamespace(registered=True)) is False
    assert widget.isVisible() and other.ran == []
    assert other.backend.missing and all(isinstance(text, str) and text.strip() for text in other.backend.missing)


def fake_platform(monkeypatch, name: str) -> None:
    for cls in (QGuiApplication, QApplication):
        monkeypatch.setattr(cls, "platformName", staticmethod(lambda: name))


def test_other_on_x11_places_the_window_and_keeps_it_above(other, widget, monkeypatch):
    fake_platform(monkeypatch, "xcb")
    other.backend.show_own(widget)
    other.backend.place_own(widget, (100, 70))
    assert (widget.x(), widget.y()) == (100, 70)
    assert widget.windowFlags() & Qt.WindowStaysOnTopHint and widget.isVisible()
    other.backend.place_own(widget, None)  # nothing saved: docked at the top right
    area = widget.screen().availableGeometry()
    assert widget.x() + widget.width() > area.center().x() and widget.y() < area.center().y()


def test_other_on_wayland_does_not_try_to_place_it(other, widget, monkeypatch):
    fake_platform(monkeypatch, "wayland")
    other.backend.show_own(widget)
    before = widget.pos()
    other.backend.place_own(widget, (100, 70))
    assert widget.pos() == before and not widget.windowFlags() & Qt.WindowStaysOnTopHint


# ------------------------------------------------------------ the neutral entries of the active window
@pytest.fixture
def no_front():
    active_window.update_from_kwin("null")
    active_window.update_panel_from_kwin("null")
    yield
    active_window.update_from_kwin("null")
    active_window.update_panel_from_kwin("null")


def test_set_front_keeps_the_window_of_the_user(no_front, monkeypatch):
    from claude_panel import config

    monkeypatch.setattr(config, "PLATFORM", "linux")
    active_window.set_front(WindowInfo("kate", "notas", 4000, geometry=(1, 2, 3, 4)))
    active_window.set_front(WindowInfo("claude-panel", "Estrela", 4001))  # ours, by app
    active_window.set_front(WindowInfo("otra", "Estrela", os.getpid()))  # ours, by pid
    assert active_window.frontmost_window().title == "notas"
    active_window.set_front(None)
    assert active_window.frontmost_window() is None


def test_set_panel_says_where_the_panel_is(no_front):
    active_window.set_panel((1, 2, 3, 4))
    assert active_window.panel_geometry() == (1, 2, 3, 4)
    active_window.set_panel(None)
    assert active_window.panel_geometry() is None


# ------------------------------------------------------------ only the backend of the desktop is loaded
NEW_MODULES = [f"claude_panel.system.{name}" for name in ("backend_kde", "backend_gnome", "backend_hyprland", "portal")]


def loaded_in_a_new_process(code: str, env: dict) -> list[str]:
    script = f"import sys\n{code}\nprint([n for n in {NEW_MODULES!r} if n in sys.modules])"
    done = subprocess.run(
        [sys.executable, "-c", script], env={**os.environ, **env}, capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return eval(done.stdout.strip().splitlines()[-1])  # noqa: S307 - our own print


def test_macos_loads_nothing_new_of_linux():
    code = (
        "from claude_panel import config; config.PLATFORM = 'macos'\n"
        "from claude_panel.system import capture, desktop_actions, window_backend\n"
        "from claude_panel.ui import capture_cover, window\n"
        "from claude_panel import app\n"
        "from PySide6.QtWidgets import QApplication, QWidget\n"
        "q = QApplication([]); w = QWidget(); w.show()\n"
        "cover = capture_cover.CaptureCover(w); cover.handle(True, None); cover.handle(False, None)"
    )
    assert loaded_in_a_new_process(code, {"XDG_CURRENT_DESKTOP": "GNOME"}) == []


def test_each_desktop_loads_only_its_backend():
    code = "from claude_panel.system import window_backend\nwindow_backend.backend()"
    assert loaded_in_a_new_process(code, {"XDG_CURRENT_DESKTOP": "KDE"}) in ([], [NEW_MODULES[0]])
    assert loaded_in_a_new_process(code, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}) == []
