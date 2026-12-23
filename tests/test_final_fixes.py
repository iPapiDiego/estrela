"""Correcciones de la revisión final (.pipeline/logs/correcciones-final.md), sin la CLI real: V1 a V3 y F1 a F10.

Las que sí la usan están en tests/test_final_fixes_cli.py. El nombre de cada prueba empieza por el punto que fija y
las vías de F1 y F3 están en .pipeline/logs/pruebas-final.md. Todo es falso: HOME y carpetas temporales, CLI y
llavero falsos.

Lo que fijan del código, además de lo que pide cada punto:
- F1: el chat deja en `settings["disabledMcpjsonServers"]` los nombres de los `.mcp.json` de arriba (no
  `strict_mcp_config`, que quitaría los conectores de claude.ai); el repaso, `strict_mcp_config` o
  `setting_sources=[]`.
- F3: `CLAUDE_ENV_FILE` (en `options.env` o en el `env` de los ajustes) apunta a un guion que el agente no puede
  escribir.
- F4: la copia sigue usando `shutil.copyfile` (es donde estas pruebas se meten en medio).
- F9: la ventana se entera de la copia pendiente por lo que `prepare()` deja (en el proceso o en disco):
  `app.main` no le pasa nada.
"""

import asyncio
import errno
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from claude_agent_sdk.types import HookContext
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget

import test_memory_window
import test_models_window
import test_own_folder
from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import chat_providers, memory_review, model_catalog, providers, window_size
from claude_panel.core.account import AccountStatus
from claude_panel.core.text import strip_soft_breaks
from claude_panel.system import claude_auth
from claude_panel.theme import fonts, style
from claude_panel.ui import window
from claude_panel.ui.components.memory_section import MemorySection
from conftest import program, settle, wait_for
from models_fakes import CLI_LIST, model_cache, net  # noqa: F401 - autouse fixture and fixture
from test_chat_migration import CHAT, OTHER, snapshot, write_chat
from test_memory_window import notes
from test_models_window import chosen, connected, offered, pref, reconnect
from test_own_folder import CLAUDE_ENGINE, VAR

# the fixtures of other files, by assignment: importing their names would be redefined by each argument (ruff F811)
app, cli, codex = test_models_window.app, test_models_window.cli, test_models_window.codex
make_window = test_memory_window.make_window
chat_bridge, estrela = test_own_folder.chat_bridge, test_own_folder.estrela

STORAGE = "CLAUDE_SECURESTORAGE_CONFIG_DIR"
TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"
REAL_RESTORE = window.MainWindow._restore_last_chat  # make_window replaces these two
REAL_TRANSCRIPT = window.history.load_transcript
MEMORY_FILES = ("CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".claude/CLAUDE.md", ".claude/rules/regla.md")


# ------------------------------------------------------------ the folders of a test
def build_home(monkeypatch, estrela, linked: bool = False) -> Path:
    """The folders of `estrela` also for the bridge and the review. With `linked`, `~/.local` is on another disk."""
    base = estrela.home.parent
    if linked:
        real = base / "otro-disco/local"
        real.parent.mkdir(parents=True)
        shutil.move(estrela.home / ".local", real)
        (estrela.home / ".local").symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(config, "CACHE_DIR", estrela.home / ".cache/claude-panel")
    monkeypatch.setattr(bridge_mod, "HOME", estrela.home)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", estrela.session)
    return base


def above(folder: Path, base: Path) -> list[Path]:
    """The folders over `folder` (following links, as the CLI walks them), up to the one of the test."""
    top = Path(os.path.realpath(base))
    return [each for each in Path(os.path.realpath(folder)).parents if each == top or each.is_relative_to(top)]


def merged_env(options) -> dict:
    """What the CLI ends up with: ours, plus the options', plus the inline settings' (they win)."""
    return {**os.environ, **options.env, **json.loads(options.settings).get("env", {})}


def mcp_file(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    servers = {name: {"type": "stdio", "command": "/bin/true"} for name in names}
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))


