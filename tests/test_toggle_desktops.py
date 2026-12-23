"""scripts/toggle.sh en cada escritorio (C4, decisión 11).

La rama de KDE se queda como hoy: los scripts de KWin de aquí son copia literal de los que manda. En el resto se habla
con la app por D-Bus (`busctl`). `qdbus`, `busctl`, `setsid`, `sleep` y el python del venv son falsos.
"""

import fcntl
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.system import login_item
from conftest import program

pytestmark = pytest.mark.slow  # every test runs the real script

BASH = "/bin/bash"
CALL = "--user call io.github.claudepanel /Window io.github.claudepanel.Window Command s "

# the two KWin scripts of today, byte for byte ($PID and $HIDE are filled by the shell)
TOGGLE_JS = r"""for (const w of workspace.windowList()) {
  if (w.pid !== $PID) continue;
  w.opacity = 1;
  if ($HIDE && workspace.activeWindow === w && !w.minimized) { w.minimized = true; }
  else { w.minimized = false; workspace.activeWindow = w; }
}
"""
DOCK_JS = r"""function place(w) {
  const g = w.frameGeometry;
  if (SAVED) {  // only if it still falls on a screen (a monitor may be gone)
    const cx = SAVED[0] + g.width / 2, cy = SAVED[1] + 10;
    for (const o of workspace.screens) {
      const r = o.geometry;
      if (cx < r.x || cx >= r.x + r.width || cy < r.y || cy >= r.y + r.height) continue;
      const a = workspace.clientArea(KWin.PlacementArea, o, workspace.currentDesktop);
      const h = Math.min(g.height, a.height - 8);
      return { x: Math.min(Math.max(SAVED[0], a.x), a.x + a.width - g.width),
               y: Math.min(Math.max(SAVED[1], a.y), a.y + a.height - h), width: g.width, height: h };
    }
  }
  const a = workspace.clientArea(KWin.PlacementArea, w);
  return { x: a.x + a.width - g.width, y: a.y + 4, width: g.width, height: Math.min(g.height, a.height - 8) };
}
function dock(w) {
  if (!w || w.resourceClass !== "claude-panel") return;
  w.frameGeometry = place(w);
  let last = w.frameGeometry;
  w.frameGeometryChanged.connect(function () {
    const now = w.frameGeometry;
    if (w.move || w.resize) { last = now; return; }  // the user is in control
    const sizeChanged = now.width !== last.width || now.height !== last.height;
    const right = last.x + last.width;
    if (sizeChanged && (now.x !== right - now.width || now.y !== last.y)) {
      const area = workspace.clientArea(KWin.PlacementArea, w);
      const height = Math.min(now.height, area.y + area.height - last.y - 4);
      last = { x: right - now.width, y: last.y, width: now.width, height: height };
      w.frameGeometry = last;
      return;
    }
    last = now;
  });
  w.interactiveMoveResizeFinished.connect(function () {  // moved or stretched from any side
    const g = w.frameGeometry;
    callDBus("io.github.claudepanel", "/Window", "io.github.claudepanel.Window", "SavePosition",
             Math.round(g.x) + "," + Math.round(g.y));
  });
}
workspace.windowAdded.connect(dock);
"""

