"""macOS: menu bar icon, one instance, where the window opens, and what closing it does."""

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import sysconfig
import uuid
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QImage, QKeySequence, QMouseEvent, QShortcut
from PySide6.QtWidgets import QSystemTrayIcon

from claude_panel import config
from claude_panel.system import macos, single_instance
from claude_panel.theme.palette import SHADOW
from claude_panel.ui import window
from claude_panel.ui.components import animation_clock
from claude_panel.ui.components import tray as tray_mod
from conftest import settle, wait_for

# ------------------------------------------------------------ the icon
SIGNALS = (
    "toggle_requested",
    "open_requested",
    "new_chat_requested",
    "settings_requested",
    "check_updates_requested",
    "about_requested",
    "report_requested",
    "release_notes_requested",
    "logs_requested",
    "quit_requested",
    "message_clicked",
)


def keys_by_title(entries):
    found = {}
    for entry in entries:
        if entry.children:
            found.update(keys_by_title(entry.children))
        elif entry.title:
            found[entry.title] = entry.key
    return found


def make_tray(secondary=False, packaged=False, pick=None):
    """`pick` is the item chosen in the native menu (the fake one only records what it was shown)."""
    shown = []

    def popup(entries):
        shown.append(entries)
        return keys_by_title(entries).get(pick)

    tray = tray_mod.Tray(config.APP_ICON, secondary_click=lambda: secondary, popup=popup, packaged=packaged)
    got = []
    for name in SIGNALS:
        getattr(tray, name).connect(lambda name=name: got.append(name.split("_requested")[0]))
    tray.start_at_login_toggled.connect(lambda on: got.append(f"start_at_login {on}"))
    return tray, got, shown


def test_the_icon_is_the_orb_in_colour_not_a_template(qapp):
    tray, _, _ = make_tray()
    icon = tray.icon.icon()
    assert not icon.isMask()  # the orb keeps its colours in a light or a dark menu bar
    image = icon.pixmap(36, 36).toImage().convertToFormat(QImage.Format_ARGB32)
    colors = {image.pixelColor(x, y).getRgb() for x in range(image.width()) for y in range(image.height())}
    assert any(a == 0 for *_, a in colors) and any(a == 255 for *_, a in colors)  # round: a clear corner, a solid core
    visible = [(r, g, b) for r, g, b, a in colors if a]
    assert len(set(visible)) > 6 and any(b > r + 30 for r, g, b in visible)  # many tones, bluish ones too


def test_without_a_native_popup_qt_shows_the_menu_and_a_click_toggles(qapp):
    tray = tray_mod.Tray(config.APP_ICON, secondary_click=lambda: False, popup=None)
    got = []
    tray.toggle_requested.connect(lambda: got.append("toggle"))
    assert tray.icon.contextMenu() is tray.menu
    tray._activated(QSystemTrayIcon.Context)  # Qt (Plasma) already showed the menu
    tray._activated(QSystemTrayIcon.Trigger)
    assert got == ["toggle"]


def titles(entries):
    return [(e.title, titles(e.children)) if e.children else e.title or "—" for e in entries]


HELP = ("Ayuda", ["Reportar un problema", "Notas de la versión", "Abrir registros"])


def test_the_menu_of_the_packaged_app(qapp):
    tray, _, shown = make_tray(secondary=True, packaged=True)
    assert tray.icon.contextMenu() is None  # on macOS a context menu opens on every click
    tray.icon.activated.emit(QSystemTrayIcon.Context)
    assert titles(shown[0]) == [
        "Abrir",
        "Nuevo chat",
        "—",
        "Ajustes…",
        "Buscar actualizaciones…",
        "Abrir al iniciar sesión",
        "—",
        "Acerca de Estrela",
        HELP,
        "—",
        "Salir",
    ]


def test_from_the_repository_the_menu_has_no_updates_or_login(qapp):
    tray, _, shown = make_tray(secondary=True)
    tray.icon.activated.emit(QSystemTrayIcon.Context)
    assert titles(shown[0]) == [
        "Abrir",
        "Nuevo chat",
        "—",
        "Ajustes…",
        "—",
        "Acerca de Estrela",
        HELP,
        "—",
        "Salir",
    ]


@pytest.mark.parametrize(
    ("title", "signal"),
    [
        ("Abrir", "open"),
        ("Nuevo chat", "new_chat"),
        ("Ajustes…", "settings"),
        ("Buscar actualizaciones…", "check_updates"),
        ("Abrir al iniciar sesión", "start_at_login True"),
        ("Acerca de Estrela", "about"),
        ("Reportar un problema", "report"),
        ("Notas de la versión", "release_notes"),
        ("Abrir registros", "logs"),
        ("Salir", "quit"),
    ],
)
def test_each_option_of_the_native_menu_does_its_thing(qapp, title, signal):
    tray, got, _ = make_tray(secondary=True, packaged=True, pick=title)
    tray.icon.activated.emit(QSystemTrayIcon.Context)
    assert got == [signal]


