"""KDE Plasma: the KWin scripts the app has always used (system/kwin_watch.py), behind the common interface.

Its window is placed and remembered by the KWin script that scripts/toggle.sh installs, so nothing here does that.
"""

import os

from PySide6.QtWidgets import QWidget

from claude_panel.system import desktop, desktop_actions, kwin_watch
from claude_panel.system.window_backend import WindowBackend


class KdeBackend(WindowBackend):
    kind = desktop.KDE
    missing = ()

    def start(self, app, endpoint) -> bool:
        return kwin_watch.start(app, endpoint)

    def stop(self) -> None:
        kwin_watch.unload()

    def show_own(self, window: QWidget) -> None:
        window.showNormal()
        # Wayland: an app cannot unminimize nor focus itself, nor tell that KWin minimized it (Meta+C).
        # So KWin is always asked; on a window already in front it changes nothing.
        kwin_watch.run_once(kwin_watch.show_script(os.getpid()))

    def hide_own(self, window: QWidget) -> None:
        window.showMinimized()  # the KWin rule keeps it off the taskbar; hidden, toggle.sh would not find it

    def is_own_hidden(self, window: QWidget) -> bool:
        return False  # only KWin knows; the window keeps track of what it minimized itself

    def place_own(self, window: QWidget, saved: tuple[int, int] | None) -> None:
        pass

    def own_position(self) -> tuple[int, int] | None:
        return None

    def cover_own(self, window: QWidget) -> bool:
        return kwin_watch.run_once(kwin_watch.opacity_script(os.getpid(), 0))

    def uncover_own(self, window: QWidget) -> None:
        kwin_watch.run_once(kwin_watch.opacity_script(os.getpid(), 1))

    def activate_app(self, name: str) -> bool:
        return desktop_actions.kwin_activate(name)
