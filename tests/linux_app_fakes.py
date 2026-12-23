"""Fake Linux desktops for the tests of the app: none needs Linux, D-Bus, GNOME, Hyprland or a distro.

The modules of the new code are imported inside the functions, so that each test fails on its own.
"""

import builtins
import io
import json
import os
import queue
import re
import selectors
import shutil
import socket
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject
from PySide6.QtDBus import QDBusConnection, QDBusError, QDBusPendingCall

# name -> environment
DESKTOPS = {
    "kde": {"XDG_CURRENT_DESKTOP": "KDE"},
    "gnome": {"XDG_CURRENT_DESKTOP": "GNOME"},
    "hyprland": {"XDG_CURRENT_DESKTOP": "Hyprland", "HYPRLAND_INSTANCE_SIGNATURE": "no-such-instance"},
    "other": {"XDG_CURRENT_DESKTOP": "X-Cinnamon"},
}
NOT_KDE = ("gnome", "hyprland", "other")


def set_env(monkeypatch, desktop: str) -> dict:
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    for name, value in DESKTOPS[desktop].items():
        monkeypatch.setenv(name, value)
    return dict(os.environ)


def install_backend(monkeypatch, instance):
    """Whoever in the app asks for the window backend gets this one."""
    import sys

    from claude_panel.system import window_backend

    def backend(env=None):
        return instance

    real = window_backend.backend
    monkeypatch.setattr(window_backend, "backend", backend)
    for name, module in list(sys.modules.items()):  # modules that did `from window_backend import backend`
        if name.startswith("claude_panel.") and getattr(module, "backend", None) is real:
            monkeypatch.setattr(module, "backend", backend)
    return instance


def use_desktop(monkeypatch, desktop: str, tmp_path=None):
    """The app runs on that desktop, with its real backend (and nothing there to answer it)."""
    env = set_env(monkeypatch, desktop)
    if tmp_path is not None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        env["XDG_RUNTIME_DIR"] = str(tmp_path)
    from claude_panel.system import window_backend

    return install_backend(monkeypatch, window_backend.backend(env))


def fake_os_release(monkeypatch, tmp_path, text: str | None) -> None:
    """What /etc/os-release says, for whoever reads it (None: there is none)."""
    fake = tmp_path / "os-release"
    if text is None:
        fake.unlink(missing_ok=True)
    else:
        fake.write_text(text, encoding="utf-8")
    names = ("/etc/os-release", "/usr/lib/os-release")

    def redirect(path):
        return str(fake) if isinstance(path, (str, os.PathLike)) and os.fspath(path) in names else path

    real_open, real_stat = io.open, os.stat

    def opened(file, *args, **kwargs):
        return real_open(redirect(file), *args, **kwargs)

    def stat(path, *args, **kwargs):
        return real_stat(redirect(path), *args, **kwargs)

    monkeypatch.setattr(io, "open", opened)
    monkeypatch.setattr(builtins, "open", opened)
    monkeypatch.setattr(os, "stat", stat)


OS_RELEASES = {
    "fedora": 'NAME="Fedora Linux"\nID=fedora\nVERSION_ID=44\nPRETTY_NAME="Fedora Linux 44"\n',
    "debian": 'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\nVERSION_ID="26.04"\nPRETTY_NAME="Ubuntu 26.04"\n',
    "arch": 'NAME="Arch Linux"\nID=arch\nPRETTY_NAME="Arch Linux"\n',
    "suse": 'NAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n',
}


class FakeBackend:
    """A window backend that only takes notes; it shows and hides the widget as a real one would."""

    def __init__(self, kind="gnome", missing=(), position=None, covers=True, activates=True):
        self.kind, self.missing = kind, missing
        self.position, self.covers, self.activates = position, covers, activates
        self.calls: list[tuple] = []
        self.hidden = False
        self.on_activate = None

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]

    def args(self, name: str) -> list[tuple]:
        return [call[1:] for call in self.calls if call[0] == name]

    def start(self, app, endpoint):
        self.calls.append(("start",))
        return True

    def stop(self):
        self.calls.append(("stop",))

    def show_own(self, window):
        self.calls.append(("show_own",))
        self.hidden = False
        window.show()

    def hide_own(self, window):
        self.calls.append(("hide_own",))
        self.hidden = True
        window.hide()

    def is_own_hidden(self, window):
        return self.hidden

    def place_own(self, window, saved):
        self.calls.append(("place_own", None if saved is None else tuple(saved)))

    def own_position(self):
        self.calls.append(("own_position",))
        return self.position

    def cover_own(self, window):
        self.calls.append(("cover_own",))
        return self.covers

    def uncover_own(self, window):
        self.calls.append(("uncover_own",))

    def refresh_front(self):
        self.calls.append(("refresh_front", threading.current_thread()))

    def activate_app(self, name):
        self.calls.append(("activate_app", name, threading.current_thread()))
        if self.on_activate:
            self.on_activate(name)
        return self.activates


