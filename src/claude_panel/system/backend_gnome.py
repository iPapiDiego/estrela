"""GNOME (Wayland): our shell extension (gnome-extension/) does what an app cannot.

It reports the window in front and where the panel is through window_dbus.py, as the KWin script does. Here are
only the requests to it: typed D-Bus values, never code. Without the extension this behaves as an unknown desktop.
"""

from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage
from PySide6.QtWidgets import QWidget

from claude_panel.system import desktop
from claude_panel.system.window_backend import WindowBackend

SHELL = "org.gnome.Shell"
PATH = "/io/github/claudepanel/Shell"
INTERFACE = "io.github.claudepanel.Shell"
CALL_TIMEOUT_MS = 500  # the longest the window thread waits for the shell
ACTIVATE_TIMEOUT_MS = 2000  # from a worker thread
MISSING = (
    "La extensión de GNOME de Estrela no está activa: no puedo colocar la ventana ni dejarla encima, ver qué app "
    "tienes delante ni traer otras apps al frente. Si la acabas de instalar, cierra la sesión y vuelve a entrar."
)


class GnomeBackend(WindowBackend):
    kind = desktop.GNOME
    _available: bool | None = None  # None: not asked yet

    @property
    def missing(self) -> tuple[str, ...]:
        return () if self._ready() else (MISSING,)

    def start(self, app, endpoint) -> bool:
        self._available = None
        return self._ready()

    def show_own(self, window: QWidget) -> None:
        if not self._available:
            self._available = None  # enabled since the app started
        ready = self._ready()
        if not ready:
            self._hide_if_behind(window)  # nobody to raise it: as on an unknown desktop
        window.showNormal()
        window.activateWindow()
        if ready:
            self._send("ShowOwn")

    def place_own(self, window: QWidget, saved: tuple[int, int] | None) -> None:
        if self._ready():
            x, y = saved or (0, 0)
            self._send("PlaceOwn", saved is not None, int(x), int(y))

    def own_position(self) -> tuple[int, int] | None:
        return None  # the extension reports it when a move ends (SavePosition)

    def cover_own(self, window: QWidget) -> bool:
        return self._ready() and self._call("CoverOwn", True, timeout=CALL_TIMEOUT_MS) is not None

    def uncover_own(self, window: QWidget) -> None:
        if self._ready():
            self._send("CoverOwn", False)

    def activate_app(self, name: str) -> bool:
        if not self._ready():
            return False
        answer = self._call("Activate", name, timeout=ACTIVATE_TIMEOUT_MS)
        return bool(answer) and answer[0] is True

    def _ready(self) -> bool:
        if self._available is None:
            connected = QDBusConnection.sessionBus().isConnected()
            self._available = connected and self._call("Version", timeout=CALL_TIMEOUT_MS) is not None
        return self._available

    @staticmethod
    def _message(method: str, args: tuple) -> QDBusMessage:
        message = QDBusMessage.createMethodCall(SHELL, PATH, INTERFACE, method)
        message.setArguments(list(args))
        return message

    def _call(self, method: str, *args, timeout: int) -> list | None:
        """What the extension answers, or None if it did not."""
        reply = QDBusConnection.sessionBus().call(self._message(method, args), QDBus.CallMode.Block, timeout)
        return reply.arguments() if reply.type() == QDBusMessage.MessageType.ReplyMessage else None

    def _send(self, method: str, *args) -> None:
        QDBusConnection.sessionBus().asyncCall(self._message(method, args), CALL_TIMEOUT_MS)
