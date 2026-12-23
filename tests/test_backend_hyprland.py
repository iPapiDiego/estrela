"""Hyprland (system/backend_hyprland.py) against a fake of its two sockets.

What reaches Hyprland runs as Lua or as a dispatcher: only fixed templates with window addresses and numbers.
"""

import asyncio
import gc
import os
import re
import threading
import time
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from claude_panel import config
from claude_panel.system import active_window, capture, kwin_watch
from claude_panel.system.active_window import WindowInfo
from conftest import program, settle, wait_for
from linux_app_fakes import FakeHyprland, client

OWN = "0x0aaa"
HOSTILE = 'x" })) os.execute("touch PWN") --]]; dispatch exec rm -rf ~, $(reboot) `id`\n'
READS = {"j/status", "j/version", "j/clients", "j/activewindow", "j/monitors", "j/binds"}
# the only quoted strings a request may carry
QUOTED = re.compile(r"address:0x[0-9a-f]+|enable|disable|on|off|opacity[a-z_]*|[01](\.0+)?")


def lua(call: str, **fields) -> str:
    """A pattern for `dispatch hl.dsp.<call>({ ... })` with those fields, in any order."""
    body = "".join(rf"(?=[^{{}}]*\b{name} = {value}(?=[ ,}}]))" for name, value in fields.items())
    return rf"^dispatch hl\.dsp\.{re.escape(call)}\(\{{{body}[^{{}}]*\}}\)$"


def addressed(address: str) -> str:
    return rf'"address:{address}"'


def matching(requests, pattern: str) -> list[str]:
    return [request for request in requests if re.search(pattern, request)]


def assert_only_templates(requests):
    for request in requests:
        if request in READS:
            continue
        assert request.startswith("dispatch "), request
        assert "PWN" not in request and "execute" not in request and "\n" not in request, request
        assert "alterzorder" not in request and "alter_zorder" not in request, request
        assert "special:" not in request, request
        for text in re.findall(r'"([^"]*)"', request):
            assert QUOTED.fullmatch(text), request


@pytest.fixture
def server():
    made = FakeHyprland()
    yield made
    made.close()


@pytest.fixture
def no_front(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "linux")
    active_window.update_from_kwin("null")
    yield
    active_window.update_from_kwin("null")


@pytest.fixture
def hypr(qapp, monkeypatch, server, no_front):
    """`start()` gives the real backend watching the fake server; KWin is never called."""
    from claude_panel.system import window_backend

    monkeypatch.setattr(kwin_watch, "run_once", lambda source: pytest.fail("asked KWin on Hyprland"))
    made = []

    def start(started=True):
        for name, value in server.env.items():
            monkeypatch.setenv(name, value)
        backend = window_backend.backend(server.env)
        made.append(backend)
        ok = backend.start(QApplication.instance(), SimpleNamespace(registered=True))
        if started:
            assert ok is True
            assert wait_for(lambda: server.connected())
            settle(0.2)  # the version and the window in front are asked for
        return backend

    yield start
    for backend in made:
        backend.stop()


@pytest.fixture
def widget(qapp):
    made = QWidget()
    made.resize(400, 300)
    yield made
    made.hide()
    shiboken6.delete(made)


def own_window(server, **more):
    server.clients = [
        client("0x0b0b", "firefox", "Inicio - Firefox", pid=4001),
        client(OWN, "claude-panel", "Estrela", pid=os.getpid(), at=(1300, 40), size=(574, 900), **more),
    ]


# ------------------------------------------------------------ which syntax
@pytest.mark.parametrize(
    ("provider", "version", "is_lua"),
    [
        ("lua", "0.57.2", True),
        ("lua", "0.55.4", True),
        ("hyprlang", "0.56.0", False),  # the configuration decides, not the version
        (None, "0.54.3", False),
        (None, "0.52.0", False),
        (None, "0.57.2", True),  # without j/status, the version
    ],
)
def test_the_syntax_of_this_hyprland(hypr, server, provider, version, is_lua):
    server.provider, server.version = provider, version
    server.clients = [client("0x0b0b", "firefox", "Inicio")]
    backend = hypr()
    assert backend.activate_app("firefox") is True
    [request] = server.dispatched()
    if is_lua:
        assert re.search(lua("focus", window=addressed("0x0b0b")), request), request
    else:
        assert request == "dispatch focuswindow address:0x0b0b"


