"""The AI providers the panel can talk to, and what each one needs. No Qt and no SDK here.

A provider runs on one of two engines (`Provider.engine`). The ones of `claude` speak the Anthropic protocol, so
the same SDK and the same `claude` CLI serve all of them: only the environment of the CLI (`provider_env`) and one
setting (`helper_settings`) change. The ones of `codex` (GPT) run on `codex app-server` (core/codex_config.py);
those two functions are not for them. One provider is active at a time. What follows is about the `claude` engine,
except that the key of GPT by API also comes out of `claude_panel.keyhelper`.

THE KEY NEVER GOES IN THE ENVIRONMENT. The `Bash` tool of Claude inherits the environment of the CLI: a key in
`ANTHROPIC_AUTH_TOKEN` is shown by `printenv`, goes to the model and stays in the transcript. The key reaches the
CLI through its `apiKeyHelper` setting instead: a command of ours (`claude_panel.keyhelper`) that reads the key
from the system keychain and prints it. The CLI runs it itself and sends what it prints as `X-Api-Key` and
`Authorization: Bearer` (checked with the installed CLI against a local server, tests/test_keyhelper.py and
docs/arquitectura.md). The helper wins over the Claude login, and when it fails the CLI sends an empty Bearer: the
login is never sent to a third party.

The rest of the environment goes ONLY in `ClaudeAgentOptions.env`, never in `os.environ`. The SDK builds the CLI's
environment as `{**os.environ, **options.env}`, so options.env wins; and the CLI reads an EMPTY variable as an
absent one (checked with the installed CLI: `ANTHROPIC_API_KEY=""`, `ANTHROPIC_AUTH_TOKEN=""`,
`ANTHROPIC_BASE_URL=""`, `ANTHROPIC_MODEL=""`, `ANTHROPIC_DEFAULT_*_MODEL=""` and `CLAUDE_CODE_USE_BEDROCK=""`
behave as if they were not set). That is how a provider is cut off from the variables of the user's shell:
what it does not use is set to "".
"""

import json
import os
import re
import shlex
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from claude_panel import config
from claude_panel.core.claude_home import TOKEN_VAR
from claude_panel.system.bundle import APP_NAME

SUBSCRIPTION = "subscription"  # the login of the engine: Claude Code's (claude.ai) or Codex's (ChatGPT)
API_KEY = "api_key"  # a key kept in the system keychain (system/secrets.py)

CLAUDE_ENGINE = "claude"  # the `claude` CLI through the Claude Agent SDK
CODEX_ENGINE = "codex"  # `codex app-server`

# The variables of the CLI that choose where a request goes, with what credential and which model.
# A provider that does not set one of them gets it empty, whatever the user's shell exports.
BASE_URL = "ANTHROPIC_BASE_URL"
AUTH_TOKEN = "ANTHROPIC_AUTH_TOKEN"  # sent as «Authorization: Bearer»: what the third parties take
API_KEY_VAR = "ANTHROPIC_API_KEY"  # sent as «x-api-key»: what Anthropic's own API takes
MODEL_VARS = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_FABLE_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
)
COMPACT_VAR = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
MAX_OUTPUT_VAR = "CLAUDE_CODE_MAX_OUTPUT_TOKENS"  # tokens of one answer, the reasoning of the model included
SHELL_VAR = "CLAUDE_CODE_SHELL"  # how the CLI runs Bash: core/readonly.py reads commands as bash does
# Other ways of sending the requests somewhere else (the CLI 2.1.341 reads all of these).
REROUTING_VARS = (
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_UNIX_SOCKET",
    "CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_GATEWAY",
    "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_USE_VERTEX",
)
# TOKEN_VAR: a login of the user's shell; empty counts as absent (checked with the CLI 2.1.357).
MANAGED_VARS = (BASE_URL, AUTH_TOKEN, API_KEY_VAR, TOKEN_VAR, *MODEL_VARS, COMPACT_VAR, MAX_OUTPUT_VAR, *REROUTING_VARS)


