#!/usr/bin/env python3
"""RAM real por aplicación (PSS), sin contar varias veces la memoria compartida.

Uso: python3 memoria-por-app.py [N]   (N = cuántas apps mostrar, 15 por defecto)

PSS reparte cada página compartida entre los procesos que la usan: sumar el PSS de todos
los procesos de una app da lo que esa app ocupa de verdad. Sumar RSS (lo que hace
`ps aux`) cuenta las bibliotecas compartidas una vez por proceso y infla las cifras.
"""

import os
import re
import sys
from collections import defaultdict

# Nombre visible -> patrón sobre el ejecutable o el nombre del proceso.
APPS = [
    ("Estrela", r"claude_panel|stream-json"),  # ventanita + su CLI
    ("Claude Code (terminal)", r"^claude$"),
    ("Chrome", r"chrome"),
    ("Firefox", r"firefox|librewolf"),
    ("Steam", r"steam"),
    ("Discord", r"discord"),
    ("GitHub Desktop", r"github-desktop|shiftey"),
    ("Warp", r"warp"),
    ("VS Code", r"^code$|codium"),
    ("Escritorio KDE (kwin, plasma)", r"kwin|plasmashell|kded|ksmserver|xdg-desktop-portal"),
]


# The last entry is KDE's desktop: on GNOME or Hyprland it is theirs instead.
OTHER_DESKTOPS = {
    "GNOME": ("Escritorio GNOME (gnome-shell)", r"gnome-shell|gnome-session|gsd-|mutter|xdg-desktop-portal"),
    "HYPRLAND": ("Escritorio Hyprland", r"[Hh]yprland|hypridle|hyprpaper|hyprlock|xdg-desktop-portal"),
}
for name in os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":"):
    if name in OTHER_DESKTOPS:
        APPS[-1] = OTHER_DESKTOPS[name]


def field(text: str, name: str) -> int:
    m = re.search(rf"^{name}:\s+(\d+)", text, re.M)
    return int(m.group(1)) if m else 0


def app_of(comm: str, cmd: str) -> str:
    exe = os.path.basename(cmd.split(" ")[0]) if cmd else comm
    for name, pattern in APPS:
        if re.search(pattern, comm) or re.search(pattern, exe) or (pattern.startswith("claude_panel") and re.search(pattern, cmd)):
            return name
    return comm or "?"


def main() -> None:
    top = int(sys.argv[1]) if len(sys.argv) > 1 else 15
    pss, private, procs = defaultdict(int), defaultdict(int), defaultdict(int)
    me = os.getuid()
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if os.stat(f"/proc/{pid}").st_uid != me:
                continue
            comm = open(f"/proc/{pid}/comm").read().strip()
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="ignore").strip()
            rollup = open(f"/proc/{pid}/smaps_rollup").read()
        except OSError:
            continue
        app = app_of(comm, cmd)
        pss[app] += field(rollup, "Pss")
        private[app] += field(rollup, "Private_Clean") + field(rollup, "Private_Dirty")
        procs[app] += 1

    def size(kb: int) -> str:
        return f"{kb / 1048576:.2f} GB" if kb >= 1048576 else f"{kb / 1024:.0f} MB"

    print(f"{'Aplicación':32}{'RAM real (PSS)':>16}{'Solo suya':>12}{'Procesos':>10}")
    for app in sorted(pss, key=pss.get, reverse=True)[:top]:
        print(f"{app:32}{size(pss[app]):>16}{size(private[app]):>12}{procs[app]:>10}")
    print(f"\nTotal de tus procesos: {size(sum(pss.values()))}")


if __name__ == "__main__":
    main()
