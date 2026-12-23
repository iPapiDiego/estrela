"""Gets the panel out of the way of a capture that Claude takes, and puts it back where it was.

The bridge asks (a queued signal, it lives in the asyncio thread) and waits for `hidden`; once the
capture is done it asks again to show the panel. Nothing here takes the keyboard from the app the
user is looking at: that is what Claude is capturing.
"""

import os
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

from claude_panel import config
from claude_panel.system import active_window, desktop, kwin_watch, window_backend
from claude_panel.system.capture import rects_overlap

HIDE_SETTLE_MS = 300  # the window needs this long to be gone from the screen before the capture


class CaptureCover(QObject):
    hidden = Signal(bool)  # the answer to hide_if_in_the_way: whether the panel is out of the way now

    def __init__(self, window: QWidget, saved_position: Callable[[], tuple | None] = lambda: None):
        super().__init__(window)
        self._window = window
        self._saved_position = saved_position  # outside KDE, where to put it back if it had to be hidden
        self._position: tuple | None = None
        self._away = False  # we hid it: only then do we show it again
        self._faded = False  # Linux: hidden by making it invisible (KWin, Hyprland, GNOME), not by hiding it
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self.hidden.emit(True))

    def handle(self, hide: bool, region) -> None:
        """Connected to ClaudeBridge.capture_privacy."""
        if hide:
            self.hide_if_in_the_way(region)
        else:
            self.restore()

    def _in_the_way(self, region: tuple | None) -> bool:
        window = self._window
        if not window.isVisible() or window.isMinimized():
            return False
        if config.PLATFORM != "macos":
            # On Wayland only the desktop knows where the panel is (KWin and the GNOME extension tell us)
            panel = active_window.panel_geometry()
            if panel is None or region is None:  # unknown, or the whole desktop: it may cover
                return True
            return rects_overlap(panel, region)
        panel = window.frameGeometry().getRect()
        target = region or QGuiApplication.primaryScreen().geometry().getRect()  # screencapture -m
        return rects_overlap(panel, target)

    def hide_if_in_the_way(self, region: tuple | None) -> None:
        if self._away or not self._in_the_way(region):
            self.hidden.emit(self._away)
            return
        self._away = True
        if config.PLATFORM == "macos":
            self._window.hide()  # Qt keeps where it was
        else:
            backend = window_backend.backend()
            if backend.cover_own(self._window):
                self._faded = True  # invisible for a moment: no minimize animation, nothing moves
            else:  # KDE minimizes (hide() would place it again); the others hide
                if backend.kind != desktop.KDE:
                    self._position = backend.own_position() or self._saved_position()
                backend.hide_own(self._window)
        self._timer.start(HIDE_SETTLE_MS)

    def restore(self) -> None:
        self._timer.stop()  # a late answer would tell a capture that is already over
        if not self._away:
            return
        self._away = False
        backend = None if config.PLATFORM == "macos" else window_backend.backend()
        if self._faded:
            self._faded = False
            backend.uncover_own(self._window)
            return
        window = self._window
        window.setAttribute(Qt.WA_ShowWithoutActivating, True)  # the user's app keeps the keyboard
        try:
            if backend is None:
                window.show()
            elif backend.kind == desktop.KDE:
                window.showNormal()  # Qt's own idea of the state; Wayland has no way to unminimize
                kwin_watch.run_once(kwin_watch.unminimize_script(os.getpid()))
            else:
                window.show()
                backend.place_own(window, self._position)
        finally:
            window.setAttribute(Qt.WA_ShowWithoutActivating, False)