class ProviderError(Exception):
    """The provider cannot be used as it is (message for the user, in Spanish; never has a key in it)."""


def missing_key_message(provider: "Provider") -> str:
    return f"Falta la key de {provider.name}. Agrégala en Ajustes › Proveedor."


@dataclass(frozen=True)
class Capabilities:
    """What a provider can do with a given model (the window turns off what it cannot)."""

    images: bool  # sees images: attach, paste, drop and capture
    screen: bool  # look_at_screen and the eye: they are captures, so they need images
    web_search: bool
    auto_mode: bool  # the «Auto» permission mode


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str  # "" for the subscription: the CLI uses Anthropic's own address
    auth: str  # SUBSCRIPTION | API_KEY
    models: tuple[tuple[str, str], ...]  # (label shown, id passed to the engine)
    efforts: tuple[tuple[str, str], ...]  # (label shown, value passed to the engine)
    default_model: str
    small_model: str  # the cheapest one: the memory review uses it
    compact_window: int | None = None  # tokens at which the CLI compacts the chat; None = the CLI decides
    max_output_tokens: int | None = None  # of one answer; None = the CLI decides (32 000 for a model it does not know)
    vision_models: frozenset[str] = frozenset()  # the models that see images
    web_search: bool = False
    auto_mode: bool = False  # the «Auto» permission mode needs a classifier that only Anthropic's models give
    key_var: str = AUTH_TOKEN  # which variable carries the key (API_KEY providers)
    check_model: str = ""  # the id the API itself knows for `small_model` (key_check); "" = small_model
    native_models: bool = False  # the models are Claude Code's own aliases (opus, sonnet…): the CLI resolves them
    effort_note: str = ""  # what the tooltip of the effort says apart from the general text (GLM: it never turns off)
    key_note: str = ""  # a warning next to the key field (what key to paste)
    terms_note: str = ""  # a limit of the plan the key may come from, for the dialog shown before using the provider
    engine: str = CLAUDE_ENGINE  # CLAUDE_ENGINE | CODEX_ENGINE: what runs the chat
    # (model, the efforts it takes), only of the models whose list says so (core/model_catalog.py)
    model_efforts: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def uses_key(self) -> bool:
        return self.auth == API_KEY

    @property
    def claude_login(self) -> bool:
        """Claude by subscription: the only one behind the Claude account (`claude auth`, its card, the limits of
        its plan and the connectors of claude.ai). `auth == SUBSCRIPTION` alone is also GPT by ChatGPT."""
        return self.engine == CLAUDE_ENGINE and self.auth == SUBSCRIPTION

    @property
    def chatgpt_login(self) -> bool:
        return self.engine == CODEX_ENGINE and self.auth == SUBSCRIPTION

    @property
    def default_effort(self) -> str:
        return _preferred_effort([value for _, value in self.efforts])

    @property
    def probe_model(self) -> str:
        """The model a key is tested with: the cheapest one, by the id the API knows."""
        return self.check_model or self.small_model

    def model_ids(self) -> list[str]:
        return [value for _, value in self.models]

    def valid_model(self, model: str | None) -> str:
        """`model` if this provider has it; else its default."""
        return model if model in self.model_ids() else self.default_model

    def efforts_for(self, model: str | None) -> tuple[tuple[str, str], ...]:
        """The efforts of the provider that `model` takes; all of them if nothing is known about it."""
        taken = dict(self.model_efforts).get(model, ())
        return tuple(pair for pair in self.efforts if pair[1] in taken) or self.efforts

    def valid_effort(self, effort: str | None, model: str | None = None) -> str:
        """`effort` if the provider (and `model`, if given) takes it; else the default one."""
        values = [value for _, value in self.efforts_for(model)]
        return effort if effort in values else _preferred_effort(values)

    def sees_images(self, model: str) -> bool:
        return model in self.vision_models

    def capabilities(self, model: str) -> Capabilities:
        images = self.sees_images(model)
        screen = images and self.engine == CLAUDE_ENGINE  # GPT has no tools of the panel yet: nothing looks for it
        return Capabilities(images=images, screen=screen, web_search=self.web_search, auto_mode=self.auto_mode)


