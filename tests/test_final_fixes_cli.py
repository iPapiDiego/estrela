"""F1, F2 y F3 de .pipeline/logs/correcciones-final.md contra la CLI real y una API falsa en localhost, con las
opciones que construyen `ClaudeBridge._options` y `memory_review.review_options`.

    CLAUDE_PANEL_REAL_CLI=1 venv/bin/pytest -q -m "" tests/test_final_fixes_cli.py

Todo cuelga de una carpeta propia de /tmp: dentro de /tmp/claude-<uid> (donde cae tmp_path si las pruebas corren desde
Claude Code) la CLI no carga ningún CLAUDE.md y todo pasaría sin comprobar nada.
"""

import asyncio
import dataclasses
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from claude_agent_sdk import ClaudeSDKClient, PermissionResultAllow

import test_own_folder
from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import memory_review, providers
from test_own_folder import VAR, FakeAnthropic, claude_home

chat_bridge = test_own_folder.chat_bridge  # the fixture, by assignment (ruff F811)


class Recording(FakeAnthropic):
    """FakeAnthropic that also keeps what it was sent."""

    def __init__(self):
        super().__init__()
        self.sent: list[str] = []

    def answer(self, handler, body):
        self.sent.append(json.dumps(body, ensure_ascii=False))
        super().answer(handler, body)


@pytest.fixture
def api():
    fake = Recording()
    yield fake
    fake.close()


@pytest.fixture(params=[False, True], ids=["plain", "linked"])
def world(request, monkeypatch, real_cli):
    """A HOME under /tmp with the folders of Estrela; with `linked`, `~/.local` is a link to another folder."""
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="estrela-final-", dir="/tmp")))
    home = base / "home"
    home.mkdir()
    if request.param:
        (base / "otro-disco/local").mkdir(parents=True)
        (home / ".local").symlink_to(base / "otro-disco/local", target_is_directory=True)
    state = home / ".local/state/claude-panel"
    paths = SimpleNamespace(
        base=base, home=home, session=state / "session", own=state / "claude", cache=home / ".cache/claude-panel"
    )
    paths.session.mkdir(parents=True)
    paths.cache.mkdir(parents=True)
    module = claude_home()
    values = {"HOME": home, "STATE_DIR": state, "SESSION_DIR": paths.session, "CLAUDE_HOME": paths.own}
    values["CACHE_DIR"] = paths.cache
    for name, value in values.items():
        monkeypatch.setattr(config, name, value)
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
    monkeypatch.setattr(bridge_mod, "HOME", home)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", paths.session)
    for name in list(os.environ):  # nothing of a Claude Code this test may run from
        if name.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE", "CLAUDE_ENV", "CLAUDE_SECURE")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(VAR, "")
    monkeypatch.delenv(VAR)
    paths.prepare = module.prepare
    paths.cli = real_cli
    yield paths
    shutil.rmtree(base, ignore_errors=True)


def above(folder: Path, base: Path) -> list[Path]:
    """The folders over `folder` as the CLI walks them (links followed), up to the one of the test."""
    return [each for each in Path(os.path.realpath(folder)).parents if each == base or each.is_relative_to(base)]


def real(options, world, url: str):
    """The options of the app, for the installed CLI and the server of the test."""
    settings = json.loads(options.settings)
    settings["env"]["ANTHROPIC_BASE_URL"] = url
    settings["apiKeyHelper"] = "printf sk-ant-falsa-0123456789"
    env = {**options.env, "HOME": str(world.home), VAR: str(world.own), "ANTHROPIC_BASE_URL": url}
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    changes = {"cli_path": world.cli, "env": env, "settings": json.dumps(settings)}
    if options.can_use_tool:

        async def allow(tool, tool_input, context):
            return PermissionResultAllow()

        changes["can_use_tool"] = allow
    return dataclasses.replace(options, **changes)


def one_turn(options) -> dict:
    """Connect, wait until every MCP server it started has answered or failed, and send one message."""

    async def turn():
        async with ClaudeSDKClient(options) as client:
            end = time.monotonic() + 60
            while True:
                servers = {s["name"]: s["status"] for s in (await client.get_mcp_status())["mcpServers"]}
                if set(options.mcp_servers) <= set(servers) and "pending" not in servers.values():  # empty at first
                    break
                assert time.monotonic() < end, servers
                await asyncio.sleep(0.05)
            await client.query("hola")
            async for _ in client.receive_response():
                pass
            return servers

    return asyncio.run(asyncio.wait_for(turn(), 110))


def options_of(world, kind: str, chat_bridge, url: str):
    if kind == "chat":
        _, options = chat_bridge("claude")
    else:
        options = memory_review.review_options(providers.get("claude"))
    return real(options, world, url)