def test_closing_the_menu_without_choosing_does_nothing(qapp):
    tray, got, shown = make_tray(secondary=True)
    tray.icon.activated.emit(QSystemTrayIcon.Context)
    assert shown and got == []


def test_the_login_mark(qapp):
    tray, got, shown = make_tray(secondary=True, packaged=True)

    def mark():
        tray.icon.activated.emit(QSystemTrayIcon.Context)
        return next(e for e in shown[-1] if e.title == "Abrir al iniciar sesión")

    assert not mark().checked
    tray.set_start_at_login(True)
    assert mark().checked and got == []  # showing the saved value is not a change
    tray.disable_app_options()  # run from the .dmg: neither would work
    tray.icon.activated.emit(QSystemTrayIcon.Context)
    enabled = {e.title: e.enabled for e in shown[-1]}
    assert not enabled["Abrir al iniciar sesión"] and not enabled["Buscar actualizaciones…"] and enabled["Salir"]


def test_the_notification_click(qapp):
    tray, got, _ = make_tray()
    tray.icon.messageClicked.emit()
    assert got == ["message_clicked"]


@pytest.mark.parametrize(
    ("reason", "secondary", "toggles", "menu"),
    [
        (QSystemTrayIcon.Trigger, False, True, False),
        (QSystemTrayIcon.Unknown, False, True, False),  # macOS 27 may not say which button
        (QSystemTrayIcon.Unknown, True, False, True),
        (QSystemTrayIcon.Trigger, True, False, True),  # Control + click
        (QSystemTrayIcon.Context, False, False, True),
        (QSystemTrayIcon.DoubleClick, False, False, False),  # the first click already toggled
    ],
)
def test_clicks(qapp, reason, secondary, toggles, menu):
    tray, got, shown = make_tray(secondary)
    tray.icon.activated.emit(reason)
    assert got == (["toggle"] if toggles else [])
    assert bool(shown) is menu


def item_of(menu, index, selector=None, restype=ctypes.c_void_p):
    item = macos._send(menu, "itemAtIndex:", ctypes.c_void_p, ctypes.c_long, index)
    return macos._send(item, selector, restype) if selector else item


def read_menu(menu):
    rows = []
    for index in range(macos._send(menu, "numberOfItems", ctypes.c_long)):
        if item_of(menu, index, "isSeparatorItem", ctypes.c_bool):
            rows.append(None)
            continue
        row = (
            macos._text(item_of(menu, index, "title")),
            item_of(menu, index, "state", ctypes.c_long) == 1,
            item_of(menu, index, "isEnabled", ctypes.c_bool),
        )
        submenu = item_of(menu, index, "submenu")
        rows.append(row + (read_menu(submenu),) if submenu else row)
    return rows


def choose(menu, index):
    """What AppKit does when the user picks that item."""
    macos._picked.clear()
    macos._send(menu, "performActionForItemAtIndex:", None, ctypes.c_long, index)
    return macos._picked[0]


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit")
def test_the_native_menu_reports_the_chosen_item():
    macos._app()  # AppKit sends the action through the application object
    entries = [
        macos.MenuEntry("Abrir", 0),
        macos.MenuEntry(),
        macos.MenuEntry("Abrir al iniciar sesión", 1, checked=True),
        macos.MenuEntry("Gris", 2, enabled=False),
        macos.MenuEntry("Ayuda", children=(macos.MenuEntry("Registros ñ…", 3),)),
    ]
    menu = macos.native_menu(entries)
    assert read_menu(menu) == [
        ("Abrir", False, True),
        None,
        ("Abrir al iniciar sesión", True, True),
        ("Gris", False, False),
        ("Ayuda", False, True, [("Registros ñ…", False, True)]),
    ]
    assert choose(menu, 0) == 0 and choose(menu, 2) == 1
    assert choose(item_of(menu, 4, "submenu"), 0) == 3


# ------------------------------------------------------------ one instance
@pytest.fixture
def name():
    return f"cp-test-{uuid.uuid4().hex[:8]}"


def test_a_second_launch_toggles_the_first(qapp, name):
    assert not single_instance.send_toggle(name)  # nobody listening
    server = single_instance.InstanceServer(name)
    assert server.listening
    got = []
    server.toggle_requested.connect(lambda: got.append(1))
    for count in (1, 2):
        assert single_instance.send_toggle(name)
        assert wait_for(lambda count=count: len(got) == count)