def _preferred_effort(values: list[str]) -> str:
    for wanted in (config.DEFAULT_EFFORT, "high"):
        if wanted in values:
            return wanted
    return values[0]


def _third_party(**fields) -> Provider:
    return Provider(auth=API_KEY, **fields)


CLAUDE = Provider(
    id="claude",
    name="Claude",
    base_url="",
    auth=SUBSCRIPTION,
    models=tuple(config.MODELS),
    efforts=tuple(config.EFFORTS),
    default_model=config.DEFAULT_MODEL,
    small_model="haiku",
    vision_models=frozenset(value for _, value in config.MODELS),
    web_search=True,
    auto_mode=True,
    native_models=True,
)

CLAUDE_API = Provider(
    id="claude-api",
    name="Claude (API key)",
    base_url="https://api.anthropic.com",
    auth=API_KEY,
    models=CLAUDE.models,
    efforts=CLAUDE.efforts,
    default_model=CLAUDE.default_model,
    small_model="haiku",
    vision_models=CLAUDE.vision_models,
    web_search=True,
    auto_mode=True,
    key_var=API_KEY_VAR,
    check_model="claude-haiku-5-5",
    native_models=True,
)

DEEPSEEK = _third_party(
    id="deepseek",
    name="DeepSeek",
    base_url="https://api.deepseek.com/anthropic",
    models=(("DeepSeek Flash", "deepseek-flash"), ("DeepSeek V4 Pro", "deepseek-v4-pro")),
    efforts=(("Bajo", "low"), ("Alto", "high"), ("Máximo", "max")),
    default_model="deepseek-flash",
    small_model="deepseek-flash",
    compact_window=786_432,
    vision_models=frozenset({"deepseek-flash"}),
    web_search=True,
)

KIMI = _third_party(
    id="kimi",
    name="Kimi",
    base_url="https://api.moonshot.ai/anthropic",
    models=(
        ("Kimi K3.1 Pro", "kimi-k3.1-pro"),
        ("Kimi K3.1 Pro Highspeed", "kimi-k3.1-pro-highspeed"),
        ("Kimi K3", "kimi-k3"),
    ),
    efforts=(("Bajo", "low"), ("Alto", "high"), ("Máximo", "max")),
    default_model="kimi-k3.1-pro",
    small_model="kimi-k3",
    compact_window=1_000_000,
    vision_models=frozenset({"kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3"}),
)

GLM = _third_party(
    id="glm",
    name="GLM",
    base_url="https://api.z.ai/api/anthropic",
    models=(
        ("GLM 5.4", "glm-5.4"),
        ("GLM 5.3", "glm-5.3"),
        ("GLM 5.3 Flash", "glm-5.3-flash"),
        ("GLM 5.3 FlashX", "glm-5.3-flashx"),
    ),
    efforts=(("Bajo", "low"), ("Máximo", "max")),
    default_model="glm-5.4",
    small_model="glm-5.3-flash",
    compact_window=1_000_000,
    vision_models=frozenset(),  # not confirmed: treated as blind until the docs say otherwise
    effort_note="GLM siempre razona: el esfuerzo no lo apaga.",
    terms_note=(
        "Si tu key es del GLM Coding Plan, sus condiciones pueden no permitir usarla en apps de terceros; "
        "usa una key de API."
    ),
)

