"""Hyprland, through its two sockets: requests (.socket.sock) and events (.socket2.sock).

A dispatcher runs as Lua or as a command of Hyprland, so what goes there is only fixed templates with window
addresses (checked against `_ADDRESS`) and numbers: never a title, a class or a name. Events are read as they come,
with no timers and no polling; every request has a deadline.
"""

import json
import math
import os
import re
import socket
import threading
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QWidget

from claude_panel import config
from claude_panel.core import window_size
from claude_panel.system import active_window, bundle, desktop
from claude_panel.system.active_window import WindowInfo
from claude_panel.system.window_backend import WindowBackend

REQUEST_TIMEOUT_S = 0.45  # all the requests of one call together
CONNECT_MS = 200
MAX_ANSWER = 4 * 1024 * 1024
MAX_EVENT = 64 * 1024  # a longer line is dropped whole
LUA_SINCE = (0, 57)  # from here there is only Lua; before, j/status says which one is in use
MISSING = "No puedo hablar con Hyprland: no puedo colocar la ventana, ver qué app tienes delante ni traer otras."
_ADDRESS = re.compile(r"0x[0-9a-f]+")


def _address(value) -> str | None:
    return value if isinstance(value, str) and _ADDRESS.fullmatch(value) else None


def _same(address: str, number: str) -> bool:
    """Whether the hex digits of an event (no "0x") name that address."""
    return _address(f"0x{number}") is not None and int(number, 16) == int(address, 16)


def _numbers(value) -> tuple[int, int] | None:
    """A pair like "at" or "size", or None if it is anything else."""
    if not isinstance(value, list) or len(value) != 2:
        return None
    if not all(type(item) in (int, float) and math.isfinite(item) for item in value):
        return None
    return int(value[0]), int(value[1])


def _own(client: dict) -> bool:
    return client.get("pid") == os.getpid() or client.get("class") == config.APP_ID


def _window(data) -> tuple[str, WindowInfo] | None:
    """(address, window) of what j/activewindow or j/clients says of one; None if it makes no sense."""
    if not isinstance(data, dict):
        return None
    address, at, size = _address(data.get("address")), _numbers(data.get("at")), _numbers(data.get("size"))
    pid = data.get("pid")
    if address is None or at is None or size is None or type(pid) is not int:
        return None
    info = WindowInfo(str(data.get("class") or ""), str(data.get("title") or ""), pid, geometry=(*at, *size))
    return address, info


def _area(monitor: dict) -> tuple[int, int, int, int] | None:
    """The usable rectangle of a monitor in layout pixels (scaled, rotated, without the bars)."""
    try:
        width, height = (monitor[key] / monitor.get("scale", 1) for key in ("width", "height"))
        if monitor.get("transform", 0) % 2:
            width, height = height, width
        left, top, right, bottom = monitor.get("reserved") or (0, 0, 0, 0)
        x, y = monitor["x"] + left, monitor["y"] + top
        return int(x), int(y), int(width - left - right), int(height - top - bottom)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