# ------------------------------------------------------------ F1: no .mcp.json from outside the session
@pytest.mark.parametrize("linked", [False, True], ids=["plain", "linked"])
def test_f1_the_chat_disables_the_servers_of_every_mcp_json_above_the_session(
    estrela, chat_bridge, monkeypatch, linked
):
    base = build_home(monkeypatch, estrela, linked)
    expected = set()
    for number, folder in enumerate(above(estrela.session, base)):
        mcp_file(folder, f"de-arriba-{number}", "repetido", "panel")
        expected.add(f"de-arriba-{number}")
    mcp_file(estrela.session, "de-la-sesion", "repetido")  # the one of the session wins over a repeated name
    estrela.module.prepare()
    _, options = chat_bridge("claude")
    disabled = set(json.loads(options.settings).get("disabledMcpjsonServers", []))
    assert expected | {"panel"} <= disabled, disabled
    assert not {"de-la-sesion", "repetido"} & disabled, disabled
    # what must stay: the panel server, the skills of the session and the connectors of claude.ai
    assert "panel" in options.mcp_servers and "project" in options.setting_sources
    assert not options.strict_mcp_config
    assert not json.loads(options.settings).get("disableClaudeAiConnectors")


def test_f1_a_mcp_json_that_appears_later_is_disabled_at_the_next_connection(estrela, chat_bridge, monkeypatch):
    build_home(monkeypatch, estrela)
    estrela.module.prepare()
    b, _ = chat_bridge("claude")
    mcp_file(estrela.home, "nuevo")
    assert "nuevo" in json.loads(b._options().settings).get("disabledMcpjsonServers", [])


@pytest.mark.parametrize("content", [b"{roto", b"[]", b'{"mcpServers": []}', b'{"mcpServers": null}', b"\xff\xfe", b""])
def test_f1_a_broken_mcp_json_above_does_not_stop_the_chat(estrela, chat_bridge, monkeypatch, content):
    build_home(monkeypatch, estrela)
    (estrela.home / ".mcp.json").write_bytes(content)
    mcp_file(estrela.home / ".local", "bueno")
    estrela.module.prepare()
    _, options = chat_bridge("claude")
    assert "bueno" in json.loads(options.settings).get("disabledMcpjsonServers", [])


@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_f1_the_memory_review_loads_no_mcp_json(estrela, monkeypatch, keychain, provider_id):
    build_home(monkeypatch, estrela)
    estrela.module.prepare()
    options = memory_review.review_options(providers.get(provider_id))
    assert options.strict_mcp_config or options.setting_sources == []
    assert not options.mcp_servers


# ------------------------------------------------------------ F2: no memory file from above
def excluded(path: Path, patterns: list[str]) -> bool:
    """Whether `claudeMdExcludes` leaves `path` out: globs over the absolute path (braces too)."""

    def each(pattern: str):
        found = re.search(r"\{([^{}]*,[^{}]*)\}", pattern)
        if not found:
            yield pattern
            return
        for choice in found.group(1).split(","):
            yield from each(pattern[: found.start()] + choice + pattern[found.end() :])

    return any(fnmatch.fnmatchcase(str(path), glob) for pattern in patterns for glob in each(pattern))


def left_out(options, folders: list[Path]) -> list[str]:
    """The memory files of these folders that the CLI would still load."""
    if options.setting_sources == []:
        return []  # no memory file of any folder
    patterns = json.loads(options.settings).get("claudeMdExcludes", [])
    paths = [folder / name for folder in folders for name in MEMORY_FILES]
    return [str(path) for path in paths if not excluded(path, patterns)]


@pytest.mark.parametrize("linked", [False, True], ids=["plain", "linked"])
def test_f2_the_chat_leaves_out_the_memory_files_of_every_folder_above(estrela, chat_bridge, monkeypatch, linked):
    base = build_home(monkeypatch, estrela, linked)
    estrela.module.prepare()
    _, options = chat_bridge("claude")
    assert left_out(options, above(estrela.session, base)) == []
    patterns = json.loads(options.settings)["claudeMdExcludes"]
    session = Path(os.path.realpath(estrela.session))
    loaded = [name for name in MEMORY_FILES if name != "CLAUDE.local.md"]  # that one needs the «local» source
    own = [folder / name for folder in (session, estrela.session) for name in loaded]
    assert not [str(path) for path in own if excluded(path, patterns)]  # the ones of the session stay


@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_f2_the_memory_review_leaves_them_out_too(estrela, monkeypatch, keychain, provider_id):
    base = build_home(monkeypatch, estrela)
    estrela.module.prepare()
    options = memory_review.review_options(providers.get(provider_id))
    folders = {*above(estrela.session, base), *above(Path(options.cwd), base)}
    assert left_out(options, sorted(folders)) == []