MINIMAX = _third_party(
    id="minimax",
    name="MiniMax",
    base_url="https://api.minimax.io/anthropic",
    models=(("MiniMax M4", "MiniMax-M4"), ("MiniMax M3.1 Flash", "MiniMax-M3.1-Flash"), ("MiniMax M3", "MiniMax-M3")),
    efforts=(("Bajo", "low"), ("Medio", "medium"), ("Alto", "high"), ("Máximo", "max")),
    default_model="MiniMax-M4",
    small_model="MiniMax-M3.1-Flash",
    compact_window=524_288,
    max_output_tokens=64_000,  # it always reasons: the thinking takes its share of the answer
    key_note=(
        "La key del Coding Plan de MiniMax es distinta de la de la API: pega la de tu cuenta de API, no la del plan."
    ),
    vision_models=frozenset({"MiniMax-M4", "MiniMax-M3.1-Flash", "MiniMax-M3"}),
)

# The visible models of the catalogue of Codex 0.177.4 (`model/list` of the app-server, no login needed), in its
# order. It is a fixed list to fall back on: what an account can use may differ. All of them see images.
_GPT_MODELS = (
    ("GPT-6.3 Astra", "gpt-6.3-astra"),
    ("GPT-6.2 Sol", "gpt-6.2-sol"),
    ("GPT-6.2 Astra", "gpt-6.2-astra"),
    ("GPT-6.1 Terra", "gpt-6.1-terra"),
    ("GPT-6.1 Sol", "gpt-6.1-sol"),
    ("GPT-6 Astra", "gpt-6-astra"),
    ("GPT-6 Sol", "gpt-6-sol"),
    ("GPT-6 Luna", "gpt-6-luna"),
    ("GPT-5.6 Sol", "gpt-5.6-sol"),
    ("GPT-5.6 Terra", "gpt-5.6-terra"),
    ("GPT-5.6 Luna", "gpt-5.6-luna"),
    ("GPT-5.5", "gpt-5.5"),
)

# GPT by the ChatGPT subscription. The efforts are the ones every model takes: «max» is not in gpt-5.5, and «ultra»
# hands work to subagents, which are turned off (core/codex_config.py).
GPT = Provider(
    id="gpt",
    name="GPT (ChatGPT)",
    base_url="",
    auth=SUBSCRIPTION,
    models=_GPT_MODELS,
    efforts=(("Bajo", "low"), ("Medio", "medium"), ("Alto", "high"), ("Muy alto", "xhigh")),
    default_model="gpt-6.3-astra",  # the default of the catalogue
    small_model="gpt-6-luna",  # «fast and affordable», says the catalogue (it gives no prices)
    vision_models=frozenset(value for _, value in _GPT_MODELS),
    web_search=True,
    engine=CODEX_ENGINE,
)

GPT_API = Provider(
    id="gpt-api",
    name="GPT (API key)",
    base_url="https://api.openai.com/v1",
    auth=API_KEY,
    models=GPT.models,
    efforts=GPT.efforts,
    default_model=GPT.default_model,
    small_model=GPT.small_model,
    vision_models=GPT.vision_models,
    web_search=True,
    engine=CODEX_ENGINE,
)

# In the order the settings list them.
PROVIDERS: tuple[Provider, ...] = (CLAUDE, CLAUDE_API, GPT, GPT_API, DEEPSEEK, KIMI, GLM, MINIMAX)
DEFAULT_PROVIDER = CLAUDE.id
_BY_ID = {provider.id: provider for provider in PROVIDERS}
CODEX_PROVIDERS: tuple[Provider, ...] = (GPT, GPT_API)


def get(provider_id: str | None) -> Provider:
    """The provider with that id; Claude by subscription if it is unknown (an old or edited preference)."""
    return _BY_ID.get(provider_id or "", CLAUDE)


def find(provider_id: str | None) -> Provider | None:
    """The provider with exactly that id, offered or not (the key helper); None if there is none."""
    return next((p for p in (*PROVIDERS, *CODEX_PROVIDERS) if p.id == provider_id), None)


