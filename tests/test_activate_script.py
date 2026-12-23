"""El script de «Activar» (C8, decisión 9): el que corre como root por pkexec, aquí con todo falso.

Sus rutas de /etc y /run se cambian por carpetas temporales; los gestores de paquetes, `systemctl`, `modprobe`,
`stat` e `ydotoold` son programas de mentira. Nada corre como root.
"""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from claude_panel.system import desktop_actions as da
from conftest import program

BASH = "/bin/bash"
SERVICE = "claude-panel-ydotoold.service"
MANAGERS = ("dnf", "apt-get", "pacman", "zypper")
PACKAGES = {"ydotool", "ydotoold", "wl-clipboard"}
HELP_NEW = "Usage: ydotoold [OPTION]...\n  -p, --socket-path=PATH  Custom socket path\n  -P, --socket-perm=PERM"
HELP_OLD = "Usage: ydotoold\n  -h, --help  Show this help"  # 0.1.x: one fixed socket, none of the options
OWN_CODES = {0, 1, 2, 3, 4, 5, 126, 127}  # the ones the script already uses, and the shell's


class Root:
    """A computer as the script sees it. `installs` is the ydotool the package manager brings (None: none)."""

    def __init__(
        self,
        tmp: Path,
        manager: str | None = "dnf",
        *,
        installed: str | None = None,
        installs: str | None = HELP_NEW,
        manager_code: int = 0,
        help_to: str = "",
        atomic: bool = False,
        socket: bool = True,
    ):
        self.tmp, self.bin, self.log = tmp, tmp / "bin", tmp / "calls.log"
        self.units, self.run_dir = tmp / "etc" / "systemd" / "system", tmp / "run"
        for folder in (self.bin, self.units, tmp / "etc" / "modules-load.d", self.run_dir):
            folder.mkdir(parents=True)
        for tool in ("bash", "cat", "grep", "sed", "awk", "rm", "mkdir", "head", "tr", "cut", "dirname", "touch", "cp"):
            (self.bin / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
        for tool in ("seq", "tail"):
            (self.bin / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
        self.help_to = help_to
        if atomic:
            (self.run_dir / "ostree-booted").write_text("")
            program(self.bin / "rpm-ostree", f'echo "rpm-ostree $*" >> "{self.log}"')
        if installed:
            for name in ("ydotool", "ydotoold", "wl-copy", "wl-paste"):
                self.put(self.bin / name, installed)
        ready = tmp / "packages"
        ready.mkdir()
        for name in ("ydotool", "ydotoold", "wl-copy", "wl-paste"):
            if installs is not None or name.startswith("wl-"):
                self.put(ready / name, installs or "")
        program(self.bin / "modprobe", "exit 0")
        if manager:
            runner = shlex.quote(os.readlink(self.bin / "modprobe"))
            program(
                self.bin / manager,
                f'echo "{manager} $*" >> "{self.log}"\n'
                f"[ {manager_code} = 0 ] || {{ echo 'Unable to locate package ydotool' >&2; exit {manager_code}; }}\n"
                f'for f in "{ready}"/*.body; do\n'
                f"  n=${{f##*/}}; n=${{n%.body}}\n"
                f'  /bin/ln -sf {runner} "{self.bin}/$n"; /bin/cp "$f" "{self.bin}/$n.body"\n'
                "done",
            )
        maker = tmp / "make_socket.py"  # not socket.py: it would hide the module it imports
        maker.write_text(
            "import os, socket, sys\n"
            "os.makedirs(sys.argv[1], exist_ok=True)\n"
            "os.chdir(sys.argv[1])  # a short name: the whole path is too long for a unix socket\n"
            "socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM).bind('socket')\n"
        )
        folder = self.run_dir / "claude-panel-ydotoold"
        make = f"{shlex.quote(sys.executable)} {shlex.quote(str(maker))} {shlex.quote(str(folder))}"
        program(
            self.bin / "systemctl",
            f'echo "systemctl $*" >> "{self.log}"\ncase "$*" in *enable*) {make if socket else "true"} ;; esac',
        )
        program(self.bin / "sleep", "exit 0")
        program(self.bin / "stat", "echo 1000")

    def put(self, path: Path, help_text: str) -> None:
        body = f"case \"${{1:-}}\" in --help|-h) printf '%b\\n' {shlex.quote(help_text)} {self.help_to} ;; esac"
        program(path, body)

    def run(self, uid: str = "1000", gid: str = "1000") -> subprocess.CompletedProcess:
        script = da.ACTIVATE_SCRIPT.replace("/etc/", f"{self.tmp}/etc/").replace("/run/", f"{self.run_dir}/")
        return subprocess.run(
            [BASH, "-c", script, "claude-panel", uid, gid],
            env={"PATH": str(self.bin)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
        )

    def calls(self, name: str = "") -> list[str]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line for line in lines if line.startswith(name)]

    @property
    def unit(self) -> Path:
        return self.units / SERVICE


def last_line(out: subprocess.CompletedProcess) -> str:
    """What the app shows when it fails (desktop_actions.start_activation)."""
    return out.stdout.strip().splitlines()[-1]


def assert_no_service(root: Root) -> None:
    assert not root.unit.exists(), root.unit.read_text()
    assert not [c for c in root.calls("systemctl") if "enable" in c or "start" in c], root.calls()


def assert_service(root: Root, out: subprocess.CompletedProcess) -> None:
    assert out.returncode == 0 and last_line(out) == "listo", out.stdout
    unit = root.unit.read_text()
    assert f"--socket-path={root.run_dir}/claude-panel-ydotoold/socket" in unit
    assert "--socket-perm=0600 --socket-own=1000:1000" in unit
    assert f"systemctl enable --now {SERVICE}" in root.calls("systemctl")


@pytest.mark.parametrize("manager", MANAGERS)
def test_it_installs_with_the_manager_of_the_distro(tmp_path, manager):
    root = Root(tmp_path, manager)
    out = root.run()
    assert_service(root, out)
    (call,) = [c for c in root.calls(manager) if "ydotool" in c]
    words = call.split()[1:]
    assert {w for w in words if not w.startswith("-") and w != "install"} <= PACKAGES, call
    assert {"ydotool", "wl-clipboard"} <= set(words), call
    # pkexec gives no terminal: a question would never be answered
    if manager == "pacman":
        assert "--noconfirm" in words and any(w.startswith("-S") for w in words), call
        assert "-Sy" not in words and "-Syu" not in words, call  # never a partial upgrade
    elif manager == "zypper":
        assert {"-n", "--non-interactive", "-y", "--no-confirm"} & set(words) and {"install", "in"} & set(words), call
    else:
        assert "-y" in words and "install" in words, call
    assert all(c.split()[0] in (manager, "systemctl") for c in root.calls()), root.calls()


def test_with_everything_there_no_manager_is_run(tmp_path):
    root = Root(tmp_path, "apt-get", installed=HELP_NEW)
    assert_service(root, root.run())
    assert not root.calls("apt-get")


def test_a_help_written_to_stderr_counts_too(tmp_path):
    root = Root(tmp_path, "dnf", installed=HELP_NEW, help_to=">&2")
    assert_service(root, root.run())


@pytest.mark.parametrize("already", [True, False], ids=["ya-estaba", "recien-instalado"])
@pytest.mark.parametrize("manager", ["apt-get", "dnf"])
def test_ydotool_0_1_is_said_and_leaves_no_service(tmp_path, manager, already):
    root = Root(tmp_path, manager, installed=HELP_OLD if already else None, installs=HELP_OLD)
    out = root.run()
    assert out.returncode not in OWN_CODES, (out.returncode, out.stdout)
    message = last_line(out)
    assert "ydotool" in message and any(word in message for word in ("versión", "0.1", "1.0", "antigu")), message
    assert_no_service(root)


@pytest.mark.parametrize("manager", ["apt-get", "zypper"])
def test_a_package_that_does_not_exist_is_said_and_leaves_no_service(tmp_path, manager):
    """Leap has no ydotool; Debian 13 only in backports."""
    root = Root(tmp_path, manager, installs=None, manager_code=100)
    out = root.run()
    assert out.returncode != 0 and "ydotool" in last_line(out), out.stdout
    assert_no_service(root)


def test_a_manager_that_says_yes_and_installs_nothing_leaves_no_service(tmp_path):
    root = Root(tmp_path, "zypper", installs=None)
    out = root.run()
    assert out.returncode != 0 and "ydotool" in last_line(out), out.stdout
    assert_no_service(root)


@pytest.mark.parametrize("manager", [None, "dnf"])
def test_an_atomic_image_is_told_and_nothing_is_installed(tmp_path, manager):
    root = Root(tmp_path, manager, atomic=True)
    out = root.run()
    assert out.returncode != 0, out.stdout
    message = last_line(out)
    assert "rpm-ostree install" in message and "ydotool" in message and "wl-clipboard" in message, message
    assert not root.calls("dnf") and not root.calls("rpm-ostree")  # it only says it
    assert_no_service(root)


def test_an_atomic_image_that_has_the_packages_gets_the_service(tmp_path):
    root = Root(tmp_path, "dnf", installed=HELP_NEW, atomic=True)
    assert_service(root, root.run())


def test_without_a_known_manager_it_says_what_to_install(tmp_path):
    root = Root(tmp_path, None)
    out = root.run()
    assert out.returncode == 3 and "ydotool" in last_line(out), out.stdout
    assert_no_service(root)


def test_a_socket_that_never_appears_is_an_error(tmp_path):
    root = Root(tmp_path, "dnf", installed=HELP_NEW, socket=False)
    assert root.run().returncode == 4


@pytest.mark.parametrize("uid", ["1000; rm -rf /", "$(id)", "-1", "10 00"])
def test_odd_ids_stop_before_anything(tmp_path, uid):
    root = Root(tmp_path, "pacman")
    assert root.run(uid=uid).returncode == 2
    assert root.calls() == [] and not root.unit.exists()
