"""The Claude Code folder of Estrela (`CLAUDE_CONFIG_DIR`): chats, settings and login of the `claude` CLI, apart
from the Claude Code of the user, and the copy of the chats made before it existed. No Qt and no SDK here.
"""

import contextlib
import fcntl
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

from claude_panel import config
from claude_panel.core.fileio import write_text_atomic

CONFIG_VAR = "CLAUDE_CONFIG_DIR"
STORAGE_VAR = "CLAUDE_SECURESTORAGE_CONFIG_DIR"  # where the CLI keeps the login, if not in its folder
TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"  # a login of the shell that would beat Estrela's
# the CLI runs this script before each command of the agent, in the same shell: it is how that shell leaves the folder
ENV_FILE_VAR = "CLAUDE_ENV_FILE"
ENV_SCRIPT = "bash-env.sh"  # in CLAUDE_HOME, where the agent cannot write (bridge._protect_session)
SHELL_VARS = (CONFIG_VAR, STORAGE_VAR)  # what the commands of the agent get as the shell of the user had it
DONE_MARK = ".migrated"  # next to the new chats: everything was copied, do not look again
LOCK_FILE = ".migrating"  # one copy at a time between processes; the system frees it if its owner dies
LOCK_WAIT_S = 5.0  # then this start gives up and the next one tries again
PARTIAL = ".copy-"  # a copy in progress; one left by a cut run is removed by the next
MAX_KEY = 200  # a longer name of a project folder is cut and gets a hash of the CLI
# A `claude` run from the Bash of a session inherits the folder but not our inline settings, and by default it deletes
# the chats older than 30 days (checked with the CLI 2.1.357): the folder's own settings say otherwise.
OWN_SETTINGS = '{"cleanupPeriodDays": 3650}\n'

_shell: dict[str, str] = {}  # SHELL_VARS as the shell that started the app had them (our own folder does not count)
_pending: Path | None = None  # the CLAUDE_HOME whose copy of the old chats did not finish


def prepare() -> bool:
    """Make this process, and every CLI it starts, use the folder of Estrela, and bring the chats it already had.

    `app.main` calls it before the window: the SDK looks for the history where the variable of the process says. It
    never falls back to the folder of Claude Code. False if the chats are not all there (the next start tries again).
    """
    global _pending
    shell = os.environ.get(CONFIG_VAR)
    # where 1.8.0 kept them: the folder of the shell, unless empty or our own (the app started again from itself)
    inherited = not shell or os.path.realpath(shell) == os.path.realpath(config.CLAUDE_HOME)
    old = config.HOME / ".claude" if inherited else Path(shell)
    _shell.clear()
    if not inherited:
        _shell[CONFIG_VAR] = shell
    if os.environ.get(STORAGE_VAR):
        _shell[STORAGE_VAR] = os.environ[STORAGE_VAR]
    os.environ[CONFIG_VAR] = str(config.CLAUDE_HOME)
    os.environ.pop(STORAGE_VAR, None)  # it would make Estrela and Claude Code share one login
    os.environ.pop(TOKEN_VAR, None)  # it would sign Estrela in as the shell says
    # every CLI inherits it; it replaces the one of the user's shell, which is for their Claude Code (never chained)
    os.environ[ENV_FILE_VAR] = str(config.CLAUDE_HOME / ENV_SCRIPT)
    _pending = config.CLAUDE_HOME
    try:
        config.CLAUDE_HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        config.CLAUDE_HOME.chmod(0o700)  # the chats and, on Linux, the login
        if not (config.CLAUDE_HOME / "settings.json").exists():
            write_text_atomic(config.CLAUDE_HOME / "settings.json", OWN_SETTINGS)
        write_text_atomic(config.CLAUDE_HOME / ENV_SCRIPT, _env_script())
    except OSError as error:
        _report(error)
        return False
    done = migrate_chats(old / "projects", config.CLAUDE_HOME / "projects", config.SESSION_DIR)
    if done:
        _pending = None
    return done


def copy_pending() -> bool:
    """Whether `prepare()` could not bring all the old chats (the next start tries again)."""
    return _pending == config.CLAUDE_HOME


def restore_shell(env: dict[str, str]) -> None:
    """Put SHELL_VARS of an environment back as the user's shell had them, if it carries Estrela's folder (for a
    shell of an agent that does not run our CLAUDE_ENV_FILE: GPT's)."""
    if env.get(CONFIG_VAR) != str(config.CLAUDE_HOME):
        return
    for name in (*SHELL_VARS, ENV_FILE_VAR):
        env.pop(name, None)
    env.update(_shell)


def _env_script() -> str:
    """What runs before each command of the agent: a `claude` started there is the user's Claude Code, with its own
    chats, skills and login, not Estrela. Only lines of bash and zsh, and nothing after the last one."""
    return "".join(
        f"export {name}={shlex.quote(_shell[name])}\n" if name in _shell else f"unset {name}\n" for name in SHELL_VARS
    )


