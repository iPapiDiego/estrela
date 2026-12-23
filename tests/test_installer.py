"""scripts/install.sh and uninstall.sh: one command that detects the system, and the Linux uninstaller.

No Fedora is needed: `uname`, `os-release`, `plasmashell` and the KDE tools are stand-ins.
"""

import configparser
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.system import bundle
from conftest import program

pytestmark = pytest.mark.slow  # every test runs the real scripts: CI, and `pytest -m ""` when scripts/ change

BASH = "/bin/bash"  # 3.2 on a Mac: the dispatchers must work with it
SCRIPTS = config.ROOT / "scripts"

FEDORA = 'NAME="Fedora Linux"\nVERSION_ID=43\nID=fedora\n'
UBUNTU = 'NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\nID_LIKE=debian\n'
NOBARA = 'NAME="Nobara Linux"\nVERSION_ID=43\nID=nobara\nID_LIKE="rhel fedora"\n'
GENTOO = 'NAME="Gentoo"\nID=gentoo\n'  # no family the installer knows
VOID = 'NAME="Void"\nID=void\n'


def copy_scripts(repo: Path) -> None:
    shutil.copytree(SCRIPTS, repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))


# ------------------------------------------------------------ the dispatchers
class Computer:
    """A copy of scripts/ whose platform scripts only say that they ran, and with what."""

    def __init__(self, tmp: Path):
        self.repo, self.bin = tmp / "repo", tmp / "bin"
        self.release = tmp / "os-release"
        self.env: dict[str, str] = {}  # the desktop of the session, when a test needs one
        self.bin.mkdir()
        copy_scripts(self.repo)
        for action in ("install", "uninstall"):
            for system in ("linux", "macos"):
                fake = self.repo / "scripts" / action / f"{system}.sh"
                fake.write_text(f'echo "RUN {action}/{system} [$*]"\n')
        # The only programs in the PATH: a real plasmashell on this machine cannot get in.
        for tool in ("bash", "dirname"):
            (self.bin / tool).symlink_to(shutil.which(tool))

    def mac(self) -> "Computer":
        program(self.bin / "uname", "echo Darwin")
        program(self.bin / "sw_vers", "echo 27.2")
        return self

    def linux(self, release: str, plasma: bool = True) -> "Computer":
        program(self.bin / "uname", "echo Linux")
        self.release.write_text(release)
        if plasma:
            program(self.bin / "plasmashell", "exit 0")
        return self

    def run(self, script: str, *args: str) -> subprocess.CompletedProcess:
        env = {"PATH": str(self.bin), "CLAUDE_PANEL_OS_RELEASE": str(self.release), **self.env}
        command = [BASH, str(self.repo / "scripts" / script), *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)


@pytest.fixture
def computer(tmp_path):
    return Computer(tmp_path)


def ran(out: subprocess.CompletedProcess) -> list[str]:
    return [line for line in out.stdout.splitlines() if line.startswith("RUN ")]


@pytest.mark.parametrize(
    ("script", "args", "expected"),
    [
        ("install.sh", (), "RUN install/macos []"),
        ("install.sh", ("--no-autostart",), "RUN install/macos [--no-autostart]"),
        ("install.sh", ("--autostart",), "RUN install/macos [--autostart]"),
        ("uninstall.sh", (), "RUN uninstall/macos []"),
        ("uninstall.sh", ("--purge-data",), "RUN uninstall/macos [--purge-data]"),
    ],
)
def test_on_a_mac(computer, script, args, expected):
    out = computer.mac().run(script, *args)
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.splitlines() == ["Sistema detectado: macOS 27.2", expected]
    assert out.stderr == ""


@pytest.mark.parametrize(
    ("release", "script", "args", "label", "expected"),
    [
        (FEDORA, "install.sh", (), "Fedora 43", "RUN install/linux []"),
        (NOBARA, "install.sh", (), "Nobara 43", "RUN install/linux []"),
        (FEDORA, "uninstall.sh", (), "Fedora 43", "RUN uninstall/linux []"),
        (FEDORA, "uninstall.sh", ("--purge-data",), "Fedora 43", "RUN uninstall/linux [--purge-data]"),
    ],
)
def test_on_fedora_with_plasma(computer, release, script, args, label, expected):
    computer.env = {"XDG_CURRENT_DESKTOP": "KDE"}
    out = computer.linux(release).run(script, *args)
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.splitlines() == [f"Sistema detectado: {label} · KDE Plasma", expected]
    assert out.stderr == ""


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
@pytest.mark.parametrize("release", [GENTOO, VOID, ""], ids=["gentoo", "void", "vacio"])
def test_another_linux_touches_nothing(computer, script, release):
    out = computer.linux(release, plasma=False).run(script)
    assert out.returncode == 1 and not ran(out), out.stdout + out.stderr
    assert f"scripts/{script} --force" in out.stdout


