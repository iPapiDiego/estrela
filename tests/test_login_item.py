"""«Abrir al iniciar sesión» en Linux y en macOS (F6): la entrada de autostart, el LaunchAgent y la casilla."""

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import shiboken6

from claude_panel import config
from claude_panel.system import login_item
from claude_panel.ui import app_updates, window
from conftest import program

ROOT = config.ROOT


def exec_of(entry: str) -> list[str]:
    """What a desktop reads from `Exec=`: the string unescaped, then split with its quotes (Desktop Entry spec)."""
    line = next(line for line in entry.splitlines() if line.startswith("Exec="))[len("Exec=") :]
    line = line.replace("\\\\", "\\")  # the file's own escape of a backslash
    args, current, quoted, started, chars = [], "", False, False, iter(line)
    for char in chars:
        if char == "\\" and quoted:  # inside quotes a backslash makes the next one literal
            current += next(chars)
        elif char == '"':
            quoted, started = not quoted, True
        elif char == " " and not quoted:
            if started or current:
                args.append(current.replace("%%", "%"))
            current, started = "", False
        else:
            current, started = current + char, True
    args.append(current.replace("%%", "%"))
    return args


# ------------------------------------------------------------ Linux: the entry
def test_the_entry_lives_in_the_xdg_config_home_or_in_dot_config(tmp_path):
    assert login_item.autostart_path(tmp_path, {}) == tmp_path / ".config" / "autostart" / "claude-panel.desktop"
    other = tmp_path / "otro"
    assert login_item.autostart_path(tmp_path, {"XDG_CONFIG_HOME": str(other)}) == (
        other / "autostart" / "claude-panel.desktop"
    )
    relative = {"XDG_CONFIG_HOME": "relativa"}  # the spec: a relative path is ignored
    assert login_item.autostart_path(tmp_path, relative).parts[-3:] == (".config", "autostart", "claude-panel.desktop")


def test_the_entry_opens_the_app_hidden_through_toggle_sh(tmp_path):
    entry = login_item.desktop_entry(ROOT)
    lines = entry.splitlines()
    for expected in (
        "[Desktop Entry]",
        "Type=Application",
        "Name=Estrela",
        "NoDisplay=true",
        "Terminal=false",
        "X-GNOME-Autostart-enabled=true",
    ):
        assert expected in lines
    assert exec_of(entry) == [str(ROOT / "scripts" / "toggle.sh"), "hidden"]
    assert "venv" not in entry  # toggle.sh picks the venv of its own repository
    assert "X-GNOME-Autostart-enabled=false" in login_item.desktop_entry(ROOT, enabled=False)


@pytest.mark.parametrize(
    "name", ["con espacios", 'comilla"doble', "dolar$HOME", "tilde~y`back`", "barra\\inversa", "100%", "(x)"]
)
def test_the_exec_line_quotes_whatever_the_path_has(tmp_path, name):
    root = tmp_path / name
    assert exec_of(login_item.desktop_entry(root)) == [str(root / "scripts" / "toggle.sh"), "hidden"]


def test_a_path_without_special_characters_is_not_quoted(tmp_path):
    assert login_item.exec_line(Path("/home/diego/claude-panel")) == "/home/diego/claude-panel/scripts/toggle.sh hidden"


def test_ticking_creates_the_entry_and_unticking_removes_it(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path / "cfg")}
    path = login_item.autostart_path(tmp_path, env)
    assert not login_item.is_enabled(tmp_path, "linux", env)
    login_item.set_enabled(True, None, tmp_path, "linux", ROOT, env)
    assert path.is_file() and login_item.is_enabled(tmp_path, "linux", env)
    assert path.read_text() == login_item.desktop_entry(ROOT)
    assert [p.name for p in path.parent.iterdir()] == ["claude-panel.desktop"]  # no temporary file left
    login_item.set_enabled(True, None, tmp_path, "linux", ROOT, env)  # again: the same
    login_item.set_enabled(False, None, tmp_path, "linux", ROOT, env)
    assert not path.exists() and not login_item.is_enabled(tmp_path, "linux", env)
    login_item.set_enabled(False, None, tmp_path, "linux", ROOT, env)  # already off: no error


