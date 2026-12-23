"""Screenshots: screencapture on macOS; on Linux Spectacle (KDE), grim and slurp (Hyprland) or the portal (the rest).

`RegionCapture` lets the user pick a region; `grab` takes the window in front or the screen
without asking anything, for Claude.
"""

import asyncio
import re
import tempfile
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal
from PySide6.QtGui import QImage

from claude_panel import config
from claude_panel.system import active_window, desktop
from claude_panel.system.active_window import WindowInfo

SCREENCAPTURE = "/usr/sbin/screencapture"
SPECTACLE = "spectacle"
GRIM, SLURP = "grim", "slurp"
GRAB_TIMEOUT_S = 10.0
_REGION = re.compile(r"-?\d+,-?\d+ \d+x\d+")  # what slurp prints: "x,y wxh"


def capture_command(platform: str, path: Path, kind: str = desktop.KDE) -> tuple[str, list[str]]:
    """The program that lets the user pick a region and writes it to `path` (nothing on Esc).

    Only macOS and KDE have one command for it: see RegionCapture for the others.
    """
    if platform == "macos":
        return SCREENCAPTURE, ["-i", "-x", str(path)]  # interactive, no shutter sound
    return SPECTACLE, ["-b", "-n", "-r", "-o", str(path)]


def window_capture_command(
    platform: str, path: Path, info: WindowInfo | None, scope: str, kind: str = desktop.KDE
) -> tuple[str, list[str]]:
    """The program that captures without asking: `scope` is "window" (that of `info`) or "screen".

    Spectacle cannot be told which window, so on KDE it takes everything and grab() crops; grim is told the
    rectangle. GNOME and the rest have no such program: grab() uses the portal.
    """
    if platform != "macos":
        if kind != desktop.HYPRLAND:
            return SPECTACLE, ["-b", "-n", "-f", "-o", str(path)]
        if scope == "screen":
            return GRIM, [str(path)]
        x, y, width, height = (int(value) for value in info.geometry)
        return GRIM, ["-g", f"{x},{y} {width}x{height}", str(path)]
    if scope == "screen":
        return SCREENCAPTURE, ["-x", "-m", str(path)]  # the main screen
    return SCREENCAPTURE, ["-x", "-o", "-l", str(info.window_id), str(path)]  # -o: no shadow


def crop_rect(geometry: tuple, virtual_geometry: tuple, image_size: tuple) -> tuple[int, int, int, int] | None:
    """Where a window is, in pixels, inside a capture of all the screens; None if outside it.

    Geometries are (x, y, width, height) in KWin's logical pixels; the image may be larger (HiDPI).
    """
    x, y, width, height = geometry
    left_edge, top_edge, total_width, total_height = virtual_geometry
    image_width, image_height = image_size
    if total_width <= 0 or total_height <= 0:
        return None
    scale_x, scale_y = image_width / total_width, image_height / total_height
    left = max(round((x - left_edge) * scale_x), 0)
    top = max(round((y - top_edge) * scale_y), 0)
    right = min(round((x - left_edge + width) * scale_x), image_width)
    bottom = min(round((y - top_edge + height) * scale_y), image_height)
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def panel_may_cover(platform: str, scope: str) -> bool:
    """Whether the panel can end up in this capture, so that it must get out of the way first.

    macOS captures one window by its id (what lies over it does not show) or a whole screen, where the
    panel is. Spectacle always takes the whole screen and grab() crops it, so the panel shows on Linux.
    """
    return platform != "macos" or scope == "screen"


def target_region(scope: str, info: WindowInfo | None) -> tuple | None:
    """(x, y, width, height) of what a capture takes, in logical pixels; None for a whole screen."""
    return tuple(info.geometry) if scope == "window" and info and info.geometry else None


def rects_overlap(first: tuple, second: tuple) -> bool:
    """Whether two (x, y, width, height) rectangles share any area."""
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