def test_a_system_without_os_release(computer):
    computer.linux(FEDORA)
    computer.release.unlink()
    out = computer.run("install.sh")
    assert out.returncode == 1 and not ran(out) and out.stderr == "", out.stdout + out.stderr


@pytest.mark.parametrize(
    ("script", "args", "expected"),
    [
        ("install.sh", ("--force",), "RUN install/linux []"),
        ("uninstall.sh", ("--force", "--purge-data"), "RUN uninstall/linux [--purge-data]"),
    ],
)
def test_force_tries_anyway(computer, script, args, expected):
    out = computer.linux(GENTOO, plasma=False).run(script, *args)
    assert out.returncode == 0 and ran(out) == [expected], out.stdout + out.stderr
    assert "--force" in out.stdout and "puede fallar" in out.stdout


@pytest.mark.parametrize(
    ("system", "script", "option"),
    [
        ("linux", "install.sh", "--autostart"),
        ("linux", "install.sh", "--no-autostart"),
        ("linux", "install.sh", "--purge-data"),
        ("linux", "uninstall.sh", "--autostart"),
        ("linux", "install.sh", "--nope"),
        ("mac", "install.sh", "--force"),
        ("mac", "install.sh", "--purge-data"),
        ("mac", "uninstall.sh", "--force"),
        ("mac", "uninstall.sh", "--no-autostart"),
    ],
)
def test_an_option_of_the_other_system_is_an_error(computer, system, script, option):
    computer.mac() if system == "mac" else computer.linux(FEDORA)
    out = computer.run(script, option)
    assert out.returncode == 2 and not ran(out), out.stdout + out.stderr
    assert f"Opción no válida en este sistema: {option}" in out.stdout and f"Uso: scripts/{script}" in out.stdout


@pytest.mark.parametrize("flag", ["-h", "--help"])
@pytest.mark.parametrize(
    ("script", "options"),
    [
        ("install.sh", ("--no-autostart", "--autostart", "--force")),
        ("uninstall.sh", ("--purge-data", "--force")),
    ],
)
def test_help_shows_the_options_of_both_systems(computer, flag, script, options):
    out = computer.linux(UBUNTU, plasma=False).run(script, flag)
    assert out.returncode == 0 and not ran(out), out.stdout + out.stderr
    assert f"Uso: scripts/{script}" in out.stdout and "macOS" in out.stdout and "Linux" in out.stdout
    assert "En Fedora con KDE Plasma:" not in out.stdout  # Linux is no longer only that
    for option in options:
        assert option in out.stdout


def test_an_unknown_system(computer):
    program(computer.bin / "uname", "echo FreeBSD")
    out = computer.run("install.sh")
    assert out.returncode == 1 and not ran(out) and "FreeBSD" in out.stdout, out.stdout + out.stderr


def test_the_exit_code_of_the_platform_script_is_kept(computer):
    computer.mac()
    (computer.repo / "scripts" / "install" / "macos.sh").write_text("exit 7\n")
    assert computer.run("install.sh").returncode == 7


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh", "dispatch.sh"])
def test_the_dispatchers_parse_with_the_bash_of_macos(script):
    subprocess.run([BASH, "-n", SCRIPTS / script], check=True)


@pytest.mark.parametrize("script", ["install.sh", "uninstall.sh"])
def test_the_dispatchers_can_be_run(script):
    assert os.access(SCRIPTS / script, os.X_OK)


