"""CodexBridge with the installed Codex: a real `codex app-server` with our config, in a CODEX_HOME of its own, against
a Responses API of our own on localhost. Nothing reaches OpenAI and no real key is read: the key helper is replaced by a
command that prints a fake one. Skipped without Codex."""

import asyncio
import dataclasses
import json
import os
import pwd
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtGui import QImage

from claude_panel import config
from claude_panel.core import chat_providers, codex_bridge, providers
from claude_panel.core.codex_bridge import CodexBridge
from claude_panel.core.images import prepare_image
from claude_panel.core.memory import MemoryStore
from claude_panel.core.tools import summarize_tool, with_context
from claude_panel.system import codex_cli
from codex_harness import Chat, stop_bridge
from conftest import wait_for
from test_memory_window import make_window  # noqa: F401 - fixture

CODEX = codex_cli.find_codex()
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(CODEX is None or not codex_cli.is_supported(codex_cli.version(CODEX)), reason="sin Codex"),
]
FAKE_KEY = "sk-test-falsa-0123456789"
MODEL = "gpt-5.5"  # it calls its tools directly (the newest ones write JavaScript that calls them)


class Api(BaseHTTPRequestHandler):
    """The model: it asks for the command of the script once, and when it has its result it says «fin»."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(404)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.bodies.append(body)
        self.server.authorizations.add(self.headers.get("authorization"))
        items = body["input"]
        # the items since the last message of the user: has the call of this turn been answered?
        users = [i for i, item in enumerate(items) if item.get("type") == "message" and item.get("role") == "user"]
        answered = any(item.get("type", "").endswith("_call_output") for item in items[users[-1] + 1 :])
        number = len(self.server.bodies)
        if answered or self.server.command is None:
            done = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "fin"}]}
        else:
            done = {"type": "function_call", "name": "exec_command", "call_id": f"call-{number}"}
            done["arguments"] = json.dumps({"cmd": self.server.command})
        done["id"] = f"item-{number}"
        usage = {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18}
        streamed = []
        if done["type"] == "message":
            streamed = [
                {"type": "response.output_item.added", "output_index": 0, "item": {**done, "content": []}},
                {"type": "response.output_text.delta", "item_id": done["id"], "output_index": 0, "content_index": 0},
            ]
            streamed[1]["delta"] = "fin"
        events = [
            {"type": "response.created", "response": {"id": f"resp-{number}"}},
            *streamed,
            {"type": "response.output_item.done", "output_index": 0, "item": done},
            {"type": "response.completed", "response": {"id": f"resp-{number}", "usage": usage}},
        ]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def api():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    server.bodies, server.authorizations, server.command = [], set(), "true"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def local_provider(api, tmp_path, monkeypatch, keychain):
    local = dataclasses.replace(providers.GPT_API, base_url=f"http://127.0.0.1:{api.server_port}/v1")
    monkeypatch.setattr(providers, "CODEX_PROVIDERS", (providers.GPT, local))
    # the offered one too: `find` looks there first
    monkeypatch.setattr(providers, "PROVIDERS", tuple(local if p.id == local.id else p for p in providers.PROVIDERS))
    monkeypatch.setitem(providers._BY_ID, local.id, local)
    assert providers.find("gpt-api").base_url == local.base_url, "it would reach OpenAI"  # before any process
    key_file = tmp_path / "key"  # read by the helper: the key must not be in the config.toml of the test either
    key_file.write_text(FAKE_KEY)
    helper = [sys.executable, "-c", f"print(open({str(key_file)!r}).read(), end='')"]
    monkeypatch.setattr(providers, "helper_argv", lambda provider: helper)
    keychain.put("gpt-api", FAKE_KEY)
    monkeypatch.setattr(codex_cli, "find_codex", lambda: CODEX)
    monkeypatch.setattr(config, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(config, "CODEX_HOME", tmp_path / "codex-home")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    return local


@pytest.fixture
def chat(local_provider):
    chat = Chat(codex_bridge.CodexBridge(MODEL, "low", provider="gpt-api"), None)
    yield chat
    stop_bridge(chat.bridge)


def test_window_sends_an_image_with_the_default_model(api, local_provider, make_window, monkeypatch):  # noqa: F811
    """Use the installed app-server all the way from the window to the local Responses API and back."""
    api.command = None
    monkeypatch.setattr(codex_bridge, "CodexBridge", CodexBridge)  # make_window replaces both bridges
    win = make_window()
    monkeypatch.setattr(win, "_notify", lambda *_: None)
    win._ensure_bridge()
    win._switch_provider(local_provider.id)
    bridge = win.bridge
    try:
        assert wait_for(lambda: win._key_state is True)
        image = QImage(32, 32, QImage.Format_ARGB32)
        image.fill(0xFF336699)
        win.send("¿Qué color ves?", [prepare_image(image)])
        assert wait_for(lambda: not win.composer.busy, 20)
        assert [reply.raw for reply in win.chat._replies()] == ["fin"]
        assert win.usage.tokens.tokens.output == 7
        assert chat_providers.load() == {bridge.session_id: local_provider.id}
        body = api.bodies[0]
        assert body["model"] == local_provider.default_model
        content = [part for item in body["input"] if item.get("role") == "user" for part in item["content"]]
        assert any(part["type"] == "input_text" and "¿Qué color ves?" in part["text"] for part in content)
        assert any(part["type"] == "input_image" and part["image_url"].startswith("data:image/") for part in content)
        win._switch_provider("claude")
        assert not list(win.chat._replies())
        assert wait_for(lambda: bridge.stopped, 20)
    finally:
        if not bridge.stopped:
            bridge.retire()
            assert wait_for(lambda: bridge.stopped, 20)


@pytest.mark.parametrize("allowed", [False, True])
def test_a_command_runs_only_if_the_user_allows_it(api, chat, allowed):
    target = config.SESSION_DIR / "creado.txt"
    api.command = f"touch {target}"
    chat.answer = allowed
    assert chat.turn("crea el archivo") == "", chat.seen
    cards = chat.of("permission_requested")
    assert [(title, detail) for _, title, detail in cards] == [("Estrela quiere usar Bash", f"touch {target}")]
    assert target.exists() is allowed
    assert "".join(a[0] for a in chat.of("text_delta")) == "fin"
    assert [a[0] for a in chat.of("tool_used")] == [summarize_tool("Bash", {"command": f"touch {target}"})]
    assert chat.of("token_usage")[-1][0].output == 14  # the two answers of the model
    assert len(api.bodies) >= 2  # the result, or the refusal, went back to the model
    assert api.authorizations == {f"Bearer {FAKE_KEY}"}  # the helper gave it
    for path in config.CODEX_HOME.rglob("*"):
        assert not path.is_file() or FAKE_KEY.encode() not in path.read_bytes(), path


def test_it_is_taken_up_again_with_thread_resume_and_still_asks(api, chat):
    api.command = f"touch {config.SESSION_DIR / 'no.txt'}"
    chat.answer = False
    assert chat.turn("uno") == ""
    thread = chat.bridge.session_id
    chat.bridge.suspend()
    assert chat.turn("dos") == "", chat.seen
    assert chat.bridge.session_id == thread
    assert len(chat.of("permission_requested")) == 2
    assert not (config.SESSION_DIR / "no.txt").exists()


def test_a_chat_codex_does_not_have_goes_on_in_a_new_one(api, chat):
    """The id of a chat of another computer, or of a CODEX_HOME that was deleted."""
    lost = "01234567-89ab-7cde-8f01-23456789abcd"
    chat.bridge.resume(lost)
    chat.answer = True
    assert chat.turn("hola") == "", chat.seen
    assert chat.bridge.session_id not in (None, lost)
    assert chat.of("session_changed") == [(chat.bridge.session_id,)]
    assert chat.of("warning") == [("No encontré tu chat anterior con GPT: empiezo uno nuevo.",)]


def test_in_bypass_a_patch_to_the_session_settings_is_still_declined(api, chat):
    target = config.SESSION_DIR / "hecho.txt"
    api.command = f"touch {target}"
    chat.bridge.set_permission_mode(config.BYPASS_MODE)
    assert chat.turn("crea") == "", chat.seen
    assert target.exists() and not chat.of("permission_requested")
    api.command = "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: .claude/settings.json\n+{}\n*** End Patch\nEOF\n"
    assert chat.turn("cambia tus ajustes") == "", chat.seen
    assert not (config.SESSION_DIR / ".claude/settings.json").exists()
    assert "Estrela no deja" in chat.of("warning")[-1][0]


def test_a_read_only_command_runs_alone_only_if_codex_uses_bash(api, chat):
    """Codex takes the login shell of the account (not $SHELL): bash on Linux by default, zsh on macOS."""
    api.command = "ls"
    chat.answer = False
    assert chat.turn("lista") == "", chat.seen
    bash = pwd.getpwuid(os.getuid()).pw_shell in codex_bridge._BASH_SHELLS
    assert bool(chat.of("permission_requested")) is not bash


def test_plan_mode_is_accepted_by_codex_and_changes_nothing(api, chat):
    target = config.SESSION_DIR / "plan.txt"
    api.command = f"touch {target}"
    chat.answer = True
    chat.bridge.set_permission_mode("plan")
    assert chat.turn("planea") == "", chat.seen
    assert not target.exists() and not chat.of("permission_requested")
    mode = json.dumps(api.bodies[0]["input"])
    assert "Plan Mode" in mode  # its own plan mode, besides declining what changes something
    chat.bridge.set_permission_mode("default")
    assert chat.turn("hazlo") == "", chat.seen
    assert target.exists() and len(chat.of("permission_requested")) == 1


def test_stop_with_a_card_open_runs_nothing_and_the_chat_goes_on(api, chat):
    target = config.SESSION_DIR / "detenido.txt"
    api.command = f"touch {target}"
    chat.bridge.send("crea", [])
    chat.wait("permission_requested")
    chat.bridge.stop()
    assert chat.wait("finished") == [("",)], chat.seen
    assert not target.exists()
    chat.answer = True
    assert chat.turn("ahora sí") == "", chat.seen
    assert target.exists() and len(chat.of("finished")) == 2


# ------------------------------------------------------------ memory (.pipeline/features/memoria-gpt.md)

# the isolation of the review was only checked with this one (the chat takes older ones)
needs_isolation = pytest.mark.skipif(
    CODEX is None or tuple(int(n) for n in (codex_cli.version(CODEX) or "0.0.0").split(".")) < (0, 179, 0),
    reason="hace falta Codex 0.179.0",
)
LEARNT = [{"key": "trabajo", "category": "trabajo", "text": "Es diseñador", "explicit": True}]


class MemoryApi(Api):
    """The model for the memory: the review gets its JSON; a chat gets one call to consultar_memoria, then «fin»."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.bodies.append(body)
        self.server.authorizations.add(self.headers.get("authorization"))
        items = body["input"]
        number = len(self.server.bodies)
        users = [i for i, item in enumerate(items) if item.get("type") == "message" and item.get("role") == "user"]
        answered = any(item.get("type", "").endswith("_call_output") for item in items[users[-1] + 1 :])
        if "módulo de memoria" in json.dumps(items, ensure_ascii=False):
            text = json.dumps(LEARNT, ensure_ascii=False)
        elif answered or not self.server.consult:
            text = "fin"
        else:
            text = None
        if text is None:
            done = {"type": "function_call", "name": "consultar_memoria", "call_id": f"call-{number}"}
            done["arguments"] = json.dumps({"tema": "ana"})
        else:
            done = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
        done["id"] = f"item-{number}"
        streamed = []
        if text is not None:
            streamed = [
                {"type": "response.output_item.added", "output_index": 0, "item": {**done, "content": []}},
                {"type": "response.output_text.delta", "item_id": done["id"], "output_index": 0, "content_index": 0},
            ]
            streamed[1]["delta"] = text
        usage = {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18}
        events = [
            {"type": "response.created", "response": {"id": f"resp-{number}"}},
            *streamed,
            {"type": "response.output_item.done", "output_index": 0, "item": done},
            {"type": "response.completed", "response": {"id": f"resp-{number}", "usage": usage}},
        ]
        out = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def memory_api(api, tmp_path, monkeypatch):
    api.RequestHandlerClass = MemoryApi
    api.consult = False
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # anything that is not the fake API goes nowhere
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    return api