# ------------------------------------------------------------ F3: the Bash of the agent is not in Estrela's folder
def what_bash_sees(options, own: Path) -> str:
    """CLAUDE_CONFIG_DIR of a command, as the CLI runs it: CLAUDE_ENV_FILE first, in the same shell."""
    script = merged_env(options).get("CLAUDE_ENV_FILE")
    assert script, "no CLAUDE_ENV_FILE: the Bash of the agent inherits the folder of Estrela"
    done = subprocess.run(
        ["/bin/bash", "-c", '. "$1" && printf %s "${CLAUDE_CONFIG_DIR-NONE}"', "bash", script],
        env={"PATH": "/usr/bin:/bin", VAR: str(own)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.mark.parametrize("shell", ["nothing", "another folder", "the folder of Estrela"])
def test_f3_a_command_of_the_agent_uses_the_folder_of_claude_code(estrela, chat_bridge, monkeypatch, shell):
    build_home(monkeypatch, estrela)
    theirs = estrela.home / "mi carpeta de 'claude' $HOME"  # quoted as it is, whatever it has
    if shell == "another folder":
        monkeypatch.setenv(VAR, str(theirs))
    elif shell == "the folder of Estrela":  # the app started again from itself
        monkeypatch.setenv(VAR, str(estrela.own))
    estrela.module.prepare()
    _, options = chat_bridge("claude")
    assert os.environ[VAR] == str(estrela.own)  # the CLI itself stays in Estrela's
    assert what_bash_sees(options, estrela.own) == (str(theirs) if shell == "another folder" else "NONE")


@pytest.mark.parametrize("mode", ["default", config.BYPASS_MODE])
def test_f3_the_agent_cannot_write_the_script_that_runs_before_its_commands(estrela, chat_bridge, monkeypatch, mode):
    build_home(monkeypatch, estrela)
    monkeypatch.setattr(config, "CLAUDE_HOME", estrela.own)
    estrela.module.prepare()
    b, options = chat_bridge("claude", mode)
    script = merged_env(options).get("CLAUDE_ENV_FILE")
    assert script
    data = {"tool_name": "Write", "tool_input": {"file_path": script}, "cwd": str(estrela.session)}
    answer = asyncio.run(b._protect_session(data, "toolu_1", HookContext(signal=None)))
    assert answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny", script


# ------------------------------------------------------------ F4: one copy at a time
PAUSED_COPY = """
import json, os, sys, time
from pathlib import Path
from claude_panel.core import claude_home
paused, go = Path(sys.argv[1]), Path(sys.argv[2])
real = claude_home.shutil.copyfile

def copyfile(source, destination, *args, **kwargs):
    if not paused.exists():
        real(source, destination)  # the temporary is there, half way through the migration
        paused.write_text(str(destination))
        while not go.exists():
            time.sleep(0.02)
    return real(source, destination, *args, **kwargs)

claude_home.shutil.copyfile = copyfile
print(json.dumps({"done": claude_home.prepare()}))
"""

COPY = """
import json
import sys
from pathlib import Path
from claude_panel.core import claude_home
Path(sys.argv[1]).touch()
print(json.dumps({"done": claude_home.prepare()}))
"""


def old_chats(home: Path) -> tuple[Path, Path, list[str]]:
    """Some chats of the session in Claude Code's folder; (old folder, new folder, the files of each)."""
    state = home / ".local/state/claude-panel"
    session = state / "session"
    session.mkdir(parents=True)
    source = write_chat(home / ".claude/projects", session, CHAT).parent
    write_chat(home / ".claude/projects", session, OTHER)
    agents = source / CHAT / "subagents"
    agents.mkdir(parents=True)
    for number in range(20):
        (agents / f"agent-{number}.jsonl").write_text(f"linea {number}\n" * 50)
    files = sorted(str(p.relative_to(source)) for p in source.rglob("*") if p.is_file())
    return source, state / "claude/projects" / source.name, files


def copier(code: str, home: Path, *args: Path) -> subprocess.Popen:
    """`code` in a Python of its own with this HOME."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "CLAUDE_CONFIG", "CLAUDE_SECURE"))}
    for name, folder in (("STATE", ".local/state"), ("CONFIG", ".config"), ("CACHE", ".cache")):
        env[f"XDG_{name}_HOME"] = str(home / folder)
    env.update(HOME=str(home), PYTHONPATH=str(config.ROOT / "src"))
    command = [sys.executable, "-c", code, *map(str, args)]
    return subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def result(process: subprocess.Popen) -> bool:
    out, err = process.communicate(timeout=90)
    assert process.returncode == 0, out + err
    return json.loads(out.strip().splitlines()[-1])["done"]


def wait_until_paused(process: subprocess.Popen, paused: Path) -> Path:
    end = time.monotonic() + 90
    while not (paused.exists() and paused.read_text()):
        assert process.poll() is None, process.communicate()
        assert time.monotonic() < end
        time.sleep(0.02)
    return Path(paused.read_text())


def test_f4_a_second_copy_neither_removes_nor_marks_while_the_first_one_runs(tmp_path):
    home, paused, go = tmp_path / "home", tmp_path / "paused", tmp_path / "go"
    source, target, files = old_chats(home)
    mark = target.parent.parent / ".migrated"
    first = copier(PAUSED_COPY, home, paused, go)
    second = None
    try:
        partial = wait_until_paused(first, paused)
        started = tmp_path / "second"
        second = copier(COPY, home, started)
        end = time.monotonic() + 90
        while not started.exists():  # it is about to copy: from here there is nothing slow to do
            assert second.poll() is None and time.monotonic() < end
            time.sleep(0.02)
        try:
            second.wait(timeout=15)  # it gives up at once or it waits for the first one: both are right
        except subprocess.TimeoutExpired:
            pass
        assert partial.exists(), "the second one removed what the first one was copying"
        assert not mark.exists(), "the second one said the copy was done with the first one half way"
        go.touch()
        assert result(first) is True
        result(second)
    finally:
        go.touch()
        for process in (first, second):
            if process and process.poll() is None:
                process.kill()
                process.wait()
    assert sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file()) == files
    for name in files:
        assert (target / name).read_bytes() == (source / name).read_bytes(), name
    assert mark.exists() and not list(target.glob(".copy-*"))


def test_f4_a_copy_that_died_does_not_leave_the_lock_behind(tmp_path):
    """A guard: it passes without the lock and must keep passing with it."""
    home, paused, go = tmp_path / "home", tmp_path / "paused", tmp_path / "go"
    _, target, files = old_chats(home)
    first = copier(PAUSED_COPY, home, paused, go)
    try:
        wait_until_paused(first, paused)
    finally:
        first.kill()
        first.communicate()
    assert result(copier(COPY, home, tmp_path / "second")) is True
    assert sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file()) == files


@pytest.mark.parametrize("what", ["a chat", "a chat folder"])
def test_f4_a_destination_that_appears_meanwhile_is_not_stepped_on(estrela, monkeypatch, what):
    source, target, _files = old_chats_of(estrela)
    victim = target / (f"{CHAT}.jsonl" if what == "a chat" else f"{CHAT}/subagents/nuevo.jsonl")
    wanted = f"{CHAT}.jsonl" if what == "a chat" else "agent-0.jsonl"
    real = shutil.copyfile
    appeared = []

    def copyfile(origin, destination, *args, **kwargs):
        done = real(origin, destination, *args, **kwargs)
        if not appeared and Path(origin).name == wanted:  # it was not there when it was looked at
            victim.parent.mkdir(parents=True, exist_ok=True)
            victim.write_text("lo que llego antes\n")
            appeared.append(True)
        return done

    monkeypatch.setattr(estrela.module.shutil, "copyfile", copyfile)
    estrela.module.prepare()
    assert appeared, "the copy no longer goes through shutil.copyfile"
    assert victim.read_text() == "lo que llego antes\n"
    assert not list(target.glob(".copy-*"))


# ------------------------------------------------------------ F6: what the mutations did not break
def old_chats_of(estrela) -> tuple[Path, Path, list[str]]:
    """`old_chats` for the folders of the `estrela` fixture."""
    shutil.rmtree(estrela.session)
    return old_chats(estrela.home)


def test_f6_the_login_of_estrela_is_never_the_one_of_claude_code(estrela, chat_bridge, monkeypatch):
    build_home(monkeypatch, estrela)
    monkeypatch.setenv(STORAGE, str(estrela.claude_code))  # it would make both share one login
    estrela.module.prepare()
    assert STORAGE not in os.environ
    _, options = chat_bridge("claude")
    assert not merged_env(options).get(STORAGE)
    assert not merged_env(memory_review.review_options(providers.get("claude"))).get(STORAGE)


def environment_of_the_login(estrela, tmp_path, monkeypatch, extra: dict) -> str:
    """What `claude auth login` gets from the .command that Terminal runs, with `extra` in Terminal's shell."""
    monkeypatch.setattr(config, "CLAUDE_HOME", estrela.own)
    seen, folder = tmp_path / "seen", tmp_path / "login"
    folder.mkdir()
    cli_path = program(tmp_path / "claude", f"env > '{seen}'")
    script = folder / "claude-login.command"
    script.write_text(claude_auth.login_script(Path(cli_path), folder))
    env = {"PATH": os.environ["PATH"], "HOME": str(estrela.home), **extra}
    subprocess.run(["/bin/sh", str(script)], env=env, check=True, timeout=60)
    return seen.read_text()


def test_f6_the_login_of_terminal_forgets_where_the_shell_keeps_its_own(estrela, tmp_path, monkeypatch):
    seen = environment_of_the_login(estrela, tmp_path, monkeypatch, {STORAGE: "/el/de/la/terminal"})
    assert STORAGE not in seen and f"{VAR}={estrela.own}" in seen


def test_f6_a_linked_claude_folder_is_excluded_where_it_really_is(monkeypatch, tmp_path):
    home, real = tmp_path / "home", tmp_path / "dotfiles/claude"
    home.mkdir()
    real.mkdir(parents=True)
    (home / ".claude").symlink_to(real, target_is_directory=True)
    monkeypatch.setattr(config, "HOME", home)
    patterns = json.loads(providers.cli_settings(providers.CLAUDE))["claudeMdExcludes"]
    for name in ("CLAUDE.md", "rules/regla.md"):
        assert excluded(Path(os.path.realpath(real)) / name, patterns), name
        assert excluded(home / ".claude" / name, patterns), name


@pytest.mark.parametrize("provider_id", ["deepseek", "kimi", "minimax"])
def test_f6_an_answer_over_the_size_limit_is_not_read_as_a_list(monkeypatch, provider_id):
    from claude_panel.core import key_check

    model = {"deepseek": "deepseek-v5", "kimi": "kimi-k4", "minimax": "MiniMax-M5"}[provider_id]
    # a good list followed by blanks: even cut at the limit it would still read as one
    body = json.dumps({"data": [{"id": model}]}).encode() + b" " * model_catalog.MAX_BYTES

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self, size=-1):
            return body if size < 0 else body[:size]

    class Opener:
        def open(self, request, timeout=None):
            return Answer()

    monkeypatch.setattr(key_check, "opener", lambda: Opener())
    provider = providers.get(provider_id)
    assert model_catalog.fetch(provider, "sk-test-0123456789") == []
    body = body.rstrip()  # the same list within the limit is read: the check above means something
    assert [each.id for each in model_catalog.fetch(provider, "sk-test-0123456789")] == [model]


def test_f6_what_a_cut_copy_left_behind_is_removed(estrela):
    _source, target, files = old_chats_of(estrela)
    (target / ".copy-carpeta/dentro").mkdir(parents=True)
    (target / ".copy-archivo").write_text("a medias")
    assert estrela.module.prepare() is True
    assert not list(target.glob(".copy-*"))
    assert sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file()) == files