# ------------------------------------------------------------ Hyprland: its two sockets
def client(address: str, cls: str, title: str, *, at=(10, 20), size=(800, 600), pid=4000, **more) -> dict:
    return {
        "address": address,
        "mapped": True,
        "hidden": False,
        "at": list(at),
        "size": list(size),
        "workspace": {"id": 1, "name": "1"},
        "floating": False,
        "pinned": False,
        "monitor": 0,
        "class": cls,
        "title": title,
        "initialClass": cls,
        "initialTitle": title,
        "pid": pid,
        "focusHistoryID": 1,
    } | more


MONITOR = {
    "id": 0,
    "name": "DP-1",
    "x": 0,
    "y": 0,
    "width": 1920,
    "height": 1080,
    "scale": 1.0,
    "transform": 0,
    "reserved": [0, 0, 0, 0],
    "focused": True,
    "activeWorkspace": {"id": 1, "name": "1"},
}


class FakeHyprland:
    """.socket.sock (requests) and .socket2.sock (events) of a Hyprland that is not there, served by a thread.

    `provider`: what j/status says (None: it does not know that request, as 0.54). `hang`: it never answers.
    `refuse`: every dispatch fails. `slam`: it closes each events connection at once.
    """

    def __init__(self, provider="lua", version="0.57.2"):
        self.provider, self.version = provider, version
        self.clients: list = []
        self.active: object = {}
        self.requests: list[str] = []
        self.hang = self.refuse = self.slam = False
        self.refuse_only = ""  # a regex: only those dispatches fail
        self.listeners = 0  # events connections accepted so far
        self.runtime = Path(tempfile.mkdtemp(prefix="hy", dir="/tmp"))  # a unix socket path must be short
        self.folder = self.runtime / "hypr" / "s"
        self.folder.mkdir(parents=True)
        self._events: list[socket.socket] = []
        self._held: list[socket.socket] = []
        self._lock = threading.Lock()
        self._running = True
        self._selector = selectors.DefaultSelector()
        for name, handler in ((".socket.sock", self._request), (".socket2.sock", self._listener)):
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(self.folder / name))
            server.listen(64)
            self._selector.register(server, selectors.EVENT_READ, handler)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        # events leave from a thread of their own: whoever reads them may be the test's own event loop
        self._outbox: queue.Queue = queue.Queue()
        self._sender = threading.Thread(target=self._send, daemon=True)
        self._sender.start()

    @property
    def env(self) -> dict:
        return {
            "XDG_CURRENT_DESKTOP": "Hyprland",
            "HYPRLAND_INSTANCE_SIGNATURE": "s",
            "XDG_RUNTIME_DIR": str(self.runtime),
        }

    def close(self) -> None:
        if not self._running:
            return
        self._running = False
        self._thread.join(5)
        for key in list(self._selector.get_map().values()):
            key.fileobj.close()
        self.drop()  # unblocks a send that nobody is reading
        self._outbox.put(None)
        self._sender.join(5)
        for conn in self._held:
            conn.close()
        self._selector.close()
        shutil.rmtree(self.runtime, ignore_errors=True)

    def emit(self, data: str) -> None:
        """Raw text on the events socket (lines are `EVENT>>DATA\\n`), in order, to who listens now. Does not wait."""
        with self._lock:
            self._outbox.put((data.encode(), list(self._events)))

    def _send(self) -> None:
        while (item := self._outbox.get()) is not None:
            data, listeners = item
            for conn in listeners:
                try:
                    conn.sendall(data)  # without the lock: it blocks until it is read
                except OSError:
                    with self._lock:
                        if conn in self._events:
                            self._events.remove(conn)

    def drop(self) -> None:
        """Close the events connections, as a compositor that restarts its socket."""
        with self._lock:
            for conn in self._events:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                conn.close()
            self._events.clear()

    def connected(self) -> int:
        with self._lock:
            return len(self._events)

    def dispatched(self) -> list[str]:
        return [r for r in list(self.requests) if not r.startswith("j/")]

    def _serve(self) -> None:
        while self._running:
            for key, _ in self._selector.select(0.02):
                conn, _address = key.fileobj.accept()
                key.data(conn)

    def _listener(self, conn) -> None:
        with self._lock:
            self.listeners += 1
            if self.slam:
                conn.close()
            else:
                self._events.append(conn)

    def _request(self, conn) -> None:
        conn.settimeout(2)
        try:
            request = conn.recv(65536).decode(errors="replace")
        except OSError:
            conn.close()
            return
        if request.startswith("[[BATCH]]"):
            parts = [part.strip() for part in request[9:].split(";") if part.strip()]
        else:
            parts = [request]
        parts = [part.lstrip("/") for part in parts if part]
        self.requests += parts
        if self.hang:
            self._held.append(conn)
            return
        try:
            conn.sendall("\n\n\n".join(self._answer(part) for part in parts).encode())
        except OSError:
            pass
        conn.close()

    def _answer(self, request: str) -> str:
        if request == "j/status":
            return json.dumps({"configProvider": self.provider}) if self.provider else "unknown request"
        if request == "j/version":
            return json.dumps({"tag": f"v{self.version}", "version": self.version})
        if request == "j/clients":
            return json.dumps(self.clients)
        if request == "j/activewindow":
            return json.dumps(self.active)
        if request == "j/monitors":
            return json.dumps([MONITOR])
        if request == "j/binds":
            return "[]"
        refused = self.refuse or (self.refuse_only and re.search(self.refuse_only, request))
        return "error: no" if refused else "ok"


