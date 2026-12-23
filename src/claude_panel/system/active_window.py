"""The window the user has in front, never the panel itself: what Claude looks at.

While you type in the panel it is the active window, so what counts is the one under it.
macOS asks the window server (CoreGraphics through ctypes, no new dependency). On Wayland only
the desktop knows: KWin (system/kwin_watch.py) and the GNOME extension tell the app over D-Bus
(window_dbus.py), Hyprland over its sockets (backend_hyprland.py), and the last answer is kept here
for Claude's tools, which read it from the asyncio thread.
"""

import asyncio
import ctypes
import ctypes.util
import functools
import json
import os
import threading
from dataclasses import dataclass, replace

from PySide6.QtCore import QProcess

from claude_panel import config

OSASCRIPT = "/usr/bin/osascript"
OPEN = "/usr/bin/open"
# System Settings > Privacy & Security > Screen Recording
SCREEN_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
LOCATION_TIMEOUT_S = 1.5
MAX_FIELD = 200  # characters of an app, title or location: a web page chooses its own

_ON_SCREEN_ONLY, _EXCLUDE_DESKTOP = 1 << 0, 1 << 4  # CGWindowListOption
_UTF8 = 0x08000100  # kCFStringEncodingUTF8
_INT64, _DOUBLE = 4, 13  # CFNumberType

# What each app is asked, to know where in it the user is (fixed texts: no window data goes in)
_FINDER = 'tell application "Finder" to get POSIX path of (target of front window as alias)'
_SAFARI = 'tell application "Safari" to get URL of front document'
_CHROMIUM = ("Google Chrome", "Brave Browser", "Microsoft Edge", "Arc")


@dataclass
class WindowInfo:
    app: str
    title: str
    pid: int
    window_id: int | None = None  # macOS: what screencapture -l takes
    geometry: tuple | None = None  # (x, y, width, height)
    screen: tuple | None = None  # Linux: the same for all screens together, to crop a full capture
    location: str | None = None  # folder or URL, see location()


_lock = threading.Lock()
_kwin_window: WindowInfo | None = None
_panel_geometry: tuple | None = None  # (x, y, width, height) of our window, as KWin last said


def frontmost_window() -> WindowInfo | None:
    """The window in front that is not ours; None if there is none or it cannot be known."""
    if config.PLATFORM == "macos":
        return _mac_window()
    with _lock:
        return replace(_kwin_window) if _kwin_window else None


def update_from_kwin(text: str) -> None:
    """What the KWin script (or the GNOME extension) says: a window as JSON, or null when it is gone.
    Anything else is ignored."""
    try:
        data = json.loads(text)
        info = None
        if data is not None:
            info = WindowInfo(
                app=str(data["resourceClass"]),
                title=str(data["caption"]),
                pid=int(data["pid"]),
                geometry=tuple(round(data[key]) for key in ("x", "y", "width", "height")),
                screen=tuple(round(data[key]) for key in ("vx", "vy", "vw", "vh")),
            )
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return
    set_front(info)


def set_front(info: WindowInfo | None) -> None:
    """The window in front as any Linux desktop reports it (None: there is none); ours does not count."""
    global _kwin_window
    if info and (info.pid == os.getpid() or info.app == config.APP_ID):
        return  # ours: the one under it is still what matters
    with _lock:
        _kwin_window = info


def update_panel_from_kwin(text: str) -> None:
    """Where KWin says the panel is: {"x", "y", "width", "height"} as JSON, or null. Anything else is ignored."""
    try:
        data = json.loads(text)
        geometry = None if data is None else tuple(round(data[key]) for key in ("x", "y", "width", "height"))
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return
    set_panel(geometry)


def set_panel(geometry: tuple | None) -> None:
    """(x, y, width, height) of our window as the desktop reports it; None if it is not on screen."""
    global _panel_geometry
    with _lock:
        _panel_geometry = geometry


def panel_geometry() -> tuple | None:
    """(x, y, width, height) of the panel on Wayland, where the app cannot ask; None if KWin has not said."""
    with _lock:
        return _panel_geometry


def describe(info: WindowInfo) -> str:
    """One line for Claude and for the note in the chat: app — title · folder or URL."""

    def clean(text: str) -> str:
        text = " ".join(text.split())
        return text if len(text) <= MAX_FIELD else text[: MAX_FIELD - 1] + "…"

    app, title = clean(info.app) or "App desconocida", clean(info.title)
    line = f"{app} — {title}" if title and title != app else app
    if info.location:
        kind = "carpeta" if info.location.startswith("/") else "URL"
        line += f" · {kind}: {clean(info.location)}"
    return line


def location_script(app: str) -> str | None:
    """The AppleScript that returns the folder or URL in front in that app; None if we ask it nothing."""
    if app == "Finder":
        return _FINDER
    if app == "Safari":
        return _SAFARI
    if app in _CHROMIUM:
        return f'tell application "{app}" to get URL of active tab of front window'
    return None


async def location(info: WindowInfo) -> str | None:
    """The Finder folder or browser URL of that window (macOS); None if there is none or it fails.

    The first time, macOS asks the user whether this app may control that one.
    """
    script = location_script(info.app) if config.PLATFORM == "macos" else None
    if not script:
        return None
    output = await run_program(OSASCRIPT, ["-e", script], LOCATION_TIMEOUT_S)
    return (output or b"").decode(errors="replace").strip() or None


