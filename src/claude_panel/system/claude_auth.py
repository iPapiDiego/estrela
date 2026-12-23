"""Talk to the Claude Code CLI about the login: status, login (in a terminal), logout.

The login is Estrela's own (core/claude_home.py): the processes run here inherit CLAUDE_CONFIG_DIR from the app.
The app never sees credentials: the CLI keeps them (the keychain on macOS, that folder on Linux).
"""

import shlex
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from claude_panel import config
from claude_panel.config import CLAUDE_BIN
from claude_panel.core.account import AccountStatus, parse_status
from claude_panel.core.claude_home import CONFIG_VAR, STORAGE_VAR, TOKEN_VAR
from claude_panel.system import terminal

# macOS: `open` returns at once, so the app watches the login instead of waiting for the terminal. So does Linux
# with a terminal that does not wait (GNOME Console).
OPEN = "/usr/bin/open"
POLL_MS = 3000
LOGIN_TIMEOUT_MS = 5 * 60 * 1000


def login_script(claude: Path, folder: Path) -> str:
    """The .command file Terminal runs. It leaves `done` in `folder` however it ends."""
    return (
        "#!/bin/sh\n"
        'rm -f -- "$0"\n'
        f"folder={shlex.quote(str(folder))}\n"
        """trap '[ -d "$folder" ] && : > "$folder/done"' EXIT\n"""
        "trap 'exit 1' HUP INT TERM\n"  # closing the window also ends it
        # Terminal does not inherit the environment of the app, and its shell may export another folder
        f"export {CONFIG_VAR}={shlex.quote(str(config.CLAUDE_HOME))}\n"
        f"unset {STORAGE_VAR} {TOKEN_VAR}\n"
        f"{shlex.quote(str(claude))} auth login\n"
    )


class ClaudeAuth(QObject):
    status_ready = Signal(object)  # AccountStatus
    login_finished = Signal()
    login_unavailable = Signal(str)  # Linux without a terminal we know: what the user has to type
    logout_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._procs: dict[QProcess, Callable[[QProcess], None]] = {}  # running -> what to do after
        self._login_folder: Path | None = None  # set while a login is being watched
        self._login_before = AccountStatus(False)
        self._login_deadline = 0.0
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._check_login)

    def check(self) -> None:
        self._run(str(CLAUDE_BIN), ["auth", "status"], self._status_done)

    def version(self, on_done: Callable[[str], None]) -> None:
        """What `claude --version` prints; empty if it cannot be run."""

        def done(proc: QProcess) -> None:
            ok = proc.error() != QProcess.FailedToStart and proc.exitCode() == 0
            on_done(bytes(proc.readAllStandardOutput()).decode(errors="replace") if ok else "")

        self._run(str(CLAUDE_BIN), ["--version"], done)

    def login(self) -> None:
        """Opens a terminal with `claude auth login` (browser sign-in)."""
        if config.PLATFORM == "macos":
            self._login_in_terminal()
            return
        command = terminal.login_command(CLAUDE_BIN)
        if command is None:
            self.login_unavailable.emit(config.login_manual())
            return
        if command[0] in terminal.DOES_NOT_WAIT:
            self._forget_login()  # a second click replaces the first attempt
            self._watch_login(Path(tempfile.mkdtemp(prefix="claude-panel-login-")), *command)
            return
        self._run(*command, lambda _p: self.login_finished.emit())  # each one waits for its window to close

    def logout(self) -> None:
        self._run(str(CLAUDE_BIN), ["auth", "logout"], lambda _p: self.logout_finished.emit())

    # ------------------------------------------------------------ a login that is watched
    def _login_in_terminal(self) -> None:
        self._forget_login()  # a second click replaces the first attempt
        folder = Path(tempfile.mkdtemp(prefix="claude-panel-login-"))  # private (0700)
        script = folder / "claude-login.command"
        script.write_text(login_script(CLAUDE_BIN, folder))
        script.chmod(0o700)
        self._watch_login(folder, OPEN, ["-a", "Terminal", str(script)])

    def _watch_login(self, folder: Path, program: str, args: list[str]) -> None:
        """Run a launcher that may return before the user signs in, and ask `auth status` until someone new is
        signed in, `done` shows up in `folder` (the macOS script leaves it) or the time is up."""
        self._login_folder = folder

        def watch() -> None:
            if self._login_folder == folder:
                self._login_deadline = time.monotonic() + LOGIN_TIMEOUT_MS / 1000
                self._poll.start(POLL_MS)

        def opened(proc: QProcess) -> None:
            if self._login_folder != folder:
                return
            if proc.error() == QProcess.FailedToStart or proc.exitCode() != 0:
                self._end_login()
            elif program == OPEN:
                watch()

        def known(proc: QProcess) -> None:  # who is signed in now: "Cambiar de cuenta" starts logged in
            if self._login_folder == folder:
                self._login_before = self._read_status(proc)
                self._run(program, args, opened)
                if program != OPEN:  # kgx may stay as long as its window: watch from now
                    watch()

        self._run(str(CLAUDE_BIN), ["auth", "status"], known)

    def _check_login(self) -> None:
        folder = self._login_folder
        if folder is None:
            return
        if (folder / "done").exists() or time.monotonic() >= self._login_deadline:
            self._end_login()
            return

        def answered(proc: QProcess) -> None:
            now, before = self._read_status(proc), self._login_before
            new = not before.logged_in or (now.email, now.organization) != (before.email, before.organization)
            if self._login_folder == folder and now.logged_in and new:
                self._end_login()

        self._run(str(CLAUDE_BIN), ["auth", "status"], answered)

    def _forget_login(self) -> None:
        self._poll.stop()
        if self._login_folder:
            shutil.rmtree(self._login_folder, ignore_errors=True)
            self._login_folder = None

    def _end_login(self) -> None:
        self._forget_login()
        self.login_finished.emit()

    # ------------------------------------------------------------ processes
    # The signals go to methods of this object, not to nested functions: Qt then disconnects
    # them before destroying the running processes with it (quitting during a check crashed).
    def _run(self, program: str, args: list[str], on_done: Callable[[QProcess], None]) -> None:
        proc = QProcess(self)
        self._procs[proc] = on_done
        proc.finished.connect(self._process_finished)
        proc.errorOccurred.connect(self._process_error)
        proc.start(program, args)

    def _process_finished(self, *_) -> None:
        self._done(self.sender())

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.FailedToStart:  # `finished` will not come
            self._done(self.sender())

    def _done(self, proc: QProcess) -> None:
        on_done = self._procs.pop(proc, None)
        if on_done:
            on_done(proc)
            proc.deleteLater()

    @staticmethod
    def _read_status(proc: QProcess) -> AccountStatus:
        if proc.error() == QProcess.FailedToStart:
            return AccountStatus(False, error=f"No encuentro Claude Code en {CLAUDE_BIN}.")
        return parse_status(bytes(proc.readAllStandardOutput()).decode(errors="replace"))

    def _status_done(self, proc: QProcess) -> None:
        self.status_ready.emit(self._read_status(proc))