def test_the_request_needs_no_application(qapp, name):
    # the second launch sends it before creating a QApplication, so it never takes the focus
    server = single_instance.InstanceServer(name)
    got = []
    server.toggle_requested.connect(lambda: got.append(1))
    code = "import sys; from claude_panel.system import single_instance as s; sys.exit(not s.send_toggle(sys.argv[1]))"
    second = subprocess.Popen([sys.executable, "-c", code, name], stderr=subprocess.PIPE)
    assert wait_for(lambda: got and second.poll() is not None, 20)
    assert second.returncode == 0, second.stderr.read()


def test_a_socket_left_by_a_crash_is_replaced(qapp, name):
    first = single_instance.InstanceServer(name)
    path = first.full_name
    shiboken6.delete(first)
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(path)
    stale.close()  # the file stays, nobody listens
    assert not single_instance.send_toggle(name)
    assert single_instance.InstanceServer(name).listening


def test_other_messages_do_nothing(qapp, name):
    from PySide6.QtNetwork import QLocalSocket

    server = single_instance.InstanceServer(name)
    got = []
    server.toggle_requested.connect(lambda: got.append(1))
    sock = QLocalSocket()
    sock.connectToServer(name)
    assert sock.waitForConnected(1000)
    sock.write(b"rm -rf\n")
    sock.disconnectFromServer()
    settle()
    assert got == []