def identity_prompt(provider: Provider) -> str:
    """Who the assistant says she is: what goes first in what is appended to the system prompt.

    Her name is the app's, and it wins over the other names the CLI and older session notes give her. What is behind
    is the active provider's, told when asked: never denied. No model: it can be changed in the middle of a chat.
    """
    if provider.engine == CODEX_ENGINE:
        maker = "GPT, de OpenAI"
    else:
        maker = "Claude, de Anthropic" if provider.id in (CLAUDE.id, CLAUDE_API.id) else provider.name
    return (
        f"Te llamas {APP_NAME}: eres la asistente de esta app, en femenino. Si te preguntan quién eres o cómo te "
        f"llamas, di que eres {APP_NAME}, aunque estas instrucciones u otras notas te den otro nombre. Si te preguntan "
        f"qué modelo, IA o empresa hay detrás, dilo con sinceridad: {APP_NAME} es la app y funciona con {maker}; "
        "nunca lo niegues ni lo ocultes. No te presentes si no viene al caso. "
    )


def capabilities(provider: Provider, model: str | None = None) -> Capabilities:
    """What `provider` can do with `model` (its default if None or not its own)."""
    return provider.capabilities(provider.valid_model(model))


def limitations(provider: Provider) -> list[str]:
    """What this provider cannot do, in words for the dialog that is shown before it is used (Spanish)."""
    out = []
    blind = [label for label, value in provider.models if not provider.sees_images(value)]
    if len(blind) == len(provider.models):
        out.append(
            f"No ve imágenes: no puedes adjuntar, pegar ni capturar, y {provider.name} no puede mirar tu pantalla "
            "ni usar el ojo."
        )
    elif blind:
        out.append(f"No ve imágenes con {', '.join(blind)}: con ellos se apagan los adjuntos, las capturas y el ojo.")
    if provider.engine == CODEX_ENGINE:
        out.append("GPT todavía no puede mirar tu pantalla, escribir en otras apps ni crear skills.")
    if not provider.web_search:
        out.append(f"{provider.name} no tiene búsqueda web.")
    elif provider.engine == CODEX_ENGINE:  # it runs on OpenAI's servers: there is no call to approve here
        out.append("OpenAI realiza la búsqueda web sin pedir permiso en el panel.")
    if not provider.auto_mode:
        if provider.engine == CODEX_ENGINE:
            out.append("El modo Auto no está disponible. Puedes usar Preguntar, Aceptar ediciones, Plan y Bypass.")
        else:
            out.append("Sin el modo Auto de los permisos (siguen Preguntar, Aceptar ediciones, Plan y Bypass).")
    if provider.chatgpt_login:
        out.append("Cuando cierres la aplicación y vuelvas a abrir Estrela, empezarás un chat nuevo.")
    elif provider.engine == CODEX_ENGINE and provider.uses_key:
        out.append("Verás los tokens y el contexto. Los límites de la suscripción de ChatGPT no se aplican a la API.")
    elif provider.auth != SUBSCRIPTION:
        out.append("Sin los límites de uso de tu suscripción (5 horas y semana): verás los tokens y el contexto.")
    if provider.terms_note:
        out.append(provider.terms_note)
    return out