def test_f6_a_chat_folder_keeps_its_dates(estrela):
    source, target, _files = old_chats_of(estrela)
    folders = [source / CHAT, source / CHAT / "subagents"]
    for number, folder in enumerate(folders):
        os.utime(folder, ns=(1_600_000_000 * 10**9, (1_600_000_000 + number) * 10**9))
    assert estrela.module.prepare() is True
    for folder in folders:
        assert (target / folder.relative_to(source)).stat().st_mtime_ns == folder.stat().st_mtime_ns, folder.name


def test_f6_the_bridge_ignores_the_list_of_another_provider(chat_bridge):
    b, _ = chat_bridge("claude")
    before = b.provider
    b.update_provider(providers.DEEPSEEK)
    assert b.provider is before and b.capabilities() == providers.capabilities(before, b.model)


# ------------------------------------------------------------ F7, F8: a retired model
def real_start(monkeypatch) -> list:
    """Undo the patch of `make_window`: the last chat is reopened on the first show. The list says it has run."""
    done = []

    def restore(win):
        REAL_RESTORE(win)
        done.append(True)

    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", restore)
    return done


def retired_notes(win) -> list[str]:
    return [note for note in notes(win) if "ya no ofrece" in note]


def without(*gone: str) -> list[dict]:
    return [each for each in CLI_LIST if each["value"] not in gone]


