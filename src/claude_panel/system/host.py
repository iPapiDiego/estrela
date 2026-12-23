"""What system this is, for «Acerca de»."""

import os
import platform as python_platform
from pathlib import Path

from claude_panel import config
from claude_panel.system import desktop as desktops

OS_RELEASE = Path("/etc/os-release")


def system_name(
    platform: str = config.PLATFORM,
    mac_version: str | None = None,
    os_release: Path = OS_RELEASE,
    desktop: str | None = None,
) -> str:
    """«macOS 27.2» or «Fedora 43 · KDE Plasma»."""
    if platform == "macos":
        return f"macOS {mac_version or python_platform.mac_ver()[0]}"
    try:
        lines = os_release.read_text().splitlines()
    except OSError:
        lines = []
    values = {key: value.strip('"') for key, _, value in (line.partition("=") for line in lines)}
    name = f"{values.get('NAME', 'Linux').removesuffix(' Linux')} {values.get('VERSION_ID', '')}".strip()
    env = os.environ if desktop is None else {"XDG_CURRENT_DESKTOP": desktop}
    label = desktops.label(desktops.detect(env))
    return f"{name} · {label}" if label else name