def test_the_version_is_asked_once(hypr, server):
    server.clients = [client("0x0b0b", "firefox", "Inicio")]
    backend = hypr()
    for _ in range(3):
        backend.activate_app("firefox")
    assert server.requests.count("j/status") <= 1 and server.requests.count("j/version") <= 1
    assert server.requests.count("j/status") + server.requests.count("j/version") >= 1


# ------------------------------------------------------------ bringing an app forward
def test_an_exact_name_wins_over_a_partial_one(hypr, server):
    server.provider = "hyprlang"
    server.clients = [
        client("0x01", "org.kde.katepart", "otra cosa"),
        client("0x02", "Kate", "notas.md"),
    ]
    assert hypr().activate_app("kate") is True
    assert server.dispatched() == ["dispatch focuswindow address:0x02"]


def test_it_can_be_found_by_its_title(hypr, server):
    server.provider = "hyprlang"
    server.clients = [client("0x03", "firefox", "(1) WhatsApp — Mozilla Firefox")]
    assert hypr().activate_app("WhatsApp") is True
    assert server.dispatched() == ["dispatch focuswindow address:0x03"]


def test_an_app_that_is_not_there_is_not_pretended(hypr, server):
    own_window(server)
    backend = hypr()
    assert backend.activate_app("gimp") is False
    assert backend.activate_app("claude-panel") is False and backend.activate_app("Estrela") is False  # never itself
    assert server.dispatched() == []


def test_titles_and_names_never_reach_a_request(hypr, server):
    server.clients = [
        client("0x04", HOSTILE, HOSTILE),
        client("0x05", "kate", 'a, b, "c" })) os.execute("PWN") --\nd'),
    ]
    backend = hypr()
    assert backend.activate_app(HOSTILE) is True
    assert backend.activate_app("kate") is True
    assert backend.activate_app('kate"}); os.execute("PWN") --') is False
    assert_only_templates(server.requests)
    assert matching(server.dispatched(), "0x04") and matching(server.dispatched(), "0x05")


@pytest.mark.parametrize(
    "address",
    [
        "0x04\n",
        '0x04" })) os.execute("PWN") --',
        "0x04;exec rm",
        "0x04,class:.*",
        "04",
        "0xZZ",
        "0x",
        "",
        " 0x04",
        None,
        12,
    ],
)
def test_an_address_that_is_not_one_is_refused(hypr, server, address):
    server.clients = [client(address, "firefox", "Inicio")]
    assert hypr().activate_app("firefox") is False
    assert server.dispatched() == []


@pytest.mark.parametrize("answer", ["not json", {"a": 1}, [None, 3, "x"], [{"class": "firefox"}]])
def test_a_clients_answer_that_makes_no_sense(hypr, server, answer):
    server.clients = answer
    assert hypr().activate_app("firefox") is False
    assert server.dispatched() == []


# ------------------------------------------------------------ the window in front, from its events
def front():
    return active_window.frontmost_window()