# ------------------------------------------------------------ the Linux installer
def test_the_linux_installer_finds_the_repository_from_its_folder(tmp_path):
    repo, bin_, log = tmp_path / "repo", tmp_path / "bin", tmp_path / "calls.log"
    copy_scripts(repo)
    bin_.mkdir()
    for tool in ("python3", "qdbus-qt6", "spectacle", "kwriteconfig6", "kreadconfig6", "claude"):  # Plasma 6 (G3)
        program(bin_ / tool, "exit 0")
    program(bin_ / "uv", f'echo "uv $*" >> "{log}"\nexit 1')  # stop at the first thing it installs
    (tmp_path / "os-release").write_text(FEDORA)  # Fedora with python3-pyside6: the system's one is used
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{bin_}:/usr/bin:/bin",
        "CLAUDE_PANEL_OS_RELEASE": str(tmp_path / "os-release"),
        "XDG_CURRENT_DESKTOP": "KDE",
    }
    subprocess.run([BASH, repo / "scripts" / "install" / "linux.sh"], env=env, capture_output=True, timeout=30)
    assert log.read_text() == f"uv venv --system-site-packages --quiet {repo.resolve()}/venv\n"


def installer_section(start: str, end: str) -> str:
    """Part of install/linux.sh: the rest of it needs a real Fedora."""
    script = (SCRIPTS / "install" / "linux.sh").read_text()
    return script[script.index(start) : script.index(end)]


