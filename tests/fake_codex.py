"""A fake `codex app-server` for the tests of the client and of CodexBridge: one JSON message per line.

Run it with `sys.executable`. Each method is one function in `METHODS`: it gets the server and the message and
answers with `server.reply`, `server.fail` or nothing.

For a chat (thread/start, turn/start…) it follows the script in the JSON file of FAKE_CODEX_SCRIPT, read again on each
request, so a test can change it between turns:

- `approvalPolicy`, `approvalsReviewer`, `collaborationMode`: what thread/start and thread/resume answer.
- `noRollout`: the ids thread/resume does not have, answered as Codex 0.177.4 does. `resumeError`: the message of any
  other error of thread/resume.
- `steps`: what a turn does, in order. `["notify", method, params]`, `["ask", method, params]` (a request of the
  server: the turn goes on when it is answered), `["wait"]` (only turn/interrupt ends it), `["complete", status,
  error]` and `["exit"]` (the process dies). Without a «complete» the turn ends «completed». `threadId` and
  `turnId` are added to the params.
- `interrupt`: «ignore» (no answer) or «fail» (an error).
- `account`: the account/read result, or null for a signed-out client. `accountErrors` and `deferAccount`
  are keyed by method. Tests release a deferred reply and send notifications with the fake/account/* methods.
- `history`: the turns thread/turns/list gives for each thread id; `pageSize` cuts them in pages with a cursor.
- `review`: what an EPHEMERAL thread does (the memory review; the chats are never ephemeral): `answer` is the text of
  the model, `steps` go before it (same steps as above), `approvalPolicy` and `approvalsReviewer` what thread/start
  answers. Besides the steps above, `["hold", path]` waits until that file exists.

What it receives (and how it was started) goes to FAKE_CODEX_LOG, one JSON object per line. With `--version` it
prints FAKE_CODEX_VERSION.
"""

import json
import os
import signal
import subprocess
import sys
import time

ACCOUNT = {
    "account": {"type": "chatgpt", "email": "ana@example.test", "planType": "plus"},
    "requiresOpenaiAuth": True,
    "userId": "synthetic-user",
    "workspaceRouting": {"chatgptAccountId": "synthetic-workspace"},
}
AUTH_URL = "https://auth.openai.com/authorize?state=synthetic-state"


def log(entry: dict) -> None:
    path = os.environ.get("FAKE_CODEX_LOG")
    if path:
        with open(path, "a") as file:
            file.write(json.dumps({"pid": os.getpid(), **entry}) + "\n")


def script() -> dict:
    path = os.environ.get("FAKE_CODEX_SCRIPT")
    if not path or not os.path.exists(path):
        return {}
    with open(path) as file:
        return json.load(file)


class Server:
    def __init__(self):
        self.initialized = False
        self.saw_jsonrpc = False
        self.asking: dict[str, int] = {}  # id of a request of ours to the client -> id of the call that asked for it
        self.asked = 0
        self.turn: dict | None = None  # the turn under way: ids, the steps left and the request it waits for
        self.turns = 0
        self.login_id: str | None = None
        self.logins = 0
        self.account_signed_out = False
        self.account_replies: dict[str, tuple[dict, object, str]] = {}
        self.ephemeral: set[str] = set()  # threads of a memory review

    def send(self, message: dict) -> None:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    def reply(self, message: dict, result) -> None:
        self.send({"id": message["id"], "result": result})

    def fail(self, message: dict, text: str, code: int = -32600) -> None:
        self.send({"id": message["id"], "error": {"code": code, "message": text}})

    def handle(self, message: dict) -> None:
        self.saw_jsonrpc = self.saw_jsonrpc or "jsonrpc" in message
        method = message.get("method")
        log({"message": message})
        if method is None and self.turn is not None and message["id"] == self.turn["asked"]:
            self.turn["asked"] = None
            self.go_on()
        elif method is None:  # the answer of the client to a request of ours
            call = self.asking.pop(message["id"], None)
            if call is not None:
                self.send({"id": call, "result": {"answer": message}})
        elif "id" not in message:
            self.initialized = self.initialized or method == "initialized"
        elif method in METHODS:
            METHODS[method](self, message)
        else:
            self.fail(message, f"unknown method {method}", -32601)

    def notify(self, method: str, params: dict) -> None:
        self.send({"method": method, "params": params})

    def go_on(self) -> None:
        """Do the steps of the turn until it has to wait or it ends."""
        turn = self.turn
        ids = {"threadId": turn["threadId"], "turnId": turn["id"]}
        while turn["steps"]:
            step = turn["steps"].pop(0)
            if step[0] == "notify":
                self.notify(step[1], {**ids, **step[2]})
            elif step[0] == "ask":
                self.asked += 1
                turn["asked"] = f"ask-{self.asked}"
                self.send({"id": turn["asked"], "method": step[1], "params": {**ids, **step[2]}})
                return
            elif step[0] == "wait":
                turn["steps"].clear()
                return
            elif step[0] == "complete":
                self.complete(step[1], step[2] if len(step) > 2 else None)
                return
            elif step[0] == "exit":
                sys.exit(1)
            elif step[0] == "hold":
                while not os.path.exists(step[1]):
                    time.sleep(0.01)
        self.complete("completed")

    def complete(self, status: str, error: dict | None = None) -> None:
        turn, self.turn = self.turn, None
        body = {"id": turn["id"], "status": status, "error": error, "items": []}
        self.notify("turn/completed", {"threadId": turn["threadId"], "turn": body})