class _Events(QObject):
    """The sockets read in the window thread: the events, and the one question they lead to."""

    def __init__(self, backend: "HyprlandBackend", parent: QObject | None):
        super().__init__(parent)
        self._backend = backend
        self._buffer = b""
        self._skipping = False  # in the middle of a line too long to keep
        self._query: QLocalSocket | None = None
        self._answer = b""
        self.socket = QLocalSocket(self)
        self.socket.readyRead.connect(self._read)

    def listen(self) -> bool:
        """Connect (again, if it was lost)."""
        if self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            return True
        self._buffer, self._skipping = b"", False
        self.socket.abort()
        self.socket.connectToServer(str(self._backend.folder / ".socket2.sock"))
        return self.socket.waitForConnected(CONNECT_MS)

    def close(self) -> None:
        self._drop_query()
        self.socket.readyRead.disconnect(self._read)
        self.socket.abort()
        self.deleteLater()

    def _read(self) -> None:
        data = bytes(self.socket.readAll())
        if self._skipping:
            _, newline, data = data.partition(b"\n")
            if not newline:
                return
            self._skipping = False
        *lines, self._buffer = (self._buffer + data).split(b"\n")
        if len(self._buffer) > MAX_EVENT:
            self._buffer, self._skipping = b"", True
        changed = False
        for line in lines:
            if len(line) <= MAX_EVENT:
                changed = self._backend.on_event(line.decode(errors="replace")) or changed
        if changed:
            self.ask_front()

    def ask_front(self) -> None:
        """j/activewindow without blocking; a newer question replaces the one still waiting."""
        self._drop_query()
        query = self._query = QLocalSocket(self)
        self._answer = b""
        query.connected.connect(self._send_query)
        query.readyRead.connect(self._read_answer)
        query.disconnected.connect(self._answered)
        query.connectToServer(str(self._backend.folder / ".socket.sock"))

    def _send_query(self) -> None:
        self._query.write(b"j/activewindow")

    def _read_answer(self) -> None:
        self._answer += bytes(self._query.readAll())
        if len(self._answer) > MAX_ANSWER:
            self._drop_query()

    def _answered(self) -> None:
        answer = self._answer + bytes(self._query.readAll())
        self._drop_query()
        try:
            data = json.loads(answer)
        except (ValueError, RecursionError):
            data = None
        self._backend.on_front(data)

    def _drop_query(self) -> None:
        query, self._query = self._query, None
        if query is not None:
            query.blockSignals(True)
            query.abort()
            query.deleteLater()


