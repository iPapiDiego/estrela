import atexit
import functools
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

import pytest
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# ------------------------------------------------------------ nothing of whoever runs the tests
# Set here, before anything imports claude_panel: config computes its folders and CLAUDE_BIN at import time, so a
# fixture is too late (`pytest -m ""` was starting the real CLI in the real session). tests/test_sandbox.py watches it.
# With pytest-xdist each worker starts with the environment of the process that already ran this file (the sandbox
# HOME, the fake CLI first in the PATH): the first one leaves the real ones in variables for the rest.
REAL_HOME = os.environ.setdefault("CLAUDE_PANEL_TEST_REAL_HOME", os.environ.get("HOME", ""))
# only for the tests of the `real_cli` fixture
REAL_CLAUDE = os.environ.setdefault("CLAUDE_PANEL_TEST_REAL_CLAUDE", shutil.which("claude") or "") or None
if "PYTEST_XDIST_WORKER" in os.environ:
    # A worker ends on its own once it has handed its results back; this leaves before Python tears Qt down (see
    # «a clean exit», below). Registered before any other exit function so it runs after all of them.
    atexit.register(os._exit, 0)
SANDBOX = Path(tempfile.mkdtemp(prefix="claude-panel-tests-"))
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)
for _variable, _folder in (
    ("HOME", "home"),
    ("XDG_STATE_HOME", "state"),
    ("XDG_CONFIG_HOME", "config"),
    ("XDG_CACHE_HOME", "cache"),
    ("CLAUDE_CONFIG_DIR", "claude"),  # where the SDK reads the chats from
):
    (SANDBOX / _folder).mkdir()
    os.environ[_variable] = str(SANDBOX / _folder)