@pytest.mark.parametrize(
    ("lspci", "gpu"),
    [
        ('echo "00:02.0 VGA compatible controller: Intel UHD"', "GPU Intel UHD,"),
        ('echo "00:1f.0 ISA bridge: Intel"', "GPU desconocida,"),  # no graphics card listed
        ("exit 1", "GPU desconocida,"),
        (None, "GPU desconocida,"),  # not installed
    ],
)
def test_the_installer_goes_on_without_a_graphics_card(tmp_path, lspci, gpu):
    (tmp_path / "bin").mkdir()
    for tool in ("grep", "sed", "paste", "cut", "awk"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool))
    if lspci:
        program(tmp_path / "bin" / "lspci", lspci)
    release, cpu, memory = tmp_path / "os-release", tmp_path / "cpuinfo", tmp_path / "meminfo"
    release.write_text('PRETTY_NAME="Fedora Linux 43"\n')
    cpu.write_text("model name\t: Intel i5\n")
    memory.write_text("MemTotal: 12000000 kB\n")
    section = installer_section("OS_NAME=$(", 'mkdir -p "$SESSION"')
    for real, fake in (("/etc/os-release", release), ("/proc/cpuinfo", cpu), ("/proc/meminfo", memory)):
        section = section.replace(real, str(fake))
    done = subprocess.run(
        # no -u: the section may use what the lines above it set (the desktop), which this piece leaves out
        [BASH, "-c", "set -eo pipefail\n" + section + 'echo "$SYSTEM"'],
        env={"PATH": str(tmp_path / "bin"), "XDG_CURRENT_DESKTOP": "KDE"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and gpu in done.stdout, done.stdout + done.stderr


# ------------------------------------------------------------ the KWin window rule
# kwriteconfig6 / kreadconfig6 for the tests: same options, over the same files.
KCONFIG = """
import configparser, os, sys
from pathlib import Path

mode, args = sys.argv[1], sys.argv[2:]
groups, values, options = [], [], {}
while args:
    arg = args.pop(0)
    if arg == "--group":
        groups.append(args.pop(0))
    elif arg in ("--file", "--key"):
        options[arg] = args.pop(0)
    elif arg == "--delete":
        options[arg] = True
    else:
        values.append(arg)
path = Path(os.environ.get("XDG_CONFIG_HOME") or Path(os.environ["HOME"]) / ".config") / options["--file"]
ini = configparser.ConfigParser(interpolation=None, default_section="\\0")
ini.optionxform = str
ini.read(path)
section, key = "][".join(groups), options["--key"]
if mode == "read":
    print(ini.get(section, key, fallback=""))
else:
    if "--delete" in options:
        if ini.has_section(section):
            ini.remove_option(section, key)
            if not ini.options(section):
                ini.remove_section(section)
    else:
        if not ini.has_section(section):
            ini.add_section(section)
        ini.set(section, key, values[0])
    with path.open("w") as out:
        ini.write(out, space_around_delimiters=False)
"""

OTHER_RULE = "[11111111-aaaa]\nDescription=Mi regla\nwmclass=claude-panel-otra\nabove=true\n"


def our_rule(name: str) -> str:
    """The rule as the installer leaves it for a window titled `name`: «Claude» up to 1.0, «Estrela» now."""
    return (
        f"[22222222-bbbb]\nDescription=Ventanita {name} (chat)\nwmclass=claude-panel\nwmclassmatch=1\n"
        f"title={name}\ntitlematch=1\nabove=true\naboverule=3\n"
    )


OLD_RULE, OUR_RULE = our_rule("Claude"), our_rule("Estrela")


def fake_kde(bin_: Path, log: Path) -> None:
    """kwriteconfig6, kreadconfig6, qdbus-qt6 and kbuildsycoca6 that write down what they did."""
    bin_.mkdir(parents=True, exist_ok=True)
    fake = bin_.parent / "kconfig.py"
    fake.write_text(KCONFIG)
    for name, mode in (("kwriteconfig6", "write"), ("kreadconfig6", "read")):
        program(bin_ / name, f'echo "{name} $*" >> "{log}"\nexec "{sys.executable}" "{fake}" {mode} "$@"')
    for name in ("qdbus-qt6", "kbuildsycoca6"):
        program(bin_ / name, f'echo "{name} $*" >> "{log}"')


class KWin:
    """Runs the window rule part of install/linux.sh over a fake HOME."""

    def __init__(self, tmp: Path, rules: str | None):
        self.home, self.bin, self.log = tmp / "home", tmp / "bin", tmp / "calls.log"
        fake_kde(self.bin, self.log)
        self.uuid = tmp / "uuid"
        self.uuid.write_text("33333333-cccc\n")
        self.rules = self.home / ".config" / "kwinrulesrc"
        self.rules.parent.mkdir(parents=True)
        if rules is not None:
            self.rules.write_text(rules)

    def install(self) -> str:
        section = installer_section('echo "== Regla de ventana de KWin', 'echo "== Icono en la bandeja del sistema"')
        section = section.replace("/proc/sys/kernel/random/uuid", str(self.uuid))
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}
        script = 'set -euo pipefail\nok() { echo "$*"; }\n' + section
        done = subprocess.run([BASH, "-c", script], env=env, capture_output=True, text=True, timeout=30)
        assert done.returncode == 0 and done.stderr == "", done.stdout + done.stderr
        return done.stdout

    def ini(self) -> configparser.ConfigParser:
        ini = configparser.ConfigParser(interpolation=None)
        ini.optionxform = str
        ini.read(self.rules)
        return ini

    def general(self) -> dict[str, str]:
        return dict(self.ini()["General"])

    def reconfigured(self) -> bool:
        return self.log.exists() and "qdbus-qt6 org.kde.KWin /KWin reconfigure" in self.log.read_text()


@pytest.mark.parametrize(
    ("before", "rules"),
    [
        (None, "33333333-cccc"),
        (f"{OTHER_RULE}\n[General]\ncount=1\nrules=11111111-aaaa\n", "11111111-aaaa,33333333-cccc"),
        # an old file with numbered rules and no list: KWin would drop them if the list only had ours
        ("[1]\nwmclass=a\n\n[2]\nwmclass=b\n\n[General]\ncount=2\n", "1,2,33333333-cccc"),
    ],
)
def test_the_installer_adds_its_rule_to_the_list_kwin_reads(tmp_path, before, rules):
    kwin = KWin(tmp_path, before)
    assert "regla creada" in kwin.install()
    assert kwin.general() == {"rules": rules, "count": str(len(rules.split(",")))}  # no Order
    assert kwin.ini()["33333333-cccc"]["wmclass"] == "claude-panel" and kwin.reconfigured()
    if before:
        assert (tmp_path / "home" / ".config" / "kwinrulesrc.bak-claude").read_text() == before


@pytest.mark.parametrize(
    ("general", "rules"),
    [
        # what the earlier installer left: the rule only in Order, which KWin does not read
        ("count=1\nrules=11111111-aaaa\nOrder=11111111-aaaa,22222222-bbbb\n", "11111111-aaaa,22222222-bbbb"),
    ],
)
def test_the_installer_repairs_a_rule_kwin_was_not_reading(tmp_path, general, rules):
    kwin = KWin(tmp_path, f"{OTHER_RULE}\n{OUR_RULE}\n[General]\n{general}")
    assert "reparada" in kwin.install()
    order = dict(line.split("=") for line in general.split()).get("Order")
    assert kwin.general() == {"rules": rules, "count": str(len(rules.split(","))), "Order": order}  # left as is
    assert kwin.reconfigured() and "33333333" not in kwin.rules.read_text()
    kwin.log.write_text("")
    text = kwin.rules.read_text()
    assert "ya existía" in kwin.install()  # running it again changes nothing
    assert kwin.rules.read_text() == text and not kwin.reconfigured()


@pytest.mark.parametrize(
    ("general", "rules"),
    [
        # Plasma 6.8 keeps the list only in Order: the other rules must stay in it (KWin drops what is not listed)
        ("Order=11111111-aaaa\n", "11111111-aaaa,22222222-bbbb"),
    ],
)
def test_the_installer_never_drops_the_rules_listed_in_order(tmp_path, general, rules):
    kwin = KWin(tmp_path, f"{OTHER_RULE}\n{OUR_RULE}\n[General]\n{general}")
    kwin.install()
    assert kwin.general()["rules"] == rules and kwin.general()["Order"] == rules
    assert kwin.ini()["11111111-aaaa"] and kwin.ini()["22222222-bbbb"]


def test_a_rule_kwin_reads_from_order_is_left_alone(tmp_path):
    """What broke a rule of the user: its rule was in Order, KWin read it, and the installer "repaired" it."""
    before = f"{OTHER_RULE}\n{OUR_RULE}\n[General]\nOrder=22222222-bbbb,11111111-aaaa\n"
    kwin = KWin(tmp_path, before)
    assert "ya existía" in kwin.install()
    assert kwin.rules.read_text() == before and not kwin.reconfigured()


def test_a_new_rule_matches_the_window_and_a_second_run_changes_nothing(tmp_path):
    kwin = KWin(tmp_path, None)
    kwin.install()
    rule = kwin.ini()["33333333-cccc"]
    # the title is what keeps the rule off the dialogs (every window of the app has the same wmclass)
    assert (rule["title"], rule["titlematch"]) == (bundle.APP_NAME, "1")
    assert rule["Description"] == f"Ventanita {bundle.APP_NAME} (chat)"
    before = kwin.rules.read_text()
    kwin.log.write_text("")
    assert "ya existía" in kwin.install()
    assert kwin.rules.read_text() == before and not kwin.reconfigured()


def sections(kwin: KWin) -> dict[str, dict[str, str]]:
    ini = kwin.ini()
    return {name: dict(ini[name]) for name in ini.sections()}


@pytest.mark.parametrize(
    ("general", "message"),
    [
        ("count=2\nrules=11111111-aaaa,22222222-bbbb\n", "actualizada"),
        ("Order=11111111-aaaa,22222222-bbbb\n", "actualizada"),  # Plasma 6.8
        ("count=1\nrules=11111111-aaaa\n", "reparada"),  # KWin was not even reading it
    ],
)
def test_updating_moves_the_old_rule_to_the_new_title(tmp_path, general, message):
    before = f"{OTHER_RULE}\n{OLD_RULE}\n[General]\n{general}"
    kwin = KWin(tmp_path, before)
    old = sections(kwin)
    assert message in kwin.install()
    new = sections(kwin)
    renamed = {"Description": "Ventanita Estrela (chat)", "title": "Estrela"}
    assert new["22222222-bbbb"] == old["22222222-bbbb"] | renamed
    assert new["11111111-aaaa"] == old["11111111-aaaa"] and set(new) == set(old)  # no second rule
    assert "22222222-bbbb" in (new["General"].get("rules") or new["General"]["Order"]) and kwin.reconfigured()
    assert (kwin.rules.parent / "kwinrulesrc.bak-claude").read_text() == before
    after = kwin.rules.read_text()
    kwin.log.write_text("")
    assert "ya existía" in kwin.install()
    assert kwin.rules.read_text() == after and not kwin.reconfigured()


def test_updating_touches_only_our_rule(tmp_path):
    # same window class but the user's own description; our description but another window
    theirs = "[44444444-dddd]\nDescription=Mi opacidad\nwmclass=claude-panel\ntitle=Claude\ntitlematch=1\n"
    another = OLD_RULE.replace("22222222-bbbb", "55555555-eeee").replace("claude-panel", "konsole")
    before = f"{theirs}\n{another}\n{OUR_RULE}\n[General]\ncount=3\nrules=44444444-dddd,55555555-eeee,22222222-bbbb\n"
    kwin = KWin(tmp_path, before)
    assert "ya existía" in kwin.install()
    assert kwin.rules.read_text() == before and not kwin.reconfigured()


def test_updating_keeps_a_title_the_user_changed(tmp_path):
    mine = OLD_RULE.replace("title=Claude\n", "title=Mi ventana\n")
    kwin = KWin(tmp_path, f"{mine}\n[General]\ncount=1\nrules=22222222-bbbb\n")
    kwin.install()
    rule = kwin.ini()["22222222-bbbb"]
    assert (rule["title"], rule["Description"]) == ("Mi ventana", "Ventanita Estrela (chat)")


def test_install_and_uninstall_leave_the_rules_as_they_were(tmp_path):
    before = f"{OTHER_RULE}\n[General]\ncount=1\nrules=11111111-aaaa\n"
    kwin = KWin(tmp_path, before)
    kwin.install()
    copy_scripts(tmp_path / "repo")
    env = {"HOME": str(kwin.home), "PATH": f"{kwin.bin}:/usr/bin:/bin", "XDG_RUNTIME_DIR": str(tmp_path)}
    subprocess.run([BASH, tmp_path / "repo" / "scripts" / "uninstall" / "linux.sh"], env=env, check=True)
    assert kwin.general() == {"count": "1", "rules": "11111111-aaaa"}
    assert kwin.ini().sections() == ["11111111-aaaa", "General"]


# ------------------------------------------------------------ the Linux uninstaller


class Desktop:
    """A fake HOME as scripts/install/linux.sh leaves it, and a copy of the repository."""

    def __init__(self, tmp: Path):
        self.home, self.repo, self.bin = tmp / "home", tmp / "repo", tmp / "bin"
        self.run_dir, self.log = tmp / "run", tmp / "calls.log"
        for folder in (self.run_dir, self.bin, self.repo / "venv" / "bin"):
            folder.mkdir(parents=True)
        copy_scripts(self.repo)
        fake_kde(self.bin, self.log)

        share = self.home / ".local" / "share"
        self.desktop = self.write(share / "applications" / "claude-panel.desktop", "[Desktop Entry]\n")
        self.other_desktop = self.write(share / "applications" / "otra.desktop", "x")
        icons = share / "icons" / "custom"
        self.icons = [
            self.write(icons / name, "<svg/>")
            for name in ("claude-chat.svg", "estrela-icon.svg", "claude-panel-icon.svg")
        ]
        self.other_icon = self.write(icons / "mio.svg", "<svg/>")
        conf = self.home / ".config"
        self.autostart = self.write(
            conf / "autostart" / "claude-panel.desktop", "[Desktop Entry]\n"
        )  # the user ticked it
        self.other_autostart = self.write(conf / "autostart" / "otra.desktop", "x")
        self.shortcuts = self.write(
            conf / "kglobalshortcutsrc",
            "[services][claude-panel.desktop]\n_launch=Meta+C\n\n[services][otra.desktop]\n_launch=Meta+O\n",
        )
        self.rules = self.write(
            conf / "kwinrulesrc",
            f"{OTHER_RULE}\n{OUR_RULE}\n[General]\nOrder=11111111-aaaa,22222222-bbbb\ncount=1\nrules=11111111-aaaa\n",
        )
        self.data = [
            self.write(self.home / ".local" / "state" / "claude-panel" / "session" / "CLAUDE.md", "mis notas"),
            self.write(conf / "claude-panel" / "prefs.json", "{}"),
            self.write(self.home / ".cache" / "claude-panel" / "check.svg", "<svg/>"),
            self.write(conf / "claude-panel" / "skills" / "mi-skill" / "SKILL.md", "---\nname: mi-skill\n---\n"),
            self.write(conf / "claude-panel" / "memory" / "memoria.json", "{}"),
        ]
        self.history = self.write(self.home / ".claude" / "projects" / "x" / "chat.jsonl", "{}")

    @staticmethod
    def write(path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def uninstall(self, *args: str) -> subprocess.CompletedProcess:
        return self.uninstall_with(*args)

    def uninstall_with(self, *args: str, **env: str) -> subprocess.CompletedProcess:
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "XDG_RUNTIME_DIR": str(self.run_dir),
            # by default a folder with no service, so the real /etc of whoever runs the tests does not matter
            "CLAUDE_PANEL_SYSTEMD_DIR": str(self.home / "none"),
            **env,
        }
        command = [BASH, str(self.repo / "scripts" / "uninstall" / "linux.sh"), *args]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)

    def calls(self) -> str:
        return self.log.read_text() if self.log.exists() else ""


