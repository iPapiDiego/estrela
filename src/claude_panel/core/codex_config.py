"""What the app gives `codex app-server`: its config.toml, its environment and the params of a chat. No Qt, no SDK.

What Codex does with its defaults and why each line is here was checked with Codex 0.177.4 (docs/arquitectura.md):
with them, some things run without asking (typing into an open shell, reading any image, the read-only tools of an
MCP server, the rules of a trusted project) and the keys of the environment reach the shell of the agent. This
config closes that. `approvalPolicy = "untrusted"` is no longer accepted in the file, so it goes in every
`thread/start` (`thread_params`), and the session is marked untrusted here, which gives the same.

The key of GPT by API never goes in the file or in the environment: Codex runs the key helper for it.
"""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from claude_panel import config
from claude_panel.core import claude_home, providers

API_PROVIDER_ID = "estrela-openai-api"  # «openai» is reserved by Codex for its own provider
APPROVAL_POLICY = "untrusted"  # every command and every patch is asked for
SANDBOX = "danger-full-access"  # as with Claude: the permission card is the barrier
_AUTH_TIMEOUT_MS = 60_000  # Codex waits 5 s by default; a locked keychain asks for its password first

_DISABLED_FEATURES = (
    "unified_exec_tty",  # an approved interactive shell takes more input without asking
    "view_image",  # reads any image of the disk without asking
    "multi_agent",
    "multi_agent_v2",
    "apps",
    "plugins",
    "hooks",
    "image_generation",
    "shell_snapshot",  # it writes in CODEX_HOME what the shell of the user exports, keys included
    "tool_suggest",
    "goals",
    "sleep_tool",
    "skill_mcp_dependency_install",
)

# Out of the environment of the app-server, besides providers.MANAGED_VARS and whatever ends like a secret.
_OPENAI_VARS = (
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_ORG_ID",
    "OPENAI_ORGANIZATION",
    "OPENAI_PROJECT",
)
_SECRET_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET")


def _require_codex(provider: providers.Provider) -> None:
    if provider.engine != providers.CODEX_ENGINE:
        raise ValueError(f"{provider.id} does not run on Codex")


