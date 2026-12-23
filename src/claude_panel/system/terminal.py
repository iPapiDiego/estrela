"""Which terminal signs in to Claude on Linux, and what to type when there is none. No Qt here.

The login is Estrela's own: terminals that hand the command to a process already running (with its environment,
not ours) get the folder of Estrela in the command itself.
"""

import os
import shlex
import shutil
from collections.abc import Mapping
from pathlib import Path

from claude_panel.system import desktop

# name -> (title shown to the user, arguments before the command). Each one waits until the command ends (but see
# DOES_NOT_WAIT) and runs it in its own process, not in one already open.
_TERMINALS = {
    "konsole": ("Konsole", ["--separate", "-e"]),
    "ptyxis": ("Ptyxis", ["--standalone", "--"]),
    "gnome-terminal": ("GNOME Terminal", ["--wait", "--"]),
    "kgx": ("Consola de GNOME", ["--wait", "--"]),
    "kitty": ("kitty", []),
    "foot": ("foot", []),
    "alacritty": ("Alacritty", ["-e"]),
    "ghostty": ("Ghostty", ["-e"]),  # -e turns its single instance off
    "wezterm": ("WezTerm", ["start", "--always-new-process", "--"]),
    "xfce4-terminal": ("Xfce Terminal", ["--disable-server", "-x"]),
    "xterm": ("xterm", ["-e"]),
}
DOES_NOT_WAIT = ("kgx",)  # its --wait is still to be done: the app has to watch the login instead
_SERVED = ("ptyxis", "gnome-terminal", "kgx")
_PREFERRED = {
    desktop.KDE: ("konsole",),
    desktop.GNOME: _SERVED,
    desktop.HYPRLAND: ("kitty", "foot", "alacritty"),
}


def find(env: Mapping[str, str] | None = None) -> str | None:
    """The terminal of the desktop, else any other we know how to use."""
    env = os.environ if env is None else env
    for name in (*_PREFERRED.get(desktop.detect(env), ()), *_TERMINALS):
        if shutil.which(name, path=env.get("PATH", os.defpath)):
            return name
    return None


def title(name: str) -> str:
    return _TERMINALS[name][0]


def _own_folder() -> list[str]:
    # imported here: config imports this module while it loads (and claude_home imports config): a cycle at the top
    from claude_panel import config
    from claude_panel.core.claude_home import CONFIG_VAR, STORAGE_VAR, TOKEN_VAR

    return ["env", "-u", STORAGE_VAR, "-u", TOKEN_VAR, f"{CONFIG_VAR}={config.CLAUDE_HOME}"]


def login_command(cli: Path, env: Mapping[str, str] | None = None) -> tuple[str, list[str]] | None:
    """(terminal, arguments) that run `claude auth login` in a window; None without a known terminal."""
    name = find(env)
    if name is None:
        return None
    command = [str(cli), "auth", "login"]
    return name, [*_TERMINALS[name][1], *(_own_folder() if name in _SERVED else []), *command]


def manual_login(cli: Path) -> str:
    """The line the user types in a terminal we do not know."""
    return shlex.join([*_own_folder(), str(cli), "auth", "login"])