@pytest.fixture
def desktop(tmp_path):
    return Desktop(tmp_path)


def test_linux_uninstall(desktop):
    out = desktop.uninstall()
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    for gone in (desktop.desktop, *desktop.icons, desktop.repo / "venv", desktop.autostart):
        assert not gone.exists(), gone
    assert desktop.other_desktop.is_file() and desktop.other_icon.is_file() and desktop.other_autostart.is_file()
    shortcuts = desktop.shortcuts.read_text()
    assert "claude-panel" not in shortcuts and "[services][otra.desktop]\n_launch=Meta+O" in shortcuts
    assert all(path.is_file() for path in desktop.data) and desktop.history.is_file()
    calls = desktop.calls()
    assert "kbuildsycoca6" in calls and "qdbus-qt6 org.kde.KWin /KWin reconfigure" in calls
    assert "plasmashell" not in calls  # the panel icon is not removed by script
    assert "icono de la barra" in out.stdout and "--purge-data" in out.stdout


@pytest.mark.parametrize("rule", [OLD_RULE, OUR_RULE], ids=["regla-vieja", "regla-nueva"])
def test_linux_uninstall_removes_only_its_window_rule(desktop, rule):
    desktop.rules.write_text(desktop.rules.read_text().replace(OUR_RULE, rule))
    assert desktop.uninstall().returncode == 0
    rules = desktop.rules.read_text()
    assert "22222222" not in rules and "wmclass=claude-panel\n" not in rules
    assert OTHER_RULE.strip() in rules
    assert "Order=11111111-aaaa\n" in rules and "rules=11111111-aaaa\n" in rules and "count=1\n" in rules


