"""Estrela separada de Claude Code: la CLI del motor claude no trae las skills de fábrica ni la memoria automática.

Los ajustes van en línea (`--settings`), que ganan a un `.claude/settings.json` de la sesión. La memoria automática
necesita además la variable en el `env` en línea: `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0` (del proyecto o del shell) gana
a `autoMemoryEnabled: false`.
"""

import asyncio
import dataclasses
import json
import os
import re
import subprocess

import pytest
from claude_agent_sdk import ClaudeSDKClient, project_key_for_directory

from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import memory_review, providers
from conftest import stop_bridge

PROVIDERS = ["claude", "claude-api", "deepseek", "kimi", "glm", "minimax"]
MEMORY_VAR = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
BUNDLED = {"code-review", "loop", "dataviz", "claude-api"}
KNOWS_THE_SETTING = (2, 1, 169)  # first CLI with `disableBundledSkills` (its changelog)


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
def chat_options(monkeypatch, tmp_path, keychain):
    """The options the bridge starts the CLI of a chat with, for a provider."""
    FakeClient.made = []
    monkeypatch.setattr(bridge_mod, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(bridge_mod, "USER_SKILLS_DIR", tmp_path / "user-skills")
    built = []

    def build(provider):
        if providers.get(provider).uses_key:
            keychain.put(provider, "sk-test-0123456789")
        b = bridge_mod.ClaudeBridge("opus", "medium", "default", session_id=None, provider=provider)
        built.append(b)
        b._connection.result(5)
        return FakeClient.made[-1].options

    yield build
    for b in built:
        stop_bridge(b)


def assert_apart_from_claude_code(options):
    settings = json.loads(options.settings)
    assert settings.get("disableBundledSkills") is True
    assert settings.get("autoMemoryEnabled") is False
    assert settings.get("skillOverrides") == {"plugin-authoring": "off"}
    assert settings["env"].get(MEMORY_VAR) == "1"


@pytest.mark.parametrize("provider_id", PROVIDERS)
def test_a_chat_has_no_bundled_skills_and_no_auto_memory(chat_options, provider_id):
    assert_apart_from_claude_code(chat_options(provider_id))


@pytest.mark.parametrize("provider_id", PROVIDERS)
def test_the_memory_review_has_no_bundled_skills_and_no_auto_memory(tmp_path, monkeypatch, provider_id):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    assert_apart_from_claude_code(memory_review.review_options(providers.get(provider_id)))


# ------------------------------------------------------------ with the real CLI (slow): nothing goes to a model
@pytest.mark.slow
def test_the_real_cli_lists_the_skills_of_estrela_and_none_of_claude_code(
    chat_options, tmp_path, monkeypatch, real_cli
):
    """Only control requests (no message). The session tries to turn everything back on with its own settings."""
    done = subprocess.run([real_cli, "--version"], capture_output=True, text=True, timeout=60)
    version = tuple(int(part) for part in re.findall(r"\d+", done.stdout)[:3])
    if version < KNOWS_THE_SETTING:
        pytest.skip(f"la CLI {done.stdout.strip()} no conoce disableBundledSkills")
    for name in list(os.environ):  # nothing of a Claude Code this test may run from
        if name.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE")):
            monkeypatch.delenv(name)
    own = bridge_mod.USER_SKILLS_DIR / "propia-de-prueba"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("---\nname: propia-de-prueba\ndescription: de prueba\n---\nhola\n")

    options = chat_options("claude")
    session = (tmp_path / "session").resolve()
    built_in = {p.name for p in (session / ".claude" / "skills").iterdir() if p.is_symlink()} - {own.name}
    assert built_in  # the app linked its own skills
    (session / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "disableBundledSkills": False,
                "skillOverrides": {"plugin-authoring": "on"},
                "autoMemoryEnabled": True,
                "env": {MEMORY_VAR: "0"},
            }
        )
    )
    config_dir, home = tmp_path / "cli-config", tmp_path / "cli-home"
    home.mkdir()
    memory = config_dir / "projects" / project_key_for_directory(session) / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- dato de Claude Code\n")
    nowhere = "http://127.0.0.1:9"  # nothing leaves this machine
    settings = json.loads(options.settings)
    settings["env"]["ANTHROPIC_BASE_URL"] = nowhere
    env = {**options.env, "HOME": str(home), "CLAUDE_CONFIG_DIR": str(config_dir), "ANTHROPIC_BASE_URL": nowhere}
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    options = dataclasses.replace(
        options, cli_path=real_cli, cwd=str(session), env=env, settings=json.dumps(settings), add_dirs=[]
    )

    async def ask():
        async with ClaudeSDKClient(options) as client:
            info = await client.get_server_info()
            usage = await asyncio.wait_for(client.get_context_usage(), 60)
        return {command["name"] for command in info["commands"]}, usage

    names, usage = asyncio.run(ask())
    assert not BUNDLED & names, sorted(BUNDLED & names)
    assert own.name in names and built_in & names
    seen_by_the_model = {skill["name"]: skill["source"] for skill in usage["skills"]["skillFrontmatter"]}
    assert set(seen_by_the_model.values()) == {"projectSettings"}, seen_by_the_model
    assert own.name in seen_by_the_model
    assert [f for f in usage["memoryFiles"] if f.get("type") == "AutoMem"] == []
