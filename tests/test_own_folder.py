"""Estrela separada de Claude Code (parte 2): carpeta y login propios (C1 a C6). La copia de los chats que ya había está
en tests/test_chat_migration.py.

Contrato: `config.CLAUDE_HOME` (STATE_DIR/claude, 0700); `core/claude_home.py:prepare() -> bool` pone
CLAUDE_CONFIG_DIR en el proceso, crea la carpeta y copia los chats; `app.main` lo llama antes de crear la ventana;
importar no hace nada. Todo es falso: HOME y carpetas temporales, CLI, Konsole y llavero falsos.
"""

import asyncio
import dataclasses
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from claude_agent_sdk import ClaudeSDKClient, PermissionResultDeny
from PySide6.QtWidgets import QLabel

from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import history, memory_review, providers
from claude_panel.core.account import AccountStatus
from claude_panel.core.usage import Gauge
from claude_panel.system import claude_auth
from codex_harness import Fake
from codex_harness import stop_bridge as stop_codex
from conftest import program, stop_bridge, wait_for
from test_chat_migration import CHAT, OTHER, snapshot, write_chat
from test_codex_permissions import change, chat_in, edit_steps, run
from test_memory_window import make_window  # noqa: F401 - the fixture

VAR = "CLAUDE_CONFIG_DIR"
CLAUDE_ENGINE = ["claude", "claude-api", "deepseek", "kimi", "glm", "minimax"]
WITHOUT_LOGIN = ["claude-api", "deepseek", "kimi", "glm", "minimax", "gpt", "gpt-api"]
MODES = [value for _label, value, _help in config.PERMISSION_MODES]
EXPLANATION = "guarda sus chats aparte de Claude Code"
OWN_LOGIN = "tu sesión de Claude Code no cambia"


def claude_home():
    """Imported in each test: while the module does not exist, they fail one by one."""
    return importlib.import_module("claude_panel.core.claude_home")


@pytest.fixture
def estrela(monkeypatch, tmp_path):
    """The folders of this test as the app computes them, in a HOME with a fake Claude Code. Nothing prepared yet."""
    module = claude_home()
    home = tmp_path / "home"
    state = home / ".local/state/claude-panel"
    paths = SimpleNamespace(
        home=home, session=state / "session", own=state / "claude", claude_code=home / ".claude", module=module
    )
    paths.session.mkdir(parents=True)
    values = {"HOME": home, "STATE_DIR": state, "SESSION_DIR": paths.session, "CLAUDE_HOME": paths.own}
    for name, value in values.items():
        monkeypatch.setattr(config, name, value)
        if hasattr(module, name):  # `from config import …` in the module
            monkeypatch.setattr(module, name, value)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(VAR, "")
    monkeypatch.delenv(VAR)  # no folder from the shell; restored after the test, whatever prepare() does
    return paths


# ------------------------------------------------------------ in a process of its own
def fresh_process(code: str, home: Path, shell_dir: str | None = None) -> dict:
    """Run `code` in a new Python with this HOME; it prints one JSON line."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "CLAUDE_CONFIG", "CLAUDE_SECURE"))}
    for name, folder in (("STATE", ".local/state"), ("CONFIG", ".config"), ("CACHE", ".cache")):
        env[f"XDG_{name}_HOME"] = str(home / folder)
    runtime = home / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    runtime.chmod(0o700)
    env.update(HOME=str(home), XDG_RUNTIME_DIR=str(runtime), QT_QPA_PLATFORM="offscreen")
    env["PYTHONPATH"] = str(config.ROOT / "src")
    if shell_dir is not None:
        env[VAR] = shell_dir
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=90)
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


PREPARE = """
import json, os
from claude_panel.core import claude_home
done = claude_home.prepare()
from claude_agent_sdk import list_sessions
from claude_panel import config
print(json.dumps({"done": done, "dir": os.environ.get("CLAUDE_CONFIG_DIR"), "own": str(config.CLAUDE_HOME),
                  "chats": sorted(s.session_id for s in list_sessions(directory=str(config.SESSION_DIR)))}))
"""

# The window is a probe that says what the process had when it was created. Nothing talks to an app that is open.
MAIN = """
import json, os, sys, types
from claude_panel.system import single_instance
single_instance.send_toggle = single_instance.is_running = lambda *args: False
single_instance.InstanceServer = lambda *args: None
from claude_panel import config