def test_the_state_is_what_is_on_disk_not_a_preference(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = login_item.autostart_path(tmp_path, env)
    path.parent.mkdir(parents=True)
    path.write_text("[Desktop Entry]\nType=Application\nExec=x\n")  # made by hand, or by an older version
    assert login_item.is_enabled(tmp_path, "linux", env)
    for off in ("Hidden=true", "X-GNOME-Autostart-enabled=false"):  # what a desktop writes when it switches it off
        path.write_text(f"[Desktop Entry]\nExec=x\n{off}\n")
        assert not login_item.is_enabled(tmp_path, "linux", env)


def test_a_failed_write_raises_an_error_and_leaves_what_was_there(tmp_path, monkeypatch):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = login_item.autostart_path(tmp_path, env)
    path.parent.mkdir(parents=True)
    path.write_text("[Desktop Entry]\nExec=viejo\n")

    def broken(*_):
        raise OSError("disco lleno")

    monkeypatch.setattr(login_item.os, "replace", broken)
    with pytest.raises(OSError, match="disco lleno"):
        login_item.set_enabled(True, None, tmp_path, "linux", ROOT, env)
    assert path.read_text() == "[Desktop Entry]\nExec=viejo\n"  # atomic: the old file is intact
    assert [p.name for p in path.parent.iterdir()] == ["claude-panel.desktop"]  # and the temporary file is gone


def test_a_folder_that_cannot_be_made_is_an_error_too(tmp_path):
    blocker = tmp_path / "cfg"
    blocker.write_text("soy un archivo")
    with pytest.raises(OSError):
        login_item.set_enabled(True, None, tmp_path, "linux", ROOT, {"XDG_CONFIG_HOME": str(blocker)})


def test_without_toggle_sh_it_cannot_be_ticked(tmp_path):
    reason = login_item.unavailable_reason(None, "linux", tmp_path)
    assert "toggle.sh" in reason and login_item.unavailable_reason(None, "linux", ROOT) == ""
    with pytest.raises(OSError, match="toggle.sh"):
        login_item.set_enabled(True, None, tmp_path, "linux", tmp_path, {"XDG_CONFIG_HOME": str(tmp_path)})
    assert not (tmp_path / "autostart").exists()


# ------------------------------------------------------------ Linux: the installer only points it at the new path
def test_the_installer_never_creates_the_entry(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    assert login_item.refresh(tmp_path, ROOT, env) == "" and not (tmp_path / "autostart").exists()


def test_the_installer_updates_the_path_and_keeps_it_on(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = login_item.autostart_path(tmp_path, env)
    path.parent.mkdir(parents=True)
    path.write_text(login_item.desktop_entry(Path("/otro/repo"), enabled=True))
    assert login_item.refresh(tmp_path, ROOT, env) == "actualizado"
    assert exec_of(path.read_text()) == [str(ROOT / "scripts" / "toggle.sh"), "hidden"]
    assert login_item.is_enabled(tmp_path, "linux", env)


def test_the_installer_does_not_turn_on_what_was_off(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    path = login_item.autostart_path(tmp_path, env)
    path.parent.mkdir(parents=True)
    path.write_text(login_item.desktop_entry(Path("/otro/repo"), enabled=False))
    assert login_item.refresh(tmp_path, ROOT, env) == "actualizado"
    assert not login_item.is_enabled(tmp_path, "linux", env)
    assert exec_of(path.read_text()) == [str(ROOT / "scripts" / "toggle.sh"), "hidden"]


# ------------------------------------------------------------ macOS: which .app
def make_app(home: Path, identifier: str = login_item.BUNDLE_ID, name: str = "Estrela.app") -> Path:
    app = home / "Applications" / name
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": identifier}))
    return app


def test_the_packaged_app_is_its_own_login_item(tmp_path):
    packaged = tmp_path / "Apps" / "Estrela.app"
    assert login_item.find_app(tmp_path, packaged) == packaged


def test_from_the_repository_the_app_is_the_one_the_install_script_made(tmp_path):
    assert login_item.find_app(tmp_path) is None
    app = make_app(tmp_path)
    assert login_item.find_app(tmp_path) == app
    assert login_item.unavailable_reason(app, "macos") == ""


def test_an_app_of_somebody_else_is_not_ours(tmp_path):
    make_app(tmp_path, "com.otro.app")
    make_app(tmp_path, "com.otro.app", "Claude Panel.app")
    assert login_item.find_app(tmp_path) is None


def test_an_install_of_the_old_name_is_still_found(tmp_path):
    old = make_app(tmp_path, name="Claude Panel.app")
    assert login_item.find_app(tmp_path) == old
    new = make_app(tmp_path)  # the installer made the new one: it wins
    assert login_item.find_app(tmp_path) == new


def test_the_old_app_of_somebody_else_does_not_hide_ours(tmp_path):
    make_app(tmp_path, "com.otro.app", "Estrela.app")
    old = make_app(tmp_path, name="Claude Panel.app")
    assert login_item.find_app(tmp_path) == old


def test_the_names_come_from_bundle():
    assert login_item.APP_NAME == "Estrela.app" and login_item.LEGACY_APP == "Claude Panel.app"
    lines = login_item.desktop_entry(ROOT).splitlines()
    assert "Name=Estrela" in lines and "Comment=Abre Estrela oculto al iniciar sesión" in lines


def test_on_a_mac_without_an_app_the_box_cannot_be_ticked(tmp_path):
    assert "Estrela.app" in login_item.unavailable_reason(None, "macos")
    with pytest.raises(OSError, match="Estrela.app"):
        login_item.set_enabled(True, None, tmp_path, "macos")
    assert not login_item.agent_path(tmp_path).exists()
    login_item.set_enabled(False, None, tmp_path, "macos")  # unticking never needs the app


def test_the_launch_agent_of_a_repo_app_opens_it_hidden(tmp_path):
    app = make_app(tmp_path)
    login_item.set_enabled(True, login_item.find_app(tmp_path), tmp_path, "macos")
    assert login_item.is_enabled(tmp_path, "macos")
    data = plistlib.loads(login_item.agent_path(tmp_path).read_bytes())
    assert data["ProgramArguments"] == [f"{app}/Contents/MacOS/claude-panel", "--hidden"]


def test_the_launch_agent_of_the_packaged_app_opens_the_bundle(tmp_path):
    packaged = tmp_path / "Apps" / "Estrela.app"
    (packaged / "Contents" / "MacOS").mkdir(parents=True)
    login_item.set_enabled(True, login_item.find_app(tmp_path, packaged), tmp_path, "macos")
    data = plistlib.loads(login_item.agent_path(tmp_path).read_bytes())
    assert data["ProgramArguments"] == [f"{packaged}/Contents/MacOS/claude-panel", "--hidden"]
    assert data["AssociatedBundleIdentifiers"] == [login_item.BUNDLE_ID]


# ------------------------------------------------------------ the window
@pytest.fixture
def make_window(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(window.prefs, "load", dict)
    monkeypatch.setattr(window.prefs, "save", lambda *_: None)
    monkeypatch.setattr(window.ClaudeAuth, "check", lambda _: None)  # no CLI
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", lambda _: None)
    monkeypatch.setattr(window.active_window, "screen_access", lambda: True)
    monkeypatch.setattr(window.desktop_actions, "accessibility_access", lambda: True)
    monkeypatch.setattr(window.desktop_actions, "typing_ready", lambda: True)
    monkeypatch.setattr(window.macos, "own_the_edges", lambda _: None)
    monkeypatch.setattr(app_updates.UpdateFlow, "check_if_due", lambda self: None)
    made = []

    def make(platform="linux", tray=True, repo_root=None):
        monkeypatch.setattr(config, "PLATFORM", platform)
        monkeypatch.setattr(config, "APP_BUNDLE", None)
        monkeypatch.setattr(config, "ROOT", repo_root or ROOT)
        monkeypatch.setattr(window.Tray, "available", staticmethod(lambda: tray))
        made.append(window.MainWindow())
        return made[-1]

    yield make
    for main in made:
        main.hide()
        shiboken6.delete(main)


def entry_path() -> Path:
    return login_item.autostart_path()


def test_on_linux_the_box_is_in_ajustes_and_starts_off(make_window):
    from claude_panel.ui.components.login_section import LoginSection

    main = make_window()
    (section,) = main.settings.findChildren(LoginSection)
    assert section.start_at_login.isEnabled() and not section.start_at_login.isChecked()
    assert not entry_path().exists()  # nothing is created until the user ticks it
    assert main.tray._login is not None and not main.tray._login.isChecked()


def test_ticking_the_box_on_linux_writes_the_entry_and_the_menu_follows(make_window):
    main = make_window()
    section = main._login_section
    section.start_at_login.setChecked(True)
    assert entry_path().is_file() and main.tray._login.isChecked()
    assert main.prefs["start_at_login"] is True
    section.start_at_login.setChecked(False)
    assert not entry_path().exists() and not main.tray._login.isChecked()


def test_the_menu_item_works_too_and_the_box_follows(make_window):
    main = make_window()
    main.tray._login.trigger()  # the click on «Abrir al iniciar sesión» of the tray menu
    assert entry_path().is_file() and main._login_section.start_at_login.isChecked()
    main.tray._login.trigger()
    assert not entry_path().exists() and not main._login_section.start_at_login.isChecked()


def test_the_box_shows_what_is_on_disk_not_the_preferences(make_window):
    login_item.set_enabled(
        True, platform="linux", root=ROOT
    )  # on disk (made at another time), whatever the preferences say
    main = make_window()
    assert main._login_section.start_at_login.isChecked() and main.tray._login.isChecked()


def test_a_write_error_is_shown_and_the_box_goes_back(make_window, monkeypatch):
    main = make_window()
    errors = []
    monkeypatch.setattr(main, "show_error", errors.append)

    def broken(*_args, **_kwargs):
        raise OSError("Permiso denegado")

    monkeypatch.setattr(window.login_item, "set_enabled", broken)
    main._login_section.start_at_login.setChecked(True)
    assert errors == ["No pude cambiar el arranque al iniciar sesión: Permiso denegado"]
    assert not main._login_section.start_at_login.isChecked() and not main.tray._login.isChecked()
    assert "start_at_login" not in main.prefs  # nothing was changed, nothing is remembered


def test_without_toggle_sh_the_box_is_off_with_the_reason(make_window, tmp_path):
    main = make_window(repo_root=tmp_path)
    box = main._login_section.start_at_login
    assert not box.isEnabled() and "toggle.sh" in box.toolTip()
    assert not main.tray._login.isEnabled() and "toggle.sh" in main.tray._login.toolTip()


def test_on_a_mac_from_the_repo_without_an_app_the_box_is_off_with_the_reason(make_window):
    main = make_window("macos")
    box = main._login_section.start_at_login
    assert not box.isEnabled() and "Estrela.app" in box.toolTip()
    assert not main.tray._login.isEnabled()


def test_on_a_mac_from_the_repo_with_the_app_the_box_works(make_window):
    app = make_app(Path.home())
    main = make_window("macos")
    box = main._login_section.start_at_login
    assert box.isEnabled() and not box.isChecked()
    box.setChecked(True)
    data = plistlib.loads(login_item.agent_path(Path.home()).read_bytes())
    assert data["ProgramArguments"][0] == f"{app}/Contents/MacOS/claude-panel"
    assert main.tray._login.isChecked()


def test_without_a_tray_the_box_still_works(make_window):
    main = make_window(tray=False)
    assert main.tray is None
    main._login_section.start_at_login.setChecked(True)
    assert entry_path().is_file()


# ------------------------------------------------------------ the scripts
def fake_toggle_repo(tmp: Path) -> tuple[Path, Path, dict]:
    """A copy of toggle.sh with a `venv/bin/python` that only writes down its arguments, and fake KDE tools."""
    repo, bin_ = tmp / "repo", tmp / "bin"
    (repo / "scripts").mkdir(parents=True)
    (repo / "venv" / "bin").mkdir(parents=True)
    bin_.mkdir()
    shutil.copy(ROOT / "scripts" / "toggle.sh", repo / "scripts" / "toggle.sh")
    calls = tmp / "python.log"
    program(repo / "venv" / "bin" / "python", f'echo "$@" >> "{calls}"')
    program(bin_ / "setsid", 'exec "$@"')
    for tool in ("qdbus-qt6", "python3"):
        program(bin_ / tool, "exit 0")
    for tool in ("bash", "mktemp", "cat", "rm", "seq", "sleep", "dirname", "readlink"):
        (bin_ / tool).symlink_to(shutil.which(tool))
    run = tmp / "run"
    run.mkdir()
    env = {"PATH": str(bin_), "XDG_RUNTIME_DIR": str(run), "HOME": str(tmp), "XDG_CURRENT_DESKTOP": "KDE"}
    return repo, calls, env


def run_toggle(repo: Path, env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["/bin/bash", str(repo / "scripts" / "toggle.sh"), *args], env=env, capture_output=True, text=True, timeout=30
    )


@pytest.mark.slow
def test_toggle_sh_hidden_starts_the_app_with_hidden_and_does_not_toggle(tmp_path):
    repo, calls, env = fake_toggle_repo(tmp_path)
    done = run_toggle(repo, env, "hidden")
    assert done.returncode == 0, done.stderr
    import time

    for _ in range(50):
        if calls.exists():
            break
        time.sleep(0.1)
    assert calls.read_text().split() == ["-m", "claude_panel", "--hidden"]
    assert (Path(env["XDG_RUNTIME_DIR"]) / "claude-panel.pid").is_file()  # so Meta+C finds it later


@pytest.mark.slow
def test_toggle_sh_without_hidden_starts_it_as_always(tmp_path):
    repo, calls, env = fake_toggle_repo(tmp_path)
    assert run_toggle(repo, env).returncode == 0
    import time

    for _ in range(50):
        if calls.exists():
            break
        time.sleep(0.1)
    assert calls.read_text().split() == ["-m", "claude_panel"]


@pytest.mark.slow
def test_toggle_sh_hidden_does_nothing_if_the_app_is_running(tmp_path):
    repo, calls, env = fake_toggle_repo(tmp_path)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        (Path(env["XDG_RUNTIME_DIR"]) / "claude-panel.pid").write_text(str(sleeper.pid))
        assert run_toggle(repo, env, "hidden").returncode == 0
        assert not calls.exists()  # no second copy; and the window was neither shown nor hidden
    finally:
        sleeper.kill()
        sleeper.wait()


def kwin_script_of_a_toggle(tmp_path, *args: str) -> str:
    """The KWin script toggle.sh runs with the app open."""
    repo, _, env = fake_toggle_repo(tmp_path)
    bin_, sent = Path(env["PATH"]), tmp_path / "kwin.js"
    program(bin_ / "qdbus-qt6", f'case "$*" in *.loadScript*) cp "$4" "{sent}"; echo 1;; esac')
    program(bin_ / "mktemp", f'echo "{tmp_path / "made.js"}"')  # `mktemp --suffix` is GNU's: macOS has no such thing
    (bin_ / "cp").symlink_to(shutil.which("cp"))
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        (Path(env["XDG_RUNTIME_DIR"]) / "claude-panel.pid").write_text(str(sleeper.pid))
        done = run_toggle(repo, env, *args)
    finally:
        sleeper.kill()
        sleeper.wait()
    assert done.stderr == ""  # its exit code is that of its last test: 1 after a plain toggle, as before
    return sent.read_text()


@pytest.mark.slow
def test_toggle_sh_minimizes_through_kwin(tmp_path):
    """Meta+C: KWin hides it (and animates it), without asking the app."""
    script = kwin_script_of_a_toggle(tmp_path)
    assert "if (true && workspace.activeWindow === w && !w.minimized) { w.minimized = true; }" in script
    assert "callDBus(" not in script
    assert "w.opacity = 1" in script and "workspace.activeWindow = w" in script


@pytest.mark.slow
def test_toggle_sh_with_a_menu_option_never_hides(tmp_path):
    script = kwin_script_of_a_toggle(tmp_path, "settings")
    assert "if (false && workspace.activeWindow === w" in script


@pytest.mark.slow
def test_toggle_sh_rejects_an_unknown_argument(tmp_path):
    repo, _, env = fake_toggle_repo(tmp_path)
    done = run_toggle(repo, env, "visible")
    assert done.returncode == 2 and "hidden" in done.stderr


def test_the_linux_installer_points_an_existing_entry_at_the_repo_and_never_creates_one():
    """It only calls `refresh` (which creates nothing); the box in Ajustes is the one that turns it on."""
    text = (ROOT / "scripts" / "install" / "linux.sh").read_text()
    assert (
        "login_item.refresh()" in text
        and "set_enabled" not in text
        and "autostart" not in text.replace("inicio automático", "")
    )
    assert "autostart/claude-panel.desktop" in (ROOT / "scripts" / "uninstall" / "linux.sh").read_text()


def test_the_linux_installer_quotes_the_launcher_exec_for_paths_with_spaces():
    text = (ROOT / "scripts" / "install" / "linux.sh").read_text()
    assert "quote_exec" in text and "Exec=$TOGGLE" in text
    assert "Exec=$ROOT/scripts/toggle.sh" not in text  # unquoted: a repository path with spaces would break Meta+C


def test_the_linux_installer_keeps_the_window_out_of_the_taskbar():
    text = (ROOT / "scripts" / "install" / "linux.sh").read_text()
    assert "rule skiptaskbar true" in text and "rule skippager true" in text


def test_meta_c_unminimizes_and_focuses_the_hidden_window():
    text = (ROOT / "scripts" / "toggle.sh").read_text()
    assert "w.minimized = false" in text and "workspace.activeWindow = w" in text


def test_a_hidden_linux_start_minimizes_the_window(monkeypatch):
    from claude_panel import app
    from claude_panel.system import kwin_watch

    calls = []

    class FakeSignal:
        def connect(self, slot):
            pass

    class FakeApp:
        aboutToQuit = FakeSignal()

        def __init__(self, argv):
            pass

        def __getattr__(self, name):
            return lambda *args: 0

    class FakeWindow:
        window_dbus = object()

        def shutdown(self):
            pass

        def __getattr__(self, name):
            def call(*args):
                calls.append(name)

            return call

    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(sys, "argv", ["claude-panel", "--hidden"])
    monkeypatch.setattr(app, "QApplication", FakeApp)
    monkeypatch.setattr(window, "MainWindow", FakeWindow)
    monkeypatch.setattr(app, "write_file_assets", lambda _: {"chevron": None})
    monkeypatch.setattr(app.style, "install", lambda *_: None)
    monkeypatch.setattr(app.fonts, "load", lambda: None)
    monkeypatch.setattr(app.fonts, "ui", lambda: None)
    monkeypatch.setattr(kwin_watch, "start", lambda *_: None)
    with pytest.raises(SystemExit):
        app.main()
    # Meta+C (toggle.sh) finds it through the pid file; the KWin rule keeps it off the taskbar.
    assert calls == ["showMinimized"]