def _string(value: str) -> str:
    """A TOML basic string: the escapes of JSON are TOML's too, except that TOML also wants DEL escaped."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _string(value)
    return "[" + ", ".join(_string(item) for item in value) + "]"


def _table(path: Sequence[str], values: Mapping[str, object]) -> str:
    header = f"[{'.'.join(_string(part) for part in path)}]\n" if path else ""
    return header + "".join(f"{name} = {_value(value)}\n" for name, value in values.items())


def _api_provider(provider: providers.Provider, helper: Sequence[str]) -> tuple[dict, dict]:
    """(the entry of GPT by API in `model_providers`, its `auth` table)."""
    entry = {
        "name": "OpenAI API",  # not «OpenAI»: that name turns on what is only of the built-in provider
        "base_url": provider.base_url,
        "wire_api": "responses",
    }
    return entry, {"command": helper[0], "args": list(helper[1:]), "timeout_ms": _AUTH_TIMEOUT_MS}


def cli_overrides(provider: providers.Provider, helper: Sequence[str] | None) -> list[str]:
    """`-c key=value` flags that fix, for one process, where its messages go and how it gets its credential.

    They win over config.toml, which the chat of the other GPT may rewrite while that process runs (the memory
    review, core/codex_review.py).
    """
    _require_codex(provider)
    values: dict[str, object] = {
        "model_provider": API_PROVIDER_ID if provider.uses_key else "openai",
        "cli_auth_credentials_store": "ephemeral" if provider.uses_key else "keyring",
        "web_search": "disabled",
    }
    if provider.uses_key:
        if not helper:
            raise ValueError(f"{provider.id} needs the command of the key helper")
        entry, auth = _api_provider(provider, helper)
        prefix = f"model_providers.{API_PROVIDER_ID}"
        values.update({f"{prefix}.{name}": value for name, value in entry.items()})
        values.update({f"{prefix}.auth.{name}": value for name, value in auth.items()})
    return [arg for key, value in values.items() for arg in ("-c", f"{key}={_value(value)}")]


def config_toml(
    provider: providers.Provider,
    session_dir: str | Path,
    helper: Sequence[str] | None,
    mcp_servers: Mapping[str, Sequence[str]] | None = None,
) -> str:
    """The config.toml of CODEX_HOME for this provider and a chat in `session_dir`.

    `helper` is the argv that prints the key (providers.helper_argv), needed by GPT by API and ignored by the
    subscription. `mcp_servers` (name → argv) are the only MCP servers of the chat: each asks for every tool,
    because by default the ones that call themselves read-only run alone.
    """
    _require_codex(provider)
    top: dict[str, object] = {
        "web_search": "live",  # on the server of OpenAI: it does not go through the permission card
        "cli_auth_credentials_store": "ephemeral" if provider.uses_key else "keyring",  # never a file
    }
    if provider.uses_key:
        if not helper:
            raise ValueError(f"{provider.id} needs the command of the key helper")
        top["model_provider"] = API_PROVIDER_ID
    # By both names when there is a link on the way: without an entry, Codex writes «trusted» on its own.
    folders = dict.fromkeys((str(session_dir), os.path.realpath(session_dir)))
    tables = [
        _table((), top),
        *(_table(("projects", folder), {"trust_level": "untrusted"}) for folder in folders),
        _table(("agents",), {"enabled": False}),
        _table(("features",), dict.fromkeys(_DISABLED_FEATURES, False)),
        _table(("shell_environment_policy",), {"ignore_default_excludes": False}),  # no *KEY*, *TOKEN*, *SECRET*
    ]
    if provider.uses_key:
        entry, auth = _api_provider(provider, helper)
        entry["supports_standalone_web_search"] = True  # the newest models search this way, not as a hosted tool
        tables.append(_table(("model_providers", API_PROVIDER_ID), entry))
        tables.append(_table(("model_providers", API_PROVIDER_ID, "auth"), auth))
    for name, argv in (mcp_servers or {}).items():
        server = {"command": argv[0], "args": list(argv[1:]), "default_tools_approval_mode": "prompt"}
        tables.append(_table(("mcp_servers", name), server))
    return "\n".join(tables)


def codex_env(base: Mapping[str, str]) -> dict[str, str]:
    """The environment to start the app-server with: `base` without keys or another destination, plus CODEX_HOME.

    The shell of the agent inherits it, and Codex must take its credential and its address only from config.toml.
    """
    dropped = {*_OPENAI_VARS, *providers.MANAGED_VARS}
    env = {
        name: value
        for name, value in base.items()
        if name not in dropped and not name.upper().endswith(_SECRET_SUFFIXES)
    }
    env["CODEX_HOME"] = str(config.CODEX_HOME)
    claude_home.restore_shell(env)  # a `claude` started from that shell is the user's, not Estrela's
    return env


def thread_params(
    provider: providers.Provider,
    model: str | None,
    effort: str | None,
    cwd: str | Path,
    base_instructions: str | None = None,
    developer_instructions: str | None = None,
) -> dict[str, object]:
    """The params of `thread/start` (and the overrides of `thread/resume`).

    Whoever sends them must check that the answer says `approvalPolicy` APPROVAL_POLICY, and not go on otherwise.
    """
    _require_codex(provider)
    params: dict[str, object] = {
        "model": provider.valid_model(model),
        "cwd": str(cwd),
        "approvalPolicy": APPROVAL_POLICY,
        "approvalsReviewer": "user",
        "sandbox": SANDBOX,
        "config": {"model_reasoning_effort": provider.valid_effort(effort, provider.valid_model(model))},
    }
    if provider.uses_key:
        params["modelProvider"] = API_PROVIDER_ID
    if base_instructions is not None:
        params["baseInstructions"] = base_instructions
    if developer_instructions is not None:
        params["developerInstructions"] = developer_instructions
    return params
