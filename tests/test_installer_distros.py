"""scripts/install.sh en las distros y escritorios populares (C1, C2, C5, C6, C11; decisiones 6, 10 y 12).

No hace falta Linux: `Machine` es una copia del repo con un HOME temporal, un os-release falso y programas falsos
como único PATH (gsettings, hyprctl, kwriteconfig6, uv, python3…). sudo y los gestores de paquetes apuntan que los
llamaron: ninguna prueba admite que se ejecuten. install.sh corre entero, con el bash 3.2 en un Mac.
Los otros test_*_distros y de escritorio reutilizan esta máquina.
"""

import ast
import configparser
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from claude_panel import config
from conftest import program
from test_installer import Computer, fake_kde, ran

pytestmark = pytest.mark.slow  # every test runs the real scripts

BASH = "/bin/bash"
ROOT = config.ROOT
UUID = "estrela@claudepanel.github.io"
MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM = f"{MEDIA_KEYS}.custom-keybinding:"
CUSTOM_DIR = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"

# ------------------------------------------------------------ distros
RELEASES = {
    "fedora": 'NAME="Fedora Linux"\nVERSION_ID=44\nID=fedora\nPRETTY_NAME="Fedora Linux 44"\n',
    "silverblue": 'NAME="Fedora Linux"\nVERSION_ID=44\nID=fedora\nVARIANT_ID=silverblue\n'
    'PRETTY_NAME="Fedora Linux 44 (Silverblue)"\n',
    "bazzite": 'NAME="Bazzite"\nVERSION_ID=44\nID=bazzite\nID_LIKE="fedora"\nPRETTY_NAME="Bazzite 44"\n',
    "debian13": 'NAME="Debian GNU/Linux"\nVERSION_ID="13"\nID=debian\nPRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n',
    "ubuntu2404": 'NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\nPRETTY_NAME="Ubuntu 24.04 LTS"\n',
    "ubuntu2604": 'NAME="Ubuntu"\nVERSION_ID="26.04"\nID=ubuntu\nID_LIKE=debian\nPRETTY_NAME="Ubuntu 26.04 LTS"\n',
    "mint": 'NAME="Linux Mint"\nVERSION_ID="22.1"\nID=linuxmint\nID_LIKE="ubuntu debian"\n'
    'PRETTY_NAME="Linux Mint 22.1"\n',
    "arch": 'NAME="Arch Linux"\nID=arch\nPRETTY_NAME="Arch Linux"\n',
    "manjaro": 'NAME="Manjaro Linux"\nID=manjaro\nID_LIKE=arch\nPRETTY_NAME="Manjaro Linux"\n',
    "tumbleweed": 'NAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n'
    'VERSION_ID="20261220"\nPRETTY_NAME="openSUSE Tumbleweed"\n',
    "leap": 'NAME="openSUSE Leap"\nVERSION_ID="16.0"\nID="opensuse-leap"\nID_LIKE="suse opensuse"\n'
    'PRETTY_NAME="openSUSE Leap 16.0"\n',
}
UNKNOWN = {
    "gentoo": 'NAME="Gentoo"\nID=gentoo\nPRETTY_NAME="Gentoo Linux"\n',
    "void": 'NAME="Void"\nID="void"\nPRETTY_NAME="Void Linux"\n',
    "alpine": 'NAME="Alpine Linux"\nID=alpine\nPRETTY_NAME="Alpine Linux v3.22"\n',
    "nixos": 'NAME="NixOS"\nID=nixos\nPRETTY_NAME="NixOS 26.05"\n',
}
FAMILY = {
    "fedora": "fedora",
    "silverblue": "fedora",
    "bazzite": "fedora",
    "debian13": "debian",
    "ubuntu2404": "debian",
    "ubuntu2604": "debian",
    "mint": "debian",
    "arch": "arch",
    "manjaro": "arch",
    "tumbleweed": "suse",
    "leap": "suse",
}
# The command each family is told to run (printed, never run).
INSTALL = {
    "fedora": r"sudo dnf install",
    "debian": r"sudo apt(?:-get)? install",
    "arch": r"sudo pacman -S(?:\s+--needed)?",
    "suse": r"sudo zypper (?:install|in)",
}
MANAGERS = {"fedora": ("dnf",), "debian": ("apt", "apt-get"), "arch": ("pacman",), "suse": ("zypper",)}
# Package names checked in the repositories (.pipeline/logs/hechos-linux.md §1).
KDE_PACKAGES = {
    "fedora": {"spectacle", "qt6-qttools"},
    "debian": {"kde-spectacle", "qdbus-qt6"},
    "arch": {"spectacle", "qt6-tools"},
    "suse": {"spectacle", "qt6-tools-qdbus"},
}
FORBIDDEN = ("sudo", "su", "doas", "pkexec", "dnf", "apt", "apt-get", "pacman", "zypper", "rpm-ostree")

DESKTOPS = {
    "kde": {"XDG_CURRENT_DESKTOP": "KDE"},
    "gnome": {"XDG_CURRENT_DESKTOP": "GNOME"},
    "hyprland": {"XDG_CURRENT_DESKTOP": "Hyprland", "HYPRLAND_INSTANCE_SIGNATURE": "abc_123"},
    "xfce": {"XDG_CURRENT_DESKTOP": "XFCE"},
}
LABELS = {"kde": "KDE Plasma", "gnome": "GNOME", "hyprland": "Hyprland"}

