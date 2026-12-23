"""Which Linux distro this is, from os-release. Pure (no Qt)."""

import re
from pathlib import Path

OS_RELEASE = Path("/etc/os-release")
FALLBACK_OS_RELEASE = Path("/usr/lib/os-release")  # where the file lives when /etc has none
_FAMILIES = {
    "fedora": "fedora",
    "debian": "debian",
    "ubuntu": "debian",
    "arch": "arch",
    "suse": "suse",
    "opensuse": "suse",
    "opensuse-tumbleweed": "suse",
    "opensuse-leap": "suse",
}
_INSTALL = {
    "fedora": "sudo dnf install",
    "debian": "sudo apt install",
    "arch": "sudo pacman -S",
    "suse": "sudo zypper install",
}


def _values(os_release: Path) -> dict[str, str]:
    paths = [os_release, FALLBACK_OS_RELEASE] if os_release == OS_RELEASE else [os_release]
    for path in paths:
        try:
            text = path.read_bytes().decode(errors="replace")
        except OSError:
            continue
        pairs = (line.partition("=") for line in text.splitlines())
        return {key: value.strip().strip("\"'") for key, _, value in pairs}
    return {}


def atomic(marker: Path = Path("/run/ostree-booted")) -> bool:
    """An image-based system (Silverblue, Kinoite, Bazzite): packages are added with rpm-ostree."""
    return marker.exists()


def family(os_release: Path = OS_RELEASE) -> str:
    """ "fedora", "debian", "arch", "suse" or "": by ID, else by the first known word of ID_LIKE."""
    values = _values(os_release)
    words = [values.get("ID", ""), *values.get("ID_LIKE", "").split()]
    return next((_FAMILIES[word] for word in words if word in _FAMILIES), "")


def name(os_release: Path = OS_RELEASE) -> str:
    """ "Ubuntu", "Arch"…; empty without os-release. Only plain characters: it goes in the system prompt."""
    text = _values(os_release).get("NAME", "").removesuffix(" Linux")
    return re.sub(r"[^\w .+!/()-]", "", text)[:40].strip()


def install_command(family: str, programs: list[str]) -> str:
    """The line that installs those packages there; without a known family, just what to install."""
    command = _INSTALL.get(family)
    if command is None:
        return f"instala {', '.join(programs)} con el gestor de paquetes de tu sistema"
    return f"{command} {' '.join(programs)}"
