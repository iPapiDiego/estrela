"""D-Bus endpoint the KWin scripts call: where our window was left and which one is in front.

On Wayland the app cannot read its own position nor see other windows: only KWin can.
scripts/toggle.sh installs a KWin script that calls SavePosition("x,y") when a move/resize
ends, and places the window there the next time it opens. system/kwin_watch.py loads the one
that calls SetActiveWindow(json) and SetPanelGeometry(json).
"""

from PySide6.QtCore import ClassInfo, QObject, Signal, Slot
from PySide6.QtDBus import QDBusConnection

from claude_panel.system import active_window

SERVICE = "io.github.claudepanel"
PATH = "/Window"
INTERFACE = "io.github.claudepanel.Window"


@ClassInfo({"D-Bus Interface": INTERFACE})
class WindowDBus(QObject):
    position_changed = Signal(str)  # "x,y" as KWin sent it
    command_requested = Signal(str)  # "toggle" (Super+C outside KDE), "new-chat", "settings", "quit" (toggle.sh)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        bus = QDBusConnection.sessionBus()
        self.registered = (
            bus.isConnected()
            and bus.registerService(SERVICE)
            and bus.registerObject(PATH, self, QDBusConnection.ExportAllSlots)
        )

    @Slot(str)
    def SavePosition(self, position: str) -> None:  # noqa: N802 (D-Bus method name)
        self.position_changed.emit(position)

    @Slot(str)
    def Command(self, name: str) -> None:  # noqa: N802
        self.command_requested.emit(name)

    @Slot(str)
    def SetActiveWindow(self, data: str) -> None:  # noqa: N802
        active_window.update_from_kwin(data)

    @Slot(str)
    def SetPanelGeometry(self, data: str) -> None:  # noqa: N802
        active_window.update_panel_from_kwin(data)