COREUTILS = [
    "sh",
    "env",
    "cat",
    "cp",
    "mv",
    "rm",
    "mkdir",
    "chmod",
    "ln",
    "dirname",
    "readlink",
    "grep",
    "sed",
    "awk",
    "cut",
    "paste",
    "head",
    "tail",
    "sort",
    "uniq",
    "tr",
    "wc",
    "date",
    "mktemp",
    "touch",
    "find",
    "xargs",
    "stat",
    "cmp",
    "diff",
    "basename",
    "seq",
    "sleep",
    "ls",
    "tee",
    "id",
    "printf",
    "rmdir",
    "install",
    "realpath",
    "dd",
    "od",
    "expr",
    "true",
    "false",
    "test",
]


# ------------------------------------------------------------ a gsettings of GNOME, in a JSON file
GSETTINGS = r"""
import ast, json, sys

STATE = sys.argv[1]
args = [a for a in sys.argv[2:] if a != "--"]
with open(STATE) as handle:
    state = json.load(handle)
schemas = state["schemas"]
CUSTOM = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"


def fail(message):
    print(message, file=sys.stderr)
    raise SystemExit(1)


def quote(text):
    return repr(text)


def show(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(quote(v) for v in value) + "]" if value else "@as []"
    return quote(value)


def keys_of(schema):
    name, _, path = schema.partition(":")
    if name == CUSTOM:
        if not (path.startswith("/") and path.endswith("/")):
            fail("Path must begin and end with a slash")
        return {"name": "", "command": "", "binding": "", **schemas.get(schema, {})}
    if path or name not in schemas:
        fail(f"No such schema “{name}”")
    return schemas[name]


def current(schema, key):
    keys = keys_of(schema)
    if key not in keys:
        fail(f"No such key “{key}”")
    return keys[key]


def save():
    with open(STATE, "w") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)


def parse(old, text):
    if isinstance(old, bool):
        if text in ("true", "false"):
            return text == "true"
        fail("bad boolean")
    if isinstance(old, list):
        try:
            value = ast.literal_eval(text.removeprefix("@as "))
        except (ValueError, SyntaxError):
            fail("expected an array")
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            fail("expected an array of strings")
        return value
    if text[:1] in ("'", '"'):  # as GVariant: a quoted text loses its quotes; otherwise the raw string is taken
        try:
            value = ast.literal_eval(text)
        except (ValueError, SyntaxError):
            return text
        if isinstance(value, str):
            return value
    return text


command = args[0] if args else ""
if command == "get":
    print(show(current(args[1], args[2])))
elif command == "set":
    schemas.setdefault(args[1], {}) if args[1].startswith(CUSTOM + ":") else None
    old = current(args[1], args[2])
    schemas.setdefault(args[1], {})[args[2]] = parse(old, args[3])
    save()
elif command == "reset":
    name = args[1].partition(":")[0]
    if name == CUSTOM:
        schemas.get(args[1], {}).pop(args[2], None)
    else:
        current(args[1], args[2])
        schemas[args[1]][args[2]] = state["defaults"].get(args[1], {}).get(args[2], schemas[args[1]][args[2]])
    save()
elif command == "reset-recursively":
    if args[1].startswith(CUSTOM + ":"):
        schemas.pop(args[1], None)
    save()
elif command == "writable":
    current(args[1], args[2])
    print("true")
elif command == "list-schemas":
    print("\n".join(s for s in schemas if ":" not in s))
elif command == "list-keys":
    print("\n".join(keys_of(args[1])))
elif command == "list-recursively":
    for schema in ([args[1]] if len(args) > 1 else [s for s in schemas if ":" not in s]):
        for key, value in keys_of(schema).items():
            print(schema.partition(":")[0], key, show(value))
else:
    fail(f"Unknown command {command}")
"""

GNOME_DEFAULTS = {
    "org.gnome.shell": {
        "enabled-extensions": [],
        "disabled-extensions": [],
        "disable-user-extensions": False,
    },
    MEDIA_KEYS: {"custom-keybindings": [], "screensaver": ["<Super>l"], "terminal": [], "home": []},
    "org.gnome.shell.keybindings": {
        "toggle-message-tray": ["<Super>v", "<Super>m"],
        "toggle-overview": ["<Super>s"],
        "toggle-application-view": ["<Super>a"],
    },
    "org.gnome.desktop.wm.keybindings": {"close": ["<Alt>F4"], "minimize": ["<Super>h"], "maximize": ["<Super>Up"]},
    "org.gnome.mutter.keybindings": {"toggle-tiled-left": ["<Super>Left"]},
    "org.gnome.mutter.wayland.keybindings": {"restore-shortcuts": ["<Super>Escape"]},
}

# ------------------------------------------------------------ a hyprctl
HYPRCTL = r"""
import json, sys

with open(sys.argv[1]) as handle:
    state = json.load(handle)
args = sys.argv[2:]
json_out = "-j" in args or "--json" in args or any(a.startswith("j/") for a in args)
rest = [a.removeprefix("j/") for a in args if a not in ("-j", "--json")]
command = rest[0] if rest else ""
version = state["version"]
lua_capable = tuple(int(n) for n in version.split(".")[:2]) >= (0, 55)
if command == "version":
    if json_out:
        print(json.dumps({"branch": "", "commit": "x", "version": version, "tag": "v" + version}))
    else:
        print(f"Hyprland {version} built from branch  at commit x\nTag: v{version}, commits: 1")
elif command == "status":
    if not lua_capable:
        print("unknown request")
    elif json_out:
        print(json.dumps({"configProvider": state["provider"], "backend": "drm"}))
    else:
        print(f"configProvider: {state['provider']}")
elif command == "binds":
    if json_out:
        print(json.dumps(state["binds"]))
    else:
        for bind in state["binds"]:
            print("bind\n\tmodmask: %(modmask)s\n\tkey: %(key)s\n\tdispatcher: %(dispatcher)s\n\targ: %(arg)s\n" % bind)
else:
    print("ok")
"""