async def run_program(
    program: str,
    args: list[str],
    timeout: float,
    *,
    stdin: bytes | None = None,
    env: dict | None = None,
    capture: bool = True,
) -> bytes | None:
    """What the program printed, or None if it is missing, fails or takes too long.

    `stdin` is fed to it. With `capture` False nothing is read (the result is b"" on success): for
    programs that leave a child holding the output open, like wl-copy or a browser from xdg-open.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            program,
            *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
    except OSError:
        return None
    try:
        output, _ = await asyncio.wait_for(process.communicate(stdin), timeout)
    except TimeoutError:
        return None
    finally:
        if process.returncode is None:  # timed out or cancelled
            process.kill()
            await process.wait()
    return (output or b"") if process.returncode == 0 else None


# ------------------------------------------------------------ macOS
@functools.cache
def _frameworks():
    """CoreFoundation and CoreGraphics, with the types of what we call (pointers are 64 bits)."""
    cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
    cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics"))
    pointer, long, uint = ctypes.c_void_p, ctypes.c_long, ctypes.c_uint32
    for function, restype, argtypes in (
        (cg.CGWindowListCopyWindowInfo, pointer, [uint, uint]),
        (cg.CGPreflightScreenCaptureAccess, ctypes.c_bool, []),
        (cg.CGRequestScreenCaptureAccess, ctypes.c_bool, []),
        (cf.CFArrayGetCount, long, [pointer]),
        (cf.CFArrayGetValueAtIndex, pointer, [pointer, long]),
        (cf.CFDictionaryGetValue, pointer, [pointer, pointer]),
        (cf.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, uint]),
        (cf.CFStringGetLength, long, [pointer]),
        (cf.CFStringGetMaximumSizeForEncoding, long, [long, uint]),
        (cf.CFStringGetCString, ctypes.c_bool, [pointer, ctypes.c_char_p, long, uint]),
        (cf.CFNumberGetValue, ctypes.c_bool, [pointer, long, pointer]),
        (cf.CFRelease, None, [pointer]),
    ):
        function.restype, function.argtypes = restype, argtypes
    return cf, cg


def screen_access() -> bool:
    """Whether macOS lets this app record the screen (titles and captures); Linux asks nothing."""
    return config.PLATFORM != "macos" or _frameworks()[1].CGPreflightScreenCaptureAccess()


def request_screen_access() -> bool:
    """Have macOS show its permission prompt (it does so once); True if already granted."""
    return config.PLATFORM != "macos" or _frameworks()[1].CGRequestScreenCaptureAccess()


def open_screen_settings() -> None:
    """macOS: where the user grants that permission."""
    QProcess.startDetached(OPEN, [SCREEN_SETTINGS_URL])


def _value(cf, dictionary: int, key: str) -> int | None:
    """The entry of a CFDictionary; not ours to release."""
    name = cf.CFStringCreateWithCString(None, key.encode(), _UTF8)  # equal to the kCGWindow… constant
    try:
        return cf.CFDictionaryGetValue(dictionary, name)
    finally:
        cf.CFRelease(name)


def _string(cf, dictionary: int, key: str) -> str:
    string = _value(cf, dictionary, key)
    if not string:
        return ""
    size = cf.CFStringGetMaximumSizeForEncoding(cf.CFStringGetLength(string), _UTF8) + 1
    buffer = ctypes.create_string_buffer(size)
    return buffer.value.decode(errors="replace") if cf.CFStringGetCString(string, buffer, size, _UTF8) else ""


def _number(cf, dictionary: int, key: str, kind: int = _INT64) -> float | None:
    number = _value(cf, dictionary, key)
    if not number:
        return None
    out = ctypes.c_double() if kind == _DOUBLE else ctypes.c_int64()
    cf.CFNumberGetValue(number, kind, ctypes.byref(out))
    return out.value


def _bounds(cf, window: int) -> tuple | None:
    bounds = _value(cf, window, "kCGWindowBounds")
    if not bounds:
        return None
    sides = [_number(cf, bounds, key, _DOUBLE) for key in ("X", "Y", "Width", "Height")]
    return None if None in sides else tuple(round(side) for side in sides)


def _mac_window() -> WindowInfo | None:
    cf, cg = _frameworks()
    windows = cg.CGWindowListCopyWindowInfo(_ON_SCREEN_ONLY | _EXCLUDE_DESKTOP, 0)  # front to back
    if not windows:
        return None
    try:
        for index in range(cf.CFArrayGetCount(windows)):
            window = cf.CFArrayGetValueAtIndex(windows, index)
            pid = _number(cf, window, "kCGWindowOwnerPID")
            # layer 0 is where app windows are: above are the menu bar, the Dock, overlays…
            if _number(cf, window, "kCGWindowLayer") != 0 or pid is None or pid == os.getpid():
                continue
            return WindowInfo(
                app=_string(cf, window, "kCGWindowOwnerName"),
                title=_string(cf, window, "kCGWindowName"),  # empty without screen recording permission
                pid=pid,
                window_id=_number(cf, window, "kCGWindowNumber"),
                geometry=_bounds(cf, window),
            )
        return None
    finally:
        cf.CFRelease(windows)