def test_second_launch_exits_without_a_window(monkeypatch):
    from claude_panel import app

    monkeypatch.setattr(config, "PLATFORM", "macos")
    monkeypatch.setattr(single_instance, "send_toggle", lambda _name: True)
    monkeypatch.setattr(app, "QApplication", lambda *_: pytest.fail("created a second app"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", os.environ.get("CLAUDE_CONFIG_DIR", ""))  # app.main sets it: restored
    assert app.main() is None


# ------------------------------------------------------------ the window
class FakeBridge(QObject):
    memory_learned = Signal(str)
    models_changed = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.closed = 0

    def close(self):
        self.closed += 1


@pytest.fixture
def make_window(qapp, monkeypatch):
    made, saved_prefs, calls = [], {}, []

    def make(platform="macos", prefs=None, can_post=False, started=None, tray=True, real_can_post=False):
        monkeypatch.setattr(config, "PLATFORM", platform)
        # A clock of its own: an earlier test that faked the time may have left the shared one set hours ahead.
        monkeypatch.setattr(animation_clock, "_clock", None)
        monkeypatch.setattr(window, "SAVE_DELAY_MS", 20)
        monkeypatch.setattr(window, "FIRST_PAINT_MS", 0)
        monkeypatch.setattr(window.prefs, "load", lambda: dict(prefs or {}))
        monkeypatch.setattr(window.prefs, "save", lambda data: saved_prefs.update(data))
        if started is None:
            monkeypatch.setattr(window.ClaudeAuth, "check", lambda _: None)  # no CLI
            monkeypatch.setattr(window.MainWindow, "_restore_last_chat", lambda _: None)
        else:  # record what would launch the claude CLI
            monkeypatch.setattr(window.ClaudeAuth, "check", lambda _: started.append("auth status"))
            monkeypatch.setattr(window.MainWindow, "_ensure_bridge", lambda _: started.append("chat"))
            monkeypatch.setattr(window.last_session, "load", lambda: None)
        monkeypatch.setattr(window.Tray, "available", staticmethod(lambda: tray))
        monkeypatch.setattr(window.macos, "activate_app", lambda: calls.append("activate"))
        monkeypatch.setattr(window.macos, "own_the_edges", lambda view: calls.append("edges"))
        shadow = lambda view, on: calls.append(f"shadow {on}")  # noqa: E731 - there is no NSView behind winId() here
        monkeypatch.setattr(window.macos, "set_window_shadow", shadow, raising=False)
        monkeypatch.setattr(window.macos, "hide_app", lambda: calls.append("hide app"), raising=False)
        monkeypatch.setattr(window.macos, "app_is_active", lambda: True, raising=False)
        monkeypatch.setattr(window.macos, "secondary_click", lambda: False)
        monkeypatch.setattr(window.active_window, "screen_access", lambda: True)  # Linux has no CoreGraphics
        monkeypatch.setattr(window.desktop_actions, "accessibility_access", lambda: True)
        monkeypatch.setattr(window.desktop_actions, "typing_ready", lambda: True)
        if not real_can_post:  # Linux never reaches the Objective-C runtime: the real function must not be needed
            monkeypatch.setattr(window.macos, "can_post_notifications", lambda: can_post)
        monkeypatch.setattr(window.QApplication, "quit", staticmethod(lambda: calls.append("quit")))
        monkeypatch.setattr(window, "notify", lambda *a, **k: calls.append(("osascript", a[0])))
        main = window.MainWindow()
        made.append(main)
        return main

    make.saved, make.calls = saved_prefs, calls
    yield make
    for main in made:
        main.hide()
        shiboken6.delete(main)


def area(main):
    return main.screen().availableGeometry()


def top_right(main):
    return QPoint(area(main).x() + area(main).width() - main.width(), area(main).y() + 4)


def test_opens_top_right_and_stays_on_top(make_window):
    main = make_window()
    main.show_window()
    assert main.isVisible() and main.pos() == top_right(main)
    assert main.windowFlags() & Qt.WindowStaysOnTopHint
    assert "activate" in make_window.calls


def test_opens_where_it_was_left(make_window):
    main = make_window(prefs={"window_pos": [40, 50]})
    main.show_window()
    assert main.pos() == QPoint(40, 50)


@pytest.mark.parametrize("bad", [[9000, 9000], "x", [1], None])
def test_a_useless_saved_position_is_ignored(make_window, bad):
    main = make_window(prefs={"window_pos": bad})
    main.show_window()
    assert main.pos() == top_right(main)


def test_only_a_move_by_the_user_is_saved(make_window):
    main = make_window()
    main.show_window()
    main._remember_position()  # the placement itself
    assert "window_pos" not in make_window.saved
    main.move(33, 44)
    assert main._save_pos_timer.isActive()  # not one write per pixel
    assert wait_for(lambda: make_window.saved.get("window_pos") == [33, 44])


def test_a_pending_move_is_saved_when_quitting(make_window):
    main = make_window()
    main.show_window()
    main.move(35, 46)
    main.shutdown()
    assert make_window.saved["window_pos"] == [35, 46]


def test_a_new_width_keeps_the_right_edge(make_window):
    main = make_window()
    main.show_window()
    right = main.x() + main.width()
    main._set_window_size("medium", "fixed")
    assert main.width() == 520 + 2 * SHADOW and main.x() + main.width() == right
    main._remember_position()
    assert "window_pos" not in make_window.saved  # still docked by the app, not by the user


def test_a_new_width_after_a_drag_saves_the_new_spot(make_window):
    main = make_window()
    main.show_window()
    main.move(200, 100)
    assert wait_for(lambda: make_window.saved.get("window_pos") == [200, 100])
    right = main.x() + main.width()
    main._set_window_size("medium", "fixed")
    assert main.x() + main.width() == right
    assert wait_for(lambda: make_window.saved["window_pos"] == [main.x(), 100], 3)


def test_a_new_width_after_reopening_saves_the_new_spot(make_window):
    main = make_window(prefs={"window_pos": [200, 100]})
    main.show_window()  # restored where the user had left it
    right = main.x() + main.width()
    main._set_window_size("medium", "fixed")
    assert main.x() + main.width() == right
    assert wait_for(lambda: make_window.saved.get("window_pos") == [main.x(), 100], 3)


def fake_clock(monkeypatch, now: list) -> None:
    """The window reads its time from `now`; only the window: the animations go on with the real one."""
    monkeypatch.setattr(window, "time", SimpleNamespace(monotonic=lambda: now[0]))


def landed(main) -> bool:
    """Wait for the window to get to its icon (ui/components/fly_away.py); at once if it did not fly."""
    arrived = wait_for(lambda: not main.fly_away.running, 3)
    # The «minimized» notice of the platform may still be queued (Linux, glib): delivered during a later flight, it
    # would cancel it. A person always leaves that time.
    settle()
    return arrived


def test_toggle(make_window, monkeypatch):
    main = make_window()
    main.toggle_window()
    assert main.isVisible()
    monkeypatch.setattr(main, "isActiveWindow", lambda: False)
    main.toggle_window()  # behind other windows: bring it to the front, as on Linux
    assert main.isVisible()
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    main.tray.toggle_requested.emit()
    assert landed(main) and not main.isVisible()


def test_a_window_without_the_keyboard_is_focused_not_hidden(make_window, monkeypatch):
    main = make_window()
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)  # Qt calls it active...
    monkeypatch.setattr(window.macos, "app_is_active", lambda: False)  # ...but another app has the keyboard
    make_window.calls.clear()
    main.toggle_window()
    assert main.isVisible() and "activate" in make_window.calls and "hide app" not in make_window.calls


@pytest.mark.parametrize(("ago", "stays"), [(0.0, False), (5.0, True)])
def test_the_click_that_takes_the_focus_still_hides(make_window, monkeypatch, ago, stays):
    # macOS 27: clicking the menu bar icon takes the keyboard away from the app, and only then tells us.
    clock = [100.0]
    fake_clock(monkeypatch, clock)
    main = make_window()
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: False)
    QCoreApplication.sendEvent(main, QEvent(QEvent.ActivationChange))
    clock[0] += ago  # a while ago: the user went to another app, bring the window back
    make_window.calls.clear()
    main.tray.toggle_requested.emit()
    assert landed(main)
    assert main.isVisible() is stays and ("hide app" in make_window.calls) is not stays


