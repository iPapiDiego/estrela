"""Doubles for the tests of «Lista de modelos siempre al día» (test_model_catalog.py and test_models_window.py): the
list the Claude CLI gives, a Codex that answers model/list and the endpoints of the providers.

Nothing here reaches the network: the connections of http.client are replaced, so a request is written down and
answered from memory. No key of whoever runs the tests is read (the keychain of conftest is in memory).
"""

import http.client
import importlib
import io
import json
import socket
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import pytest

from claude_panel import config
from codex_harness import Fake
from conftest import program

KEY = "sk-test-0123456789"
HOSTS = {"deepseek": "api.deepseek.com", "kimi": "api.moonshot.ai", "minimax": "api.minimax.io"}
PATHS = {"deepseek": "/models", "kimi": "/v1/models", "minimax": "/anthropic/v1/models"}
TESTS_DIR = Path(__file__).parent


def catalog():
    """The module under test, imported when a test asks: without it, that test fails and the rest are collected."""
    return importlib.import_module("claude_panel.core.model_catalog")


def effort_values(provider, model: str) -> list[str]:
    """The efforts a model takes, as values (`efforts_for` may give them alone or with their label)."""
    return [each[1] if isinstance(each, (tuple, list)) else each for each in provider.efforts_for(model)]


@pytest.fixture(autouse=True)
def model_cache(monkeypatch, tmp_path):
    """Each test has its own cache of models; gives the path of its file."""
    folder = tmp_path / "model-cache"
    try:
        module = catalog()
    except ImportError:
        module = None
    monkeypatch.setattr(config, "CACHE_DIR", folder)
    for name, value in list(vars(module).items() if module else []):  # a path computed when it was imported
        if isinstance(value, Path) and value.name == "models.json":
            monkeypatch.setattr(module, name, folder / "models.json")
        elif name == "CACHE_DIR":
            monkeypatch.setattr(module, name, folder)
    return folder / "models.json"


def later(monkeypatch, hours: float) -> None:
    """The clock of the wall moves on: what was saved until now is `hours` old."""
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + hours * 3600)


# ------------------------------------------------------------ the providers' endpoints
@dataclass
class Request:
    scheme: str
    host: str
    port: int
    method: str
    path: str
    headers: dict
    thread: threading.Thread


class _Socket:
    """What http.client writes to and reads from."""

    def __init__(self, net: "Net", scheme: str, host: str, port: int):
        self.net, self.scheme, self.host, self.port = net, scheme, host, port
        self.sent = b""

    def sendall(self, data) -> None:
        self.sent += bytes(data)

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self.net.respond(self))

    def settimeout(self, timeout) -> None:
        pass

    def setsockopt(self, *args) -> None:
        pass

    def close(self) -> None:
        pass