def test_linux_uninstall_takes_the_rule_out_of_the_list_kwin_reads(desktop):
    # System Settings keeps the list in General/rules, with the number in count
    desktop.rules.write_text(f"{OUR_RULE}\n[General]\ncount=1\nrules=22222222-bbbb\n")
    assert desktop.uninstall().returncode == 0
    rules = desktop.rules.read_text()
    assert "22222222" not in rules and "count=1" not in rules and "rules=" not in rules


def test_linux_uninstall_keeps_the_rest_of_the_list(desktop):
    desktop.rules.write_text(f"{OTHER_RULE}\n{OUR_RULE}\n[General]\ncount=2\nrules=22222222-bbbb,11111111-aaaa\n")
    assert desktop.uninstall().returncode == 0
    assert "[General]\ncount=1\nrules=11111111-aaaa\n" in desktop.rules.read_text()


def test_linux_uninstall_twice(desktop):
    assert desktop.uninstall().returncode == 0
    rules, shortcuts = desktop.rules.read_text(), desktop.shortcuts.read_text()
    desktop.log.write_text("")
    out = desktop.uninstall()
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    assert desktop.rules.read_text() == rules and desktop.shortcuts.read_text() == shortcuts
    assert "reconfigure" not in desktop.calls()  # no rule left: KWin is not touched


