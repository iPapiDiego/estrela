"""Signing in on Linux (system/terminal.py): the terminal of the desktop, or else what to type."""

from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.system import claude_auth
from conftest import program, settle, wait_for
from test_system import LOGGED_OUT, account

NEW = ["ghostty", "wezterm", "xfce4-terminal", "xterm"]
KNOWN = ["konsole", "ptyxis", "gnome-terminal", "kgx", "kitty", "foot", "alacritty", *NEW]
CLI = Path("/opt/apps/claude")


@pytest.fixture
def terminals(tmp_path, monkeypatch):
    """`only(*names, desktop=)`: the PATH has exactly those programs; returns the environment."""
    folder = tmp_path / "bin"
    folder.mkdir()

    def only(*names, desktop="KDE"):
        for old in folder.iterdir():
            old.unlink()
        for name in names:
            program(folder / name, "exit 0")
        monkeypatch.setenv("PATH", str(folder))
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
        return {"PATH": str(folder), "XDG_CURRENT_DESKTOP": desktop, "HOME": str(tmp_path)}

    return only


def found(env, cli=CLI):
    from claude_panel.system import terminal

    answer = terminal.login_command(cli, env)
    return None if answer is None else (Path(answer[0]).name, list(answer[1]))


def test_kde_opens_konsole_as_today(terminals):
    env = terminals(*KNOWN, desktop="KDE")
    assert found(env) == ("konsole", ["--separate", "-e", str(CLI), "auth", "login"])


@pytest.mark.parametrize("name", KNOWN)
def test_each_known_terminal_runs_the_login(terminals, name):
    env = terminals(name, desktop="X-Cinnamon")
    terminal_name, args = found(env)
    assert terminal_name == name and args[-3:] == [str(CLI), "auth", "login"]


@pytest.mark.parametrize("name", NEW)
def test_the_new_terminals_wait_and_keep_the_login_in_their_own_process(terminals, name):
    """Each with its documented option: without it the launcher hands the command to a terminal already open and
    returns at once, and the chat would think the login ended."""
    env = terminals(name, desktop="XFCE")
    _name, args = found(env)
    head = args[: args.index("env") if "env" in args else args.index(str(CLI))]  # the terminal's own options
    if name == "wezterm":  # `wezterm start` alone asks a running GUI to open a tab
        assert head[0] == "start" and "--always-new-process" in head
    elif name == "xfce4-terminal":  # it has a D-Bus server; -x takes the rest of the line, one argument each
        assert "--disable-server" in head and head[-1] in ("-x", "--execute")
    else:  # ghostty's -e turns its single instance off; xterm has none
        assert head[-1] == "-e"


@pytest.mark.parametrize("name", NEW)
def test_a_path_stays_one_argument_in_the_new_terminals(terminals, name):
    env = terminals(name, desktop="Hyprland")
    cli = Path('/home/a b/"; rm -rf ~; $(reboot)/claude')
    _name, args = found(env, cli)
    assert args[-3:] == [str(cli), "auth", "login"]


def test_gnome_terminal_is_told_to_wait(terminals):
    env = terminals("gnome-terminal", desktop="GNOME")
    assert "--wait" in found(env)[1]  # or the chat would think the login ended as it opens


@pytest.mark.parametrize("own", ["ptyxis", "gnome-terminal", "kgx"])
def test_gnome_prefers_its_own_terminal(terminals, own):
    env = terminals("konsole", own, desktop="ubuntu:GNOME")
    assert found(env)[0] == own


def test_without_its_own_terminal_the_others_are_tried(terminals):
    assert found(terminals("konsole", desktop="GNOME"))[0] == "konsole"
    assert found(terminals("foot", desktop="KDE"))[0] == "foot"


def test_no_terminal_at_all(terminals):
    assert found(terminals(desktop="GNOME")) is None
    assert found(terminals("xterm-that-nobody-knows", "bash", desktop="Hyprland")) is None


def test_a_path_with_spaces_and_shell_text_stays_one_argument(terminals):
    env = terminals("kitty", desktop="Hyprland")
    cli = Path('/home/a b/"; rm -rf ~; $(reboot)/claude')
    _name, args = found(env, cli)
    assert args[-3:] == [str(cli), "auth", "login"]
    assert not any(str(cli) in arg and arg != str(cli) for arg in args)  # never inside a command line for a shell