def test_events_say_which_window_is_in_front(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", at=(5, 6), size=(700, 500), pid=4001)
    hypr()
    server.emit("activewindow>>firefox,Inicio\nactivewindowv2>>b0b\n")
    assert wait_for(lambda: front() and front().app == "firefox")
    assert (front().title, front().pid, front().geometry) == ("Inicio", 4001, (5, 6, 700, 500))
    server.active = client("0x0b0b", "firefox", "Uno, dos, tres", at=(5, 6), size=(700, 500), pid=4001)
    server.emit("windowtitlev2>>b0b,Uno, dos, tres\n")  # a title may carry commas
    assert wait_for(lambda: front().title == "Uno, dos, tres")
    server.active = {}
    server.emit("closewindow>>b0b\n")
    assert wait_for(lambda: front() is None)


def test_the_panel_is_never_the_window_in_front(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", pid=4001)
    hypr()
    server.emit("activewindowv2>>b0b\n")
    assert wait_for(lambda: front())
    server.active = client(OWN, "claude-panel", "Estrela", pid=os.getpid())
    before = server.requests.count("j/activewindow")
    server.emit("activewindowv2>>aaa\n")
    assert wait_for(lambda: server.requests.count("j/activewindow") > before)
    settle(0.2)
    assert front().app == "firefox"


def test_an_event_that_arrives_in_pieces(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", pid=4001)
    hypr()
    active_window.update_from_kwin("null")
    server.emit("activewin")
    settle(0.1)
    server.emit("dowv2>>b0b\nsomething>>")
    assert wait_for(lambda: front() and front().app == "firefox")


@pytest.mark.parametrize(
    "noise",
    [
        "x" * 2_000_000 + "\n",  # a line without end
        "no arrow at all\n>>\n\n",
        "windowtitlev2>>zzz\nactivewindowv2\n\xff\x00\n",
        f"windowtitlev2>>b0b,{HOSTILE}\n",
    ],
)
def test_odd_events_break_nothing(hypr, server, noise):
    server.active = client("0x0b0b", "firefox", HOSTILE, pid=4001)
    hypr()
    server.emit(noise)
    settle(0.1)
    server.emit("activewindowv2>>b0b\n")
    assert wait_for(lambda: front() and front().app == "firefox")
    assert_only_templates(server.requests)


@pytest.mark.parametrize("answer", ["{", [1], {"class": "a"}, {"address": "0x1", "at": "x"}, "null"])
def test_an_odd_answer_about_the_window_in_front(hypr, server, answer):
    hypr()
    server.active = answer
    server.emit("activewindowv2>>b0b\n")
    settle(0.2)
    assert front() is None


def in_a_thread(call):
    worker = threading.Thread(target=call)
    worker.start()
    assert wait_for(lambda: not worker.is_alive(), 10)


def test_refresh_asks_again_for_where_the_window_is(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", at=(5, 6), size=(700, 500), pid=4001)
    backend = hypr()
    server.emit("activewindowv2>>b0b\n")
    assert wait_for(lambda: front())
    server.active = client("0x0b0b", "firefox", "Inicio", at=(900, 80), size=(300, 200), pid=4001)  # moved: no event
    in_a_thread(backend.refresh_front)
    assert wait_for(lambda: front().geometry == (900, 80, 300, 200))


def test_a_capture_asked_by_the_assistant_uses_where_the_window_is_now(hypr, server, monkeypatch, tmp_path):
    from claude_panel.core import tools_server
    from linux_app_fakes import install_backend

    server.active = client("0x0b0b", "firefox", "Inicio", at=(5, 6), size=(700, 500), pid=4001)
    install_backend(monkeypatch, hypr())
    server.emit("activewindowv2>>b0b\n")
    assert wait_for(lambda: front())
    server.active = client("0x0b0b", "firefox", "Inicio", at=(900, 80), size=(300, 200), pid=4001)
    args = fake_shooters(tmp_path, monkeypatch)
    tools_server.set_cover(None)
    tools_server.set_vision(None)
    result = asyncio.run(tools_server.look_at_screen({}))
    assert not result.get("is_error"), result
    assert "900,80 300x200" in args.read_text()


# ------------------------------------------------------------ our own window
@pytest.mark.parametrize("provider", ["lua", "hyprlang"])
def test_placing_it_floats_pins_and_moves_it(hypr, server, widget, provider):
    server.provider = provider
    own_window(server)
    backend = hypr()
    backend.show_own(widget)
    backend.place_own(widget, (111, 222))
    server.emit(f"openwindow>>{OWN[2:]},1,claude-panel,Estrela\n")
    mine = addressed(OWN)
    if provider == "lua":
        patterns = [
            lua("window.float", window=mine, action='"enable"'),
            lua("window.pin", window=mine, action='"enable"'),
            lua("window.move", window=mine, x="111", y="222"),
        ]
    else:
        patterns = [
            rf"^dispatch setfloating address:{OWN}$",
            rf"^dispatch pin address:{OWN}$",
            rf"^dispatch movewindowpixel exact 111 222,address:{OWN}$",
        ]
    for pattern in patterns:
        assert wait_for(lambda p=pattern: matching(server.dispatched(), p)), (pattern, server.dispatched())
    assert not matching(server.dispatched(), "0x0b0b")  # nobody else's window
    assert_only_templates(server.requests)


def test_hyprlang_pin_toggles_so_a_pinned_window_is_left_alone(hypr, server, widget):
    server.provider = "hyprlang"
    own_window(server, pinned=True, floating=True)
    backend = hypr()
    backend.show_own(widget)
    backend.place_own(widget, (111, 222))
    assert wait_for(lambda: matching(server.dispatched(), "movewindowpixel"))
    settle(0.2)
    assert not matching(server.dispatched(), r"^dispatch pin ")


def test_nothing_is_saved_to_move_it_to(hypr, server, widget):
    own_window(server)
    backend = hypr()
    backend.show_own(widget)
    backend.place_own(widget, None)
    settle(0.2)
    assert_only_templates(server.requests)
    for request in matching(server.dispatched(), "move"):
        assert "None" not in request


def test_where_it_is(hypr, server):
    own_window(server)
    assert hypr().own_position() == (1300, 40)


@pytest.mark.parametrize("at", [["a; rm", 1], [1], "x", None, [1.5e999, 0]])
def test_where_it_is_when_the_answer_makes_no_sense(hypr, server, at):
    server.clients = [client(OWN, "claude-panel", "Estrela", pid=os.getpid()) | {"at": at}]
    assert hypr().own_position() is None


@pytest.mark.parametrize("provider", ["lua", "hyprlang"])
def test_covering_it_makes_it_transparent_without_touching_the_focus(hypr, server, widget, provider):
    server.provider = provider
    own_window(server)
    backend = hypr()
    widget.show()
    assert backend.cover_own(widget) is True
    zero, one = r"0(\.0+)?", r"1(\.0+)?"
    mine = addressed(OWN)

    def pattern(value):
        if provider == "lua":
            return lua("window.set_prop", window=mine, prop='"opacity[a-z_]*"', value=f'"{value}"')
        return rf"^dispatch setprop address:{OWN} opacity[a-z_]* {value}$"

    assert wait_for(lambda: matching(server.dispatched(), pattern(zero)))
    assert widget.isVisible() and not widget.isMinimized()
    backend.uncover_own(widget)
    assert wait_for(lambda: matching(server.dispatched(), pattern(one)))
    assert not matching(server.dispatched(), "focus")
    assert_only_templates(server.requests)


def test_a_cover_that_hyprland_refuses_is_not_said_to_be_done(hypr, server, widget):
    own_window(server)
    server.refuse = True
    backend = hypr()
    widget.show()
    assert backend.cover_own(widget) is False


def opacity_request(provider: str, prop: str, value: str) -> str:
    """The dispatch that sets exactly that property (`opacity` is not `opacity_inactive`)."""
    if provider == "lua":
        return lua("window.set_prop", window=addressed(OWN), prop=f'"{prop}"', value=rf'"{value}(\.0+)?"')
    return rf"^dispatch setprop address:{OWN} {prop} {value}(\.0+)?$"


@pytest.mark.parametrize("provider", ["lua", "hyprlang"])
def test_covering_it_also_covers_it_without_the_focus(hypr, server, widget, provider):
    """Hyprland paints a window without the focus with `opacity_inactive`: with only `opacity` the panel would
    still be in the picture while the user is in another app."""
    server.provider = provider
    own_window(server)
    backend = hypr()
    widget.show()
    for call, value in ((backend.cover_own, "0"), (backend.uncover_own, "1")):
        call(widget)
        for prop in ("opacity", "opacity_inactive"):
            pattern = opacity_request(provider, prop, value)
            assert wait_for(lambda p=pattern: matching(server.dispatched(), p)), (pattern, server.dispatched())
    assert_only_templates(server.requests)


@pytest.mark.parametrize("refused", [r"opacity_inactive", r"opacity(?!_inactive)"], ids=["inactive", "active"])
@pytest.mark.parametrize("provider", ["lua", "hyprlang"])
def test_half_a_cover_is_not_a_cover(hypr, server, widget, provider, refused):
    server.provider = provider
    own_window(server)
    server.refuse_only = refused
    backend = hypr()
    widget.show()
    assert backend.cover_own(widget) is False  # the caller hides it instead


@pytest.mark.parametrize("refused", [r"opacity_inactive", r"opacity(?!_inactive)"], ids=["inactive", "active"])
def test_a_window_that_cannot_get_both_opacities_back_is_made_anew(hypr, server, widget, refused):
    own_window(server)
    backend = hypr()
    widget.show()
    assert backend.cover_own(widget) is True
    server.refuse_only = refused
    seen = []

    class Watch(QObject):
        def eventFilter(self, _object, event):  # noqa: N802
            if event.type() in (QEvent.Hide, QEvent.Show):
                seen.append(event.type())
            return False

    watch = Watch()
    widget.installEventFilter(watch)
    backend.uncover_own(widget)
    widget.removeEventFilter(watch)
    assert seen == [QEvent.Hide, QEvent.Show] and widget.isVisible()  # never left invisible


def test_a_cover_without_finding_the_window_is_not_said_to_be_done(hypr, server, widget):
    server.clients = [client("0x0b0b", "firefox", "Inicio")]
    backend = hypr()
    widget.show()
    assert backend.cover_own(widget) is False
    assert server.dispatched() == []


def test_hiding_is_qt_hiding_not_a_workspace_of_hyprland(hypr, server, widget):
    own_window(server)
    backend = hypr()
    backend.show_own(widget)
    assert widget.isVisible() and not backend.is_own_hidden(widget)
    backend.hide_own(widget)
    assert not widget.isVisible() and not widget.isMinimized() and backend.is_own_hidden(widget)
    assert not matching(server.dispatched(), "special|minimize")
    before = len(server.dispatched())
    backend.show_own(widget)
    assert widget.isVisible()
    assert wait_for(lambda: matching(server.dispatched()[before:], f"focus.*{OWN}"))


# ------------------------------------------------------------ when Hyprland does not answer
def test_a_socket_that_never_answers_does_not_freeze_the_window(hypr, server, widget):
    own_window(server)
    backend = hypr()
    server.hang = True
    widget.show()
    for call in (
        lambda: backend.cover_own(widget),
        lambda: backend.uncover_own(widget),
        lambda: backend.show_own(widget),
        lambda: backend.place_own(widget, (1, 2)),
        backend.own_position,
        lambda: backend.activate_app("firefox"),
    ):
        start = time.monotonic()
        call()
        assert time.monotonic() - start < 5  # the limit is 0.5 s a request; without one this never ends
    assert backend.cover_own(widget) is False and backend.activate_app("firefox") is False
    assert backend.own_position() is None
    backend.hide_own(widget)
    assert not widget.isVisible()


def test_without_the_sockets_the_app_still_opens_and_hides(hypr, server, widget):
    server.close()
    backend = hypr(started=False)
    backend.show_own(widget)
    backend.place_own(widget, (1, 2))
    assert widget.isVisible()
    assert backend.activate_app("firefox") is False and backend.cover_own(widget) is False
    assert backend.own_position() is None
    backend.refresh_front()
    backend.hide_own(widget)
    assert not widget.isVisible()


def test_it_listens_again_after_losing_the_events(hypr, server, widget):
    server.active = client("0x0b0b", "firefox", "Inicio", pid=4001)
    backend = hypr()
    first = server.listeners
    server.drop()
    settle(0.1)
    backend.show_own(widget)  # if not at once, at the next thing the user does
    in_a_thread(backend.refresh_front)
    assert wait_for(lambda: server.listeners > first and server.connected())
    active_window.update_from_kwin("null")
    server.emit("activewindowv2>>b0b\n")
    assert wait_for(lambda: front() and front().app == "firefox")


def test_a_server_that_closes_at_once_is_not_retried_in_a_loop(hypr, server):
    server.slam = True
    hypr(started=False)
    settle(0.5)
    assert server.listeners <= 3


def active_timers() -> set[int]:
    return {id(o) for o in gc.get_objects() if isinstance(o, QTimer) and shiboken6.isValid(o) and o.isActive()}


def test_at_rest_there_are_no_timers_and_no_polling(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", pid=4001)
    before = active_timers()
    hypr()
    assert wait_for(lambda: not active_timers() - before)
    asked, listeners = len(server.requests), server.listeners
    settle(1.2)
    assert (len(server.requests), server.listeners) == (asked, listeners)


def test_after_stopping_nothing_is_heard(hypr, server):
    server.active = client("0x0b0b", "firefox", "Inicio", pid=4001)
    backend = hypr()
    active_window.update_from_kwin("null")
    backend.stop()
    asked = len(server.requests)
    server.emit("activewindowv2>>b0b\n")
    settle(0.3)
    assert front() is None and len(server.requests) == asked


# ------------------------------------------------------------ captures: slurp and grim
def fake_shooters(tmp_path, monkeypatch, slurp='echo "10,20 300x200"', grim_fails=False):
    """`slurp` and `grim` in the PATH; returns the file where grim leaves its arguments, one per line."""
    from PySide6.QtGui import QColor, QImage

    folder = tmp_path / "shooters"
    folder.mkdir(exist_ok=True)
    shot = QImage(30, 20, QImage.Format_RGB32)
    shot.fill(QColor("red"))
    assert shot.save(str(folder / "shot.png"))
    args = folder / "grim-args"
    program(folder / "slurp", slurp)
    end = "exit 1" if grim_fails else f'for last; do :; done; cp "{folder}/shot.png" "$last"'
    program(folder / "grim", f'printf "%s\\n" "$@" > "{args}"\n{end}')
    program(folder / "spectacle", f'echo spectacle > "{args}"; exit 1')
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Hyprland")
    return args


def grim_args(args_file) -> list[str]:
    *flags, target = args_file.read_text().splitlines()
    assert not os.path.exists(target)  # nothing left behind
    return flags


def choose_a_region():
    region = capture.RegionCapture()
    got = []
    region.done.connect(got.append)
    region.start()
    assert wait_for(lambda: got, 20)
    settle()
    assert len(got) == 1
    return got[0]


def test_a_zone_is_chosen_with_slurp_and_taken_with_grim(qapp, tmp_path, monkeypatch):
    args = fake_shooters(tmp_path, monkeypatch)
    image = choose_a_region()
    assert (image.width(), image.height()) == (30, 20)
    assert grim_args(args) == ["-g", "10,20 300x200"]


def test_cancelling_slurp_captures_nothing(qapp, tmp_path, monkeypatch):
    args = fake_shooters(tmp_path, monkeypatch, slurp="exit 1")
    assert choose_a_region().isNull() and not args.exists()


def test_a_grim_that_fails_gives_no_image(qapp, tmp_path, monkeypatch):
    fake_shooters(tmp_path, monkeypatch, grim_fails=True)
    assert choose_a_region().isNull()


@pytest.mark.parametrize("output", ['1,2 3x4"; touch PWN; "', "$(touch PWN) 1x1", "-o PWN", "1,2 3x4\n`touch PWN`"])
def test_what_slurp_prints_never_reaches_a_shell(qapp, tmp_path, monkeypatch, output):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "said").write_text(output)
    args = fake_shooters(tmp_path, monkeypatch, slurp=f'cat "{tmp_path}/said"')
    choose_a_region()
    assert not (tmp_path / "PWN").exists()
    if args.exists():  # refused, or handed over whole as the one value of -g
        flags = args.read_text().splitlines()
        assert flags[0] == "-g" and "\n".join(flags[1:-1]) in output.strip()  # no last element: grim's file


def test_the_window_in_front_is_cut_by_grim(qapp, tmp_path, monkeypatch):
    args = fake_shooters(tmp_path, monkeypatch)
    info = WindowInfo("firefox", "Inicio", 4001, geometry=(40, 50, 640, 480))
    image = asyncio.run(capture.grab("window", info))
    assert image is not None and not image.isNull()
    assert grim_args(args) == ["-g", "40,50 640x480"]


def test_without_knowing_where_the_window_is_nothing_is_captured(qapp, tmp_path, monkeypatch):
    args = fake_shooters(tmp_path, monkeypatch)
    assert asyncio.run(capture.grab("window", WindowInfo("firefox", "Inicio", 4001))) is None
    assert not args.exists()  # never the whole screen in its place


def test_the_whole_screen(qapp, tmp_path, monkeypatch):
    args = fake_shooters(tmp_path, monkeypatch)
    assert asyncio.run(capture.grab("screen")) is not None
    assert grim_args(args) == []