os.environ["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
# The tests of before fix what Linux does with KDE, so KDE is the desktop unless a test says otherwise.
os.environ["XDG_CURRENT_DESKTOP"] = "KDE"
os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
os.environ.pop("KDE_FULL_SESSION", None)  # says KDE by itself: a test that wants it sets it
os.environ.pop("KDE_SESSION_VERSION", None)  # 5 is not KDE for the app: the tests of KDE fix Plasma 6

# A `claude` that only fails, first in the PATH (config.CLAUDE_BIN and whoever looks for it find this one).
_FAKE_CLI = SANDBOX / "bin" / "claude"
_FAKE_CLI.parent.mkdir()
_FAKE_CLI.write_text('#!/bin/sh\necho "CLI falsa: las pruebas no ejecutan la CLI real" >&2\nexit 1\n')
_FAKE_CLI.chmod(0o755)
# ...and a `konsole` that only fails: a KDE has one, and the login looks for its terminal (no test opens a real one).
_FAKE_KONSOLE = _FAKE_CLI.with_name("konsole")
_FAKE_KONSOLE.write_text("#!/bin/sh\nexit 1\n")
_FAKE_KONSOLE.chmod(0o755)
os.environ["PATH"] = f"{_FAKE_CLI.parent}{os.pathsep}{os.environ.get('PATH', '')}"
# Without a path the SDK prefers the CLI it brings inside (the venv of CI has it).
SubprocessCLITransport._find_cli = lambda _self: str(_FAKE_CLI)

_getaddrinfo = socket.getaddrinfo
# where the lists of models are asked for: a real bridge with a key would go there
_MODEL_LIST_HOSTS = ("api.deepseek.com", "api.moonshot.ai", "api.minimax.io")


def _no_anthropic(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else str(host)
    if name.rstrip(".").endswith(("anthropic.com", "claude.ai", "claude.com")):
        raise OSError(f"una prueba no habla con Anthropic: {name}")
    if name.rstrip(".") in _MODEL_LIST_HOSTS:
        raise OSError(f"una prueba no habla con los proveedores: {name}")
    return _getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _no_anthropic


@pytest.fixture
def real_cli() -> str:
    """The installed CLI, for the few tests that check what it does against a server of their own.

    Off unless asked for: CLAUDE_PANEL_REAL_CLI=1 venv/bin/pytest -m "" -k "real_cli or installed_cli".
    """
    if os.environ.get("CLAUDE_PANEL_REAL_CLI") != "1":
        pytest.skip("ejecuta la CLI real: solo con CLAUDE_PANEL_REAL_CLI=1")
    if not REAL_CLAUDE:
        pytest.skip("sin la CLI de Claude")
    return REAL_CLAUDE


@pytest.fixture(autouse=True)
def _own_user_folders(tmp_path, monkeypatch):
    """Each test has its own memory and skills, and no test talks to an app that is open."""
    from claude_panel import config
    from claude_panel.system import single_instance

    monkeypatch.setattr(single_instance, "SERVER_NAME", f"cp-tests-{os.getpid()}")
    monkeypatch.setattr(config, "MEMORY_DIR", tmp_path / "user-memory")
    monkeypatch.setattr(config, "USER_SKILLS_DIR", tmp_path / "user-skills")
    monkeypatch.setattr(config, "CHAT_PROVIDERS_FILE", tmp_path / "chat-providers.json")
    # the cache of the lists of models lives in the sandbox, shared by the tests of a process: each starts without it
    (SANDBOX / "cache" / "claude-panel" / "models.json").unlink(missing_ok=True)
    from claude_panel.core import last_session

    # `saved_at()` reads the date of this file: with the real one a test passed on a machine that had used the app
    # (an old file) and failed on CI (none). Now nobody has a last chat file unless the test writes it.
    monkeypatch.setattr(last_session, "LAST_SESSION_FILE", tmp_path / "last-session")


@pytest.fixture(autouse=True)
def kde_by_default(monkeypatch):
    """The desktop of every test, whatever the machine has: KDE (tests/linux_app_fakes.py picks another)."""
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.delenv("KDE_FULL_SESSION", raising=False)
    monkeypatch.delenv("KDE_SESSION_VERSION", raising=False)


class FakeKeychain:
    """A keychain in memory (a keyring backend): no test reaches the real KWallet or Keychain of whoever runs it."""

    def __new__(cls):
        from keyring.backend import KeyringBackend
        from keyring.errors import PasswordDeleteError

        class Backend(KeyringBackend):
            priority = 1

            def __init__(self):
                self.items: dict[tuple[str, str], str] = {}

            def get_password(self, service, username):
                return self.items.get((service, username))

            def set_password(self, service, username, password):
                self.items[(service, username)] = password

            def delete_password(self, service, username):
                if (service, username) not in self.items:
                    raise PasswordDeleteError("not found")
                del self.items[(service, username)]

            def put(self, provider_id: str, key: str) -> None:
                """Leave a key as the app would (service «claude-panel»)."""
                self.items[("claude-panel", provider_id)] = key

        return Backend()


@pytest.fixture(autouse=True)
def login_home(monkeypatch, tmp_path_factory):
    """The login item (autostart entry, LaunchAgent, ~/Applications) of every test lives in a folder of its own."""
    home = tmp_path_factory.mktemp("login-home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


@pytest.fixture(autouse=True)
def motion_not_reduced(monkeypatch):
    """«Reducir movimiento» is off in every test, whatever the machine says (GitHub's macOS runners have it on).

    Only the read of that flag is answered here: `macos.reduce_motion` stays the real one, and a test that wants the
    flag on replaces it (or `macos._send`), which wins over this.
    """
    from claude_panel.system import macos

    send = macos._send

    def not_reduced(target, selector, *args, **kwargs):
        if selector == "accessibilityDisplayShouldReduceMotion":
            return False
        return send(target, selector, *args, **kwargs)

    monkeypatch.setattr(macos, "_send", not_reduced)


@pytest.fixture(autouse=True)
def keychain():
    """The keychain of every test: an empty one in memory. Tests leave keys with `keychain.put(provider, key)`."""
    import keyring

    previous = keyring.get_keyring()
    fake = FakeKeychain()
    keyring.set_keyring(fake)
    yield fake
    keyring.set_keyring(previous)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication  # widgets need QApplication, not just QGuiApplication

    return QApplication.instance() or QApplication([])


FONTS_DIR = Path(__file__).parent / "fonts"
DEJAVU = "DejaVu Sans"


@pytest.fixture(scope="session")
def dejavu(qapp):
    """DejaVu Sans from tests/fonts, registered: every machine measures the layout with the same font.

    It is the widest usual family (the one Ubuntu's CI had, where the old tests failed): the layout tests ask for
    it by name instead of whichever font is installed. The fontconfig of scripts/ci-local.sh is the other half on
    Linux; on macOS and without fontconfig, Qt gets it from here. Its license is next to it: tests/fonts/LICENSE.
    """
    from PySide6.QtGui import QFontDatabase

    for name in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
        path = FONTS_DIR / name
        assert path.is_file(), path
        QFontDatabase.addApplicationFont(str(path))
    assert DEJAVU in QFontDatabase.families()
    return DEJAVU


@functools.cache
def _runner() -> str:
    folder = Path(tempfile.mkdtemp(prefix="claude-panel-fakes-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    (folder / "run").write_text('#!/bin/sh\n. "$0.body"\n')
    (folder / "run").chmod(0o755)
    return str(folder / "run")


def program(path: Path, body: str) -> str:
    """A fake program running `body` with sh.

    A link to one shared script: macOS checks every new executable the first time it runs (~0.1 s).
    """
    Path(f"{path}.body").write_text(body + "\n")
    path.unlink(missing_ok=True)
    path.symlink_to(_runner())
    return str(path)


def stop_bridge(b) -> None:
    """Shut down the loop of a ClaudeBridge a test built, and leave nothing of it behind.

    Cancel what is still waiting, stop the loop, wait for its thread and close it: a loop that only gets `stop()`
    stays open with its thread, and tests that build one each (hundreds) pile them up. The module-level hooks of
    core/tools_server.py point at the newest bridge: a test must not leave them pointing at a dead one.
    """
    import asyncio

    from claude_panel.core import tools_server

    loop = b._loop

    async def drain():
        for _ in range(3):
            await asyncio.sleep(0)  # the answers the test gave reach their coroutines
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()
        await asyncio.sleep(0)

    try:
        b._connection.result(2)  # the constructor's _connect must have run before the loop stops
    except Exception:  # noqa: BLE001 - a test that replaced _submit has no real future
        pass
    if loop.is_running():
        try:
            asyncio.run_coroutine_threadsafe(drain(), loop).result(2)
        except Exception:  # noqa: BLE001 - whatever the test left, the loop stops anyway
            pass
        loop.call_soon_threadsafe(loop.stop)
    thread = getattr(b, "_thread", None)
    if thread is not None:
        thread.join(5)
    if not loop.is_running():
        loop.close()
    tools_server.set_host(None)
    tools_server.set_cover(None)
    tools_server.set_vision(None)


# What an event posted by another one (a queued signal of a thread, a 0 ms timer) needs to arrive.
MIN_PASSES = 5


def wait_for(condition, seconds=5.0):
    """Run Qt's events until `condition` holds (or the time runs out); returns its last value.

    Never fewer than MIN_PASSES passes of the events, even with the time gone: on a loaded machine one pass can
    take longer than a short wait, and the caller would look before anything had a chance to happen.
    """
    from PySide6.QtCore import QCoreApplication

    end = time.monotonic() + seconds
    passes = 0
    while not condition() and (passes < MIN_PASSES or time.monotonic() < end):
        QCoreApplication.processEvents()
        time.sleep(0.002)
        passes += 1
    return condition()


def settle(seconds=0.05):
    """For checks that something does *not* happen: give it a chance to, with delays patched short."""
    wait_for(lambda: False, seconds)


# ------------------------------------------------------------ a slow machine, here
# CLAUDE_PANEL_SLOW_TESTS=1: every pass of the events takes longer than the short timers and waits of the tests, as
# on GitHub's macOS runners. A test that counts on looking before a timer fires fails here too. scripts/ci-local.sh
# runs the UI tests (the «ui» marker: those that use the application) once more like this.
SLOW_PAUSE_S = 0.03  # before and after: a pass takes longer than a 20 ms timer and than the 50 ms of settle()


def slow_machine() -> None:
    from PySide6.QtCore import QCoreApplication

    real = QCoreApplication.processEvents

    def slow(*args):
        time.sleep(SLOW_PAUSE_S)
        real(*args)
        time.sleep(SLOW_PAUSE_S)

    QCoreApplication.processEvents = staticmethod(slow)


def pytest_configure(config):
    if os.environ.get("CLAUDE_PANEL_SLOW_TESTS") == "1":
        slow_machine()


def pytest_collection_modifyitems(items):
    for item in items:
        if "qapp" in getattr(item, "fixturenames", ()):
            item.add_marker("ui")


# ------------------------------------------------------------ a clean exit
# PySide6 can crash while the interpreter tears Qt down at exit (a segfault after all tests passed: exit code 139 on
# macOS and Ubuntu CI, a core dump with Python 3.15 that KDE reports as a crash). So the run ends here: close what is
# open, delete the QApplication before the garbage collector does it in any order, and leave with pytest's exit code.
# A pytest-xdist worker closes Qt the same way, but still has to hand its results back before it leaves (the exit
# function registered at the top of this file).
_exit_status = [0]


def pytest_sessionfinish(session, exitstatus):
    _exit_status[0] = int(exitstatus)


def _close_qt() -> None:
    import gc

    try:
        import shiboken6
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtWidgets import QApplication
    except ImportError:  # no Qt: nothing to close
        return
    app = QCoreApplication.instance()
    if app is None:
        return
    if isinstance(app, QApplication):
        for widget in QApplication.topLevelWidgets():
            widget.close()
    for _ in range(3):
        QCoreApplication.processEvents()
    gc.collect()
    shiboken6.delete(app)
    gc.collect()


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    """The very last hook, after the summary: close Qt cleanly and leave with the real exit code (1 on a failure)."""
    if os.environ.get("PYTEST_KEEP_PYTHON_EXIT"):  # opt out
        return
    _close_qt()
    if hasattr(config, "workerinput"):  # an xdist worker
        return
    atexit._run_exitfuncs()  # os._exit skips them (the folder of fake programs is deleted by one)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_exit_status[0])