@pytest.mark.parametrize("name", ["ptyxis", "gnome-terminal", "kgx"])
def test_a_terminal_with_a_server_still_signs_in_to_estrela(terminals, name):
    """These hand the command to a process already running, with its environment and not ours: the folder of
    Estrela's login has to go in the command, or the session would be left in Claude Code's."""
    env = terminals(name, desktop="GNOME")
    assert any(str(config.CLAUDE_HOME) in arg for arg in found(env)[1])


# ------------------------------------------------------------ GNOME Console does not wait (G6)
@pytest.fixture
def kgx_login(qapp, tmp_path, monkeypatch):
    """Only `kgx` in the PATH; with a window already open it returns at once, whatever the login is doing."""
    state = tmp_path / "state.json"
    state.write_text(LOGGED_OUT)
    claude = program(tmp_path / "claude", f'/bin/cat "{state}"')
    (tmp_path / "bin").mkdir()
    ran = tmp_path / "kgx.log"
    program(tmp_path / "bin" / "kgx", f'echo "$*" >> "{ran}"')
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(claude_auth, "CLAUDE_BIN", Path(claude))
    monkeypatch.setattr(claude_auth, "POLL_MS", 20)  # the same check, and the same limit, as on macOS
    auth = claude_auth.ClaudeAuth()
    finished = []
    auth.login_finished.connect(lambda: finished.append(state.read_text()))
    yield auth, finished, state, ran


@pytest.mark.parametrize("before", ["out", "another account"])
def test_after_kgx_returns_the_login_is_still_going_on(kgx_login, before):
    auth, finished, state, ran = kgx_login
    if before != "out":
        state.write_text(account("old@example.com"))  # «Cambiar de cuenta» starts signed in
    auth.login()
    assert wait_for(ran.exists)
    settle(0.3)
    assert finished == []  # closing kgx says nothing
    state.write_text(account("new@example.com"))
    assert wait_for(lambda: finished)
    settle(0.1)
    assert finished == [account("new@example.com")]  # once


def test_a_kgx_login_that_never_ends_is_given_up_after_the_limit(kgx_login, monkeypatch):
    auth, finished, _state, ran = kgx_login
    monkeypatch.setattr(claude_auth, "LOGIN_TIMEOUT_MS", 300)
    auth.login()
    assert wait_for(lambda: finished and ran.exists())
    settle(0.1)
    assert finished == [LOGGED_OUT] and "auth login" in ran.read_text()


# ------------------------------------------------------------ what the app does and says with it
def login_runs(monkeypatch):
    ran = []
    monkeypatch.setattr(config, "PLATFORM", "linux")
    auth = claude_auth.ClaudeAuth()
    monkeypatch.setattr(auth, "_run", lambda program_, args, on_done: ran.append((Path(program_).name, list(args))))
    auth.login()
    return ran


def test_signing_in_on_gnome_opens_its_terminal(qapp, terminals, monkeypatch):
    terminals("konsole", "ptyxis", desktop="GNOME")
    [(name, args)] = login_runs(monkeypatch)
    assert name == "ptyxis" and args[-2:] == ["auth", "login"]


def test_signing_in_without_a_terminal_does_not_launch_a_missing_one(qapp, terminals, monkeypatch):
    terminals(desktop="GNOME")
    assert login_runs(monkeypatch) == []


def test_the_login_texts_name_the_terminal_found(terminals):
    terminals("ptyxis", desktop="GNOME")
    help_text, waiting = config.login_help("linux"), config.login_waiting("linux")
    for text in (help_text, waiting):
        assert "ptyxis" in text.lower() and "konsole" not in text.lower()


def test_without_a_terminal_the_help_says_what_to_type(terminals):
    terminals(desktop="Hyprland")
    text = config.login_help("linux")
    assert "auth login" in text and str(config.CLAUDE_HOME) in text  # in Estrela's own folder
    assert "Konsole" not in text and "Konsole" not in config.login_waiting("linux")


def test_the_macos_login_texts_do_not_change_with_the_terminals_there(terminals):
    before = config.login_help("macos"), config.login_waiting("macos")
    terminals(desktop="Hyprland")
    assert (config.login_help("macos"), config.login_waiting("macos")) == before
