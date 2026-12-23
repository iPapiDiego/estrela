"""The list of models of each provider, kept up to date without updating Estrela. No Qt and no SDK here.

Where each list comes from: Claude, from the CLI that is already connected (`from_claude`); GPT, from `model/list` of
Codex (`from_codex`); DeepSeek, Kimi and MiniMax, from their own endpoint (`fetch`); GLM has none. The lists of the
CLI and of Codex replace the factory one (core/providers.py); the ones asked by HTTP only add to it, because the ids
the app uses may not be listed. What was last seen is kept in CACHE_DIR/models.json (never a key), so the app starts
with it.

Everything that comes from outside is checked before it is used: the id of a model ends up in the environment and the
settings of the CLI.
"""

import contextlib
import dataclasses
import json
import re
import threading
import time
from collections.abc import Callable, Iterable

from claude_panel import config
from claude_panel.core import providers
from claude_panel.core.fileio import write_text_atomic
from claude_panel.system import secrets

MAX_MODELS = 40
MAX_LABEL = 40
MAX_BYTES = 1024 * 1024  # of an answer or of the cache: a real one is a few KB
TIMEOUT_S = 15
TTL_S = 24 * 3600  # a list asked by HTTP is asked again after this
_ID = re.compile(r"[A-Za-z0-9._:-]{1,80}")
_EFFORT = re.compile(r"[a-z]{1,16}")

# Where each HTTP list is, always the provider's own host (not under the /anthropic of the chat, but for MiniMax)
LIST_URLS = {
    providers.DEEPSEEK.id: "https://api.deepseek.com/models",
    providers.KIMI.id: "https://api.moonshot.ai/v1/models",
    providers.MINIMAX.id: "https://api.minimax.io/anthropic/v1/models",
}
# The chat models of each list: they also carry older families, embeddings and models of others
_CHAT_IDS = {
    providers.DEEPSEEK.id: re.compile(r"deepseek-"),
    providers.KIMI.id: re.compile(r"kimi-k\d"),
    providers.MINIMAX.id: re.compile(r"MiniMax-M\d"),
}

_lock = threading.Lock()  # both bridges and the threads of `refresh` write the cache
_read: tuple = (None, {})  # (which file it was: path, time, size; its content)
_asked: dict[tuple, float] = {}  # (cache file, provider) -> when it was asked by HTTP: a failure waits a day too


@dataclasses.dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str
    images: bool | None = None  # None: the provider does not say
    efforts: tuple[str, ...] | None = None


def _info(model, label, images=None, efforts=None) -> ModelInfo | None:
    """A model as it came from outside, checked; None if its id is not one to use."""
    if not isinstance(model, str) or not _ID.fullmatch(model):
        return None
    label = "".join(c for c in label if c.isprintable() and c not in "<>").strip() if isinstance(label, str) else ""
    label = label or model
    if len(label) > MAX_LABEL:
        label = label[: MAX_LABEL - 1].rstrip() + "…"
    if isinstance(efforts, list | tuple):
        efforts = tuple(e for e in efforts[:16] if isinstance(e, str) and _EFFORT.fullmatch(e)) or None
    else:
        efforts = None
    return ModelInfo(model, label, images if isinstance(images, bool) else None, efforts)


def _collect(infos: Iterable[ModelInfo | None]) -> list[ModelInfo]:
    """The good ones, each id once, up to MAX_MODELS."""
    found: dict[str, ModelInfo] = {}
    for info in infos:
        if info is not None:
            found.setdefault(info.id, info)
            if len(found) == MAX_MODELS:
                break
    return list(found.values())


def _entries(data) -> list[dict]:
    return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []


# ------------------------------------------------------------ what each one says
def _claude_name(resolved) -> str:
    """«claude-opus-5-6» → «Opus 5.6», without the date of «claude-haiku-4-5-20251001»; "" if it is not one."""
    if not isinstance(resolved, str) or not resolved.startswith("claude-"):
        return ""
    parts = resolved.removeprefix("claude-").split("[")[0].split("-")
    words = [part.capitalize() for part in parts if not part.isdigit()]
    numbers = [part for part in parts if part.isdigit() and len(part) < 8]
    return " ".join([*words, ".".join(numbers)]).strip()


