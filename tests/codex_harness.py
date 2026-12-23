"""A CodexBridge for the tests, running against tests/fake_codex.py: its signals are collected and the fake is
told what to do through its script and its log. The fixtures are used by test_codex_bridge.py and
test_codex_permissions.py, and by the tests of the memory (test_codex_review.py, test_codex_memory.py)."""

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt

from claude_panel import config
from claude_panel.core import codex_bridge
from claude_panel.system import codex_cli
from conftest import program

FAKE = Path(__file__).parent / "fake_codex.py"
SIGNALS = (
    "ready",
    "turn_started",
    "text_delta",
    "activity",
    "tool_used",
    "permission_requested",
    "finished",
    "context_usage",
    "token_usage",
    "rate_limits",
    "chatgpt_status_changed",
    "chatgpt_limits",
    "chatgpt_browser",
    "chatgpt_reset",
    "chatgpt_rejected",
    "warning",
    "model_failed",
    "mode_changed",
    "mode_failed",
    "mcp_status",
    "session_changed",
    "context_attached",
    "capture_privacy",
    "memory_learned",
)


def stop_bridge(bridge) -> None:
    """Close the bridge and its loop: nothing of a test stays behind."""
    bridge.close()
    loop = bridge._loop

    async def drain():
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()
        await asyncio.sleep(0)

    asyncio.run_coroutine_threadsafe(drain(), loop).result(5)
    loop.call_soon_threadsafe(loop.stop)
    bridge._thread.join(5)
    loop.close()


class Fake:
    """The `codex` the bridge finds, its script and what it received."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.tmp = tmp_path
        (tmp_path / "bin").mkdir()
        self.codex = Path(program(tmp_path / "bin" / "codex", f'exec "{sys.executable}" "{FAKE}" "$@"'))
        self.script_file = tmp_path / "script.json"
        self.log_file = tmp_path / "codex-log.jsonl"
        self.script: dict = {}
        self.bridges: list = []
        monkeypatch.setenv("FAKE_CODEX_SCRIPT", str(self.script_file))
        monkeypatch.setenv("FAKE_CODEX_LOG", str(self.log_file))
        monkeypatch.delenv("FAKE_CODEX_VERSION", raising=False)
        monkeypatch.setattr(codex_cli, "find_codex", lambda: self.codex)
        monkeypatch.setattr(config, "SESSION_DIR", tmp_path / "session")
        monkeypatch.setattr(config, "CODEX_HOME", tmp_path / "codex-home")

    def play(self, *steps, **options) -> None:
        """What the next turns do (see fake_codex.py)."""
        self.set(**options, steps=list(steps))

    def set(self, **options) -> None:
        """Change the script and leave the rest of it. Written at once or not at all: a fake may be reading it."""
        self.script = {**self.script, **options}
        partial = self.script_file.with_suffix(".tmp")
        partial.write_text(json.dumps(self.script))
        partial.replace(self.script_file)

    def history(self, thread_id: str, *turns: list[dict]) -> None:
        """What thread/turns/list gives for this thread; each turn is a list of items."""
        listed = [{"id": f"past-{n}", "status": "completed", "items": items} for n, items in enumerate(turns)]
        self.set(history={**self.script.get("history", {}), thread_id: listed})

    def processes(self) -> list[dict]:
        """How each fake process was started, with «messages»: what that one received."""
        found = {e["pid"]: {**e, "messages": []} for e in self.entries() if "argv" in e}
        for entry in self.entries():
            if "message" in entry:
                found[entry["pid"]]["messages"].append(entry["message"])
        return list(found.values())

    def reviewers(self) -> list[dict]:
        """The processes of a memory review: those that did not start or take up a chat."""

        def chats(message):
            method, params = message.get("method"), message.get("params") or {}
            return method == "thread/resume" or (method == "thread/start" and not params.get("ephemeral"))

        return [p for p in self.processes() if not any(chats(m) for m in p["messages"])]

    def entries(self) -> list[dict]:
        if not self.log_file.exists():
            return []
        lines = self.log_file.read_text().split("\n")[:-1]  # a line a fake is still writing is left for later
        return [json.loads(line) for line in lines]

    def received(self, method: str) -> list[dict]:
        """The params of each request or notification with this method."""
        return [
            e["message"].get("params") or {}
            for e in self.entries()
            if "message" in e and e["message"].get("method") == method
        ]

    def answers(self) -> list[dict]:
        """What the bridge answered to the requests of the server, in order."""
        return [
            e["message"]
            for e in self.entries()
            if "message" in e and "method" not in e["message"] and str(e["message"].get("id", "")).startswith("ask-")
        ]

    def starts(self) -> list[dict]:
        return [e for e in self.entries() if "argv" in e]

    def alive(self) -> list[int]:
        """The fake processes still running."""
        found = []
        for entry in self.starts():
            try:
                os.kill(entry["pid"], 0)
            except ProcessLookupError:
                continue
            found.append(entry["pid"])
        return found

    def bridge(self, *args, **kwargs) -> "Chat":
        kwargs.setdefault("provider", "gpt")
        args = args or ("gpt-6.3-astra", "medium")
        chat = Chat(codex_bridge.CodexBridge(*args, **kwargs), self)
        self.bridges.append(chat)
        return chat


class Chat:
    """A bridge and what it has emitted."""

    def __init__(self, bridge, fake: Fake):
        self.bridge = bridge
        self.fake = fake
        self.seen: list[tuple] = []  # (signal, arguments)
        self.answer: bool | None = None  # what to answer to each card; None: leave it open
        self._changed = threading.Condition()
        for name in SIGNALS:
            # Direct: they come from the asyncio thread and the test has no Qt event loop.
            getattr(bridge, name).connect(lambda *a, name=name: self._note(name, a), Qt.DirectConnection)
        bridge.permission_requested.connect(self._card, Qt.DirectConnection)
        bridge.wake()

    def _note(self, name: str, args: tuple) -> None:
        with self._changed:
            self.seen.append((name, args))
            self._changed.notify_all()

    def _card(self, request_id: str, title: str, detail: str) -> None:
        if self.answer is not None:
            self.bridge.answer_permission(request_id, self.answer)

    def of(self, name: str) -> list[tuple]:
        with self._changed:
            return [args for seen, args in self.seen if seen == name]

    def wait(self, name: str, count: int = 1, seconds: float = 20) -> list[tuple]:
        end = time.monotonic() + seconds
        with self._changed:
            while len(found := [a for seen, a in self.seen if seen == name]) < count:
                left = end - time.monotonic()
                assert left > 0, f"no llegó «{name}» ({count}); llegó: {self.seen}"
                self._changed.wait(left)
        return found

    def turn(self, text: str = "hola", images=()) -> str:
        """Send and wait for the end of the turn; gives the error message of `finished`."""
        before = len(self.of("finished"))
        self.bridge.send(text, list(images))
        return self.wait("finished", before + 1)[before][0]

    def settle(self) -> None:
        """Let what is queued on the loop of the bridge run."""
        asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), self.bridge._loop).result(5)


def user_item(*content) -> dict:
    """A userMessage as Codex keeps it: each part is a text or the dict of another kind of content."""
    parts = [{"type": "text", "text": c, "text_elements": []} if isinstance(c, str) else c for c in content]
    return {"type": "userMessage", "id": "item-user", "clientId": None, "content": parts}


def agent_item(text: str) -> dict:
    return {"type": "agentMessage", "id": "item-agent", "text": text}


def wait_until(condition, seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "no se cumplió a tiempo"
        time.sleep(0.01)
