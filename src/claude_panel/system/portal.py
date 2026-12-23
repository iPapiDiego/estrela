"""Captures through the Screenshot portal (GNOME and desktops without their own tool).

`request` is the only part that talks D-Bus: it registers the app and asks for the screenshot on the same
connection, in the window thread (where the signals arrive), and can be awaited from any other thread.
"""

import asyncio
import contextlib
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import SLOT, QCoreApplication, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher

from claude_panel import config

SERVICE = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
SCREENSHOT = "org.freedesktop.portal.Screenshot"
REQUEST = "org.freedesktop.portal.Request"
REGISTRY = "org.freedesktop.host.portal.Registry"
ANSWER_TIMEOUT_S = 180.0  # the user may be choosing a region, or reading the permission question
FAILED = 2  # the portal's "ended in some other way"


def _discard(code: int, uri) -> None:
    """A capture that nobody waits for any more (stopped, or out of time): it is not left in Pictures."""
    path = _local_file(uri) if code == 0 else None
    if path is not None:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


def _finish(future: asyncio.Future, result: tuple) -> None:
    if future.done():
        _discard(*result)
    else:
        future.set_result(result)


class _Call(QObject):
    """One request: what the portal answers to it."""

    def __init__(self, parent: "_Portal", path: str, done):
        super().__init__(parent)
        self.path, self._done = path, done

    @Slot("uint", "QVariantMap")
    def response(self, code, results) -> None:
        self.finish(int(code), results.get("uri", ""))

    def failed(self, watcher) -> None:
        if watcher.isError():
            self.finish(FAILED, "")

    def finish(self, code: int, uri) -> None:
        done, self._done = self._done, None
        if done is None:
            return
        QDBusConnection.sessionBus().disconnect(
            SERVICE, self.path, REQUEST, "Response", self, SLOT("response(uint,QVariantMap)")
        )
        done(code, uri)
        self.deleteLater()


class _Portal(QObject):
    asked = Signal(bool, object)  # interactive, done(code, uri): queued to the window thread

    def __init__(self):
        super().__init__()
        self._registered = False
        self.asked.connect(self._ask)

    @Slot(bool, object)
    def _ask(self, interactive: bool, done) -> None:
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            done(FAILED, "")
            return
        if not self._registered:  # before any other call to the portal; an old one does not know it
            self._registered = True
            message = QDBusMessage.createMethodCall(SERVICE, PATH, REGISTRY, "Register")
            message.setArguments([config.APP_ID, {}])
            bus.asyncCall(message)
        token = f"estrela{uuid.uuid4().hex}"
        sender = bus.baseService().lstrip(":").replace(".", "_")
        call = _Call(self, f"{PATH}/request/{sender}/{token}", done)
        # listening before asking: the answer cannot be lost
        bus.connect(SERVICE, call.path, REQUEST, "Response", call, SLOT("response(uint,QVariantMap)"))
        message = QDBusMessage.createMethodCall(SERVICE, PATH, SCREENSHOT, "Screenshot")
        message.setArguments(["", {"handle_token": token, "interactive": bool(interactive)}])
        watcher = QDBusPendingCallWatcher(bus.asyncCall(message), call)
        watcher.finished.connect(call.failed)


_portal: _Portal | None = None


async def request(interactive: bool) -> tuple[int, str]:
    """(response, uri) of one Screenshot call; response 0 is a capture taken."""
    global _portal
    if _portal is None:
        _portal = _Portal()
        _portal.moveToThread(QCoreApplication.instance().thread())
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def done(code: int, uri) -> None:
        try:
            loop.call_soon_threadsafe(_finish, future, (code, uri))
        except RuntimeError:  # the thread that asked has ended, and its loop with it
            _discard(code, uri)

    _portal.asked.emit(interactive, done)
    return await asyncio.wait_for(future, ANSWER_TIMEOUT_S)


def _local_file(uri) -> Path | None:
    """The file of a local file:// URI; None for anything else (a link is not followed)."""
    if not isinstance(uri, str):
        return None
    try:
        parts = urlsplit(uri)
        if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
            return None
        path = Path(unquote(parts.path))
        return path if path.is_absolute() and path.is_file() and not path.is_symlink() else None
    except (ValueError, OSError):
        return None


async def screenshot(interactive: bool) -> Path | None:
    """The file of a new capture, which the caller reads and deletes; None if cancelled, denied or failed."""
    try:
        code, uri = await request(interactive)
    except (OSError, RuntimeError, TimeoutError):
        return None
    return _local_file(uri) if code == 0 else None