def test_linux_uninstall_with_nothing_installed(desktop):
    shutil.rmtree(desktop.home)
    desktop.home.mkdir()
    out = desktop.uninstall("--purge-data")
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    assert list(desktop.home.iterdir()) == []


def test_linux_uninstall_keeps_the_skills_and_the_memory_unless_purged(desktop):
    mine = [p for p in desktop.data if p.name in ("SKILL.md", "memoria.json")]
    assert len(mine) == 2 and {p.parent.name for p in mine} == {"mi-skill", "memory"}
    assert desktop.uninstall().returncode == 0
    assert all(p.is_file() for p in mine)  # kept without --purge-data
    assert desktop.uninstall("--purge-data").returncode == 0
    assert not any(p.exists() for p in mine)  # gone with it


def test_linux_uninstall_can_remove_the_data_too(desktop):
    assert desktop.uninstall("--purge-data").returncode == 0
    assert not any(path.exists() for path in desktop.data)
    for folder in (".local/state", ".config", ".cache"):
        assert not (desktop.home / folder / "claude-panel").exists()
    assert desktop.history.is_file() and desktop.rules.is_file()


def test_linux_uninstall_says_how_to_remove_the_ydotoold_service(desktop):
    # "Activar" installs it as root: the uninstaller never uses sudo, so it only explains
    units = desktop.home / "units"
    desktop.write(units / "claude-panel-ydotoold.service", "[Unit]\n")
    out = desktop.uninstall_with(CLAUDE_PANEL_SYSTEMD_DIR=str(units))
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    assert "claude-panel-ydotoold.service" in out.stdout
    assert "pkexec /bin/sh -c 'systemctl disable --now claude-panel-ydotoold.service;" in out.stdout
    assert "sudo" not in out.stdout
    assert (units / "claude-panel-ydotoold.service").is_file()  # it does not touch it
    assert "claude-panel-ydotoold" not in desktop.calls()