def thread_answer(server, message, thread_id, plan=None):
    plan = script() if plan is None else plan
    server.reply(
        message,
        {
            "thread": {"id": thread_id},
            "approvalPolicy": plan.get("approvalPolicy", "untrusted"),
            "approvalsReviewer": plan.get("approvalsReviewer", "user"),
            "collaborationMode": plan.get("collaborationMode"),
        },
    )


def thread_start(server, message):
    if (message.get("params") or {}).get("ephemeral"):
        thread_id = f"review-{os.getpid()}"
        server.ephemeral.add(thread_id)
        thread_answer(server, message, thread_id, script().get("review", {}))
    else:
        thread_answer(server, message, f"thread-{os.getpid()}")


def review_steps() -> list:
    """A turn of the memory review, with the items a real one has: the message, the reasoning and the answer."""
    plan = script().get("review", {})

    def both(item_type, **fields):
        item = {"type": item_type, "id": f"item-{item_type}", **fields}
        return [["notify", "item/started", {"item": item}], ["notify", "item/completed", {"item": item}]]

    answer = plan.get("answer", "[]")
    return [
        *both("userMessage", content=[]),
        *both("reasoning", summary=[], content=[]),
        *plan.get("steps", []),
        ["notify", "item/started", {"item": {"type": "agentMessage", "id": "item-answer", "text": ""}}],
        ["notify", "item/agentMessage/delta", {"itemId": "item-answer", "delta": answer}],
        ["notify", "item/completed", {"item": {"type": "agentMessage", "id": "item-answer", "text": answer}}],
    ]


def thread_turns(server, message):
    """A page of the turns of a thread, as `itemsView`, `sortDirection`, `limit` and `cursor` ask."""
    plan, params = script(), message["params"]
    turns = list(plan.get("history", {}).get(params["threadId"], []))
    if params.get("sortDirection") != "asc":
        turns.reverse()
    if params.get("itemsView") != "full":
        turns = [{**turn, "items": []} for turn in turns]
    start = int(params.get("cursor") or 0)
    size = min(params.get("limit") or 1000, plan.get("pageSize", 1000))
    cursor = str(start + size) if start + size < len(turns) else None
    server.reply(message, {"data": turns[start : start + size], "nextCursor": cursor, "backwardsCursor": None})


def thread_resume(server, message):
    plan, thread_id = script(), message["params"]["threadId"]
    if thread_id in plan.get("noRollout", []):
        server.fail(message, f"no rollout found for thread id {thread_id}")
    elif plan.get("resumeError"):
        server.fail(message, plan["resumeError"])
    else:
        thread_answer(server, message, thread_id)


def turn_start(server, message):
    server.turns += 1
    turn_id = f"turn-{server.turns}"
    thread_id = message["params"]["threadId"]
    steps = review_steps() if thread_id in server.ephemeral else list(script().get("steps", []))
    server.turn = {"id": turn_id, "threadId": thread_id, "steps": steps, "asked": None}
    server.reply(message, {"turn": {"id": turn_id, "status": "inProgress", "items": []}})
    server.notify("turn/started", {"threadId": thread_id, "turn": {"id": turn_id, "status": "inProgress"}})
    server.go_on()


def turn_interrupt(server, message):
    how = script().get("interrupt")
    if how == "fail":
        server.fail(message, "cannot interrupt")
    elif how != "ignore":
        server.reply(message, {})
        if server.turn is not None:
            server.complete("interrupted")