# environment -> desktop. The same table as system/desktop.py detect (the last test compares them).
SIGNATURE = {"HYPRLAND_INSTANCE_SIGNATURE": "abc_123"}
KDE_ENVS = [
    {"XDG_CURRENT_DESKTOP": "KDE"},
    {"XDG_CURRENT_DESKTOP": "kde"},
    {"XDG_CURRENT_DESKTOP": "ubuntu:KDE"},
    {"XDG_CURRENT_DESKTOP": "KDE", **SIGNATURE},  # a signature left over from another session
    {"KDE_FULL_SESSION": "true"},  # a KDE that does not set XDG_CURRENT_DESKTOP (F4)
    {"KDE_FULL_SESSION": "true", "XDG_CURRENT_DESKTOP": ""},
    {"KDE_FULL_SESSION": "true", **SIGNATURE},
    {"XDG_CURRENT_DESKTOP": "KDE", "KDE_SESSION_VERSION": "6"},
]
OTHER_ENVS = [
    ({"XDG_CURRENT_DESKTOP": "GNOME"}, "gnome"),
    ({"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}, "gnome"),
    ({"XDG_CURRENT_DESKTOP": "gnome"}, "gnome"),
    ({"XDG_CURRENT_DESKTOP": "GNOME", **SIGNATURE}, "gnome"),
    ({"XDG_CURRENT_DESKTOP": "Hyprland"}, "hyprland"),
    ({**SIGNATURE}, "hyprland"),
    ({"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, "other"),
    ({"XDG_CURRENT_DESKTOP": "XFCE"}, "other"),
    ({"XDG_CURRENT_DESKTOP": "NOTKDE"}, "other"),
    ({"XDG_CURRENT_DESKTOP": ""}, "other"),
    ({"XDG_CURRENT_DESKTOP": "GNOME", "KDE_FULL_SESSION": "true"}, "gnome"),  # the named desktop wins
    ({"KDE_FULL_SESSION": "false"}, "other"),
    ({"XDG_CURRENT_DESKTOP": "KDE", "KDE_SESSION_VERSION": "5"}, "other"),  # Plasma 5 (G3)
    ({"KDE_FULL_SESSION": "true", "KDE_SESSION_VERSION": "5"}, "other"),
]

# `flock` of util-linux (a Mac has none), with real locks. It writes down the file it locks. With a folder
# `flock.barrier`, nobody gets the lock until two have asked for it: two starts really are at the same time.
FLOCK = r"""
import fcntl, os, sys, time

tmp, args = sys.argv[1], sys.argv[2:]
mode, wait, conflict, close = fcntl.LOCK_EX, None, 1, False
while args and args[0].startswith("-"):
    option = args.pop(0)
    if len(option) > 2 and option[1] != "-":  # -xn
        args = [f"-{letter}" for letter in option[1:]] + args
    elif option in ("-x", "-e", "--exclusive"):
        mode = fcntl.LOCK_EX
    elif option in ("-s", "--shared"):
        mode = fcntl.LOCK_SH
    elif option in ("-u", "--unlock"):
        mode = fcntl.LOCK_UN
    elif option in ("-n", "--nb", "--nonblock"):
        wait = 0.0
    elif option in ("-w", "--wait", "--timeout"):
        wait = float(args.pop(0))
    elif option in ("-E", "--conflict-exit-code"):
        conflict = int(args.pop(0))
    elif option in ("-o", "--close"):
        close = True
    else:
        sys.exit(f"flock falso: no conozco {option}")
target, command = args[0], args[1:]
if target.isdigit() and not command:
    fd = int(target)
else:
    fd = os.open(target, os.O_RDWR | os.O_CREAT, 0o600)
    os.set_inheritable(fd, not close)
if mode != fcntl.LOCK_UN:
    if hasattr(fcntl, "F_GETPATH"):
        locked = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0")[0].decode()
    else:
        locked = os.readlink(f"/proc/self/fd/{fd}")
    with open(os.path.join(tmp, "calls.log"), "a") as log:
        log.write(f"flock {locked}\n")
    barrier = os.path.join(tmp, "flock.barrier")
    if os.path.isdir(barrier):
        open(os.path.join(barrier, str(os.getpid())), "w").close()
        deadline = time.monotonic() + 20
        while len(os.listdir(barrier)) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
deadline = time.monotonic() + (wait or 0)
while True:
    try:
        fcntl.flock(fd, mode if wait is None else mode | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic() >= deadline:
            sys.exit(conflict)
        time.sleep(0.01)
if command:
    if command[0] == "-c":
        command = ["/bin/sh", "-c", command[1]]
    os.execvp(command[0], command)
"""

# The app that stays open: it says it started (and closes LAUNCH_FD, so the test knows) and waits to be killed.
# Any other descriptor it was given stays open, as in the real one.
APP = r"""
import os, sys, time

tmp = sys.argv[1]
with open(os.path.join(tmp, "apps.pids"), "a") as pids:
    pids.write(f"{os.getpid()}\n")
with open(os.path.join(tmp, "python.log"), "a") as log:
    log.write(" ".join(sys.argv[2:]) + "\n")
os.close(int(os.environ["LAUNCH_FD"]))
time.sleep(120)
"""


class Toggle:
    """A copy of toggle.sh, with everything it calls faked and written down."""

    def __init__(self, tmp: Path, env: dict[str, str], repo_name: str = "repo"):
        self.tmp, self.repo, self.bin = tmp, tmp / repo_name, tmp / "bin"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "venv" / "bin").mkdir(parents=True)
        self.bin.mkdir()
        shutil.copy(config.ROOT / "scripts" / "toggle.sh", self.repo / "scripts" / "toggle.sh")
        self.launched, self.log = tmp / "python.log", tmp / "calls.log"
        program(self.repo / "venv" / "bin" / "python", f'echo "$@" >> "{self.launched}"')
        tools = ("bash", "cat", "rm", "seq", "dirname", "readlink", "cp", "sed", "tr", "grep", "cut", "env")
        for tool in (*tools, "awk", "head", "tail", "mkdir", "touch"):
            (self.bin / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
        (tmp / "flock.py").write_text(FLOCK)
        program(self.bin / "flock", f'exec "{sys.executable}" "{tmp / "flock.py"}" "{tmp}" "$@"')
        program(self.bin / "setsid", 'exec "$@"')
        program(self.bin / "python3", f'exec "{sys.executable}" "$@"')
        # GNU's `mktemp --suffix` does not exist on a Mac
        program(self.bin / "mktemp", f'echo "{tmp / "made.js"}"')
        program(self.bin / "sleep", f'echo "sleep $1" >> "{self.log}"')  # nothing waits for real
        self.busctl()
        self.qdbus()
        self.run_dir = tmp / "run"
        self.run_dir.mkdir()
        self.env = {"PATH": str(self.bin), "XDG_RUNTIME_DIR": str(self.run_dir), "HOME": str(tmp), **env}
        self.pid_file = self.run_dir / "claude-panel.pid"

    def busctl(self, failures: int = 0) -> None:
        """Answers after failing `failures` times."""
        count = self.tmp / "busctl.count"
        program(
            self.bin / "busctl",
            f'echo "busctl $*" >> "{self.log}"\necho x >> "{count}"\n'
            f'n=0; while read -r _; do n=$((n+1)); done < "{count}"\n[ "$n" -gt {failures} ]',
        )

    def qdbus(self, name: str = "qdbus-qt6") -> None:
        """Writes down each call, and each script it is asked to load."""
        program(
            self.bin / name,
            f'echo "{name} $*" >> "{self.log}"\ncase "$*" in *.loadScript*) cp "$4" "{self.tmp}/$5.js"; echo 1 ;; esac',
        )

    def run(self, *args: str) -> subprocess.CompletedProcess:
        command = [BASH, str(self.repo / "scripts" / "toggle.sh"), *args]
        return subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=60)

    def calls(self, name: str = "") -> list[str]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line for line in lines if line.startswith(name)]

    def bus(self) -> list[str]:
        return [line.removeprefix("busctl ") for line in self.calls("busctl ")]

    def app_args(self) -> list[str]:
        """What the app was started with (it runs in the background: wait for it)."""
        deadline = time.monotonic() + 30
        while not (self.launched.exists() and self.launched.read_text()):
            assert time.monotonic() < deadline, "la app no arrancó"
            time.sleep(0.02)
        return self.launched.read_text().split()

    def autostart(self, text: str | None = None, base: Path | None = None) -> None:
        """The entry the box «Abrir al iniciar sesión» writes (on, unless `text` says something else)."""
        path = (base or self.tmp / ".config") / "autostart" / "claude-panel.desktop"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((login_item.desktop_entry(self.repo) if text is None else text).encode())

    def keep_the_app_open(self) -> None:
        (self.tmp / "app.py").write_text(APP)
        app = self.repo / "venv" / "bin" / "python"
        program(app, f'exec "{sys.executable}" "{self.tmp / "app.py"}" "{self.tmp}" "$@"')

    def together(self, *commands: str) -> list[subprocess.CompletedProcess]:
        """Run toggle.sh once per command, all at once, and wait until every app they started has said so."""
        read, write = os.pipe()
        high = fcntl.fcntl(write, fcntl.F_DUPFD, 100)  # out of the way of the descriptors a script uses
        os.close(write)
        env = {**self.env, "LAUNCH_FD": str(high)}
        script = [BASH, str(self.repo / "scripts" / "toggle.sh")]
        pipes = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
        processes = [subprocess.Popen([*script, c], env=env, pass_fds=(high,), **pipes) for c in commands]
        os.close(high)
        try:
            done = []
            for process in processes:
                out, err = process.communicate(timeout=60)
                done.append(subprocess.CompletedProcess(process.args, process.returncode, out, err))
            while select.select([read], [], [], 30)[0]:  # the end of the pipe: nobody is still about to start
                if not os.read(read, 64):
                    return done
            raise AssertionError("una app lanzada no llegó a arrancar")
        finally:
            os.close(read)
            for process in processes:
                process.kill()

    def launches(self) -> list[str]:
        return self.launched.read_text().splitlines() if self.launched.exists() else []

    def kill_apps(self) -> None:
        pids = self.tmp / "apps.pids"
        for pid in pids.read_text().split() if pids.exists() else []:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.fixture
def running():
    """A process that stands for the open app."""
    process = subprocess.Popen(["sleep", "60"])
    yield process.pid
    process.kill()
    process.wait()


def with_app(toggle: Toggle, pid: int) -> Toggle:
    toggle.pid_file.write_text(f"{pid}\n")
    return toggle


# ------------------------------------------------------------ KDE: exactly as today
@pytest.mark.parametrize("env", KDE_ENVS)
@pytest.mark.parametrize(("args", "hide", "command"), [((), "true", None), (("settings",), "false", "settings")])
def test_kde_with_the_app_open_sends_todays_script(tmp_path, running, env, args, hide, command):
    toggle = with_app(Toggle(tmp_path, env), running)
    done = toggle.run(*args)
    assert done.stderr == ""
    script = (tmp_path / "claude-panel-toggle.js").read_text()
    assert script == TOGGLE_JS.replace("$PID", str(running)).replace("$HIDE", hide)
    scripting = "qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting."
    expected = [
        f"{scripting}unloadScript claude-panel-toggle",
        f"{scripting}loadScript {tmp_path / 'made.js'} claude-panel-toggle",
        "qdbus-qt6 org.kde.KWin /Scripting/Script1 org.kde.kwin.Script.run",
        f"{scripting}unloadScript claude-panel-toggle",
    ]
    if command:
        expected.append(f"qdbus-qt6 io.github.claudepanel /Window io.github.claudepanel.Window.Command {command}")
    assert toggle.calls("qdbus-qt6") == expected and toggle.bus() == []


@pytest.mark.parametrize(
    ("prefs", "saved"), [(None, "null"), ('{"window_pos": [40, 50]}', "[40, 50]"), ("roto", "null")]
)
def test_kde_start_places_the_window_with_todays_script(tmp_path, prefs, saved):
    toggle = Toggle(tmp_path, KDE_ENVS[0])
    if prefs:
        path = tmp_path / ".config" / "claude-panel" / "prefs.json"
        path.parent.mkdir(parents=True)
        path.write_text(prefs)
    assert toggle.run().returncode == 0
    assert toggle.app_args() == ["-m", "claude_panel"]
    assert (tmp_path / "claude-panel-dock.js").read_text() == f"const SAVED = {saved};\n" + DOCK_JS
    assert toggle.bus() == []


def test_kde_with_only_qdbus6_still_opens_and_hides(tmp_path, running):
    """Arch and openSUSE (and Debian) name it qdbus6: the same calls, with that one."""
    toggle = with_app(Toggle(tmp_path, KDE_ENVS[0]), running)
    (toggle.bin / "qdbus-qt6").unlink()
    toggle.qdbus("qdbus6")
    done = toggle.run()
    assert "not found" not in done.stderr, done.stderr
    assert (tmp_path / "claude-panel-toggle.js").read_text() == TOGGLE_JS.replace("$PID", str(running)).replace(
        "$HIDE", "true"
    )


# ------------------------------------------------------------ the rest: D-Bus
@pytest.mark.parametrize("env", [env for env, _ in OTHER_ENVS])
def test_elsewhere_the_open_app_is_told_to_toggle(tmp_path, running, env):
    toggle = with_app(Toggle(tmp_path, env), running)
    done = toggle.run()
    assert done.returncode == 0, done.stderr
    assert toggle.bus() == [CALL + "toggle"]
    assert not toggle.calls("qdbus") and not toggle.launched.exists()
    assert toggle.pid_file.read_text().strip() == str(running)


@pytest.mark.parametrize("command", ["new-chat", "settings", "quit"])
def test_elsewhere_the_menu_options_go_by_d_bus(tmp_path, running, command):
    toggle = with_app(Toggle(tmp_path, OTHER_ENVS[0][0]), running)
    assert toggle.run(command).returncode == 0
    assert toggle.bus() == [CALL + command]  # never a toggle too: it would hide the window just asked for


@pytest.mark.parametrize("env", [OTHER_ENVS[0][0], OTHER_ENVS[4][0]])
def test_a_start_at_login_never_shows_nor_hides_an_open_app(tmp_path, running, env):
    toggle = with_app(Toggle(tmp_path, env), running)
    assert toggle.run("hidden").returncode == 0
    assert toggle.bus() == [] and not toggle.launched.exists()


def test_an_app_that_is_still_starting_is_waited_for(tmp_path, running):
    toggle = with_app(Toggle(tmp_path, OTHER_ENVS[0][0]), running)
    toggle.busctl(failures=3)
    done = toggle.run()
    assert done.returncode == 0, done.stderr
    assert toggle.bus() == [CALL + "toggle"] * 4 and not toggle.launched.exists()


@pytest.mark.parametrize("command", [(), ("new-chat",), ("quit",)])
def test_an_app_that_never_answers_is_an_error_and_never_a_second_copy(tmp_path, running, command):
    toggle = with_app(Toggle(tmp_path, OTHER_ENVS[0][0]), running)
    toggle.busctl(failures=10**6)
    done = toggle.run(*command)
    assert done.returncode == 1 and done.stderr.strip(), done.stdout + done.stderr
    assert len(toggle.bus()) > 1 and not toggle.launched.exists()
    assert sum(float(line.split()[1]) for line in toggle.calls("sleep ")) >= 4  # about 5 s of retries
    assert toggle.pid_file.read_text().strip() == str(running)


@pytest.mark.parametrize("env", [env for env, _ in OTHER_ENVS])
def test_elsewhere_without_the_app_it_is_started_with_no_kwin(tmp_path, env):
    toggle = Toggle(tmp_path, env)
    done = toggle.run()
    assert done.returncode == 0, done.stderr
    assert toggle.app_args() == ["-m", "claude_panel"]
    assert not toggle.calls("qdbus") and toggle.pid_file.read_text().strip().isdigit()


def test_a_stale_pid_starts_the_app_again(tmp_path):
    toggle = Toggle(tmp_path, OTHER_ENVS[0][0])
    dead = subprocess.Popen(["true"])
    dead.wait()
    with_app(toggle, dead.pid)
    assert toggle.run().returncode == 0
    assert toggle.app_args() == ["-m", "claude_panel"] and toggle.bus() == []


def test_elsewhere_hidden_starts_it_hidden_and_quit_starts_nothing(tmp_path):
    toggle = Toggle(tmp_path, OTHER_ENVS[4][0])
    assert toggle.run("quit").returncode == 0
    assert not toggle.launched.exists() and not toggle.pid_file.exists() and toggle.bus() == []
    assert toggle.run("hidden").returncode == 0
    assert toggle.app_args() == ["-m", "claude_panel", "--hidden"]


def test_a_menu_option_without_the_app_is_sent_once_it_answers(tmp_path):
    toggle = Toggle(tmp_path, OTHER_ENVS[0][0])
    toggle.busctl(failures=2)
    assert toggle.run("settings").returncode == 0
    assert toggle.app_args() == ["-m", "claude_panel"]
    assert toggle.bus() == [CALL + "settings"] * 3


@pytest.mark.parametrize("command", ["toggle; rm -rf x", "visible", "$(id)"])
def test_an_unknown_argument_is_rejected_everywhere(tmp_path, running, command):
    toggle = with_app(Toggle(tmp_path, OTHER_ENVS[0][0]), running)
    assert toggle.run(command).returncode == 2
    assert toggle.bus() == [] and not toggle.launched.exists()


@pytest.mark.parametrize("name", ["mis cosas/repo", "José's apps/repo", 'repo "v2"', "año (x) [y]"])
def test_it_starts_from_any_folder(tmp_path, name):
    toggle = Toggle(tmp_path, OTHER_ENVS[0][0], repo_name=name)
    done = toggle.run()
    assert done.returncode == 0, done.stderr
    assert toggle.app_args() == ["-m", "claude_panel"]


@pytest.mark.parametrize(("env", "kind"), [(env, "kde") for env in KDE_ENVS] + OTHER_ENVS)
def test_bash_and_python_agree_on_the_desktop(tmp_path, running, env, kind):
    from claude_panel.system import desktop

    assert desktop.detect(env) == kind
    toggle = with_app(Toggle(tmp_path, env), running)
    toggle.run()
    assert bool(toggle.calls("qdbus")) == (kind == "kde") and bool(toggle.bus()) == (kind != "kde")


# ------------------------------------------------------------ `autostart`: the start line of Hyprland (F1)
HYPR = {"XDG_CURRENT_DESKTOP": "Hyprland", **SIGNATURE}
GNOME = {"XDG_CURRENT_DESKTOP": "GNOME"}


def entry(extra: str = "", *, on: bool = True, newline: str = "\n"):
    return lambda root: (login_item.desktop_entry(root, on) + extra).replace("\n", newline)


# name -> (the entry of the repository in `root`, or None without a file; whether it is on)
ENTRIES = {
    "on": (entry(), True),
    "on-without-the-gnome-key": (lambda root: "[Desktop Entry]\nType=Application\nExec=x\n", True),
    "hidden-false": (entry("Hidden=false\n"), True),
    "no-file": (None, False),
    "off-by-gnome": (entry(on=False), False),
    "hidden": (entry("Hidden=true\n"), False),
    "hidden-in-capitals-and-spaces": (entry("  HIDDEN=TRUE  \n"), False),
    "off-with-crlf": (entry(on=False, newline="\r\n"), False),
}


@pytest.mark.parametrize("env", [HYPR, GNOME], ids=["hyprland", "gnome"])
@pytest.mark.parametrize("name", ENTRIES)
def test_autostart_starts_it_hidden_only_if_the_box_is_on(tmp_path, env, name):
    make, on = ENTRIES[name]
    toggle = Toggle(tmp_path, env)
    if make:
        toggle.autostart(make(toggle.repo))
    assert login_item.is_enabled(tmp_path, "linux", toggle.env) is on  # the same rule as the box of the app
    done = toggle.run("autostart")
    assert (done.returncode, done.stderr) == (0, "")
    assert toggle.pid_file.exists() is on and toggle.bus() == []
    if on:
        assert toggle.app_args() == ["-m", "claude_panel", "--hidden"]
    else:
        assert not toggle.launched.exists()


@pytest.mark.parametrize("on", [True, False])
def test_autostart_leaves_an_open_app_alone(tmp_path, running, on):
    toggle = with_app(Toggle(tmp_path, HYPR), running)
    if on:
        toggle.autostart()
    done = toggle.run("autostart")
    assert done.returncode == 0, done.stderr
    assert toggle.bus() == [] and not toggle.launched.exists()
    assert toggle.pid_file.read_text().strip() == str(running)


@pytest.mark.parametrize(
    ("configured", "folder", "on"),
    [
        ("{tmp}/otra config", "otra config", True),
        ("{tmp}/otra config", ".config", False),  # an entry where nobody looks
        ("relativa", ".config", True),  # only an absolute XDG path counts, as for the box
    ],
)
def test_autostart_looks_where_the_app_writes_the_entry(tmp_path, configured, folder, on):
    toggle = Toggle(tmp_path, {**HYPR, "XDG_CONFIG_HOME": configured.format(tmp=tmp_path)})
    toggle.autostart(base=tmp_path / folder)
    done = toggle.run("autostart")
    assert done.returncode == 0, done.stderr
    assert toggle.pid_file.exists() is on


@pytest.mark.parametrize("env", [HYPR, GNOME], ids=["hyprland", "gnome"])
@pytest.mark.parametrize("pair", [("autostart", "hidden"), ("autostart", "autostart"), ("", "")], ids=str)
def test_two_starts_at_once_open_one_app(tmp_path, env, pair):
    """uwsm runs the XDG entry (`hidden`) while Hyprland runs its own line (`autostart`)."""
    toggle = Toggle(tmp_path, env)
    toggle.autostart()
    toggle.keep_the_app_open()
    (tmp_path / "flock.barrier").mkdir()
    try:
        done = toggle.together(*pair)
        assert [d.returncode for d in done] == [0, 0], [d.stderr for d in done]
        locks = [Path(line.removeprefix("flock ")) for line in toggle.calls("flock ")]
        assert len(locks) >= 2 and len(set(locks)) == 1, locks  # both under the same lock
        assert locks[0].parent == toggle.run_dir.resolve()
        assert len(toggle.launches()) == 1, toggle.launches()
    finally:
        toggle.kill_apps()


def test_the_lock_does_not_stay_with_the_app(tmp_path):
    """Held by the app (it inherits the descriptor), the next start or Super+C would hang until it quits."""
    toggle = Toggle(tmp_path, HYPR)
    toggle.autostart()
    toggle.keep_the_app_open()
    try:
        (done,) = toggle.together("autostart")
        assert done.returncode == 0, done.stderr
        (locked, *_) = [line.removeprefix("flock ") for line in toggle.calls("flock ")] or [None]
        assert locked, "arrancó sin candado"
        with open(locked, "rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)  # BlockingIOError: the app still has it
    finally:
        toggle.kill_apps()


@pytest.mark.parametrize("args", [(), ("hidden",)])
def test_kde_starts_with_no_lock(tmp_path, args):
    toggle = Toggle(tmp_path, KDE_ENVS[0])
    assert toggle.run(*args).returncode == 0
    toggle.app_args()
    assert toggle.calls("flock") == []


def test_kde_autostart_with_the_box_off_does_nothing(tmp_path):
    toggle = Toggle(tmp_path, KDE_ENVS[0])
    done = toggle.run("autostart")
    assert (done.returncode, done.stderr) == (0, "")
    assert toggle.calls() == [] and not toggle.pid_file.exists()


def test_kde_autostart_with_the_box_on_is_hidden(tmp_path):
    toggle = Toggle(tmp_path, KDE_ENVS[0])
    toggle.autostart()
    assert toggle.run("autostart").returncode == 0
    assert toggle.app_args() == ["-m", "claude_panel", "--hidden"]
    assert (tmp_path / "claude-panel-dock.js").read_text() == "const SAVED = null;\n" + DOCK_JS
    assert toggle.calls("flock") == []


def test_toggle_sh_parses_with_the_bash_of_macos():
    subprocess.run([BASH, "-n", config.ROOT / "scripts" / "toggle.sh"], check=True)
