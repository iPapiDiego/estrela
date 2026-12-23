"""Claude chat window for the Linux desktop (KDE Plasma, GNOME, Hyprland and others) and the macOS menu bar."""

import sys

if sys.version_info >= (3, 15):
    import concurrent.futures
    from concurrent.futures.thread import ThreadPoolExecutor

    concurrent.futures.ThreadPoolExecutor = ThreadPoolExecutor