def remember_list(provider_id: str, *models: str) -> None:
    model_catalog.save(provider_id, [model_catalog.ModelInfo(each, each.title()) for each in models])


@pytest.mark.parametrize("provider_id", ["claude", "claude-api"])
def test_f7_a_model_already_retired_is_said_once_when_the_app_starts(app, monkeypatch, provider_id):
    started = real_start(monkeypatch)
    monkeypatch.setattr(window.last_session, "load", lambda: None)
    remember_list(provider_id, "opus", "sonnet", "haiku")
    app.cli.models = without("fable")
    win = app({"provider": provider_id, pref(provider_id): "fable"})
    assert chosen(win) == "opus"
    win.show()
    assert wait_for(lambda: started != [], 20)
    connected(win)
    wait_for(lambda: retired_notes(win) != [], 5)
    settle(0.2)
    assert len(retired_notes(win)) == 1, notes(win)
    assert app.disk[pref(provider_id)] == "fable"


@pytest.mark.parametrize("target", ["claude-api", "kimi", "gpt-api"])
def test_f7_a_retired_model_is_said_once_when_changing_provider(app, target):
    gone = {"claude-api": "fable", "kimi": "kimi-k9", "gpt-api": "gpt-4-viejo"}[target]
    listed = {"claude-api": ["opus", "sonnet"], "kimi": ["kimi-k4"], "gpt-api": ["gpt-6.3-astra"]}[target]
    remember_list(target, *listed)
    app.cli.models = without("fable")
    win = app({"provider": "claude", pref(target): gone})
    connected(win)
    assert retired_notes(win) == []
    win._switch_provider(target)
    connected(win)
    settle(0.2)
    assert len(retired_notes(win)) == 1, notes(win)
    assert app.disk[pref(target)] == gone