async def grab(scope: str = "window", info: WindowInfo | None = None) -> QImage | None:
    """The window in front (or `info`'s), or the whole screen with scope "screen"; None if it fails.

    A window that cannot be told apart is not replaced by the whole screen: that shows more than asked.
    Safe outside the GUI thread (QImage is reentrant).
    """
    mac = config.PLATFORM == "macos"
    kind = desktop.KDE if mac else desktop.detect()
    by_rect = kind == desktop.HYPRLAND  # the program is told where the window is: nothing to crop
    if scope != "screen":
        scope = "window"
        info = info or active_window.frontmost_window()
        if info is None:
            return None
        known = info.window_id is not None if mac else info.geometry and (by_rect or info.screen)
        if not known:
            return None
    if kind in (desktop.GNOME, desktop.OTHER):
        image = await _portal_image(False)
    else:
        with tempfile.TemporaryDirectory(prefix="claude-captura-") as folder:  # private, and removed
            path = Path(folder) / "captura.png"
            program, args = window_capture_command(config.PLATFORM, path, info, scope, kind)
            if await active_window.run_program(program, args, GRAB_TIMEOUT_S) is None:
                return None
            image = QImage(str(path))
    if image is None or image.isNull():
        return None
    if scope == "window" and not mac and not by_rect:
        rect = crop_rect(info.geometry, info.screen, (image.width(), image.height()))
        return image.copy(*rect) if rect else None
    return image


async def _portal_image(interactive: bool) -> QImage | None:
    """A capture through the portal; the file it leaves (nobody else deletes it) is removed."""
    from claude_panel.system import portal

    path = await portal.screenshot(interactive)
    if path is None:
        return None
    try:
        return QImage(str(path))
    finally:
        path.unlink(missing_ok=True)


class RegionCapture(QObject):
    """`start()` lets the user pick a region; `done` carries the image (null if cancelled)."""

    done = Signal(QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path: Path | None = None
        self._proc: QProcess | None = None
        self._folder: tempfile.TemporaryDirectory | None = None  # Hyprland: where grim writes

    def start(self) -> None:
        kind = desktop.KDE if config.PLATFORM == "macos" else desktop.detect()
        if kind == desktop.HYPRLAND:
            self._process(SLURP, [], self._region_chosen)
        elif kind == desktop.KDE:
            self._path = Path(tempfile.gettempdir()) / f"claude-captura-{uuid.uuid4().hex[:8]}.png"
            self._process(*capture_command(config.PLATFORM, self._path), self._finished)
        else:  # the portal shows its own window to choose in; its answer arrives in this thread
            threading.Thread(target=self._ask_portal, daemon=True).start()

    def _process(self, program: str, args: list[str], finished) -> None:
        self._proc = QProcess(self)
        self._proc.finished.connect(finished)
        self._proc.errorOccurred.connect(self._error)
        self._proc.start(program, args)

    def _ask_portal(self) -> None:
        image = asyncio.run(_portal_image(True))
        self.done.emit(image if image is not None else QImage())

    def _region_chosen(self, code: int, _status) -> None:
        region = bytes(self._proc.readAllStandardOutput()).decode(errors="replace").strip()
        if code != 0 or not _REGION.fullmatch(region):  # cancelled, or not what slurp prints
            self.done.emit(QImage())
            return
        self._folder = tempfile.TemporaryDirectory(prefix="claude-captura-")
        self._path = Path(self._folder.name) / "captura.png"
        self._process(GRIM, ["-g", region, str(self._path)], self._finished)

    def _error(self, error):
        if error == QProcess.FailedToStart:  # e.g. spectacle or slurp not installed
            self.done.emit(QImage())

    def _finished(self, *_):
        img = QImage()
        if self._path and self._path.exists():
            img = QImage(str(self._path))
            self._path.unlink(missing_ok=True)
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None
        self.done.emit(img)