def bind(key: str, dispatcher: str, arg: str, modmask: int = 64) -> dict:
    return {"modmask": modmask, "key": key, "dispatcher": dispatcher, "arg": arg, "submap": "", "keycode": 0}


class Machine:
    """One computer: distro, desktop, installed programs and a HOME of its own."""

    def __init__(
        self,
        tmp: Path,
        distro: str = "fedora",
        desktop: str = "kde",
        *,
        repo_name: str = "repo",
        pyside: bool | None = None,
        atomic: bool = False,
        missing: tuple[str, ...] = (),
        hypr_version: str = "0.57.2",
        hypr_provider: str = "lua",
    ):
        self.tmp, self.distro, self.desktop = tmp, distro, desktop
        self.family = FAMILY.get(distro, "")
        self.home, self.bin, self.stubs = tmp / "home", tmp / "bin", tmp / "stubs"
        self.repo, self.sys, self.run_dir = tmp / repo_name, tmp / "sys", tmp / "run"
        self.log = tmp / "calls.log"
        for folder in (self.home / ".config", self.bin, self.stubs, self.sys, self.run_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self.gsettings_state, self.hypr_state = tmp / "gsettings.json", tmp / "hypr.json"
        self.release = self.sys / "os-release"
        self.release.write_text(RELEASES.get(distro) or UNKNOWN[distro])
        self.ostree = self.sys / "ostree-booted"
        if atomic:
            self.ostree.write_text("")
        self.pyside = (self.family == "fedora" and not atomic) if pyside is None else pyside
        self._copy_repo()
        self._stubs()
        self._programs(missing, hypr_version, hypr_provider)

    # ---- the pieces
    def _copy_repo(self) -> None:
        self.repo.mkdir(parents=True)
        skip = shutil.ignore_patterns("__pycache__")
        for name in ("scripts", "src", "templates", "assets", "gnome-extension"):
            if (ROOT / name).is_dir():
                shutil.copytree(ROOT / name, self.repo / name, ignore=skip)
        shutil.copy(ROOT / "pyproject.toml", self.repo / "pyproject.toml")
        (self.sys / "cpuinfo").write_text("model name\t: Intel i5\n")
        (self.sys / "meminfo").write_text("MemTotal: 16000000 kB\n")
        (self.sys / "uuid").write_text("33333333-cccc\n")
        # the system files the scripts read are the fake ones (the same trick test_installer uses)
        fakes = {
            "/etc/os-release": self.release,
            "/proc/cpuinfo": self.sys / "cpuinfo",
            "/proc/meminfo": self.sys / "meminfo",
            "/proc/sys/kernel/random/uuid": self.sys / "uuid",
            "/run/ostree-booted": self.ostree,
        }
        for path in [*(self.repo / "scripts").rglob("*.sh"), *(self.repo / "src").rglob("*.py")]:
            text = path.read_text(encoding="utf-8")
            new = text
            for real, fake in fakes.items():
                new = new.replace(real, str(fake))
            if new != text:
                path.write_text(new, encoding="utf-8")

    def _stubs(self) -> None:
        """What the python of the fake venv sees first: Linux, no keychain and no SDK of the real venv."""
        (self.stubs / "sitecustomize.py").write_text('import sys\n\nsys.platform = "linux"\n')
        for name in ("keyring", "claude_agent_sdk"):
            (self.stubs / name).mkdir()
        (self.stubs / "keyring" / "__init__.py").write_text(
            "def __getattr__(name):\n    raise RuntimeError('no keychain in tests')\n"
        )
        (self.stubs / "claude_agent_sdk" / "__init__.py").write_text("")

    def add(self, name: str, body: str = "exit 0") -> None:
        program(self.bin / name, body)

    def logged(self, name: str, body: str = "exit 0") -> None:
        self.add(name, f'printf "%s\\n" "{name} $*" >> "{self.log}"\n{body}')

    def remove(self, name: str) -> None:
        (self.bin / name).unlink(missing_ok=True)

    def _programs(self, missing: tuple[str, ...], hypr_version: str, hypr_provider: str) -> None:
        for tool in COREUTILS:
            found = shutil.which(tool, path="/usr/bin:/bin:/usr/sbin:/sbin")
            if found:
                (self.bin / tool).symlink_to(found)
        (self.bin / "bash").symlink_to(BASH)
        self.add("uname", 'case "${1:-}" in -m) echo x86_64 ;; -r) echo 6.14.0 ;; *) echo Linux ;; esac')
        self.add("getent", 'echo "ana:x:1000:1000:Ana Pérez,,,:/home/ana:/bin/bash"')
        self.add("lspci", 'echo "00:02.0 VGA compatible controller: Intel UHD"')
        self.add("pgrep", "exit 1")
        self.add("ldconfig", "echo 'libxcb-cursor.so.0 libEGL.so.1 libGL.so.1 libxkbcommon.so.0 libxkbcommon-x11.so.0'")
        # quoted: some tests install from a folder whose name is hostile to a shell
        env = f"PYTHONPATH={shlex.quote(f'{self.stubs}:{self.repo}/src')}; export PYTHONPATH"
        # the venv's python: the real one, without -I/-E (they would drop the stubs)
        venv_python = (
            f'printf "%s\\n" "venv-python $*" >> "{self.log}"\n'
            'while true; do case "${1:-}" in -I|-E|-P|-B) shift ;; *) break ;; esac; done\n'
            f'{env}\nexec {shlex.quote(sys.executable)} "$@"'
        )
        (self.stubs / "venv-python.body").write_text(venv_python + "\n")
        self.add(
            "python3",
            f'case "$*" in *"import PySide6"*) exit {0 if self.pyside else 1} ;; esac\n'
            f'{env}\nexec "{sys.executable}" "$@"',
        )
        runner = Path(program(self.stubs / "venv-python", venv_python)).resolve()
        self.logged(
            "uv",
            'if [ "${1:-}" = venv ]; then\n'
            '  for arg in "$@"; do case "$arg" in */venv) last=$arg ;; esac; done\n'  # wherever the path goes
            '  mkdir -p "$last/bin"\n'
            f'  cp {shlex.quote(str(self.stubs / "venv-python.body"))} "$last/bin/python.body"\n'
            f'  ln -sf {shlex.quote(str(runner))} "$last/bin/python"\n'
            "fi",
        )
        self.add("claude")
        for name in ("sudo", "su", "doas", "pkexec", "rpm-ostree", *MANAGERS.get(self.family, ())):
            self.add(name, f'printf "%s\\n" "FORBIDDEN {name} $*" >> "{self.log}"\nexit 1')
        for name in ("wl-copy", "wl-paste", "ydotool", "ydotoold", "notify-send", "busctl", "gdbus"):
            self.add(name)
        self.logged("systemctl")
        # the desktop
        (self.tmp / "gsettings.py").write_text(GSETTINGS)
        self.write_gsettings(GNOME_DEFAULTS)
        (self.tmp / "hyprctl.py").write_text(HYPRCTL)
        self.hypr_state.write_text(json.dumps({"version": hypr_version, "provider": hypr_provider, "binds": []}))
        if self.desktop == "kde":
            fake_kde(self.bin, self.log)
            self.add("plasmashell")
            self.add("spectacle")
        elif self.desktop == "gnome":
            self.logged("gsettings", f'exec "{sys.executable}" "{self.tmp}/gsettings.py" "{self.gsettings_state}" "$@"')
            self.logged("gnome-extensions", "echo 'Extension does not exist' >&2; exit 2")
            self.add("gnome-shell", "echo 'GNOME Shell 48.7'")
        elif self.desktop == "hyprland":
            self.logged("hyprctl", f'exec "{sys.executable}" "{self.tmp}/hyprctl.py" "{self.hypr_state}" "$@"')
            self.add("Hyprland", f"echo 'Hyprland {hypr_version} built from branch'")
            self.add("grim")
            self.add("slurp")
        for name in missing:
            self.remove(name)

    # ---- running
    def env(self, **extra: str) -> dict[str, str]:
        return {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "USER": "ana",
            "LANG": "en_US.UTF-8",
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "XDG_SESSION_TYPE": "wayland",
            "CLAUDE_PANEL_OS_RELEASE": str(self.release),
            "CLAUDE_PANEL_SYSTEMD_DIR": str(self.tmp / "units"),
            **DESKTOPS[self.desktop],
            **extra,
        }

    def script(self, name: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        command = [BASH, str(self.repo / "scripts" / name), *args]
        return subprocess.run(command, env=self.env(**env), capture_output=True, text=True, timeout=60)

    def install(self, *args: str) -> subprocess.CompletedProcess:
        out = self.script("install.sh", *args)
        assert not self.forbidden(), f"install.sh ran them: {self.forbidden()}\n{out.stdout}{out.stderr}"
        return out

    def installed(self, *args: str) -> str:
        out = self.install(*args)
        assert out.returncode == 0, out.stdout + out.stderr
        return out.stdout

    # ---- looking
    def calls(self, name: str | None = None) -> list[str]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line for line in lines if name is None or line.split(" ", 1)[0] == name]

    def forbidden(self) -> list[str]:
        return self.calls("FORBIDDEN")

    def write_gsettings(self, schemas: dict) -> None:
        self.gsettings_state.write_text(json.dumps({"schemas": schemas, "defaults": GNOME_DEFAULTS}))

    def gsettings(self) -> dict:
        return json.loads(self.gsettings_state.read_text())["schemas"]

    def set_gsettings(self, schema: str, **keys) -> None:
        schemas = self.gsettings()
        schemas.setdefault(schema, {}).update({k.replace("_", "-"): v for k, v in keys.items()})
        self.write_gsettings(schemas)

    def add_keybinding(self, path: str, name: str, command: str, binding: str) -> None:
        paths = self.gsettings()[MEDIA_KEYS]["custom-keybindings"]
        self.set_gsettings(MEDIA_KEYS, custom_keybindings=[*paths, path])
        self.set_gsettings(CUSTOM + path, name=name, command=command, binding=binding)

    def keybindings(self) -> dict[str, dict[str, str]]:
        """path -> {name, command, binding} of the custom keybindings in the list."""
        schemas = self.gsettings()
        empty = {"name": "", "command": "", "binding": ""}
        return {p: {**empty, **schemas.get(CUSTOM + p, {})} for p in schemas[MEDIA_KEYS]["custom-keybindings"]}

    def our_keybindings(self) -> list[dict[str, str]]:
        return [k for k in self.keybindings().values() if str(self.repo) in command_words(k["command"])[0]]

    def hypr_set(self, **keys) -> None:
        self.hypr_state.write_text(json.dumps({**json.loads(self.hypr_state.read_text()), **keys}))

    @property
    def extension(self) -> Path:
        return self.home / ".local/share/gnome-shell/extensions" / UUID

    @property
    def desktop_file(self) -> Path:
        return self.home / ".local/share/applications/claude-panel.desktop"

    @property
    def session(self) -> Path:
        return self.home / ".local/state/claude-panel/session"

    def toggle(self) -> str:
        return str(self.repo / "scripts" / "toggle.sh")


def command_words(command: str) -> list[str]:
    """A command line as GNOME (g_shell_parse_argv) or sh split it."""
    try:
        return shlex.split(command) or [""]
    except ValueError:
        return [""]


def install_lines(output: str, family: str) -> list[list[str]]:
    """The arguments of every install command printed for that family."""
    found = []
    for line in output.splitlines():
        match = re.search(INSTALL[family] + r"\s+(.*)", line)
        if match:
            found.append(re.split(r"\s+\(|\s{2,}", match.group(1))[0].split())
    return found


def offered(output: str, family: str) -> set[str]:
    words = (word.strip("`'\".,;:") for line in install_lines(output, family) for word in line)
    return {word for word in words if word and not word.startswith("-")}


def other_managers(output: str, family: str) -> list[str]:
    return [p for name, p in INSTALL.items() if name != family and re.search(p, output)]


# ------------------------------------------------------------ C1: which systems are accepted
def computer_for(tmp_path, release: str, desktop: str) -> Computer:
    computer = Computer(tmp_path).linux(release, plasma=desktop == "kde")
    computer.env = DESKTOPS[desktop]
    return computer


@pytest.mark.parametrize("desktop", ["kde", "gnome", "hyprland"])
@pytest.mark.parametrize("distro", sorted(RELEASES))
def test_every_popular_distro_and_desktop_is_accepted(tmp_path, distro, desktop):
    out = computer_for(tmp_path, RELEASES[distro], desktop).run("install.sh")
    assert out.returncode == 0 and ran(out) == ["RUN install/linux []"], out.stdout + out.stderr
    first = out.stdout.splitlines()[0]
    name = ast.literal_eval(RELEASES[distro].splitlines()[0].removeprefix("NAME=")).removesuffix(" Linux")
    assert first.startswith(f"Sistema detectado: {name}") and first.endswith(f"· {LABELS[desktop]}"), first
    assert "--force" not in out.stdout


def test_another_desktop_is_accepted_too(tmp_path):
    out = computer_for(tmp_path, RELEASES["mint"], "xfce").run("install.sh")
    assert out.returncode == 0 and ran(out) == ["RUN install/linux []"], out.stdout + out.stderr


@pytest.mark.parametrize("desktop", ["kde", "gnome", "hyprland"])
@pytest.mark.parametrize("distro", sorted(UNKNOWN))
def test_an_unknown_distro_is_told_and_nothing_is_touched(tmp_path, distro, desktop):
    computer = computer_for(tmp_path, UNKNOWN[distro], desktop)
    out = computer.run("install.sh")
    assert out.returncode == 1 and not ran(out), out.stdout + out.stderr
    assert "No se tocó nada" in out.stdout and "scripts/install.sh --force" in out.stdout
    assert not any(re.search(p, out.stdout) for p in INSTALL.values()), out.stdout  # no command of another distro
    forced = computer.run("install.sh", "--force")
    assert forced.returncode == 0 and ran(forced) == ["RUN install/linux []"], forced.stdout + forced.stderr


# ------------------------------------------------------------ C1: the exact command, never run
@pytest.mark.parametrize(
    "distro", ["fedora", "debian13", "ubuntu2404", "ubuntu2604", "mint", "arch", "manjaro", "tumbleweed", "leap"]
)
def test_kde_says_the_packages_of_its_distro(tmp_path, distro):
    machine = Machine(tmp_path, distro, "kde", missing=("spectacle", "qdbus-qt6"))
    out = machine.install()
    family = machine.family
    assert out.returncode == 1, out.stdout + out.stderr
    assert KDE_PACKAGES[family] <= offered(out.stdout, family), out.stdout
    assert not other_managers(out.stdout, family), out.stdout
    assert not machine.desktop_file.exists() and not (machine.repo / "venv").exists()


@pytest.mark.parametrize("distro", ["fedora", "ubuntu2404", "arch", "tumbleweed"])
def test_hyprland_says_grim_and_slurp(tmp_path, distro):
    machine = Machine(tmp_path, distro, "hyprland", missing=("grim", "slurp"))
    out = machine.install()
    assert {"grim", "slurp"} <= offered(out.stdout, machine.family), out.stdout + out.stderr
    assert not offered(out.stdout, machine.family) & {"spectacle", "kde-spectacle"}


@pytest.mark.parametrize("distro", ["fedora", "ubuntu2404", "arch", "leap"])
def test_gnome_asks_for_nothing_of_kde(tmp_path, distro):
    machine = Machine(tmp_path, distro, "gnome", missing=("wl-copy", "wl-paste"))
    out = machine.install()
    assert out.returncode == 0, out.stdout + out.stderr  # optional: it does not stop the install
    asked = offered(out.stdout, machine.family)
    assert "wl-clipboard" in asked, out.stdout
    assert not asked & {"spectacle", "kde-spectacle", "qt6-qttools", "qdbus-qt6", "qt6-tools", "grim", "slurp"}


@pytest.mark.parametrize(
    ("distro", "suggested"),
    [
        ("fedora", True),
        ("ubuntu2604", True),
        ("arch", True),
        ("tumbleweed", True),
        ("debian13", False),
        ("leap", False),
    ],
)
def test_ydotool_is_only_put_in_a_command_that_can_work(tmp_path, distro, suggested):
    """Leap has no ydotool and Debian 13 only in backports: a plain command with it would fail whole."""
    machine = Machine(tmp_path, distro, "gnome", missing=("ydotool", "ydotoold", "wl-copy", "wl-paste"))
    out = machine.install()
    assert out.returncode == 0, out.stdout + out.stderr
    plain = [words for words in install_lines(out.stdout, machine.family) if "-t" not in words]
    assert any("ydotool" in words for words in plain) == suggested, out.stdout
    assert "ydotool" in out.stdout  # it is said either way


@pytest.mark.parametrize("distro", ["debian13", "arch"])
def test_without_uv_it_stops_and_says_it(tmp_path, distro):
    machine = Machine(tmp_path, distro, "gnome", missing=("uv",))
    out = machine.install()
    assert out.returncode == 1 and "uv" in out.stdout, out.stdout + out.stderr
    assert not other_managers(out.stdout, machine.family) and not machine.desktop_file.exists()


@pytest.mark.parametrize(("distro", "desktop"), [("silverblue", "gnome"), ("fedora", "kde"), ("bazzite", "kde")])
def test_an_atomic_fedora_is_told_to_use_rpm_ostree(tmp_path, distro, desktop):
    missing = ("spectacle", "qdbus-qt6") if desktop == "kde" else ("wl-copy", "wl-paste")
    machine = Machine(tmp_path, distro, desktop, atomic=True, missing=missing)
    out = machine.install()
    lines = [line for line in out.stdout.splitlines() if "rpm-ostree install" in line]
    expected = {"spectacle", "qt6-qttools"} if desktop == "kde" else {"wl-clipboard"}
    assert lines and expected <= set(re.findall(r"[\w.+-]+", " ".join(lines))), out.stdout + out.stderr
    assert "dnf install" not in out.stdout


def test_an_atomic_fedora_with_everything_installs_with_pyside_from_pypi(tmp_path):
    machine = Machine(tmp_path, "silverblue", "gnome", atomic=True)
    machine.installed()
    assert_pypi_venv(machine)


# ------------------------------------------------------------ C2: Python and Qt
def venv_call(machine: Machine) -> str:
    (call,) = [c for c in machine.calls("uv") if c.startswith("uv venv")]
    return call


def assert_pypi_venv(machine: Machine) -> None:
    call = venv_call(machine)
    assert "--system-site-packages" not in call, call
    assert re.search(r"(--python|-p)[ =](>=3\.12,<3\.15|3\.1[234])\b", call), call
    assert any("pip install" in c and "pyside6" in c.lower() for c in machine.calls("uv")), machine.calls("uv")


def test_fedora_keeps_the_pyside_of_the_system(tmp_path):
    machine = Machine(tmp_path, "fedora", "kde")
    machine.installed()
    assert "--system-site-packages" in venv_call(machine)
    assert not any("pip install" in c and "pyside6" in c.lower() for c in machine.calls("uv"))


@pytest.mark.parametrize(
    ("distro", "pyside"),
    [
        ("fedora", False),
        ("debian13", False),
        ("debian13", True),
        ("ubuntu2404", False),
        ("arch", True),
        ("tumbleweed", False),
    ],
)
def test_elsewhere_pyside_comes_from_pypi(tmp_path, distro, pyside):
    machine = Machine(tmp_path, distro, "gnome", pyside=pyside)
    out = machine.installed()
    assert_pypi_venv(machine)
    assert "python3-pyside6" not in out


# ------------------------------------------------------------ the whole install, on each desktop
@pytest.mark.parametrize(("distro", "desktop"), [("fedora", "kde"), ("debian13", "kde"), ("arch", "kde")])
def test_kde_is_set_up_as_always(tmp_path, distro, desktop):
    machine = Machine(tmp_path, distro, desktop)
    machine.installed()
    assert "X-KDE-Shortcuts=Meta+C" in machine.desktop_file.read_text()
    assert (
        "kwriteconfig6 --file kglobalshortcutsrc --group services --group claude-panel.desktop --key _launch Meta+C"
        in machine.calls("kwriteconfig6")
    )
    rules = configparser_of(machine.home / ".config/kwinrulesrc")
    assert rules == {  # the KWin rule, exactly the one of today
        "33333333-cccc": {
            "Description": "Ventanita Estrela (chat)",
            "wmclass": "claude-panel",
            "wmclassmatch": "1",
            "title": "Estrela",
            "titlematch": "1",
            "above": "true",
            "aboverule": "3",
            "skiptaskbar": "true",
            "skiptaskbarrule": "2",
            "skippager": "true",
            "skippagerrule": "2",
        },
        "General": {"rules": "33333333-cccc", "count": "1"},
    }


@pytest.mark.parametrize("current", ["", "X-Generic"])
def test_a_kde_that_only_says_full_session_is_set_up_as_kde(tmp_path, current):
    """No plasmashell in the PATH and no name in XDG_CURRENT_DESKTOP: it must not turn into «another» desktop."""
    machine = Machine(tmp_path, "fedora", "kde")
    machine.remove("plasmashell")
    out = machine.script("install.sh", XDG_CURRENT_DESKTOP=current, KDE_FULL_SESSION="true")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "KDE Plasma" in out.stdout and not machine.forbidden()
    assert "X-KDE-Shortcuts=Meta+C" in machine.desktop_file.read_text()


# ------------------------------------------------------------ Plasma 5 (G3), and a Plasma 6 without its tool
@pytest.mark.parametrize("distro", ["ubuntu2404", "debian13"])
def test_plasma_5_is_installed_as_another_desktop(tmp_path, distro):
    """It used to be refused untouched; now nothing of Plasma 6 may be used, or the script dies half way."""
    machine = Machine(tmp_path, distro, "kde")
    for tool in ("kwriteconfig6", "kreadconfig6", "kbuildsycoca6"):
        machine.remove(tool)
    out = machine.script("install.sh", KDE_SESSION_VERSION="5")
    assert out.returncode == 0, out.stdout + out.stderr
    assert not machine.forbidden() and "command not found" not in out.stderr
    assert "KDE Plasma" not in out.stdout
    assert machine.desktop_file.is_file() and "X-KDE-Shortcuts" not in machine.desktop_file.read_text()
    assert not (machine.home / ".config/kwinrulesrc").exists()
    assert not [c for c in machine.calls() if "org.kde." in c]


@pytest.mark.parametrize("distro", ["fedora", "arch"])
def test_plasma_6_without_kwriteconfig6_is_told_before_anything_is_made(tmp_path, distro):
    machine = Machine(tmp_path, distro, "kde", missing=("kwriteconfig6",))
    out = machine.script("install.sh", KDE_SESSION_VERSION="6")
    assert out.returncode != 0 and "kwriteconfig6" in out.stdout, out.stdout + out.stderr
    assert not machine.forbidden() and "command not found" not in out.stderr
    assert not (machine.repo / "venv").exists() and not machine.desktop_file.exists()
    assert not machine.session.exists() and not (machine.home / ".config/kwinrulesrc").exists()


def configparser_of(path: Path) -> dict:
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    ini.read(path)
    return {name: dict(ini[name]) for name in ini.sections()}


@pytest.mark.parametrize("distro", ["arch", "tumbleweed"])
def test_kde_outside_fedora_accepts_its_qdbus6(tmp_path, distro):
    """Arch and openSUSE ship qdbus6, not qdbus-qt6 (hechos §1): what was asked for is installed."""
    machine = Machine(tmp_path, distro, "kde", missing=("qdbus-qt6",))
    machine.logged("qdbus6")
    machine.installed()
    assert "qdbus6 org.kde.KWin /KWin reconfigure" in machine.calls("qdbus6")


@pytest.mark.parametrize(
    ("distro", "desktop"),
    [
        ("fedora", "gnome"),
        ("ubuntu2404", "gnome"),
        ("arch", "hyprland"),
        ("fedora", "hyprland"),
        ("mint", "xfce"),
        ("leap", "gnome"),
    ],
)
def test_outside_kde_nothing_of_kde_is_touched_or_said(tmp_path, distro, desktop):
    machine = Machine(tmp_path, distro, desktop)
    out = machine.installed()
    assert machine.desktop_file.is_file() and machine.toggle() in machine.desktop_file.read_text()
    assert not (machine.home / ".config/kwinrulesrc").exists()
    assert not (machine.home / ".config/kglobalshortcutsrc").exists()
    assert "KDE" not in out and "polkit-kde" not in out, out
    if desktop != "gnome":
        assert not machine.calls("gsettings") and not machine.extension.exists()
    if desktop != "hyprland":
        assert not (machine.home / ".config/hypr").exists()


@pytest.mark.parametrize(
    ("distro", "desktop", "name", "label"),
    [
        ("fedora", "kde", "Fedora Linux 44", "Plasma"),
        ("ubuntu2404", "gnome", "Ubuntu 24.04 LTS", "GNOME"),
        ("arch", "hyprland", "Arch Linux", "Hyprland"),
    ],
)
def test_new_notes_say_the_real_distro_and_desktop(tmp_path, distro, desktop, name, label):
    machine = Machine(tmp_path, distro, desktop)
    machine.installed()
    notes = (machine.session / "CLAUDE.md").read_text()
    assert name in notes and label in notes
    if desktop != "kde":
        for word in ("KDE", "Plasma", "Fedora"):
            assert word not in notes, word
    assert "pkexec" in notes and "{" not in notes


def test_notes_that_exist_are_not_touched(tmp_path):
    machine = Machine(tmp_path, "ubuntu2404", "gnome")
    mine = "# Mías\n- Uso KDE Plasma en otra máquina\n- memoria-por-app: como siempre\n"
    machine.session.mkdir(parents=True)
    (machine.session / "CLAUDE.md").write_text(mine)
    machine.installed()
    assert (machine.session / "CLAUDE.md").read_text() == mine


# ------------------------------------------------------------ GNOME: the extension (C5)
def test_gnome_installs_and_enables_the_extension_and_says_to_log_out(tmp_path):
    machine = Machine(tmp_path, "ubuntu2404", "gnome")
    machine.set_gsettings(
        "org.gnome.shell",
        enabled_extensions=["appindicator@x", "otra@y"],
        disabled_extensions=[UUID, "apagada@z"],
    )
    out = machine.installed()
    assert (machine.extension / "metadata.json").is_file() and (machine.extension / "extension.js").is_file()
    shell = machine.gsettings()["org.gnome.shell"]
    assert shell["enabled-extensions"] == ["appindicator@x", "otra@y", UUID]
    assert shell["disabled-extensions"] == ["apagada@z"]
    assert re.search(r"(?i)extensi[oó]n", out) and re.search(r"(?i)(cierra|cerrar|cerrando)( la)? sesión", out), out


def test_gnome_with_user_extensions_off_is_told_and_left_as_it_is(tmp_path):
    machine = Machine(tmp_path, "fedora", "gnome")
    machine.set_gsettings("org.gnome.shell", disable_user_extensions=True)
    out = machine.installed()
    assert machine.gsettings()["org.gnome.shell"]["disable-user-extensions"] is True
    assert re.search(r"(?i)extensiones.*(desactivad|apagad)|disable-user-extensions", out), out


def test_gnome_without_gsettings_does_not_break_the_install(tmp_path):
    machine = Machine(tmp_path, "arch", "gnome", missing=("gsettings",))
    out = machine.installed()
    assert machine.desktop_file.is_file() and "Super+C" in out


# ------------------------------------------------------------ GNOME: Super+C (C6)
def test_gnome_adds_super_c_keeping_the_users_shortcuts(tmp_path):
    machine = Machine(tmp_path, "ubuntu2404", "gnome")
    mine = f"{CUSTOM_DIR}/custom0/"
    machine.add_keybinding(mine, "Terminal", "kgx", "<Super>t")
    machine.installed()
    bindings = machine.keybindings()
    assert bindings[mine] == {"name": "Terminal", "command": "kgx", "binding": "<Super>t"}
    (ours,) = machine.our_keybindings()
    assert ours["binding"].lower() == "<super>c" and ours["name"]
    assert command_words(ours["command"]) == [machine.toggle()]
    assert len(bindings) == 2


@pytest.mark.parametrize("name", ["mis cosas/repo", "José's apps/repo", 'repo "v2"', "tilde~y (x)"])
def test_gnome_shortcut_works_with_any_path(tmp_path, name):
    machine = Machine(tmp_path, "fedora", "gnome", repo_name=name)
    machine.installed()
    (ours,) = machine.our_keybindings()
    assert command_words(ours["command"]) == [machine.toggle()], ours["command"]


def is_super_shift_c(binding: str) -> bool:
    modifiers = re.findall(r"<(\w+)>", binding.lower())
    return sorted(modifiers) == ["shift", "super"] and binding.lower().rsplit(">", 1)[1] == "c"


SAYS_SHIFT = r"Super\+(Shift|Mayús)\+C"


@pytest.mark.parametrize("binding", ["<Super>c", "<Super>C"])
def test_gnome_super_c_of_the_user_is_not_taken(tmp_path, binding):
    machine = Machine(tmp_path, "fedora", "gnome")
    mine = f"{CUSTOM_DIR}/custom0/"
    machine.add_keybinding(mine, "Mi calculadora", "gnome-calculator", binding)
    out = machine.installed()
    assert machine.keybindings()[mine]["binding"] == binding
    assert [k for k in machine.keybindings().values() if k["binding"].lower() == "<super>c"] == [
        machine.keybindings()[mine]
    ]
    assert "Super+C" in out and ("Mi calculadora" in out or "gnome-calculator" in out), out
    (ours,) = machine.our_keybindings()  # the next key over, and it is said (G8)
    assert is_super_shift_c(ours["binding"]) and re.search(SAYS_SHIFT, out), out


@pytest.mark.parametrize(
    ("schema", "key"),
    [("org.gnome.desktop.wm.keybindings", "close"), ("org.gnome.shell.keybindings", "toggle-overview")],
)
def test_gnome_super_c_of_the_system_is_not_taken(tmp_path, schema, key):
    machine = Machine(tmp_path, "ubuntu2604", "gnome")
    machine.set_gsettings(schema, **{key.replace("-", "_"): ["<Super>c"]})
    out = machine.installed()
    assert machine.gsettings()[schema][key] == ["<Super>c"]
    assert not [k for k in machine.keybindings().values() if k["binding"].lower() == "<super>c"]
    assert "Super+C" in out and re.search(r"(?i)ocupad|ya (lo )?(está|usa)|en uso", out), out
    (ours,) = machine.our_keybindings()
    assert is_super_shift_c(ours["binding"]) and command_words(ours["command"]) == [machine.toggle()]
    assert re.search(SAYS_SHIFT, out), out


@pytest.mark.parametrize("shifted", ["<Super><Shift>c", "<Shift><Super>C"])
def test_gnome_with_both_keys_taken_nothing_is_taken(tmp_path, shifted):
    machine = Machine(tmp_path, "fedora", "gnome")
    machine.add_keybinding(f"{CUSTOM_DIR}/custom0/", "Mi calculadora", "gnome-calculator", "<Super>c")
    machine.add_keybinding(f"{CUSTOM_DIR}/custom1/", "Mi reloj", "gnome-clocks", shifted)
    before = machine.keybindings()
    out = machine.installed()
    assert machine.keybindings() == before
    assert "Super+C" in out and re.search(r"(?i)ocupad|ya (lo )?(está|usa)|en uso", out), out


def test_gnome_super_shift_c_of_the_system_is_not_taken_either(tmp_path):
    machine = Machine(tmp_path, "ubuntu2604", "gnome")
    machine.set_gsettings("org.gnome.desktop.wm.keybindings", close=["<Super>c"])
    machine.set_gsettings("org.gnome.shell.keybindings", toggle_overview=["<Shift><Super>c"])
    machine.installed()
    assert machine.our_keybindings() == []


@pytest.mark.parametrize("taken", [False, True])
def test_gnome_keeps_the_key_the_user_chose(tmp_path, taken):
    machine = Machine(tmp_path, "arch", "gnome")
    if taken:
        machine.add_keybinding(f"{CUSTOM_DIR}/custom0/", "Mi calculadora", "gnome-calculator", "<Super>c")
    machine.installed()
    paths = machine.gsettings()[MEDIA_KEYS]["custom-keybindings"]
    (ours,) = [p for p in paths if str(machine.repo) in machine.keybindings()[p]["command"]]
    machine.set_gsettings(CUSTOM + ours, binding="<Super>x")
    machine.installed()
    assert machine.keybindings()[ours]["binding"] == "<Super>x" and len(machine.our_keybindings()) == 1


def test_gnome_twice_changes_nothing(tmp_path):
    machine = Machine(tmp_path, "arch", "gnome")
    machine.add_keybinding(f"{CUSTOM_DIR}/custom0/", "Terminal", "kgx", "<Super>t")
    machine.installed()
    first = machine.gsettings()
    out = machine.installed()
    assert machine.gsettings() == first
    assert not re.search(r"(?i)Super\+C.*(ocupad|en uso)", out), out  # our own shortcut is not «occupied»