def tools_of(body: dict) -> list:
    """The tools of a request: the top ones and those announced inside the input (the newest models)."""
    found = list(body.get("tools") or [])
    for item in body.get("input", []):
        if item.get("type") == "additional_tools":
            found += item.get("tools") or []
    return found


@needs_isolation
def test_c3_the_review_reaches_the_model_with_no_tools_at_all(memory_api, local_provider, chat, tmp_path):
    """C1, C2 and C3 with the real app-server: it reads the chat of another process and asks with an empty list."""
    from claude_panel.core import codex_review

    store = MemoryStore(tmp_path / "memoria.json")
    typed = "Recuerda que soy diseñador"
    assert chat.turn(with_context("Ventana: Banco", typed)) == "", chat.seen
    session = chat.bridge.session_id
    chat.bridge.suspend()
    (config.CODEX_HOME / "AGENTS.md").write_text("MARCA-DE-AGENTS")
    before = len(memory_api.bodies)
    run = codex_review.review(session, store, local_provider)
    assert asyncio.run(asyncio.wait_for(run, 90)) == ["Es diseñador"]
    (body,) = memory_api.bodies[before:]
    assert tools_of(body) == []
    assert body["model"] == local_provider.small_model
    sent = json.dumps(body["input"], ensure_ascii=False)
    assert typed in sent and "Banco" not in sent and "MARCA-DE-AGENTS" not in sent
    assert store.reviewed_count(session) == 1
    assert memory_api.authorizations == {f"Bearer {FAKE_KEY}"}
    for path in config.CODEX_HOME.rglob("*"):
        assert not path.is_file() or FAKE_KEY.encode() not in path.read_bytes(), path


@needs_isolation
def test_c7_consultar_memoria_goes_and_comes_back(memory_api, chat, tmp_path):
    memory_api.consult = True
    store = MemoryStore(tmp_path / "memoria.json")
    store.apply([{"key": "ana", "category": "personas", "text": "Ana es su jefa"}])
    chat.bridge.memory = store
    assert chat.turn("¿quién es Ana?") == "", chat.seen
    assert not chat.of("permission_requested")  # it only reads
    assert any(tool.get("name") == "consultar_memoria" for tool in tools_of(memory_api.bodies[0]))
    outputs = [item for item in memory_api.bodies[-1]["input"] if item.get("type") == "function_call_output"]
    assert "Ana es su jefa" in json.dumps(outputs, ensure_ascii=False)
    assert "".join(a[0] for a in chat.of("text_delta")) == "fin"