@pytest.mark.parametrize("how", ["button", "shortcut"])
def test_closing_only_hides(make_window, how):
    main = make_window()
    main._bridge = bridge = FakeBridge()
    main.show_window()
    if how == "button":
        assert main.header.close_button.toolTip() == "Ocultar (sigue en la barra de menús)"
        main.header.close_button.click()
    else:
        close = [s for s in main.findChildren(QShortcut) if s.key() == QKeySequence(QKeySequence.Close)]
        close[0].activated.emit()
    assert landed(main) and not main.isVisible() and bridge.closed == 0


def test_quit_frees_the_cli_once(make_window):
    main = make_window()
    main._bridge = bridge = FakeBridge()
    main.tray.quit_requested.emit()
    assert "quit" in make_window.calls
    main.shutdown()  # aboutToQuit
    main.close()  # Cmd+Q also closes the visible windows
    assert bridge.closed == 1
    assert any(s.key() == QKeySequence(QKeySequence.Quit) for s in main.findChildren(QShortcut))


def test_a_window_nobody_has_seen_does_not_launch_the_cli(make_window):
    started = []
    main = make_window(started=started)  # --hidden: only the menu bar icon
    settle()
    assert started == []
    main.show_window()
    assert wait_for(lambda: "chat" in started)
    main.hide()
    settle()
    main.show_window()  # only the first time
    settle()
    assert sorted(started) == ["auth status", "chat"]


def test_linux_starts_claude_when_the_window_shows(make_window):
    started = []
    make_window(platform="linux", started=started).show()
    assert wait_for(lambda: "chat" in started) and "auth status" in started


@pytest.mark.parametrize("how", ["toggle", "button", "shortcut"])
def test_putting_the_window_away_gives_the_focus_back(make_window, monkeypatch, how):
    main = make_window()
    main.show_window()
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    if how == "toggle":
        main.toggle_window()
    elif how == "button":
        main.header.close_button.click()
    else:
        [s for s in main.findChildren(QShortcut) if s.key() == QKeySequence(QKeySequence.Close)][0].activated.emit()
    assert landed(main) and not main.isVisible() and make_window.calls.count("hide app") == 1


def test_the_capture_does_not_hide_the_app(make_window, monkeypatch):
    main = make_window()
    monkeypatch.setattr(main.capture, "start", lambda: None)
    main.show_window()
    main.start_capture()  # the window comes back by itself
    assert not main.isVisible() and "hide app" not in make_window.calls


def test_linux_never_hides_the_app(make_window, monkeypatch):
    main = make_window(platform="linux")
    main.show()
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    monkeypatch.setattr(window.macos, "app_is_active", lambda: False)  # not asked on Linux
    main.toggle_window()
    assert landed(main) and main.isMinimized()
    main.show()
    main.dismiss()
    assert landed(main) and "hide app" not in make_window.calls


def test_tray_menu_opens_and_starts_a_chat(make_window, monkeypatch):
    main = make_window()
    chats = []
    monkeypatch.setattr(main, "new_chat", lambda: chats.append(main.isVisible()))
    main.tray.new_chat_requested.emit()
    assert chats == [True]
    main.hide()
    settle()
    main.tray.open_requested.emit()
    assert main.isVisible()


@pytest.fixture
def notices(make_window, monkeypatch):
    """A window whose icon records what it posts; `presented` says whether macOS showed it."""
    monkeypatch.setattr(window, "NOTICE_CHECK_MS", 30)

    def make(can_post=True, presented=True):
        main = make_window(can_post=can_post)
        shown = []
        monkeypatch.setattr(main.tray.icon, "showMessage", lambda title, body, *_: shown.append((title, body)))
        monkeypatch.setattr(main.tray.icon, "supportsMessages", lambda: True)
        monkeypatch.setattr(window.macos, "notification_presented", lambda title, body: presented)
        return main, shown

    return make


def test_notification_in_the_name_of_the_app(make_window, notices):
    main, shown = notices()
    main._notify("Claude terminó", "listo")
    settle()
    assert shown == [("Claude terminó", "listo")] and not make_window.calls
    main.tray.icon.messageClicked.emit()
    assert main.isVisible()


def test_a_notification_macos_did_not_show_goes_through_osascript(make_window, notices):
    main, shown = notices(presented=False)  # no permission for the app (yet)
    main._notify("Claude pide permiso", "Bash")
    assert wait_for(lambda: ("osascript", "Claude pide permiso") in make_window.calls)
    assert shown  # it is still posted: that is what makes macOS ask for the permission