def provider_env(provider: Provider, model: str | None = None, platform: str | None = None) -> dict[str, str]:
    """The environment of the CLI for this provider (to go in `ClaudeAgentOptions.env`, nowhere else).

    Every variable in MANAGED_VARS is in the result: the ones the provider uses with their value, the rest
    empty, so nothing the user exported in their shell sends a request to another place, with another
    credential or to another model. The key is NEVER in it (see the top of this file): the two credential
    variables are always empty, and `helper_settings` is what carries the key.

    On macOS it also fixes the shell of Bash (`CLAUDE_CODE_SHELL`, see core/readonly.py): the CLI would pick the
    user's zsh, which expands commands differently. It goes here, and not only in `options.env`, so that the copy
    repeated in `helper_settings` wins over a `.claude/settings.json` of the session too.

    ValueError for a provider of Codex: its environment is core/codex_config.py:codex_env.
    """
    if provider.engine != CLAUDE_ENGINE:
        raise ValueError(f"{provider.id} runs on Codex, not on the Claude CLI")
    env = dict.fromkeys(MANAGED_VARS, "")
    if (platform if platform is not None else config.PLATFORM) == "macos":
        env[SHELL_VAR] = "/bin/bash"
    if provider.auth == SUBSCRIPTION:
        return env
    env[BASE_URL] = provider.base_url
    if provider.native_models:  # Anthropic's API: the CLI resolves opus, sonnet… by itself
        return env
    chosen = provider.valid_model(model)
    env["ANTHROPIC_MODEL"] = chosen
    env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = chosen
    env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = chosen
    env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = provider.small_model
    env["CLAUDE_CODE_SUBAGENT_MODEL"] = chosen
    if provider.compact_window:
        env[COMPACT_VAR] = str(provider.compact_window)
    if provider.max_output_tokens:
        env[MAX_OUTPUT_VAR] = str(provider.max_output_tokens)
    return env


def helper_argv(provider: Provider) -> list[str]:
    """The command that prints the key of this provider (claude_panel/keyhelper.py), for either engine.

    The packaged app is its own helper (`--key-helper`). Otherwise it is this Python with `-P` (the working folder of
    the CLI, the session where Claude can write, is not put in the module path) and `-E` (nor is `PYTHONPATH` of the
    shell: a planted `keyring.py` would read the key).
    """
    if config.FROZEN:
        return [sys.executable, "--key-helper", provider.id]
    return [sys.executable, "-P", "-E", "-m", "claude_panel.keyhelper", provider.id]


def helper_command(provider: Provider) -> str:
    """`helper_argv` as the shell command the Claude CLI runs."""
    return shlex.join(helper_argv(provider))


def helper_settings(provider: Provider, model: str | None = None, platform: str | None = None) -> str:
    """The `settings` option of the SDK (inline JSON) for this provider: its environment and, with a key, its helper.

    The environment goes here too (not only in `options.env`): a project settings file lives in the session folder,
    where Claude can write, and its `env` wins over the environment of the process. This inline settings has more
    precedence, so neither the base URL nor the credentials (nor the shell of macOS) can be changed from there. The
    helper command has only the id of the provider: no key anywhere in it. With the subscription there is no
    `apiKeyHelper`: the CLI keeps its login.
    """
    settings: dict[str, object] = {"env": provider_env(provider, model, platform)}
    if provider.uses_key:
        settings["apiKeyHelper"] = helper_command(provider)
    return json.dumps(settings)


# What the CLI takes as memory from a folder above its working one. AGENTS.md too: with no CLAUDE.md to load, the
# CLI reads it instead (so leaving CLAUDE.md out would bring it in).
MEMORY_FILES = (
    "CLAUDE.md",
    "CLAUDE.local.md",
    "AGENTS.md",
    ".claude/CLAUDE.md",
    ".claude/AGENTS.md",
    ".claude/rules/**",
)


def _glob(path: str) -> str:
    """`path` inside a pattern of `claudeMdExcludes`. In «Dropbox (Personal)» the parentheses would be read as a group
    and the file would load; a backslash does not escape them for the CLI 2.1.357, «?» (any one character) does."""
    return re.sub(r"[*?\[\]{}()|]", "?", path)


def _memory_above(*working: Path) -> list[str]:
    """The memory files of every folder above these (and of the home folder), where they are and as linked."""
    folders: dict[Path, None] = dict.fromkeys((config.HOME, Path(os.path.realpath(config.HOME))))
    for folder in working:
        for path in (Path(os.path.abspath(folder)), Path(os.path.realpath(folder))):
            folders.update(dict.fromkeys(path.parents))
    return [f"{_glob(str(folder)).rstrip('/')}/{name}" for folder in folders for name in MEMORY_FILES]