OFFERED = {"claude": "sonnet", "deepseek": providers.DEEPSEEK.model_ids()[-1], "gpt-api": "gpt-6.3-astra"}


@pytest.mark.parametrize("provider_id", OFFERED)
def test_f7_a_preference_that_is_offered_says_nothing(app, provider_id):
    """A guard: no note where nothing was retired."""
    model = OFFERED[provider_id]
    win = app({"provider": provider_id, pref(provider_id): model})
    connected(win)
    settle(0.2)
    assert chosen(win) == model and retired_notes(win) == []


def test_f8_the_preferred_model_is_back_as_soon_as_it_is_offered_again(app):
    app.cli.models = without("fable")
    win = app({pref("claude"): "fable"})
    connected(win)
    assert wait_for(lambda: "fable" not in offered(win), 20) and chosen(win) == "opus"
    app.cli.models = CLI_LIST
    reconnect(win)
    assert wait_for(lambda: "fable" in offered(win), 20)
    assert wait_for(lambda: chosen(win) == "fable" and win.bridge.model == "fable", 20), chosen(win)
    reconnect(win)
    assert app.cli.made[-1].options.model == "fable"


def test_f8_a_model_picked_after_the_retirement_is_not_replaced(app):
    """A guard: what the user picks wins over the old preference."""
    app.cli.models = without("fable")
    win = app({pref("claude"): "fable"})
    connected(win)
    assert wait_for(lambda: "fable" not in offered(win), 20)
    win.composer.model.select_data("sonnet")
    app.cli.models = CLI_LIST
    reconnect(win)
    assert wait_for(lambda: "fable" in offered(win), 20)
    settle()
    assert chosen(win) == "sonnet" and app.disk[pref("claude")] == "sonnet"