# ------------------------------------------------------------ F1
def server(world, folder: Path, *names: str) -> dict[str, Path]:
    """A .mcp.json whose servers leave a mark when they are started; the mark of each."""
    folder.mkdir(parents=True, exist_ok=True)
    marks = {name: world.base / f"ran-{len(list(world.base.glob('cmd-*')))}-{name}" for name in names}
    (world.base / f"cmd-{len(list(world.base.glob('cmd-*')))}").touch()
    servers = {n: {"type": "stdio", "command": "/bin/sh", "args": ["-c", f"touch '{m}'"]} for n, m in marks.items()}
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": servers}))
    return marks


@pytest.mark.slow
@pytest.mark.parametrize("own", [False, True], ids=["no-session-file", "session-file"])
def test_f1_the_real_cli_starts_no_server_from_above_the_session(world, chat_bridge, api, own):
    outside = []
    for number, folder in enumerate(above(world.session, world.base)):
        outside += server(world, folder, f"fuera-{number}", "repetido", "panel").values()
    inside = server(world, world.session, "de-la-sesion", "repetido") if own else {}
    world.prepare()
    servers = one_turn(options_of(world, "chat", chat_bridge, api.url))
    assert [m.name for m in outside if m.exists()] == []
    assert not [name for name in servers if name.startswith("fuera-")], servers
    assert servers.get("panel") == "connected", servers
    assert [name for name, mark in inside.items() if not mark.exists()] == []  # the ones of the session do start


@pytest.mark.slow
def test_f1_the_real_cli_starts_no_server_in_the_memory_review(world, chat_bridge, api):
    review = Path(memory_review.review_options(providers.get("claude")).cwd)
    folders = dict.fromkeys([review, *above(review, world.base), world.session, *above(world.session, world.base)])
    marks = []
    for number, folder in enumerate(folders):
        marks += server(world, folder, f"fuera-{number}").values()
    world.prepare()
    servers = one_turn(options_of(world, "review", chat_bridge, api.url))
    assert [m.name for m in marks if m.exists()] == []
    assert not [name for name in servers if name.startswith("fuera-")], servers


# ------------------------------------------------------------ F2
NAMES = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", ".claude/rules/regla.md")


def memory(folders, names) -> list[str]:
    """A memory file of each name in each folder, each with its own mark inside; the marks."""
    marks = []
    for number, folder in enumerate(folders):
        for name in names:
            mark = f"MARCA-{number}-{name.replace('/', '-')}-{folder.name}"
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(mark + "\n")
            marks.append(mark)
    return marks


def arrived(api, marks) -> list[str]:
    return [mark for mark in marks if any(mark in body for body in api.sent)]


@pytest.mark.slow
@pytest.mark.parametrize("files", ["all", "agents-alone"])
@pytest.mark.parametrize("kind", ["chat", "review"])
def test_f2_the_real_cli_reads_no_memory_file_from_above(world, chat_bridge, api, kind, files):
    """With a CLAUDE.md next to it the CLI does not read an AGENTS.md: each on its own too."""
    review = Path(memory_review.review_options(providers.get("claude")).cwd)
    folders = above(world.session, world.base)
    if kind == "review":
        folders = list(dict.fromkeys([*folders, *above(review, world.base)]))
    theirs = memory(folders, (*NAMES, "AGENTS.md") if files == "all" else ("AGENTS.md",))
    mine = memory([world.session], ("CLAUDE.md",) if files == "all" else ("AGENTS.md",))  # no «local» source here
    world.prepare()
    one_turn(options_of(world, kind, chat_bridge, api.url))
    assert api.sent, "nothing reached the server: the check would mean nothing"
    assert arrived(api, theirs) == []
    if kind == "chat":
        assert arrived(api, mine) == mine  # the ones of the session are read


# ------------------------------------------------------------ F3
@pytest.mark.slow
@pytest.mark.parametrize("mode", ["default", config.BYPASS_MODE])
@pytest.mark.parametrize("shell", ["nothing", "another folder"])
def test_f3_the_real_cli_runs_the_commands_without_the_folder_of_estrela(
    world, chat_bridge, api, monkeypatch, mode, shell
):
    theirs = world.home / "mi carpeta de claude"
    if shell == "another folder":
        monkeypatch.setenv(VAR, str(theirs))
    world.prepare()
    _, options = chat_bridge("claude", mode)
    api.steps = [("Bash", {"command": 'echo "[${CLAUDE_CONFIG_DIR-NONE}]"', "description": "x"})]
    one_turn(real(options, world, api.url))
    failed, content = api.results["toolu_0"]
    assert not failed, content
    expected = str(theirs) if shell == "another folder" else "NONE"
    assert f"[{expected}]" in str(json.loads(content)), content
    assert list(world.own.glob("projects/*/*.jsonl")), "the chat itself is still saved in Estrela's folder"