def initialize(server, message):
    server.reply(message, {"userAgent": "fake-codex", "received": message["params"]})


def account_reply(server, message, result):
    plan, method = script(), message["method"]
    error = plan.get("accountErrors", {}).get(method, "")
    if method in plan.get("deferAccount", []):
        server.account_replies[method] = message, result, error
    elif error:
        server.fail(message, error)
    else:
        server.reply(message, result)


def account_read(server, message):
    data = None if server.account_signed_out else script().get("account", ACCOUNT)
    account_reply(server, message, data if data is not None else {"account": None, "requiresOpenaiAuth": True})


def account_login(server, message):
    if message.get("params") != {"type": "chatgpt"}:
        server.fail(message, "expected a ChatGPT login")
        return
    server.logins += 1
    server.login_id = f"login-{server.logins}"
    url = script().get("authUrl", AUTH_URL)
    account_reply(server, message, {"type": "chatgpt", "loginId": server.login_id, "authUrl": url})


def account_cancel(server, message):
    matches = message["params"]["loginId"] == server.login_id
    if matches:
        server.login_id = None
    account_reply(server, message, {"status": "canceled" if matches else "notFound"})


def account_logout(server, message):
    if not script().get("accountErrors", {}).get("account/logout"):
        server.account_signed_out = True
    account_reply(server, message, {})


def account_limits(server, message):
    account_reply(server, message, script().get("accountLimits", {"rateLimits": {}}))


def account_release(server, message):
    held, result, error = server.account_replies.pop(message["params"]["method"])
    if error:
        server.fail(held, error)
    else:
        server.reply(held, result)
    server.reply(message, {})


def account_notify(server, message):
    method, params = message["params"]["method"], message["params"]["params"]
    if method == "account/login/completed" and params.get("loginId") == server.login_id:
        server.login_id = None
        if params.get("success"):
            server.account_signed_out = False
    server.notify(method, params)
    server.reply(message, {})


def state(server, message):
    """What the server saw: the handshake, where it runs and one variable of its environment."""
    server.reply(
        message,
        {
            "initialized": server.initialized,
            "jsonrpc": server.saw_jsonrpc,
            "cwd": os.getcwd(),
            "env": os.environ.get("FAKE_CODEX_VAR"),
            "pid": os.getpid(),
        },
    )


def echo(server, message):
    server.reply(message, message.get("params"))


def notify(server, message):
    server.send({"method": "thing/happened", "params": message.get("params")})
    server.reply(message, {})


def ask(server, message):
    """Ask the client something, with the SAME id as this call: only «method» tells them apart."""
    server.asked += 1
    request_id = message["id"] if server.asked == 1 else f"server-{server.asked}"
    server.asking[request_id] = message["id"]
    server.send({"id": request_id, "method": message["params"]["method"], "params": message["params"]["params"]})


def error(server, message):
    server.fail(message, message["params"]["message"])


def silent(server, message):
    pass


def big(server, message):
    server.reply(message, {"text": "x" * message["params"]["size"]})


def garbage(server, message):
    sys.stdout.write("this is not JSON\n[1, 2]\n")
    server.reply(message, "after the garbage")


def die(server, message):
    sys.stderr.write(message["params"]["stderr"] + "\n")
    sys.stderr.flush()
    sys.exit(3)


def stubborn(server, message):
    """Ignore SIGTERM and the end of stdin, with a child of its own: only killing the whole group ends both."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen(
        [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    server.reply(message, {"child": child.pid})
    time.sleep(600)


METHODS = {
    "initialize": initialize,
    "state": state,
    "echo": echo,
    "notify": notify,
    "ask": ask,
    "error": error,
    "silent": silent,
    "big": big,
    "garbage": garbage,
    "die": die,
    "stubborn": stubborn,
    "thread/start": thread_start,
    "thread/resume": thread_resume,
    "thread/turns/list": thread_turns,
    "turn/start": turn_start,
    "turn/interrupt": turn_interrupt,
    "account/read": account_read,
    "account/login/start": account_login,
    "account/login/cancel": account_cancel,
    "account/logout": account_logout,
    "account/rateLimits/read": account_limits,
    "fake/account/release": account_release,
    "fake/account/notify": account_notify,
}


def main() -> None:
    if "--version" in sys.argv:
        print(f"codex-cli {os.environ.get('FAKE_CODEX_VERSION', '0.177.4')}")
        return
    log({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)})
    server = Server()
    for line in sys.stdin:
        server.handle(json.loads(line))


if __name__ == "__main__":
    main()