def test_linux_uninstall_without_the_ydotoold_service_says_nothing_about_it(desktop):
    out = desktop.uninstall_with(CLAUDE_PANEL_SYSTEMD_DIR=str(desktop.home / "no-units"))
    assert out.returncode == 0 and "ydotoold" not in out.stdout


def test_linux_uninstall_unknown_option_removes_nothing(desktop):
    out = desktop.uninstall("--nope")
    assert out.returncode == 2 and desktop.desktop.is_file() and (desktop.repo / "venv").is_dir()


@pytest.mark.parametrize(("name", "stopped"), [("claude_panel", True), ("otro_programa", False)])
def test_linux_uninstall_stops_the_app_and_nothing_else(desktop, name, stopped):
    # the number in an old pid file may belong to another program by now
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "-m", name])
    pid_file = desktop.write(desktop.run_dir / "claude-panel.pid", f"{running.pid}\n")
    try:
        assert desktop.uninstall().returncode == 0
        if stopped:
            running.wait(timeout=10)
        assert (running.poll() is not None) == stopped
        assert not pid_file.exists()
    finally:
        running.kill()
        running.wait()


def test_an_array_that_may_be_empty_is_expanded_the_way_bash_3_2_accepts():
    """macOS ships bash 3.2: with `set -u`, "${ORDERED[@]}" of an empty array is «unbound variable» (CI found it)."""
    script = (config.ROOT / "scripts" / "install" / "linux.sh").read_text(encoding="utf-8")
    assert '"${ORDERED[@]}"; do' not in script
    assert '${ORDERED[@]+"${ORDERED[@]}"}' in script


def fake_venv_python(desktop, exit_code: int = 0) -> Path:
    """venv/bin/python that writes down it was called (and the code it was given) and ends with `exit_code`."""
    code = desktop.repo.parent / "keys-code.py"
    return Path(
        program(
            desktop.repo / "venv" / "bin" / "python",
            f'echo "venv-python $1" >> "{desktop.log}"\nprintf "%s" "$3" > "{code}"\nexit {exit_code}',
        )
    )


def test_linux_purge_forgets_the_provider_keys_before_removing_the_venv(desktop):
    fake_venv_python(desktop)
    out = desktop.uninstall("--purge-data")
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    assert "venv-python -I" in desktop.calls() and not (desktop.repo / "venv").exists()
    code = (desktop.repo.parent / "keys-code.py").read_text()
    assert "secrets.delete_key(provider.id)" in code and "uses_key" in code
    assert "keys de los proveedores borradas" in out.stdout


def test_linux_uninstall_without_purge_leaves_the_keys(desktop):
    fake_venv_python(desktop)
    assert desktop.uninstall().returncode == 0
    assert "venv-python" not in desktop.calls()


def test_linux_purge_says_so_when_a_key_cannot_be_deleted(desktop):
    fake_venv_python(desktop, exit_code=1)  # a locked keychain
    out = desktop.uninstall("--purge-data")
    assert out.returncode == 0 and not (desktop.repo / "venv").exists()  # the rest goes on
    assert "No pude borrar las keys" in out.stdout and "llavero" in out.stdout


def test_linux_purge_without_a_venv_warns_that_the_keys_stay(desktop):
    shutil.rmtree(desktop.repo / "venv")
    out = desktop.uninstall("--purge-data")
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    assert "No hay venv" in out.stdout and "llavero" in out.stdout
    assert not any(path.exists() for path in desktop.data)