# ------------------------------------------------------------ GNOME: the session bus and the extension
class _Interface:
    def __init__(self, bus):
        self.bus = bus

    def isServiceRegistered(self, _name):  # noqa: N802
        class Reply:
            def value(_self):  # noqa: N805
                return self.bus.extension

        return Reply()


class FakeBus(QObject):
    """QDBusConnection.sessionBus() with (or without) the extension of Estrela inside gnome-shell."""

    def __init__(self, monkeypatch, extension=True, activates=True):
        super().__init__()
        self.extension, self.activates = extension, activates
        self.calls: list[dict] = []
        monkeypatch.setattr(QDBusConnection, "sessionBus", staticmethod(lambda: self))

    def members(self) -> list[str]:
        return [call["member"] for call in self.calls]

    def of(self, member: str) -> list[dict]:
        return [call for call in self.calls if call["member"] == member]

    def isConnected(self):  # noqa: N802
        return True

    def baseService(self):  # noqa: N802
        return ":1.7"

    def interface(self):
        return _Interface(self)

    def registerService(self, _name):  # noqa: N802
        return True

    def registerObject(self, *_args):  # noqa: N802
        return True

    def connect(self, *_args):
        return True

    def disconnect(self, *_args):
        return True

    def _reply(self, message, how: str, timeout: int):
        self.calls.append(
            {
                "service": message.service(),
                "path": message.path(),
                "member": message.member(),
                "args": message.arguments(),
                "how": how,
                "timeout": timeout,
                "thread": threading.current_thread(),
            }
        )
        if not self.extension:
            return message.createErrorReply(QDBusError.ErrorType.UnknownObject, "no such object")
        if message.member() == "Version":
            return message.createReply(1)
        if message.member() == "Activate":
            return message.createReply(self.activates)
        return message.createReply()

    def call(self, message, _mode=None, timeout=-1):
        return self._reply(message, "sync", timeout)

    def asyncCall(self, message, timeout=-1):  # noqa: N802
        return QDBusPendingCall.fromCompletedCall(self._reply(message, "async", timeout))

    def send(self, message):
        self._reply(message, "async", -1)
        return True