def test_a_notification_already_clicked_is_not_repeated(make_window, notices):
    main, _ = notices(presented=False)  # clicking removes it from the center
    main._notify("Claude terminó", "listo")
    main.tray.icon.messageClicked.emit()
    settle()
    assert not [c for c in make_window.calls if c[0] == "osascript"]


def test_outside_an_app_it_is_osascript(make_window, notices):
    main, shown = notices(can_post=False)
    main._notify("Claude terminó", "listo")
    assert shown == [] and make_window.calls == [("osascript", "Claude terminó")]


def test_linux_with_a_tray_notifies_with_notify_send(make_window, monkeypatch):
    """`macos.can_post_notifications` cannot even load its runtime on Linux: it is not asked there."""
    main = make_window("linux", real_can_post=True)
    shown = []
    monkeypatch.setattr(main.tray.icon, "showMessage", lambda *args: shown.append(args))
    main._post_notification("Claude terminó", "listo")
    assert make_window.calls == [("osascript", "Claude terminó")]  # `notify`, whatever the fixture calls it
    assert shown == [] and main._unseen is None


def test_capture_hides_instead_of_minimizing(make_window, monkeypatch):
    main = make_window(prefs={"window_pos": [40, 50]})
    monkeypatch.setattr(main.capture, "start", lambda: None)
    main.show_window()
    main.start_capture()
    assert not main.isVisible()
    settle()
    main._capture_done(QImage())
    assert main.isVisible() and main.pos() == QPoint(40, 50)


def test_linux_without_a_tray_closes_as_before(make_window):
    main = make_window("linux", tray=False)
    main._bridge = bridge = FakeBridge()
    main.show()
    assert main.tray is None and not main.windowFlags() & Qt.WindowStaysOnTopHint
    main.move(33, 44)
    assert not main._save_pos_timer.isActive()  # KWin tells the position
    assert not [s for s in main.findChildren(QShortcut)]
    main.header.close_button.click()
    assert not main.isVisible() and bridge.closed == 1


@pytest.fixture
def kwin(monkeypatch):
    scripts = []
    monkeypatch.setattr(window.kwin_watch, "run_once", lambda source: scripts.append(source) or True)
    return scripts


def test_linux_has_an_icon_in_the_system_tray_with_its_menu(make_window, kwin):
    main = make_window("linux")
    assert main.tray is not None
    assert main.tray.icon.contextMenu() is main.tray.menu  # Plasma shows Qt's menu
    assert not main.tray.icon.icon().isMask()  # the logo in color, not a macOS template
    assert "bandeja" in main.header.close_button.toolTip()
    assert not [s for s in main.findChildren(QShortcut)]


def test_linux_the_x_puts_the_window_away_and_claude_keeps_running(make_window, kwin):
    main = make_window("linux")
    main._bridge = bridge = FakeBridge()
    main.show()
    main.header.close_button.click()
    assert landed(main) and main.isMinimized() and bridge.closed == 0  # minimized: scripts/toggle.sh (Meta+C) finds it
    assert "hide app" not in make_window.calls


def test_linux_the_icon_brings_the_window_back_through_kwin(make_window, kwin, monkeypatch):
    main = make_window("linux")
    main.show()
    main._put_away()
    assert landed(main) and main.isMinimized()
    main.tray.toggle_requested.emit()
    assert not main.isMinimized()
    assert kwin and "w.minimized = false" in kwin[-1] and "workspace.activeWindow = w" in kwin[-1]
    assert "w.opacity = 1" in kwin[-1]
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    main.tray.toggle_requested.emit()  # in front: put away
    assert landed(main) and main.isMinimized()


def test_linux_menu_quit_quits(make_window, kwin):
    main = make_window("linux")
    main.tray.quit_requested.emit()
    assert "quit" in make_window.calls


@pytest.mark.skipif(shutil.which("osascript") is None, reason="needs the Objective-C runtime (macOS)")
@pytest.mark.skipif(
    bool(sysconfig.get_config_var("PYTHONFRAMEWORK")), reason="a framework Python runs inside Python.app"
)
def test_a_python_process_outside_an_app_cannot_post_notifications():
    from claude_panel.system import macos

    assert macos.can_post_notifications() is False
    assert macos.notification_presented("t", "b") is False
    assert macos.secondary_click() in (True, False)


# ------------------------------------------------------------ stretching by the edges
def mouse(main, kind, local, moved=(0, 0), buttons=Qt.LeftButton):
    origin = main.mapToGlobal(local) + QPoint(*moved)
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    event = QMouseEvent(kind, QPointF(local), QPointF(origin), button, buttons, Qt.NoModifier)
    QCoreApplication.sendEvent(main, event)


