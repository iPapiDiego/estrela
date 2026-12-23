"""What the app asks of the desktop about windows: its own one and the one in front (Linux only).

`WindowBackend` itself is the backend of a desktop we cannot talk to: the window is shown and hidden by Qt, and
`missing` says what cannot be done. Only the module of the desktop in use is imported; macOS imports none.
"""

import os
from collections.abc import Mapping

from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QWidget

from claude_panel.core import window_size
from claude_panel.system import desktop


def _x11() -> bool:
    """On X11 an app may place its own window and keep it above; on Wayland it may not."""
    return QGuiApplication.platformName() == "xcb"


class WindowBackend:
    kind = desktop.OTHER

    def __init__(self, env: Mapping[str, str] | None = None):
        self._window: QWidget | None = None

    @property
    def missing(self) -> tuple[str, ...]:
        """What this desktop cannot do, to say it in Ajustes."""
        lines = ["No puedo ver qué app tienes delante ni traer otras apps al frente."]
        if not _x11():
            lines.append("No puedo dejar la ventana encima de las demás ni recordar dónde la dejaste.")
        return tuple(lines)

    def start(self, app, endpoint) -> bool:
        """Watch the window in front; False if it cannot."""
        return False

    def stop(self) -> None:
        pass

    def show_own(self, window: QWidget) -> None:
        """Show our window and give it the focus."""
        self._window = window
        if _x11():
            self._keep_above(window)
        self._hide_if_behind(window)
        window.showNormal()
        window.activateWindow()

    def hide_own(self, window: QWidget) -> None:
        window.hide()  # minimizing does nothing on some compositors

    def is_own_hidden(self, window: QWidget) -> bool:
        return not window.isVisible()

    def place_own(self, window: QWidget, saved: tuple[int, int] | None) -> None:
        """Where it was left (else docked top-right) and above the rest."""
        self._window = window
        if not _x11():
            return
        self._keep_above(window)
        screens = QGuiApplication.screens()
        areas = [screen.availableGeometry().getRect() for screen in screens]
        pointer = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        current = screens.index(pointer) if pointer in screens else 0
        window.move(*window_size.place(saved, (window.width(), window.height()), areas, current))

    def own_position(self) -> tuple[int, int] | None:
        """Where our window is now; None if it cannot be known."""
        window = self._window
        if window is None or not _x11() or not window.isVisible():
            return None
        return window.x(), window.y()

    def cover_own(self, window: QWidget) -> bool:
        """Take it out of a capture without taking the focus; False if the caller has to hide it."""
        return False

    def uncover_own(self, window: QWidget) -> None:
        pass

    def refresh_front(self) -> None:
        """Ask again for the window in front, from a worker thread, before a capture."""

    def activate_app(self, name: str) -> bool:
        """Bring another app to the front, from a worker thread; False if it cannot."""
        return False

    @staticmethod
    def _hide_if_behind(window: QWidget) -> None:
        """Wayland does not let an app raise its window: one on screen without the focus is hidden first, so that
        showing it makes a new one, which the desktop brings forward."""
        if not _x11() and window.isVisible() and not window.isActiveWindow():
            window.hide()

    @staticmethod
    def _keep_above(window: QWidget) -> None:
        if window.windowFlags() & Qt.WindowStaysOnTopHint:
            return
        visible = window.isVisible()
        window.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        if visible:  # changing a flag hides the window
            window.show()


_instances: dict[tuple, WindowBackend] = {}


def _make(kind: str, env: Mapping[str, str]) -> WindowBackend:
    if kind == desktop.KDE:
        from claude_panel.system.backend_kde import KdeBackend

        return KdeBackend(env)
    if kind == desktop.GNOME:
        from claude_panel.system.backend_gnome import GnomeBackend

        return GnomeBackend(env)
    if kind == desktop.HYPRLAND:
        from claude_panel.system.backend_hyprland import HyprlandBackend

        return HyprlandBackend(env)
    return WindowBackend(env)


def backend(env: Mapping[str, str] | None = None) -> WindowBackend:
    """The backend of the desktop: one for the app; with `env`, a new one for that environment."""
    if env is not None:
        return _make(desktop.detect(env), env)
    kind = desktop.detect()
    key = (kind, os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"), os.environ.get("XDG_RUNTIME_DIR"))
    if key not in _instances:
        _instances[key] = _make(kind, os.environ)
    return _instances[key]