class HyprlandBackend(WindowBackend):
    kind = desktop.HYPRLAND

    def __init__(self, env: Mapping[str, str] | None = None):
        super().__init__(env)
        env = os.environ if env is None else env
        runtime, signature = env.get("XDG_RUNTIME_DIR"), env.get("HYPRLAND_INSTANCE_SIGNATURE")
        self.folder = Path(runtime) / "hypr" / signature if runtime and signature else None
        self._syntax: str | None = None  # "lua" or "hyprlang", once known
        self._events: _Events | None = None
        self._lock = threading.Lock()  # the window in front is also asked for from worker threads
        self._front: tuple[str, WindowInfo] | None = None
        self._want_focus = False  # pending until Hyprland has our window (openwindow)
        self._want_place: tuple | None = None  # (saved position,) likewise

    @property
    def missing(self) -> tuple[str, ...]:
        there = self.folder is not None and (self.folder / ".socket.sock").exists()
        return () if there else (MISSING,)

    # ------------------------------------------------------------ watching
    def start(self, app, endpoint) -> bool:
        if self.folder is None:
            return False
        self._events = _Events(self, app if isinstance(app, QObject) else None)
        if not self._events.listen():
            return False
        self._lua_or_not(self._deadline())
        self._events.ask_front()
        return True

    def stop(self) -> None:
        events, self._events = self._events, None
        if events is not None:
            events.close()

    def _listen_again(self) -> None:
        """Lost events come back with the next thing the user does, never in a loop."""
        if self._events is not None:
            self._events.listen()

    def on_event(self, line: str) -> bool:
        """One "EVENT>>DATA" line; True if the window in front has to be asked for."""
        event, arrow, data = line.partition(">>")
        if not arrow:
            return False
        if event == "activewindowv2":
            return bool(_address(f"0x{data}"))
        if event == "windowtitlev2":
            number, comma, title = data.partition(",")
            with self._lock:
                if comma and self._front and _same(self._front[0], number):
                    self._front = (self._front[0], replace(self._front[1], title=title))
                    active_window.set_front(self._front[1])
        elif event == "closewindow":
            with self._lock:
                if self._front and _same(self._front[0], data):
                    self._set_front(None)
        elif event == "openwindow" and data.split(",")[2:3] == [config.APP_ID]:
            self._apply_pending()
        return False

    def on_front(self, data) -> None:
        """What j/activewindow answered after an event."""
        if isinstance(data, dict) and _own(data):
            return  # ours: the one under it is still what matters
        with self._lock:
            self._set_front(_window(data))

    def _set_front(self, front: tuple[str, WindowInfo] | None) -> None:
        self._front = front
        active_window.set_front(front[1] if front else None)

    def refresh_front(self) -> None:
        """There is no event for a move or a resize: ask where the window is right before using it."""
        deadline = self._deadline()
        data = self._json("j/activewindow", deadline)
        if isinstance(data, dict) and data and not _own(data):
            with self._lock:
                self._set_front(_window(data))
            return
        with self._lock:
            last = self._front[0] if self._front else None
        if last is None:
            return
        # the panel (or nothing) has the focus: the last window, only if it is still on screen
        monitors = self._json("j/monitors", deadline)
        shown = [
            (monitor.get(key) or {}).get("id")
            for monitor in (monitors if isinstance(monitors, list) else [])
            if isinstance(monitor, dict)
            for key in ("activeWorkspace", "specialWorkspace")
        ]
        found = next((c for c in self._clients(deadline) if c["address"] == last), None)
        visible = found is not None and not found.get("hidden") and (found.get("workspace") or {}).get("id") in shown
        with self._lock:
            self._set_front(_window(found) if visible else None)

    # ------------------------------------------------------------ requests
    @staticmethod
    def _deadline() -> float:
        return time.monotonic() + REQUEST_TIMEOUT_S

    def _request(self, text: str, deadline: float) -> str | None:
        """What Hyprland answers; None if there is no Hyprland or it takes too long."""
        if self.folder is None:
            return None
        answer = b""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as link:
                link.settimeout(max(deadline - time.monotonic(), 0.001))
                link.connect(str(self.folder / ".socket.sock"))
                link.sendall(text.encode())
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or len(answer) > MAX_ANSWER:
                        return None
                    link.settimeout(left)
                    data = link.recv(65536)
                    if not data:
                        return answer.decode(errors="replace")
                    answer += data
        except OSError:
            return None

    def _json(self, request: str, deadline: float):
        try:
            return json.loads(self._request(request, deadline) or "")
        except (ValueError, RecursionError):
            return None

    def _lua_or_not(self, deadline: float) -> str | None:
        """The syntax of this Hyprland, asked until it answers once."""
        if self._syntax:
            return self._syntax
        answer = self._request("j/status", deadline)
        if answer is None:
            return None
        try:
            provider = json.loads(answer).get("configProvider")
        except (ValueError, RecursionError, AttributeError):
            provider = None
        if provider not in ("lua", "hyprlang"):  # 0.54 and older do not know j/status
            version = self._json("j/version", deadline)
            text = str(version.get("version") or version.get("tag") or "") if isinstance(version, dict) else ""
            found = re.search(r"(\d+)\.(\d+)", text)
            if not found:
                return None
            provider = "lua" if (int(found[1]), int(found[2])) >= LUA_SINCE else "hyprlang"
        self._syntax = provider
        return provider

    def _clients(self, deadline: float) -> list[dict]:
        """The windows of j/clients that have a usable address."""
        data = self._json("j/clients", deadline)
        clients = data if isinstance(data, list) else []
        return [c for c in clients if isinstance(c, dict) and c.get("mapped", True) and _address(c.get("address"))]

    def _own_client(self, deadline: float) -> dict | None:
        mine = [c for c in self._clients(deadline) if c.get("pid") == os.getpid() and c.get("class") == config.APP_ID]
        main = next((c for c in mine if c.get("title") == bundle.APP_NAME), None)  # not one of our dialogs
        return main or (mine[0] if mine else None)

    def _dispatch(self, lua: str, classic: str, deadline: float) -> bool:
        syntax = self._lua_or_not(deadline)
        if syntax is None:
            return False
        answer = self._request(f"dispatch {lua if syntax == 'lua' else classic}", deadline)
        return answer is not None and answer.strip() == "ok"

    def _focus(self, address: str, deadline: float) -> bool:
        return self._dispatch(
            f'hl.dsp.focus({{ window = "address:{address}" }})', f"focuswindow address:{address}", deadline
        )

    def _opacity(self, address: str, value: int, deadline: float) -> bool:
        """With the focus and without it (Hyprland paints each with its own property): both, or it is not done."""
        return all(
            self._dispatch(
                f'hl.dsp.window.set_prop({{ window = "address:{address}", prop = "{prop}", value = "{int(value)}" }})',
                f"setprop address:{address} {prop} {int(value)}",
                deadline,
            )
            for prop in ("opacity", "opacity_inactive")
        )

    # ------------------------------------------------------------ our own window
    def show_own(self, window: QWidget) -> None:
        window.showNormal()
        window.activateWindow()
        self._listen_again()
        self._want_focus = True
        self._apply_pending()

    def hide_own(self, window: QWidget) -> None:
        self._want_focus, self._want_place = False, None
        window.hide()
        self._listen_again()

    def place_own(self, window: QWidget, saved: tuple[int, int] | None) -> None:
        self._listen_again()
        self._want_place = (saved,)
        self._apply_pending()

    def _apply_pending(self) -> None:
        """Float, pin, move and focus our window as soon as Hyprland has it."""
        if not (self._want_focus or self._want_place):
            return
        deadline = self._deadline()
        client = self._own_client(deadline)
        if client is None:
            return  # not mapped yet: openwindow brings us back here
        address = client["address"]
        if self._want_place:
            saved, self._want_place = self._want_place[0], None
            self._place(client, saved, deadline)
        if self._want_focus:
            self._want_focus = False
            self._focus(address, deadline)

    def _place(self, client: dict, saved: tuple[int, int] | None, deadline: float) -> None:
        address = client["address"]
        window = f'window = "address:{address}"'
        self._dispatch(
            f'hl.dsp.window.float({{ {window}, action = "enable" }})', f"setfloating address:{address}", deadline
        )
        if self._lua_or_not(deadline) == "lua" or not client.get("pinned"):  # the classic `pin` toggles
            self._dispatch(f'hl.dsp.window.pin({{ {window}, action = "enable" }})', f"pin address:{address}", deadline)
        position = self._position_for(saved, _numbers(client.get("size")), deadline)
        if position is not None:
            x, y = int(position[0]), int(position[1])
            self._dispatch(
                f"hl.dsp.window.move({{ {window}, x = {x}, y = {y} }})",
                f"movewindowpixel exact {x} {y},address:{address}",
                deadline,
            )

    def _position_for(self, saved, size, deadline: float) -> tuple[int, int] | None:
        """The saved spot while its header is on a monitor; else the top-right of the one in use."""
        data = self._json("j/monitors", deadline)
        monitors = [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []
        areas = [(area, bool(m.get("focused"))) for m in monitors if (area := _area(m))]
        if not areas or size is None:
            return saved
        if saved and any(
            x <= saved[0] + size[0] // 2 < x + width and y <= saved[1] + 10 < y + height
            for (x, y, width, height), _ in areas
        ):
            return saved
        current = next((index for index, (_, focused) in enumerate(areas) if focused), 0)
        return window_size.place(None, size, [area for area, _ in areas], current)

    def own_position(self) -> tuple[int, int] | None:
        client = self._own_client(self._deadline())
        return _numbers(client.get("at")) if client else None

    def cover_own(self, window: QWidget) -> bool:
        deadline = self._deadline()
        client = self._own_client(deadline)
        return client is not None and self._opacity(client["address"], 0, deadline)

    def uncover_own(self, window: QWidget) -> None:
        deadline = self._deadline()
        client = self._own_client(deadline)
        if client is None or not self._opacity(client["address"], 1, deadline):
            window.hide()  # a new window comes back opaque: never leave ours invisible
            window.show()

    # ------------------------------------------------------------ other apps
    def activate_app(self, name: str) -> bool:
        """Focus the window of that app, by class or title (an exact match first); never ours."""
        target = name.strip().lower()
        if not target:
            return False
        deadline = self._deadline()
        found = None
        for client in self._clients(deadline):
            if _own(client):
                continue
            texts = [str(client.get(key) or "").lower() for key in ("class", "title")]
            if target in texts:
                found = client
                break
            if found is None and any(target in text for text in texts):
                found = client
        return found is not None and self._focus(found["address"], deadline)