def drag(main, local, moved):
    start = main.mapToGlobal(local)
    mouse(main, QEvent.MouseButtonPress, local)
    now = main.mapFromGlobal(start)  # the window may move under the pointer: same screen point
    mouse(main, QEvent.MouseMove, now, moved)
    mouse(main, QEvent.MouseButtonRelease, main.mapFromGlobal(start + QPoint(*moved)), buttons=Qt.NoButton)


def test_stretching_from_the_left_resizes_and_is_saved(make_window):
    main = make_window(prefs={"window_pos": [200, 100]})
    main.show_window()
    assert "edges" in make_window.calls  # else macOS keeps the corners for itself
    before = main.geometry()
    drag(main, QPoint(3, before.height() // 2), (-50, 0))
    assert main.geometry().getRect() == (before.x() - 50, before.y(), before.width() + 50, before.height())
    assert wait_for(lambda: make_window.saved.get("window_custom_width") == before.width() + 50 - 2 * SHADOW, 3)
    assert wait_for(lambda: make_window.saved.get("window_pos") == [before.x() - 50, before.y()], 3)


def test_stretching_from_the_bottom_saves_the_height(make_window):
    main = make_window()
    main.show_window()
    before = main.geometry()
    drag(main, QPoint(before.width() // 2, before.height() - 3), (0, -30))
    drag(main, QPoint(before.width() // 2, main.height() - 3), (0, 20))
    assert main.height() == before.height() - 10 and main.pos() == before.topLeft()
    assert wait_for(lambda: make_window.saved.get("window_fixed_height") == main.height() - 2 * SHADOW, 3)


def test_after_releasing_moving_the_mouse_does_not_resize(make_window):
    main = make_window()
    main.show_window()
    before = main.geometry()
    drag(main, QPoint(3, 300), (-20, 0))
    stretched = main.geometry()
    mouse(main, QEvent.MouseMove, QPoint(3, 300), (-80, 0), buttons=Qt.NoButton)
    assert main.geometry() == stretched != before


def test_linux_leaves_the_resize_to_the_system(make_window, monkeypatch):
    main = make_window("linux")
    main.show()
    asked = []
    handle = type("Handle", (), {"startSystemResize": lambda self, edges: asked.append(edges)})()
    monkeypatch.setattr(main, "windowHandle", lambda: handle)
    before = main.geometry()
    drag(main, QPoint(3, 300), (-50, 0))
    assert asked == [Qt.LeftEdge] and main.geometry() == before and "edges" not in make_window.calls


# ------------------------------------------------------------ starting hidden, and being opened again
def test_is_running_does_not_toggle(qapp, name):
    assert not single_instance.is_running(name)
    server = single_instance.InstanceServer(name)
    got = []
    server.toggle_requested.connect(lambda: got.append(1))
    assert single_instance.is_running(name)
    settle()
    assert got == []


@pytest.fixture
def run_main(monkeypatch):
    """app.main with everything that touches the screen or the system replaced."""
    from claude_panel import app
    from claude_panel.system import macos

    def run(*args, tray=True, running=False):
        calls, hooks = [], {}

        class Signal:
            def connect(self, slot):
                pass

        class FakeApp:
            aboutToQuit = Signal()

            def __init__(self, argv):
                calls.append("app")

            def __getattr__(self, _):
                return lambda *a: 0

        class FakeWindow:
            def __init__(self):
                self.tray = object() if tray else None

            def __getattr__(self, attr):
                return lambda *a: calls.append(attr)

        class FakeServer:
            toggle_requested = Signal()

            def __init__(self, *_):
                pass

        monkeypatch.setattr(config, "PLATFORM", "macos")
        monkeypatch.setattr(sys, "argv", ["claude-panel", *args])
        monkeypatch.setattr(single_instance, "send_toggle", lambda _: running and not calls.append("sent toggle"))
        monkeypatch.setattr(single_instance, "is_running", lambda _: running)
        monkeypatch.setattr(single_instance, "InstanceServer", FakeServer)
        monkeypatch.setattr(app, "QApplication", FakeApp)
        monkeypatch.setattr(window, "MainWindow", FakeWindow)
        monkeypatch.setattr(app, "write_file_assets", lambda _: {"chevron": None})
        monkeypatch.setattr(app.style, "install", lambda *_: None)
        monkeypatch.setattr(app.fonts, "load", lambda: None)
        monkeypatch.setattr(app.fonts, "ui", lambda: None)
        monkeypatch.setattr(macos, "set_dock_icon", lambda _: None)
        monkeypatch.setattr(macos, "on_reopen", lambda slot: hooks.update(reopen=slot))
        monkeypatch.delenv("QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM", raising=False)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", os.environ.get("CLAUDE_CONFIG_DIR", ""))  # app.main sets it: restored
        try:
            app.main()
        except SystemExit:
            pass
        monkeypatch.delenv("QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM", raising=False)
        return calls, hooks

    return run


def test_a_normal_start_shows_the_window(run_main):
    calls, _ = run_main()
    assert calls == ["app", "show_window"]


def test_hidden_start_leaves_only_the_icon(run_main):
    calls, _ = run_main("--hidden")
    assert calls == ["app"]


def test_hidden_start_without_a_menu_bar_still_shows(run_main):
    calls, _ = run_main("--hidden", tray=False)
    assert calls == ["app", "show_window"]  # else there would be no way to reach it


def test_hidden_start_never_toggles_a_running_app(run_main):
    calls, _ = run_main("--hidden", running=True)
    assert calls == []


def test_opening_the_app_again_toggles_the_window(run_main):
    calls, hooks = run_main("--hidden")
    hooks["reopen"]()  # "Abrir app" in Shortcuts, Raycast, Spotlight, double click
    assert calls == ["app", "reopen"]


def test_reopening_focuses_before_it_hides(make_window, monkeypatch):
    now = [100.0]
    fake_clock(monkeypatch, now)
    main = make_window()
    main.reopen()  # hidden: show it
    assert main.isVisible()
    monkeypatch.setattr(main, "isActiveWindow", lambda: True)
    now[0] += 30
    QCoreApplication.sendEvent(main, QEvent(QEvent.ActivationChange))  # macOS activates the app, then asks
    now[0] += 0.05
    main.reopen()
    assert main.isVisible()  # it was behind: only brought to the front
    now[0] += 1
    main.reopen()
    assert landed(main) and not main.isVisible()  # it was already in front: hide


cocoa_only = pytest.mark.skipif(sys.platform != "darwin", reason="needs Cocoa")


@pytest.fixture(scope="module")
def cocoa():
    """The checks against real Cocoa: each changes its application, so each is a process.

    All start with the first one that asks, so they run side by side.
    """
    env = {**os.environ, "QT_QPA_PLATFORM": "cocoa", "QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM": "1"}
    env["PYTHONPATH"] = str(config.ROOT / "src")
    running = {
        name: subprocess.Popen(
            [sys.executable, "-c", globals()[name]], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        for name in ("REOPEN", "EDGES", "HIDE")
    }
    yield lambda name: running[name].communicate(timeout=60)
    for process in running.values():
        process.kill()
        process.wait()


REOPEN = """
import ctypes, sys
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv)
from claude_panel.system import macos
got = []
assert macos.on_reopen(lambda: got.append(1))
delegate = macos._send(macos._app(), "delegate")
runtime = macos._objc()
types = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)
send = ctypes.CFUNCTYPE(ctypes.c_bool, *types)(("objc_msgSend", runtime))
send(delegate, runtime.sel_registerName(b"applicationShouldHandleReopen:hasVisibleWindows:"), macos._app(), False)
print(got)
"""


@cocoa_only
def test_the_system_reopen_reaches_the_callback(cocoa):
    out, err = cocoa("REOPEN")
    assert out.strip() == "[1]", err


EDGES = """
import ctypes, sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication(sys.argv)
from claude_panel.system import macos
w = QWidget()
w.setWindowFlag(Qt.FramelessWindowHint)
w.show()
window = macos._send(int(w.winId()), "window")
before = macos._send(window, "styleMask", ctypes.c_ulong)
macos.own_the_edges(int(w.winId()))
after = macos._send(window, "styleMask", ctypes.c_ulong)
w.setGeometry(10, 60, 500, 400)
app.processEvents()
print(bool(before & 8), bool(after & 8), w.width(), w.height())
"""


@cocoa_only
def test_the_app_owns_the_edges_of_its_window(cocoa):
    out, err = cocoa("EDGES")
    # macOS's own resize zones (corners, outer pixels) are off; resizing from code still works
    assert out.split() == ["True", "False", "500", "400"], err


HIDE = """
import ctypes, sys, time
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv)
from claude_panel.system import macos
macos.set_dock_icon(False)
before = macos._send(macos._app(), "isHidden", ctypes.c_bool)
macos.hide_app()
end = time.monotonic() + 10
while time.monotonic() < end and not macos._send(macos._app(), "isHidden", ctypes.c_bool):
    app.processEvents()  # AppKit hides it on a later turn of the event loop
    time.sleep(0.01)
print(before, macos._send(macos._app(), "isHidden", ctypes.c_bool), macos.app_is_active())
"""


@cocoa_only
def test_hide_app_hides_the_application(cocoa):
    out, err = cocoa("HIDE")
    assert out.split() == ["False", "True", "False"], err  # never activated: not the active app