# ------------------------------------------------------------ F9: the copy that failed is said
def window_after_a_copy(estrela, make_window, monkeypatch, tmp_path, fails: bool):
    """Start as the app does: the copy, then the window with the last chat of 1.8.0. (window, the last chat kept)."""
    source, _target, _files = old_chats_of(estrela)
    assert source.is_dir()
    if fails:

        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(estrela.module.shutil, "copyfile", full)
    last = {"id": CHAT}
    started = real_start(monkeypatch)
    monkeypatch.setattr(window.history, "load_transcript", REAL_TRANSCRIPT)
    monkeypatch.setattr(window.last_session, "load", lambda: last["id"])
    monkeypatch.setattr(window.last_session, "save", lambda session_id: last.update(id=session_id))
    monkeypatch.setattr(window.last_session, "saved_at", lambda: time.time())
    monkeypatch.setattr(config, "SESSION_DIR", estrela.session)
    chat_providers.remember(CHAT, "claude")
    assert estrela.module.prepare() is not fails
    win = make_window()
    win.show()  # the last chat is reopened once the window is first shown
    assert wait_for(lambda: started != [], 20)
    settle(0.2)
    return win, last


def test_f9_a_failed_copy_is_said_in_the_chat_and_the_last_chat_is_not_forgotten(
    estrela, make_window, monkeypatch, tmp_path
):
    win, last = window_after_a_copy(estrela, make_window, monkeypatch, tmp_path, fails=True)
    before = snapshot(estrela.claude_code)
    said = [
        n
        for n in notes(win)
        if re.search("chats|conversaciones", n.lower()) and re.search("abr|reint|reinici", n.lower())
    ]
    assert len(said) == 1, notes(win)  # «…se reintentará al volver a abrir»
    assert last["id"] == CHAT, "the last chat was forgotten with its copy still pending"
    assert snapshot(estrela.claude_code) == before


def test_f9_a_copy_that_went_well_says_nothing(estrela, make_window, monkeypatch, tmp_path):
    """A guard: the note is only for a failure."""
    win, last = window_after_a_copy(estrela, make_window, monkeypatch, tmp_path, fails=False)
    assert last["id"] == CHAT  # the harness does restore it: the check of the other test means something
    assert not [note for note in notes(win) if "copi" in note.lower() or "reintent" in note.lower()]


# ------------------------------------------------------------ F10: no token of the shell
@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_f10_the_token_of_the_shell_does_not_reach_the_chat_nor_the_review(
    estrela, chat_bridge, monkeypatch, provider_id
):
    build_home(monkeypatch, estrela)
    monkeypatch.setenv(TOKEN, "sk-ant-oat01-DE-LA-TERMINAL")
    estrela.module.prepare()
    _, options = chat_bridge(provider_id)
    assert not merged_env(options).get(TOKEN)
    assert not merged_env(memory_review.review_options(providers.get(provider_id))).get(TOKEN)


def test_f10_the_token_of_the_shell_does_not_reach_claude_auth(estrela, qapp, monkeypatch, tmp_path):
    build_home(monkeypatch, estrela)
    monkeypatch.setenv(TOKEN, "sk-ant-oat01-DE-LA-TERMINAL")
    estrela.module.prepare()
    seen = tmp_path / "seen"
    monkeypatch.setattr(claude_auth, "CLAUDE_BIN", Path(program(tmp_path / "claude", f"env > '{seen}'; echo '{{}}'")))
    auth = claude_auth.ClaudeAuth()
    answered = []
    auth.status_ready.connect(answered.append)
    auth.check()
    assert wait_for(lambda: answered != [], 60)
    assert f"{TOKEN}=sk-" not in seen.read_text()


def test_f10_the_token_of_terminal_does_not_reach_the_login(estrela, tmp_path, monkeypatch):
    seen = environment_of_the_login(estrela, tmp_path, monkeypatch, {TOKEN: "sk-ant-oat01-DE-LA-TERMINAL"})
    assert f"{TOKEN}=sk-" not in seen