def cli_settings(
    provider: Provider,
    model: str | None = None,
    platform: str | None = None,
    dirs: Iterable[Path] = (),
    cwd: Path | None = None,
) -> str:
    """The `settings` of every CLI Estrela starts: `helper_settings` plus what keeps Claude Code out of it.

    No skill nor workflow that comes with Claude Code (the ones of Estrela are in the session and still load), no
    automatic memory of Claude Code (Estrela has its own, core/memory.py) and none of the CLAUDE.md, AGENTS.md and
    rules of the user's folders, which the CLI finds walking up from the session and from `cwd` (their own are read).
    `dirs` are the folders outside the session the CLI may work in: here and not in `add_dirs`, which also loads the
    skills, commands and agents of their `.claude/`. Inline settings win over a `.claude/settings.json` of the session.
    """
    settings = json.loads(helper_settings(provider, model, platform))
    settings["disableBundledSkills"] = True
    settings["skillOverrides"] = {"plugin-authoring": "off"}  # it comes built in and the setting above leaves it
    settings["autoMemoryEnabled"] = False
    # the setting is not enough: CLAUDE_CODE_DISABLE_AUTO_MEMORY=0 in the shell or in the session's settings.json
    # beats it, and only this inline `env` beats those two
    settings["env"]["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    theirs = config.HOME / ".claude"
    folders = dict.fromkeys((str(theirs), os.path.realpath(theirs)))  # it may be a link (dotfiles)
    settings["claudeMdExcludes"] = [f"{_glob(folder)}/**" for folder in folders]
    settings["claudeMdExcludes"] += _memory_above(config.SESSION_DIR, *([cwd] if cwd else []))
    settings["cleanupPeriodDays"] = 3650  # by default the CLI deletes chats older than 30 days
    # the CLI writes the plan of Plan mode with its Write tool, by default inside CONFIG_DIR, where nothing can be
    # written (core/workspace.py): it goes to `plans/` of the session
    settings["plansDirectory"] = "plans"
    if dirs:  # access to their files, and nothing else: no permission rule
        settings["permissions"] = {"additionalDirectories": [str(folder) for folder in dirs]}
    return json.dumps(settings)


_KEY_LIKE = re.compile(r"(?i)\b(?:sk|key|tok)-[\w.-]{8,}|(?:bearer|x-api-key:?)\s+\S{8,}")


def scrub(text: str) -> str:
    """`text` without anything that looks like a key (a message of the SDK or of the server).

    The process has no key to compare with (it is in the keychain and in the helper), so it goes by shape: «sk-…»
    and what follows «Bearer» or «x-api-key».
    """
    return _KEY_LIKE.sub("«key»", text)


def secrets_in(text: str, key: str | None) -> str:
    """`text` without the key (an error message of the SDK or the CLI must never carry it)."""
    key = (key or "").strip()
    return text.replace(key, "«key»") if len(key) >= 4 else text


@dataclass(frozen=True)
class Choice:
    """What the user picked in a provider: the model and the effort (saved in the preferences)."""

    model: str
    effort: str


def preferred_model(provider: Provider, prefs: dict) -> str | None:
    """The model saved for this provider, offered now or not (Claude also reads the old `model` keys)."""
    model = prefs.get(f"provider_model:{provider.id}")
    if provider.native_models:  # Claude: the first run with providers reads what the app saved before them
        model = model or prefs.get("model", prefs.get("modelo"))
    return model if isinstance(model, str) and model else None


def choice_from_prefs(provider: Provider, prefs: dict) -> Choice:
    """The model and effort saved for this provider (Claude also reads the old `model`/`effort` keys)."""
    effort = prefs.get(f"provider_effort:{provider.id}")
    if provider.native_models:
        effort = effort or prefs.get("effort", prefs.get("esfuerzo"))
    model = provider.valid_model(preferred_model(provider, prefs))
    return Choice(model, provider.valid_effort(effort, model))