def migrate_chats(old_projects: Path, new_projects: Path, session_dir: Path) -> bool:
    """Copy the chats of the session (`<id>.jsonl` and `<id>/`) to the new folder. The originals are only read.

    Nothing already there is overwritten, links are not followed and `memory/` stays behind. The mark is left only
    when everything went well, so a failed or cut copy is finished at the next start; once it is there, a chat deleted
    in Estrela does not come back.
    """
    mark = new_projects.parent / DONE_MARK
    key = re.sub(r"[^a-zA-Z0-9]", "-", unicodedata.normalize("NFC", os.path.realpath(session_dir)))  # as the CLI
    done = True
    try:
        if mark.exists():
            return True
        with _only_one(mark.parent):
            if mark.exists():  # another process finished it while this one waited
                return True
            try:
                names = os.listdir(old_projects)
            except FileNotFoundError:
                names = []
            for name in names:
                if name == key or (len(key) > MAX_KEY and name.startswith(key[:MAX_KEY] + "-")):
                    done = _copy_chats(old_projects / name, new_projects / name) and done
            if done:
                mark.touch()
    except OSError as error:
        _report(error)
        return False
    return done


@contextlib.contextmanager
def _only_one(folder: Path):
    """Hold the lock of the copy: two starts at once would remove each other's temporaries and mark half a chat as
    copied. The system releases it when the process ends, however it ends. TimeoutError (an OSError) after
    LOCK_WAIT_S: the app does not wait forever for another one."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / LOCK_FILE, "ab") as handle:
        end = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    raise TimeoutError("otra copia de Estrela los está copiando") from None
                time.sleep(0.05)
        yield


def _copy_chats(source: Path, target: Path) -> bool:
    """One by one: a chat that cannot be copied does not keep the others out. False if any failed."""
    with os.scandir(source) as entries:
        found = list(entries)
    target.mkdir(parents=True, exist_ok=True)
    for leftover in target.glob(PARTIAL + "*"):
        _remove(leftover)
    done = True
    for entry in found:
        try:
            folder = entry.is_dir(follow_symlinks=False)
            chat = entry.name.endswith(".jsonl") and entry.is_file(follow_symlinks=False)
            if chat or (folder and entry.name != "memory"):  # memory/ is Claude Code's automatic memory
                _copy_one(entry.path, target / entry.name, folder)
        except OSError as error:
            _report(error)
            done = False
    return done


def _copy_one(source: str, destination: Path, folder: bool) -> None:
    """To a temporary next to the destination and then named: it arrives whole or not at all."""
    if os.path.lexists(destination):
        return
    if folder:
        partial = Path(tempfile.mkdtemp(prefix=PARTIAL, dir=destination.parent))
    else:
        handle, name = tempfile.mkstemp(prefix=PARTIAL, dir=destination.parent)
        os.close(handle)
        partial = Path(name)
    try:
        (_copy_folder if folder else _copy_file)(source, partial)
        _place(partial, destination, folder)
    finally:
        _remove(partial)  # nothing is left if it took its name


def _place(partial: Path, destination: Path, folder: bool) -> None:
    """Give the temporary its name, never over something that appeared while it was being copied."""
    if not folder:
        try:
            os.link(partial, destination)  # unlike a rename, it fails if the name is taken
            return
        except FileExistsError:
            return
        except OSError:
            pass  # a disk without hard links: look and rename
    if not os.path.lexists(destination):
        os.rename(partial, destination)  # of a folder, it fails over a file or a folder with something in it


def _copy_folder(source: str, destination: Path) -> None:
    with os.scandir(source) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                (destination / entry.name).mkdir()
                _copy_folder(entry.path, destination / entry.name)
            elif entry.is_file(follow_symlinks=False):
                _copy_file(entry.path, destination / entry.name)
    _copy_date(source, destination)


def _copy_file(source: str, destination: Path) -> None:
    shutil.copyfile(source, destination)  # the content only: not a read-only mode the CLI could not append to
    _copy_date(source, destination)


def _copy_date(source: str, destination: Path) -> None:
    """The history is ordered and dated by the date of the file."""
    info = os.stat(source)
    os.utime(destination, ns=(info.st_atime_ns, info.st_mtime_ns))


def _remove(partial: Path) -> None:
    """Only ever one of our own temporaries, in the new folder."""
    if partial.is_dir():
        shutil.rmtree(partial, ignore_errors=True)
    else:
        partial.unlink(missing_ok=True)


def _report(error: OSError) -> None:
    print(f"No pude preparar los chats de Estrela (se reintenta al volver a abrirla): {error}", file=sys.stderr)
