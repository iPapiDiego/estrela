"""GNOME, the side of the app (system/backend_gnome.py): what it asks the extension, on a fake session bus."""

import threading
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QWidget

from claude_panel.system import kwin_watch
from conftest import settle
from linux_app_fakes import FakeBus, set_env

SHELL, PATH = "org.gnome.Shell", "/io/github/claudepanel/Shell"
HOSTILE = 'x"); global.reexec_self(); // <node>&\n'


@pytest.fixture
def gnome(qapp, monkeypatch, tmp_path):
    """`start(extension=)`: the real backend of GNOME with that bus behind it."""
    from claude_panel.system import window_backend

    monkeypatch.setattr(kwin_watch, "run_once", lambda source: pytest.fail("asked KWin on GNOME"))
    made = []

    def start(**bus_options):
        bus = FakeBus(monkeypatch, **bus_options)
        env = set_env(monkeypatch, "gnome")
        backend = window_backend.backend(env)
        made.append(backend)
        backend.start(QCoreApplication.instance(), SimpleNamespace(registered=True))
        settle(0.1)
        return SimpleNamespace(backend=backend, bus=bus)

    yield start
    for backend in made:
        backend.stop()


@pytest.fixture
def widget(qapp):
    made = QWidget()
    made.resize(300, 200)
    yield made
    made.hide()
    shiboken6.delete(made)


def test_it_only_talks_to_the_extension_inside_the_shell(gnome, widget):
    made = gnome()
    made.backend.show_own(widget)
    made.backend.place_own(widget, (10, 20))
    made.backend.cover_own(widget)
    made.backend.uncover_own(widget)
    settle(0.1)
    assert made.bus.calls and {(c["service"], c["path"]) for c in made.bus.calls} == {(SHELL, PATH)}
    assert set(made.bus.members()) <= {"Version", "ShowOwn", "HideOwn", "CoverOwn", "PlaceOwn", "Activate"}


def test_placing_and_covering_it(gnome, widget):
    made = gnome()
    assert made.backend.missing == ()
    made.backend.show_own(widget)
    made.backend.place_own(widget, (10, 20))
    made.backend.place_own(widget, None)
    assert made.backend.cover_own(widget) is True
    made.backend.uncover_own(widget)
    settle(0.1)
    assert widget.isVisible() and made.bus.of("ShowOwn")
    saved, unsaved = [call["args"] for call in made.bus.of("PlaceOwn")]
    assert saved == [True, 10, 20] and unsaved[0] is False
    assert [call["args"] for call in made.bus.of("CoverOwn")] == [[True], [False]]


def test_the_window_thread_never_waits_long_for_the_shell(gnome, widget):
    made = gnome()
    made.bus.calls.clear()
    made.backend.show_own(widget)
    made.backend.place_own(widget, (1, 2))
    made.backend.cover_own(widget)
    made.backend.uncover_own(widget)
    made.backend.hide_own(widget)
    for call in made.bus.calls:
        assert call["how"] == "async" or 0 < call["timeout"] <= 500, call


def test_hiding_is_qt_hiding(gnome, widget):
    made = gnome()
    made.backend.show_own(widget)
    made.backend.hide_own(widget)
    assert not widget.isVisible() and not widget.isMinimized() and made.backend.is_own_hidden(widget)
    made.backend.show_own(widget)
    assert widget.isVisible() and not made.backend.is_own_hidden(widget)


def activate_from_a_thread(backend, name):
    said = []
    worker = threading.Thread(target=lambda: said.append(backend.activate_app(name)))
    worker.start()
    worker.join(10)
    return said


def test_the_name_of_the_app_goes_as_a_value_never_as_code(gnome):
    made = gnome()
    assert activate_from_a_thread(made.backend, HOSTILE) == [True]
    [call] = made.bus.of("Activate")
    assert call["args"] == [HOSTILE] and 0 < call["timeout"] <= 2000


def test_an_app_the_extension_does_not_find(gnome):
    made = gnome(activates=False)
    assert activate_from_a_thread(made.backend, "gimp") == [False]


def test_without_the_extension_it_says_so_and_pretends_nothing(gnome, widget):
    made = gnome(extension=False)
    widget.show()
    assert made.backend.missing and "extensión" in " ".join(made.backend.missing).lower()
    assert made.backend.cover_own(widget) is False
    assert activate_from_a_thread(made.backend, "kate") == [False]
    made.backend.hide_own(widget)
    assert not widget.isVisible() and not widget.isMinimized()
    made.backend.show_own(widget)
    assert widget.isVisible()


def test_without_a_session_bus_the_app_still_hides_and_shows(qapp, monkeypatch, widget):
    from claude_panel.system import window_backend

    FakeBus(monkeypatch, extension=False).isConnected = lambda: False
    backend = window_backend.backend(set_env(monkeypatch, "gnome"))
    backend.start(QCoreApplication.instance(), SimpleNamespace(registered=False))
    backend.show_own(widget)
    assert widget.isVisible() and backend.missing and backend.cover_own(widget) is False
    backend.hide_own(widget)
    assert not widget.isVisible()
    backend.stop()


def test_at_rest_there_are_no_timers_and_nothing_is_asked_again(gnome):
    import gc

    def active() -> set[int]:
        return {id(o) for o in gc.get_objects() if isinstance(o, QTimer) and shiboken6.isValid(o) and o.isActive()}

    before = active()
    made = gnome()
    asked = len(made.bus.calls)
    settle(1.2)
    assert len(made.bus.calls) == asked and not active() - before