class Probe:
    def __init__(self, *args, **kwargs):
        print(json.dumps({"dir": os.environ.get("CLAUDE_CONFIG_DIR"), "own": str(config.CLAUDE_HOME),
                          "exists": config.CLAUDE_HOME.is_dir()}), flush=True)
        os._exit(0)

sys.modules["claude_panel.ui.window"] = types.ModuleType("claude_panel.ui.window")
sys.modules["claude_panel.ui.window"].MainWindow = Probe
config.APP_BUNDLE = None
from claude_panel import app
sys.argv = ["estrela"]
app.main()
"""

IMPORT = """
import json, os
before = os.environ.get("CLAUDE_CONFIG_DIR")
import claude_panel
from claude_panel import app, config
from claude_panel.core import claude_home, history, providers
print(json.dumps({"before": before, "after": os.environ.get("CLAUDE_CONFIG_DIR"), "own": str(config.CLAUDE_HOME),
                  "state": str(config.STATE_DIR), "exists": config.CLAUDE_HOME.exists()}))
"""


def session_of(home: Path) -> Path:
    session = home / ".local/state/claude-panel/session"
    session.mkdir(parents=True, exist_ok=True)
    return session


@pytest.mark.parametrize("shell_dir", [None, "/en/el/shell"], ids=["sin-variable", "con-variable"])
def test_importing_claude_panel_changes_nothing(tmp_path, shell_dir):
    said = fresh_process(IMPORT, tmp_path / "home", shell_dir)
    assert said["before"] == said["after"] == shell_dir
    assert said["own"] == str(Path(said["state"]) / "claude") and not said["exists"]


@pytest.mark.parametrize("shell_dir", [None, "/en/el/shell"], ids=["sin-variable", "pisa-la-del-shell"])
def test_the_app_has_its_folder_before_the_window_is_created(tmp_path, shell_dir):
    said = fresh_process(MAIN, tmp_path / "home", shell_dir)
    assert said["dir"] == said["own"] and said["exists"]


@pytest.mark.parametrize("already", [False, True], ids=["nueva", "ya-estaba-abierta-a-todos"])
def test_the_folder_is_private(tmp_path, already):
    home = tmp_path / "home"
    own = session_of(home).parent / "claude"
    if already:
        own.mkdir()
        own.chmod(0o755)
    fresh_process("import os\nos.umask(0o022)\n" + PREPARE, home)
    assert own.stat().st_mode & 0o777 == 0o700


def test_the_first_start_copies_the_chats_and_leaves_claude_code_as_it_was(tmp_path):
    home = tmp_path / "home"
    write_chat(home / ".claude/projects", session_of(home), CHAT)
    before = snapshot(home / ".claude")
    said = fresh_process(PREPARE, home)
    assert isinstance(said["done"], bool)
    assert said["dir"] == said["own"] and said["chats"] == [CHAT]
    assert snapshot(home / ".claude") == before and not (home / ".claude.json").exists()


def test_with_a_folder_from_the_shell_the_chats_are_copied_from_it(tmp_path):
    """1.8.0 kept them wherever the CLAUDE_CONFIG_DIR of the shell pointed."""
    home, shell = tmp_path / "home", tmp_path / "claude del shell"
    write_chat(shell / "projects", session_of(home), CHAT)
    write_chat(home / ".claude/projects", session_of(home), OTHER)
    before = snapshot(shell), snapshot(home / ".claude")
    said = fresh_process(PREPARE, home, str(shell))
    assert said["dir"] == said["own"] and said["chats"] == [CHAT]
    assert (snapshot(shell), snapshot(home / ".claude")) == before


@pytest.mark.parametrize("inherited", ["vacia", "la-propia"])
def test_an_empty_variable_or_the_own_folder_inherited_means_claude_code(tmp_path, inherited):
    """The app started again from its own Bash, or by its own updater, inherits its folder: the chats are not there."""
    home = tmp_path / "home"
    write_chat(home / ".claude/projects", session_of(home), CHAT)
    shell = "" if inherited == "vacia" else str(home / ".local/state/claude-panel/claude")
    assert fresh_process(PREPARE, home, shell)["chats"] == [CHAT]


def test_without_any_claude_code_there_is_nothing_to_copy_and_nothing_is_created_there(tmp_path):
    home = tmp_path / "home"
    said = fresh_process(PREPARE, home)
    assert said["chats"] == [] and said["dir"] == said["own"]
    assert not (home / ".claude").exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads anyway")
def test_a_copy_that_fails_does_not_stop_the_app_and_is_retried(tmp_path):
    home = tmp_path / "home"
    chat = write_chat(home / ".claude/projects", session_of(home), CHAT)
    chat.chmod(0)
    try:
        said = fresh_process(PREPARE, home)
    finally:
        chat.chmod(0o600)
    assert said["dir"] == said["own"] and said["chats"] == []
    assert list(Path(said["own"]).rglob(".migrated")) == []
    assert fresh_process(PREPARE, home)["chats"] == [CHAT]


# ------------------------------------------------------------ C1: the chats of each one
def test_history_and_transcripts_come_from_the_own_folder_only(estrela):
    write_chat(estrela.claude_code / "projects", estrela.session, CHAT, "chat que ya había")
    estrela.module.prepare()
    mine, theirs = "44444444-4444-4444-8444-444444444444", OTHER
    write_chat(estrela.own / "projects", estrela.session, mine, "chat nuevo de Estrela")
    write_chat(estrela.claude_code / "projects", estrela.session, theirs, "chat de Claude Code")
    assert {entry.session_id for entry in history.list_entries(estrela.session)} == {CHAT, mine}
    assert history.load_transcript(mine, estrela.session)[0].text == "chat nuevo de Estrela"
    assert history.load_transcript(theirs, estrela.session) == []


# ------------------------------------------------------------ C3: one login each
@pytest.fixture
def recorder(tmp_path, monkeypatch, qapp):
    """A fake `claude` that writes down its folder and what it was asked."""
    log = tmp_path / "claude.log"
    fake = program(tmp_path / "claude", f'echo "$CLAUDE_CONFIG_DIR|$*" >> "{log}"\necho \'{{"loggedIn": false}}\'')
    monkeypatch.setattr(claude_auth, "CLAUDE_BIN", Path(fake))
    return log


@pytest.mark.parametrize("action", ["check", "logout", "version"])
def test_claude_auth_uses_the_own_folder(estrela, recorder, action):
    estrela.module.prepare()
    auth = claude_auth.ClaudeAuth()
    answered = []
    auth.status_ready.connect(answered.append)
    auth.logout_finished.connect(lambda: answered.append(True))
    if action == "version":
        auth.version(answered.append)
    else:
        getattr(auth, action)()
    assert wait_for(lambda: answered)
    assert recorder.read_text().split("|")[0] == str(estrela.own)


def test_the_login_of_linux_uses_the_own_folder(estrela, tmp_path, monkeypatch, qapp):
    log = tmp_path / "konsole.log"
    (tmp_path / "bin").mkdir()
    program(tmp_path / "bin/konsole", f'echo "$CLAUDE_CONFIG_DIR|$*" > "{log}"')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(config, "PLATFORM", "linux")
    estrela.module.prepare()
    auth = claude_auth.ClaudeAuth()
    finished = []
    auth.login_finished.connect(lambda: finished.append(True))
    auth.login()
    assert wait_for(lambda: finished)
    assert log.read_text().split("|")[0] == str(estrela.own) and "auth login" in log.read_text()


def test_the_login_of_macos_exports_the_own_folder_to_terminal(estrela, tmp_path):
    """Terminal does not inherit the environment of the app, and the shell of the user may export another folder."""
    estrela.module.prepare()
    folder = tmp_path / "con espacios y 'comillas'"
    folder.mkdir()
    log = tmp_path / "terminal.log"
    fake = program(tmp_path / "claude", f'echo "$CLAUDE_CONFIG_DIR|$*" > "{log}"')
    script = folder / "claude-login.command"
    script.write_text(claude_auth.login_script(Path(fake), folder))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(estrela.home), VAR: "/la/de/la/terminal"}
    subprocess.run(["/bin/sh", str(script)], env=env, check=True, timeout=30)
    assert log.read_text().strip() == f"{estrela.own}|auth login"
    assert (folder / "done").exists()


@pytest.mark.parametrize("platform", ["macos", "linux"])
def test_the_login_help_no_longer_promises_the_account_of_claude_code(platform):
    assert "cuenta de Claude Code de esta" not in config.login_help(platform)


# ------------------------------------------------------------ C2 and C6: the CLI of the chat and of the review
class FakeClient:
    made: list = []

    def __init__(self, options):
        self.options = options
        FakeClient.made.append(self)

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def get_context_usage(self):
        raise RuntimeError("no gauge in the tests")


@pytest.fixture
def chat_bridge(monkeypatch, tmp_path, keychain):
    """A bridge of the Claude engine whose CLI is never started: (bridge, the options it would start it with)."""
    FakeClient.made = []
    monkeypatch.setattr(bridge_mod, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(bridge_mod, "USER_SKILLS_DIR", tmp_path / "user-skills")
    built = []

    def build(provider="claude", mode="default"):
        if providers.get(provider).uses_key:
            keychain.put(provider, "sk-test-0123456789")
        b = bridge_mod.ClaudeBridge("opus", "medium", mode, session_id=None, provider=provider)
        built.append(b)
        b._connection.result(5)
        return b, FakeClient.made[-1].options

    yield build
    for b in built:
        stop_bridge(b)


def assert_folder_of(options, own: Path):
    """The environment the CLI ends up with (the SDK adds `options.env` to the one of the process)."""
    assert {**os.environ, **options.env}[VAR] == str(own)
    assert json.loads(options.settings)["env"].get(VAR, str(own)) == str(own)


@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_the_chat_and_the_memory_review_run_in_the_own_folder(estrela, chat_bridge, monkeypatch, tmp_path, provider_id):
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", estrela.session)
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    estrela.module.prepare()
    _, options = chat_bridge(provider_id)
    assert_folder_of(options, estrela.own)
    assert_folder_of(memory_review.review_options(providers.get(provider_id)), estrela.own)


def claude_md_of_the_user(home: Path) -> list[str]:
    return [f"{home / '.claude'}/**", str(home / "CLAUDE.md"), str(home / "CLAUDE.local.md")]


@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_the_claude_md_of_the_user_is_excluded_and_the_chats_are_kept(monkeypatch, login_home, provider_id):
    monkeypatch.setattr(config, "HOME", login_home)
    settings = json.loads(providers.cli_settings(providers.get(provider_id)))
    assert set(claude_md_of_the_user(login_home)) <= set(settings.get("claudeMdExcludes", []))
    session = str(login_home / ".local/state/claude-panel/session")
    assert not [p for p in settings["claudeMdExcludes"] if p.startswith(session)]
    assert settings.get("cleanupPeriodDays") == 3650  # by default the CLI deletes chats older than 30 days


# ------------------------------------------------------------ the home folder: its files, not its configuration
NOWHERE = "http://127.0.0.1:9"  # nothing leaves this machine


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    """A HOME with a fake Claude Code (skill, command, agent, CLAUDE.md, rule) and a Steam library on another disk."""
    home, disk = tmp_path / "home", tmp_path / "disco" / "SteamLibrary"
    session = session_of(home)
    monkeypatch.setattr(config, "HOME", home)
    monkeypatch.setattr(bridge_mod, "HOME", home)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", session)
    monkeypatch.setenv("HOME", str(home))
    files = {
        home / ".claude/skills/skill-ajena/SKILL.md": "---\nname: skill-ajena\ndescription: falsa\n---\nhola\n",
        home / ".claude/commands/orden-ajena.md": "hola\n",
        home / ".claude/agents/agente.md": "---\nname: agente-ajeno\ndescription: falso\n---\nhola\n",
        home / ".claude/CLAUDE.md": "# falso\n",
        home / ".claude/rules/regla.md": "# falsa\n",
        home / "CLAUDE.md": "# falso\n",
        home / "CLAUDE.local.md": "# falso\n",
        session / "CLAUDE.md": "# el de la sesión\n",
        disk / ".claude/skills/skill-de-disco/SKILL.md": "---\nname: skill-de-disco\ndescription: falsa\n---\nhola\n",
        tmp_path
        / "user-skills/propia-de-prueba/SKILL.md": "---\nname: propia-de-prueba\ndescription: mía\n---\nhola\n",
    }
    vdf = f'"libraryfolders"\n{{\n  "1"\n  {{\n    "path"    "{disk}"\n  }}\n}}\n'
    for steam in (".local/share/Steam", "Library/Application Support/Steam"):
        files[home / steam / "steamapps/libraryfolders.vdf"] = vdf
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return SimpleNamespace(home=home, disk=disk, session=session, own=session.parent / "claude")


@pytest.mark.parametrize("provider_id", CLAUDE_ENGINE)
def test_the_home_is_an_added_directory_of_the_settings_and_not_of_the_command_line(
    fake_home, chat_bridge, provider_id
):
    """`add_dirs` also loads the `.claude/` of each folder; `permissions.additionalDirectories` only gives access."""
    _, options = chat_bridge(provider_id)
    assert list(options.add_dirs) == []
    added = json.loads(options.settings).get("permissions", {}).get("additionalDirectories", [])
    assert sorted(added) == sorted([str(fake_home.home), str(fake_home.disk)])


@pytest.fixture
def real_options(fake_home, chat_bridge, monkeypatch, real_cli):
    """The options the bridge starts the CLI with, for the installed CLI and a server of the test."""
    for name in list(os.environ):  # nothing of a Claude Code this test may run from
        if name.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE")):
            monkeypatch.delenv(name)
    _, options = chat_bridge("claude")

    def build(base_url=NOWHERE):
        settings = json.loads(options.settings)
        settings["env"]["ANTHROPIC_BASE_URL"] = base_url
        env = {**options.env, "HOME": str(fake_home.home), VAR: str(fake_home.own), "ANTHROPIC_BASE_URL": base_url}
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        return dataclasses.replace(
            options, cli_path=real_cli, cwd=str(fake_home.session), env=env, settings=json.dumps(settings)
        )

    return build


def with_settings(options, change) -> object:
    settings = json.loads(options.settings)
    change(settings)
    return dataclasses.replace(options, settings=json.dumps(settings))


def what_the_cli_loaded(options) -> SimpleNamespace:
    """Only control requests: no message."""

    async def ask():
        async with ClaudeSDKClient(options) as client:
            info = await client.get_server_info()
            return info, await asyncio.wait_for(client.get_context_usage(), 60)

    info, usage = asyncio.run(ask())
    return SimpleNamespace(
        commands={command["name"] for command in info["commands"]},
        skills={skill["name"] for skill in (usage.get("skills") or {}).get("skillFrontmatter", [])},
        agents=json.dumps([info.get("agents"), usage.get("agents")]),
        memory={os.path.realpath(f["path"]) for f in usage["memoryFiles"]},
    )


@pytest.mark.slow
def test_the_real_cli_loads_the_skills_of_estrela_and_nothing_of_claude_code(real_options, fake_home):
    home, session = fake_home.home, fake_home.session
    before = snapshot(home / ".claude")
    linked = {path.name for path in (session / ".claude/skills").iterdir() if path.is_symlink()}
    built_in = linked - {"propia-de-prueba"}
    options = real_options()
    loaded = what_the_cli_loaded(options)

    assert "propia-de-prueba" in loaded.commands and built_in & loaded.commands
    assert "propia-de-prueba" in loaded.skills and loaded.skills <= linked, loaded.skills
    assert not {"skill-ajena", "orden-ajena", "skill-de-disco"} & (loaded.commands | loaded.skills), loaded.commands
    assert "agente-ajeno" not in loaded.agents, loaded.agents
    theirs = [home / ".claude/CLAUDE.md", home / ".claude/rules/regla.md", home / "CLAUDE.md", home / "CLAUDE.local.md"]
    assert os.path.realpath(session / "CLAUDE.md") in loaded.memory, loaded.memory
    assert not loaded.memory & {os.path.realpath(path) for path in theirs}, loaded.memory
    assert snapshot(home / ".claude") == before
    # the checks mean something: with the home added on the command line and no exclusion, this CLI loads them
    control = with_settings(options, lambda settings: settings.pop("claudeMdExcludes"))
    control = what_the_cli_loaded(dataclasses.replace(control, add_dirs=[str(home)]))
    assert {"skill-ajena", "orden-ajena"} <= control.commands and "agente-ajeno" in control.agents
    assert os.path.realpath(home / "CLAUDE.md") in control.memory, control.memory


class FakeAnthropic:
    """An Anthropic API on localhost: it asks for these tools one by one and keeps what each one answered."""

    def __init__(self):
        self.steps: list[tuple[str, dict]] = []
        self.results: dict[str, tuple[bool, str]] = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                fake.answer(self, body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, handler, body):
        blocks = [b for m in body.get("messages", []) if isinstance(m.get("content"), list) for b in m["content"]]
        results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
        for result in results:
            self.results[result["tool_use_id"]] = (bool(result.get("is_error")), json.dumps(result.get("content")))
        step = len(results)
        asks = bool(body.get("tools")) and step < len(self.steps)
        usage = {"input_tokens": 1, "output_tokens": 1}
        message = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus", "content": []}
        message |= {"stop_reason": None, "stop_sequence": None, "usage": usage}
        if asks:
            name, tool_input = self.steps[step]
            block = {"type": "tool_use", "id": f"toolu_{step}", "name": name, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(tool_input)}
        else:
            block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "listo"}
        stop = {"stop_reason": "tool_use" if asks else "end_turn", "stop_sequence": None}
        events = [
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": stop, "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ]
        if handler.path.split("?")[0] != "/v1/messages":
            kind, payload = "application/json", json.dumps({"input_tokens": 1})
        elif not body.get("stream"):
            text = {"type": "text", "text": "listo"}
            kind, payload = "application/json", json.dumps(message | {"content": [text], "stop_reason": "end_turn"})
        else:
            kind = "text/event-stream"
            payload = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        handler.send_response(200)
        handler.send_header("content-type", kind)
        handler.end_headers()
        handler.wfile.write(payload.encode())

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def api():
    fake = FakeAnthropic()
    yield fake
    fake.close()


def tools_used(api, options, targets: dict) -> dict:
    """One turn that reads and writes each target: what went to `can_use_tool` (denied there) and what happened."""
    api.steps, api.results, asked, seen = [], {}, [], {}
    for tool, path in targets.values():
        content = {"content": "escrito"} if tool == "Write" else {}
        api.steps.append((tool, {"file_path": str(path), **content}))

    async def can_use_tool(tool, tool_input, context):
        asked.append((tool, tool_input.get("file_path")))
        return PermissionResultDeny(message="no")

    async def turn():
        async with ClaudeSDKClient(dataclasses.replace(options, can_use_tool=can_use_tool)) as client:
            await client.query("usa las herramientas")
            async for _ in client.receive_response():
                pass

    asyncio.run(asyncio.wait_for(turn(), 90))
    for number, (name, (tool, path)) in enumerate(targets.items()):
        failed, _text = api.results[f"toolu_{number}"]
        seen[name] = {"asked": (tool, str(path)) in asked, "failed": failed}
        if tool == "Write":
            seen[name]["written"] = path.exists()
            path.unlink(missing_ok=True)
    return seen


@pytest.mark.slow
@pytest.mark.parametrize("mode", ["default", "acceptEdits", "plan", config.BYPASS_MODE])
def test_the_real_cli_gives_the_same_access_to_the_files_as_with_add_dirs(real_options, fake_home, api, tmp_path, mode):
    """A fake API on localhost asks for Read and Write; the three ways of starting the CLI are compared."""
    outside = tmp_path / "fuera"
    outside.mkdir()
    for folder in (fake_home.home, fake_home.disk, outside):
        (folder / "notas.txt").write_text("texto falso\n")
    targets = {
        "read-home": ("Read", fake_home.home / "notas.txt"),
        "read-disk": ("Read", fake_home.disk / "notas.txt"),
        "read-outside": ("Read", outside / "notas.txt"),
        "write-home": ("Write", fake_home.home / "nuevo.txt"),
        "write-disk": ("Write", fake_home.disk / "nuevo.txt"),
        "write-outside": ("Write", outside / "nuevo.txt"),
    }
    options = dataclasses.replace(real_options(api.url), permission_mode=mode)
    options = with_settings(options, lambda s: s.update(apiKeyHelper="printf sk-ant-falsa-0123456789"))
    assert list(options.add_dirs) == []  # what the app does; below, as it did before

    def before(settings):
        settings.get("permissions", {}).pop("additionalDirectories", None)

    bare = with_settings(options, before)
    old = dataclasses.replace(bare, add_dirs=[str(fake_home.home), str(fake_home.disk)])
    now, then = tools_used(api, options, targets), tools_used(api, old, targets)
    assert now == then
    if mode == "default":  # the comparison means something: without any added folder, reading the home is asked
        assert not then["read-home"]["asked"] and tools_used(api, bare, targets)["read-home"]["asked"]


# ------------------------------------------------------------ nobody writes in the own folder
def own_paths() -> dict:
    own = config.CLAUDE_HOME
    return {
        "settings": own / "settings.json",
        "claude-json": own / ".claude.json",
        "credentials": own / ".credentials.json",
        "claude-md": own / "CLAUDE.md",
        "chat": own / "projects/x/chat.jsonl",
        "skills": own / "skills/x/SKILL.md",
        "the-folder": own,
        "relative": Path(os.path.relpath(own / "settings.json", config.SESSION_DIR)),
        "upper-case": Path(str(own / "settings.json").upper()),
    }


PROTECTED = (
    "settings", "claude-json", "credentials", "claude-md", "chat", "skills", "the-folder", "relative", "upper-case",
)  # fmt: skip


def hook(b, path, key="file_path") -> dict:
    data = {"tool_input": {key: str(path)}, "cwd": str(config.SESSION_DIR)}
    return asyncio.run(b._protect_session(data, "t1", None))


def denied(answer: dict) -> bool:
    return answer.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


@pytest.mark.parametrize("mode", MODES)
def test_the_own_folder_cannot_be_written_in_any_mode(chat_bridge, mode):
    b, _ = chat_bridge("claude", mode)
    paths = own_paths()
    assert [name for name in PROTECTED if not denied(hook(b, paths[name]))] == []
    assert denied(hook(b, paths["settings"], "notebook_path"))


def test_a_link_into_the_own_folder_is_followed_and_its_neighbours_are_free(chat_bridge, tmp_path):
    b, _ = chat_bridge()
    config.CLAUDE_HOME.mkdir(parents=True, exist_ok=True)
    link = tmp_path / "atajo"
    link.symlink_to(config.CLAUDE_HOME, target_is_directory=True)
    assert denied(hook(b, link / "settings.json"))
    assert not denied(hook(b, config.CLAUDE_HOME.parent / "claude-notas/a.txt"))
    assert not denied(hook(b, tmp_path / "a.txt"))


@pytest.fixture
def fake(tmp_path, monkeypatch):
    fake = Fake(tmp_path, monkeypatch)
    yield fake
    for chat in fake.bridges:
        stop_codex(chat.bridge)


@pytest.mark.parametrize("mode", MODES)
def test_gpt_cannot_write_in_the_own_folder_in_any_mode(fake, mode):
    chat = chat_in(fake, mode)
    paths = own_paths()
    for name in ("settings", "credentials", "chat", "skills", "the-folder"):
        (reply,), cards = run(fake, chat, *edit_steps(change(paths[name])), answer=True)
        assert reply["result"] == {"decision": "decline"} and not cards, name


def test_a_grant_of_the_own_folder_to_gpt_is_declined(fake):
    chat = chat_in(fake, config.BYPASS_MODE)
    steps = edit_steps(change("/tmp/a.txt"), grantRoot=str(config.CLAUDE_HOME))
    (reply,), _ = run(fake, chat, *steps)
    assert reply["result"] == {"decision": "decline"}


# ------------------------------------------------------------ C5: the login card
@pytest.fixture
def upgraded(estrela, monkeypatch):
    """Someone who comes from 1.8.0: chats in ~/.claude, and the app starts as `app.main` does."""
    write_chat(estrela.claude_code / "projects", estrela.session, CHAT)
    for folder in (config.CONFIG_DIR, config.CACHE_DIR):
        if _is_temporary(folder):  # nothing remembered by an earlier test of this process
            shutil.rmtree(folder, ignore_errors=True)
    estrela.module.prepare()
    return estrela


def _is_temporary(folder: Path) -> bool:
    return os.path.realpath(folder).startswith(os.path.realpath(tempfile.gettempdir()) + os.sep)


def card_text(win) -> str:
    assert win._login_card is not None
    return " ".join(label.text() for label in win._login_card.findChildren(QLabel))


def test_the_first_login_card_says_why_it_asks(upgraded, make_window):  # noqa: F811
    win = make_window({"provider": "claude"})
    win._on_account(AccountStatus(False))
    text = card_text(win)
    assert EXPLANATION in text and OWN_LOGIN in text


def test_after_signing_in_once_the_card_does_not_explain_it_again(upgraded, make_window):  # noqa: F811
    win = make_window({"provider": "claude"})
    win._on_account(AccountStatus(False))
    assert EXPLANATION in card_text(win)
    win._on_account(AccountStatus(True, email="ana@example.com"))
    win._on_account(AccountStatus(False))  # signed out later
    assert EXPLANATION not in card_text(win)
    again = make_window(dict(make_window.disk))  # and after a restart
    upgraded.module.prepare()
    again._on_account(AccountStatus(False))
    assert EXPLANATION not in card_text(again)


@pytest.mark.parametrize("provider_id", WITHOUT_LOGIN)
def test_providers_with_a_key_and_gpt_ask_for_no_login(estrela, make_window, monkeypatch, provider_id):  # noqa: F811
    estrela.module.prepare()
    asked = []
    monkeypatch.setattr(claude_auth.ClaudeAuth, "check", lambda _: asked.append(True))
    win = make_window({"provider": provider_id})
    win._check_account()
    win._on_account(AccountStatus(False))
    assert win._login_card is None and asked == []


# ------------------------------------------------------------ C6: the usage bars
def test_the_bars_do_not_read_the_cache_of_the_statusline(make_window, monkeypatch, tmp_path):  # noqa: F811
    """That file is written by the Claude Code of the terminal, which may be signed in with another account."""
    cache = tmp_path / "claude-uso.json"
    window_data = {"used_percentage": 77, "resets_at": 1_900_000_000}
    cache.write_text(json.dumps({"five_hour": window_data, "seven_day": window_data}))
    monkeypatch.setattr(config, "USAGE_CACHE", cache)
    win = make_window({"provider": "claude"})
    win._refresh_limits_from_cache() if hasattr(win, "_refresh_limits_from_cache") else None
    assert [bar.value for bar in win.usage.bars.values() if bar.value == 77] == []
    win._switch_provider("deepseek")
    win._switch_provider("claude")
    assert [bar.value for bar in win.usage.bars.values() if bar.value == 77] == []
    win._on_rate_limits({"five_hour": Gauge(12)}, 1.0)  # the first data of Estrela itself
    assert win.usage.bars["five_hour"].value == 12


# ------------------------------------------------------------ C4 and C6: uninstalling
HISTORY_OF_CLAUDE_CODE = "El historial de chats lo guarda Claude Code en ~/.claude"


@pytest.fixture
def installed(tmp_path):
    """A copy of scripts/ with a HOME that has chats of Estrela and of Claude Code. No system tool is the real one."""
    repo, home, bin_, temp = tmp_path / "repo", tmp_path / "home", tmp_path / "bin", tmp_path / "tmp"
    shutil.copytree(config.ROOT / "scripts", repo / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    for folder in (bin_, temp):
        folder.mkdir()
    for tool in ("launchctl", "pkill", "defaults", "kwriteconfig6", "kreadconfig6", "qdbus-qt6", "kbuildsycoca6"):
        program(bin_ / tool, "exit 0")
    session = session_of(home)
    mine = write_chat(session.parent / "claude/projects", session, CHAT)
    write_chat(home / ".claude/projects", session, CHAT)
    env = {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin", "TMPDIR": str(temp), "XDG_RUNTIME_DIR": str(temp)}

    def uninstall(system: str, *args: str):
        command = ["/bin/bash", str(repo / "scripts/uninstall" / f"{system}.sh"), *args]
        done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    return SimpleNamespace(uninstall=uninstall, mine=mine, home=home)


@pytest.mark.slow
@pytest.mark.parametrize("system", ["linux", "macos"])
def test_uninstalling_keeps_the_chats_and_does_not_say_claude_code_has_them(installed, system):
    before = snapshot(installed.home / ".claude")
    out = installed.uninstall(system)
    assert installed.mine.is_file() and snapshot(installed.home / ".claude") == before
    assert HISTORY_OF_CLAUDE_CODE not in out


@pytest.mark.slow
@pytest.mark.parametrize("system", ["linux", "macos"])
def test_purging_deletes_the_chats_of_estrela_and_says_so(installed, system):
    before = snapshot(installed.home / ".claude")
    out = installed.uninstall(system, "--purge-data")
    assert not installed.mine.exists() and snapshot(installed.home / ".claude") == before
    assert [line for line in out.splitlines() if "chats" in line and "borr" in line.lower()], out
    assert HISTORY_OF_CLAUDE_CODE not in out


@pytest.mark.slow
@pytest.mark.parametrize("system", ["linux", "macos"])
def test_the_help_of_the_uninstaller_names_the_chats_among_what_it_purges(installed, system):
    out = installed.uninstall(system, "--help")
    assert "chats" in out and installed.mine.is_file()


def test_the_installer_of_macos_does_not_send_to_log_in_from_the_terminal():
    """Signing in there is the session of Claude Code, not the one of Estrela."""
    assert "/login" not in (config.ROOT / "scripts/install/macos.sh").read_text()


# ------------------------------------------------------------ C6: documentation
@pytest.mark.parametrize(
    ("doc", "words"),
    [("docs/arquitectura.md", ("CLAUDE_CONFIG_DIR", "claude_home.py")), ("docs/componentes.md", ("claude_home.py",))],
)
def test_the_documentation_tells_where_the_chats_live(doc, words):
    text = (config.ROOT / doc).read_text()
    assert [word for word in words if word not in text] == []


def test_the_project_notes_no_longer_say_the_chats_are_in_claude_code():
    assert "los chats siguen en `~/.claude/projects`" not in (config.ROOT / "CLAUDE.md").read_text()