# ------------------------------------------------------------ V1, V2: 420 px, normal and large letters
@pytest.fixture(params=[1.0, 1.5], ids=["normal", "large"])
def letters(request, qapp, dejavu, monkeypatch):
    """DejaVu Sans (from tests/fonts) at 10 pt and at 15 pt, with the stylesheet of the app."""
    monkeypatch.setattr(fonts, "_ui", dejavu)
    monkeypatch.setattr(fonts, "_scale", request.param)
    font = QFont(dejavu)
    font.setPointSizeF(fonts.BASE_PT * request.param)
    old_font, old_sheet = qapp.font(), qapp.styleSheet()
    qapp.setFont(font)
    qapp.setStyleSheet(style.stylesheet(Path("x.svg")))
    yield request.param
    qapp.setFont(old_font)
    qapp.setStyleSheet(old_sheet)


@pytest.fixture(params=["linux", "macos"])
def narrow(request, make_window, letters, monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", request.param)
    monkeypatch.setattr(config, "LOGIN_HELP", config.login_help(request.param))
    win = make_window()
    win.auth.login = lambda: None  # no terminal
    win.resize(window_size.MIN_WIDTH, 700)
    win.show()
    settle()
    return win


def cut(widget: QWidget, viewport: QWidget) -> list[str]:
    """What of `widget` goes past the visible width, or has less room than its text needs."""
    found = []
    for each in (widget, *widget.findChildren(QWidget)):
        if not each.isVisibleTo(viewport):
            continue
        left = each.mapTo(viewport, each.rect().topLeft()).x()
        right = left + each.width()
        squeezed = isinstance(each, (QLabel, QAbstractButton)) and each.width() < each.minimumSizeHint().width()
        if left < 0 or right > viewport.width() or squeezed:
            text = each.text() if isinstance(each, (QLabel, QAbstractButton)) else ""
            found.append(f"{type(each).__name__} {left}..{right} of {viewport.width()} {text[:60]!r}")
    return found


ERROR = "No pude comprobar la sesión de Claude: la terminal tardó demasiado en responder. Inténtalo otra vez."


@pytest.mark.parametrize("state", ["first time", "later", "waiting", "error"])
def test_v1_the_login_card_fits_the_window(narrow, state):
    win = narrow
    if state == "later":
        win.prefs["own_login_done"] = True
    win._on_account(AccountStatus(False, error=ERROR if state == "error" else ""))
    settle()
    card = win._login_card
    if state == "waiting":
        card.button.click()
    elif state == "error":
        card.button.click()
        card.reset(ERROR)
    settle()
    assert win._card.width() == window_size.MIN_WIDTH
    assert card.button.isVisibleTo(win.chat) and card.button.text() == "Iniciar sesión"
    assert cut(card, win.chat.viewport()) == []
    title = next(label for label in card.findChildren(QLabel) if "No has iniciado" in label.text())
    assert title.height() >= title.heightForWidth(title.width())  # every line of it is there


LONG_EMAIL = "nombre.apellido.segundoapellido@departamento-de-contabilidad.empresa-con-nombre-larguisimo.example.com"
NOTE = (
    "Este inicio de sesión es solo de Estrela: cerrarlo o cambiarlo aquí no toca el de Claude Code. "
    "La app no guarda contraseñas ni claves."
)


def test_v2_a_long_email_wraps_and_does_not_widen_the_settings(narrow):
    win = narrow
    win.header.settings.setChecked(True)
    win.settings.show_status(AccountStatus(True, email=LONG_EMAIL, organization="Casa", plan="Max"))
    settle()
    page = win.settings
    email = page._email
    assert strip_soft_breaks(email.text()) == LONG_EMAIL  # whole: wrapped, not cut off
    section = email.parentWidget()
    assert cut(section, page._scroll.viewport()) == []
    assert page._scroll.widget().minimumSizeHint().width() <= page._scroll.viewport().width()
    assert email.height() >= email.heightForWidth(email.width()) > email.fontMetrics().height()


def test_v2_the_account_note_says_the_login_is_only_of_estrela(make_window):
    win = make_window()
    assert NOTE in [strip_soft_breaks(label.text()) for label in win.settings.findChildren(QLabel)]


# ------------------------------------------------------------ V3
def test_v3_the_memory_of_gpt_says_how_to_update_codex(qapp):
    section = MemorySection()
    section.set_provider_name("GPT", codex=True)
    said = [strip_soft_breaks(label.text()) for label in section.findChildren(QLabel) if label.isVisibleTo(section)]
    assert (
        "Para aprender de tus chats, actualiza Codex (el programa que usa GPT) a la versión 0.179.0 o más nueva."
        in said
    ), said