class Net:
    """The servers of the providers: what each host answers and what it was asked."""

    def __init__(self):
        self.requests: list[Request] = []
        self.answers: dict[str, tuple] = {}  # host -> (status, reason, headers, body)
        self.gates: dict[str, threading.Event] = {}  # host -> its answer waits until this is set
        self.down: Exception | None = None  # raised when connecting

    def answer(self, provider_or_host: str, payload, status: int = 200, headers=None, reason: str = "OK") -> None:
        host = HOSTS.get(provider_or_host, provider_or_host)
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.answers[host] = (status, reason, headers or {}, body)

    def hold(self, provider_id: str) -> threading.Event:
        gate = self.gates[HOSTS[provider_id]] = threading.Event()
        return gate

    def release(self) -> None:
        for gate in self.gates.values():
            gate.set()

    def to(self, provider_id: str) -> list[Request]:
        return [each for each in self.requests if each.host == HOSTS[provider_id]]

    def respond(self, sock: _Socket) -> bytes:
        head = sock.sent.split(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
        method, path, _version = head[0].split(" ", 2)
        headers = {name.lower(): value.strip() for name, value in (line.split(":", 1) for line in head[1:])}
        self.requests.append(
            Request(sock.scheme, sock.host, sock.port, method, path, headers, threading.current_thread())
        )
        if sock.host in self.gates:
            self.gates[sock.host].wait(30)
        status, reason, extra, body = self.answers.get(sock.host, (404, "Not Found", {}, b"{}"))
        lines = [f"HTTP/1.1 {status} {reason}", f"Content-Length: {len(body)}", "Connection: close"]
        lines += [f"{name}: {value}" for name, value in extra.items()]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


@pytest.fixture
def net(monkeypatch):
    fake = Net()

    def connect(connection, scheme):
        if fake.down is not None:
            raise fake.down
        connection.sock = _Socket(fake, scheme, connection.host, connection.port)

    # the method, not the class: http.client names its own classes in their `super()` calls
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", lambda self: connect(self, "https"))
    monkeypatch.setattr(http.client.HTTPConnection, "connect", lambda self: connect(self, "http"))
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    resolve = socket.getaddrinfo

    def no_providers(host, *args, **kwargs):  # if something goes around http.client, it still does not get out
        if str(host) in HOSTS.values():
            raise OSError(f"una prueba no habla con {host}")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", no_providers)
    yield fake
    fake.release()


# ------------------------------------------------------------ what each one lists
DEEPSEEK_LIST = {
    "object": "list",
    "data": [
        {
            "id": "deepseek-v5",
            "name": "DeepSeek V5",
            "input_modalities": ["text", "image"],
            "output_modalities": ["text"],
            "context_window": 1_048_576,
            "effort": {"supported_levels": ["low", "high"], "default_level": "high"},
        },
        {"id": "deepseek-v5-mini", "output_modalities": ["text"]},
        {"id": "deepseek-paint", "output_modalities": ["image"]},
        {"id": "other-model", "output_modalities": ["text"]},
    ],
}
KIMI_LIST = {
    "object": "list",
    "data": [
        {"id": "kimi-k4", "context_length": 262_144, "supports_image_in": True},
        {"id": "kimi-k4-turbo", "supports_image_in": False},
        {"id": "moonshot-v1-8k"},
        {"id": "kimi-latest"},
        {"id": "kimi-embedding-2"},
    ],
}
MINIMAX_LIST = {
    "data": [
        {"id": "MiniMax-M5", "display_name": "MiniMax M5", "type": "model"},
        {"id": "DeepSeek-Flash", "display_name": "DeepSeek-Flash", "type": "model"},
        {"id": "MiniMax-Text-02", "display_name": "MiniMax Text 02", "type": "model"},
        {"id": "abab6.5s", "display_name": "abab", "type": "model"},
    ],
    "first_id": "MiniMax-M5",
    "last_id": "abab6.5s",
    "has_more": False,
}
# provider -> (what it lists, the new model in it, what of that list must never be offered)
HTTP_CASES = {
    "deepseek": (DEEPSEEK_LIST, "deepseek-v5", ["deepseek-paint", "other-model"]),
    "kimi": (KIMI_LIST, "kimi-k4", ["moonshot-v1-8k", "kimi-latest", "kimi-embedding-2"]),
    "minimax": (MINIMAX_LIST, "MiniMax-M5", ["DeepSeek-Flash", "MiniMax-Text-02", "abab6.5s"]),
}


def cli_model(value: str, resolved: str, name: str, efforts=("low", "medium", "high", "xhigh", "max")) -> dict:
    """An entry of `get_server_info()["models"]` of the Claude CLI."""
    entry = {"value": value, "resolvedModel": resolved, "displayName": name, "description": f"{name} · para probar"}
    if efforts:
        entry |= {"supportsEffort": True, "supportedEffortLevels": list(efforts), "supportsAutoMode": True}
    return entry


CLI_LIST = [
    cli_model("default", "claude-opus-5-6", "Default (recommended)"),
    cli_model("opus", "claude-opus-5-6", "Opus"),
    cli_model("fable", "claude-fable-5-2", "Fable"),
    cli_model("sonnet", "claude-sonnet-5-6", "Sonnet", efforts=("low", "medium", "high")),
    cli_model("haiku", "claude-haiku-5-5", "Haiku", efforts=()),
    cli_model("mythos", "claude-mythos-6", "Mythos"),
    cli_model("claude-opus-5", "claude-opus-5", "Opus 5"),
]
CLI_IDS = ["opus", "fable", "sonnet", "haiku", "mythos"]


class CLI:
    """The Claude CLI as the bridge sees it: `client` goes where ClaudeSDKClient was."""

    def __init__(self):
        self.models = CLI_LIST  # an Exception is raised; None: the CLI gives no information at all
        self.made: list = []
        cli = self

        class Client:
            def __init__(self, options):
                self.options, self.disconnected, self.model_calls = options, False, []
                cli.made.append(self)

            async def connect(self):
                pass

            async def disconnect(self):
                self.disconnected = True

            async def get_server_info(self):
                if isinstance(cli.models, Exception):
                    raise cli.models
                return None if cli.models is None else {"commands": [], "models": cli.models}

            async def set_model(self, model):
                self.model_calls.append(model)

            async def set_permission_mode(self, mode):
                pass

            async def get_context_usage(self):
                raise RuntimeError("no gauge in the tests")

        self.client = Client


def codex_model(model: str, name: str, efforts=("low", "medium", "high", "xhigh"), images=True, hidden=False) -> dict:
    """An entry of model/list of the app-server. `images` None: it does not say."""
    entry = {
        "id": model,
        "model": model,
        "displayName": name,
        "description": "",
        "hidden": hidden,
        "isDefault": False,
        "supportedReasoningEfforts": [{"reasoningEffort": each, "description": ""} for each in efforts],
        "defaultReasoningEffort": "medium",
    }
    if images is not None:
        entry["inputModalities"] = ["text", "image"] if images else ["text"]
    return entry


CODEX_LIST = [
    codex_model("gpt-7-nova", "GPT-7 Nova", efforts=("low", "medium", "high", "xhigh", "max", "ultra", "persistent")),
    codex_model("gpt-6.3-astra", "GPT-6.3 Astra"),
    codex_model("gpt-7-mini", "GPT-7 Mini", efforts=("low", "medium"), images=False),
    codex_model("gpt-7-secret", "GPT-7 Secret", hidden=True),
]
CODEX_IDS = ["gpt-7-nova", "gpt-6.3-astra", "gpt-7-mini"]

# tests/fake_codex.py with one method more; `models`, `modelListError` and `modelListSilent` go in its script.
_CODEX_WITH_MODELS = """
import sys

sys.path.insert(0, {tests!r})
import fake_codex


def model_list(server, message):
    plan = fake_codex.script()
    if plan.get("modelListSilent"):
        return
    if plan.get("modelListError"):
        server.fail(message, plan["modelListError"])
    else:
        server.reply(message, plan.get("modelList", {{"data": plan.get("models", []), "nextCursor": None}}))


fake_codex.METHODS["model/list"] = model_list
fake_codex.main()
"""


class ModelsCodex(Fake):
    """The Fake of codex_harness.py with a Codex that answers model/list."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        runner = tmp_path / "codex_with_models.py"
        runner.write_text(_CODEX_WITH_MODELS.format(tests=str(TESTS_DIR)))
        self.codex = Path(program(tmp_path / "bin" / "codex", f'exec "{sys.executable}" "{runner}" "$@"'))