def from_claude(models) -> list[ModelInfo]:
    """`get_server_info()["models"]` of the Claude CLI: its aliases (not «default» nor full ids)."""

    def info(entry: dict) -> ModelInfo | None:
        value = entry.get("value")
        if not isinstance(value, str) or value == "default" or value.startswith("claude-"):
            return None
        # the label is the version it resolves to: `displayName` changes from one session to another
        name = _claude_name(entry.get("resolvedModel")) or entry.get("displayName")
        return _info(value, name, True, entry.get("supportedEffortLevels"))  # every model of Claude sees images

    return _collect(map(info, _entries(models)))


def from_codex(data) -> list[ModelInfo]:
    """`data` of `model/list` of the app-server, without the hidden ones."""

    def info(entry: dict) -> ModelInfo | None:
        if entry.get("hidden"):
            return None
        modalities = entry.get("inputModalities")
        return _info(
            entry.get("model") or entry.get("id"),
            entry.get("displayName"),
            "image" in modalities if isinstance(modalities, list) else None,
            [each.get("reasoningEffort") for each in _entries(entry.get("supportedReasoningEfforts"))],
        )

    return _collect(map(info, _entries(data)))


def from_http(provider: providers.Provider, payload) -> list[ModelInfo]:
    """The answer of the list of DeepSeek, Kimi or MiniMax: only their chat models."""
    wanted = _CHAT_IDS.get(provider.id)
    if wanted is None or not isinstance(payload, dict):
        return []

    def info(entry: dict) -> ModelInfo | None:
        model = entry.get("id")
        if not isinstance(model, str) or not wanted.match(model):
            return None
        outputs = entry.get("output_modalities")
        if isinstance(outputs, list) and "text" not in outputs:
            return None
        inputs, effort = entry.get("input_modalities"), entry.get("effort")
        name = entry.get("name") or entry.get("display_name")
        if not isinstance(name, str) or not name.strip():  # «kimi-k4-turbo» → «Kimi K4 Turbo»
            brand = provider.name
            name = " ".join(
                brand if word.lower() == brand.lower() else word[:1].upper() + word[1:] for word in model.split("-")
            )
        return _info(
            model,
            name,
            "image" in inputs if isinstance(inputs, list) else entry.get("supports_image_in"),
            effort.get("supported_levels") if isinstance(effort, dict) else None,
        )

    return _collect(map(info, _entries(payload.get("data"))))


# ------------------------------------------------------------ the provider with its list
def merge(provider: providers.Provider, infos) -> providers.Provider:
    """A copy of the factory `provider` with this list; `provider` itself if the list has nothing usable.

    The default, the small model and the context are never taken from outside: the default only changes when the
    list no longer has it.
    """
    listed = {
        info.id: info
        for info in _collect(
            _info(i.id, i.label, i.images, i.efforts) if isinstance(i, ModelInfo) else None for i in infos
        )
    }
    if not listed:
        return provider
    replaces = provider.native_models or provider.engine == providers.CODEX_ENGINE  # the CLI's and Codex's lists
    factory = {} if replaces else {value: label for label, value in provider.models}
    ids = list(dict.fromkeys([*factory, *listed]))
    seen = set()
    for model in ids:
        images = listed[model].images if model in listed else None
        if provider.sees_images(model) if images is None else images:  # silent: what the factory says
            seen.add(model)
    return dataclasses.replace(
        provider,
        models=tuple((factory.get(model) or listed[model].label, model) for model in ids),
        default_model=provider.default_model if provider.default_model in ids else ids[0],
        vision_models=frozenset(seen),
        model_efforts=tuple((info.id, info.efforts) for info in listed.values() if info.efforts),
    )


# ------------------------------------------------------------ the cache
def _path():
    return config.CACHE_DIR / "models.json"


def _cache() -> dict:
    """The cache file, read again only when it changed (at start, and after a `save`); {} if missing or damaged."""
    global _read
    path = _path()
    try:
        stat = path.stat()
        mark = (path, stat.st_mtime_ns, stat.st_size)
        if mark != _read[0]:
            data = json.loads(path.read_bytes()) if stat.st_size <= MAX_BYTES else {}
            _read = (mark, data if isinstance(data, dict) else {})
    except (OSError, ValueError, RecursionError):
        return {}
    return _read[1]


def _saved(provider_id: str) -> tuple[float, list[ModelInfo]]:
    """(when it was saved, the list) of a provider, checked again: the file could have been edited."""
    entry = _cache().get(provider_id)
    if not isinstance(entry, dict):
        return 0.0, []
    at = entry.get("at")
    models = _collect(
        _info(e.get("id"), e.get("label"), e.get("images"), e.get("efforts")) for e in _entries(entry.get("models"))
    )
    return at if isinstance(at, float) else 0.0, models  # a huge int would not subtract


def load(provider: providers.Provider) -> providers.Provider:
    """The factory `provider` with the last list seen (no network: the window needs it before the preferences)."""
    return merge(provider, _saved(provider.id)[1])


def is_known(provider: providers.Provider) -> bool:
    """Whether `load` already says all that is offered: there is a saved list, or the provider gives none. If not,
    the factory list alone may lack a newer model: the live one is still to come."""
    asked = provider.native_models or provider.engine == providers.CODEX_ENGINE or provider.id in LIST_URLS
    return bool(_saved(provider.id)[1]) or not asked


def is_stale(provider_id: str) -> bool:
    at, models = _saved(provider_id)
    return not models or not 0 <= time.time() - at < TTL_S


def save(provider_id: str, infos: list[ModelInfo]) -> None:
    """Keep the list of a provider (never a key); an empty one is not kept. OSError if it cannot be written."""
    if not infos:
        return
    with _lock:
        if _saved(provider_id)[1] == list(infos) and not is_stale(provider_id):
            return  # nothing new: a connection does not write the disk
        entry = {"at": time.time(), "models": [dataclasses.asdict(info) for info in infos]}
        write_text_atomic(_path(), json.dumps(_cache() | {provider_id: entry}, ensure_ascii=False))


# ------------------------------------------------------------ the lists asked by HTTP
def fetch(provider: providers.Provider, key: str, timeout: float = TIMEOUT_S) -> list[ModelInfo]:
    """Ask a provider for its list with its key; [] if it has none to ask or anything goes wrong. Blocks.

    The key goes only to the address in LIST_URLS, with no redirect followed and the TLS of key_check.py. Nothing is
    raised nor logged: an error could repeat the key.
    """
    url = LIST_URLS.get(provider.id)
    if url is None or not key:
        return []
    headers = {"user-agent": f"claude-panel/{config.VERSION}"}
    if provider.id == providers.MINIMAX.id:
        headers["x-api-key"] = key
    else:
        headers["authorization"] = f"Bearer {key}"
    # here, not at the top: the window imports this module at start and urllib is only for who is asked by HTTP
    import urllib.error
    import urllib.request

    from claude_panel.core import key_check

    try:
        with key_check.opener().open(urllib.request.Request(url, headers=headers), timeout=timeout) as answer:
            body = answer.read(MAX_BYTES + 1)
        return from_http(provider, json.loads(body)) if len(body) <= MAX_BYTES else []
    except urllib.error.HTTPError as error:
        error.close()
        return []
    except Exception:  # noqa: BLE001 - no network, a cut or odd answer, a key that is no header: there is no list
        return []


def refresh(provider: providers.Provider, on_models: Callable[[str, list], None]) -> None:
    """If the HTTP list of `provider` is a day old, ask for it in a thread, keep it and give it to
    `on_models(provider_id, infos)` (from that thread). At most once a day, whatever the outcome.

    A daemon thread, not the loop's executor: closing the app does not wait for a provider that does not answer.
    """
    if provider.id in LIST_URLS:
        threading.Thread(target=_refresh, args=(provider, on_models), daemon=True, name="model-list").start()


def _refresh(provider: providers.Provider, on_models: Callable[[str, list], None]) -> None:
    with _lock:
        mark = (_path(), provider.id)
        if not is_stale(provider.id) or time.time() - _asked.get(mark, 0.0) < TTL_S:
            return
        _asked[mark] = time.time()
    try:
        key = (secrets.get_key(provider.id) or "").strip()
    except secrets.SecretsError:
        key = ""
    if not key:
        _asked.pop(mark, None)  # nothing was asked: with a key, it is
        return
    infos = fetch(provider, key)
    if not infos:
        return
    with contextlib.suppress(OSError):
        save(provider.id, infos)
    with contextlib.suppress(RuntimeError):  # the bridge that wanted it is gone
        on_models(provider.id, infos)
