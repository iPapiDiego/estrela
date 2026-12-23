"""Kimi, GLM y MiniMax (F4) y el uso fuera de la suscripción de Claude (F5): tokens, contexto y límites."""

import asyncio
import dataclasses
import json

import pytest
from claude_agent_sdk import ResultMessage, StreamEvent
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import key_check, providers
from claude_panel.core.usage import (
    FIVE_HOUR,
    Gauge,
    Tokens,
    calculated_context,
    short_count,
    tokens_detail,
    tokens_text,
)
from claude_panel.theme import palette
from claude_panel.ui import window
from claude_panel.ui.components.composer import Composer
from claude_panel.ui.components.usage import UsageBar, UsageStrip
from conftest import stop_bridge
from test_key_check import server  # noqa: F401 - the fixture
from test_memory_window import make_window  # noqa: F401 - the fixture

KEY = "sk-test-0123456789"


# ------------------------------------------------------------ F4: the three providers
@pytest.mark.parametrize("provider", [providers.KIMI, providers.GLM, providers.MINIMAX], ids=lambda p: p.id)
def test_the_small_model_of_each_one_is_the_one_a_key_is_tested_with(server, provider):  # noqa: F811
    server["answer"] = (200, {})
    assert key_check.check_key(dataclasses.replace(provider, base_url=server["url"]), KEY).ok
    path, headers, body = server["requests"][0]
    assert path == "/anthropic/v1/messages" and body["model"] == provider.small_model and body["max_tokens"] == 1
    assert headers["authorization"] == f"Bearer {KEY}" and "x-api-key" not in headers


def test_the_url_of_each_one_is_where_its_key_is_tested():
    seen = {}
    for provider in (providers.KIMI, providers.GLM, providers.MINIMAX):
        request = key_check._request(provider, KEY, provider.probe_model)
        seen[provider.id] = request.full_url
    assert seen == {
        "kimi": "https://api.moonshot.ai/anthropic/v1/messages",
        "glm": "https://api.z.ai/api/anthropic/v1/messages",
        "minimax": "https://api.minimax.io/anthropic/v1/messages",
    }


def test_the_capabilities_of_the_three():
    for model in providers.KIMI.model_ids():
        assert providers.capabilities(providers.KIMI, model) == providers.Capabilities(True, True, False, False)
    for model in providers.GLM.model_ids():  # not confirmed: blind, so the eye is crossed out
        assert providers.capabilities(providers.GLM, model) == providers.Capabilities(False, False, False, False)
    for model in providers.MINIMAX.model_ids():
        assert providers.capabilities(providers.MINIMAX, model) == providers.Capabilities(True, True, False, False)
    web = [p.id for p in providers.PROVIDERS if providers.capabilities(p).web_search]
    assert web == ["claude", "claude-api", "gpt", "gpt-api", "deepseek"]  # the search only where it exists


def test_minimax_asks_the_cli_for_room_to_think_and_the_others_leave_it_alone():
    env = providers.provider_env(providers.MINIMAX, "MiniMax-M4")
    assert env[providers.MAX_OUTPUT_VAR] == "64000"
    for other in (providers.CLAUDE, providers.CLAUDE_API, providers.DEEPSEEK, providers.KIMI, providers.GLM):
        assert providers.provider_env(other)[providers.MAX_OUTPUT_VAR] == ""  # and a shell's value does not go in
    assert providers.MAX_OUTPUT_VAR in providers.MANAGED_VARS


def test_the_key_help_of_minimax_says_the_coding_plan_key_is_another(make_window):  # noqa: F811
    win = make_window()
    section = win.provider_section
    section.radios["minimax"].setChecked(True)
    assert "Coding Plan" in section.info.text() and "distinta" in section.info.text()
    section.radios["kimi"].setChecked(True)
    assert "Coding Plan" not in section.info.text()


def test_glm_says_its_effort_never_turns_reasoning_off(qapp):
    composer = Composer("glm-5.4", "low", "default", providers.GLM)
    assert "GLM siempre razona: el esfuerzo no lo apaga." in composer.effort.toolTip()
    composer.set_provider(providers.KIMI, "kimi-k3.1-pro", "high")
    assert "siempre razona" not in composer.effort.toolTip()
    assert composer.effort.toolTip().startswith("Esfuerzo:")


def test_the_limits_dialog_of_each_one_says_what_it_lacks():
    kimi = " ".join(providers.limitations(providers.KIMI))
    assert "Kimi no tiene búsqueda web" in kimi and "imágenes" not in kimi
    glm = providers.limitations(providers.GLM)
    assert any("GLM Coding Plan" in line and "usa una key de API" in line for line in glm)
    assert any(line.startswith("No ve imágenes") for line in glm)
    assert not any("Coding Plan" in line for line in providers.limitations(providers.MINIMAX))
    assert providers.limitations(providers.CLAUDE) == []


# ------------------------------------------------------------ F5: the numbers
def test_tokens_are_read_from_a_usage_and_added():
    usage = {
        "input_tokens": 1234,
        "output_tokens": 56,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 10,
    }
    first = Tokens.from_usage(usage)
    assert (first.input, first.output, first.cache_read, first.cache_creation, first.sent) == (1234, 56, 100, 10, 1344)
    assert (first + first).sent == 2688 and (first + first).output == 112
    assert Tokens.from_usage(None) == Tokens() == Tokens.from_usage({"input_tokens": "x", "output_tokens": True})
    assert not Tokens() and first


def test_the_short_format_is_in_spanish():
    assert [short_count(n) for n in (0, 850, 1000, 12_345, 1_400, 999_999, 1_250_000)] == [
        "0",
        "850",
        "1,0 k",
        "12,3 k",
        "1,4 k",
        "1000,0 k",
        "1,25 M",
    ]
    assert tokens_text(Tokens(12_000, 1_400, 300, 0)) == "Tokens 12,3 k ↑ · 1,4 k ↓"
    assert "Enviados: 12.300" in tokens_detail(Tokens(12_000, 1_400, 300, 0)) and "Recibidos: 1.400" in tokens_detail(
        Tokens(12_000, 1_400, 300, 0)
    )
    for text in (tokens_text(Tokens(5, 5)), tokens_detail(Tokens(5, 5))):
        assert "$" not in text and "USD" not in text and "coste" not in text.lower()  # tokens, never money


def test_the_context_is_worked_out_from_the_last_request_and_the_window():
    gauge = calculated_context(78_643, 786_432)
    assert gauge == Gauge(pytest.approx(10.0, abs=0.01), "78.643 de 786.432 tokens")
    assert calculated_context(2_000_000, 1_000_000).percent == 100  # it never passes the bar
    assert calculated_context(0, 1_000_000) is None and calculated_context(500, None) is None


# ------------------------------------------------------------ F5: the bridge
@pytest.fixture
def make_bridge(monkeypatch):
    async def no_connect(self):
        return None

    monkeypatch.setattr(bridge_mod.ClaudeBridge, "_connect", no_connect)
    made = []

    def build(provider):
        b = bridge_mod.ClaudeBridge("x", "low", provider=provider)
        b._connection.result(2)  # let the constructor's _connect (no_connect) run before the test cancels tasks
        b.tokens, b.contexts = [], []
        b.token_usage.connect(lambda tokens, generation: b.tokens.append(tokens), Qt.DirectConnection)
        b.context_usage.connect(lambda gauge, generation: b.contexts.append(gauge), Qt.DirectConnection)
        made.append(b)
        return b

    yield build
    for b in made:
        stop_bridge(b)


def handle(b, message, conversation=None):
    asyncio.run_coroutine_threadsafe(b._handle(message, conversation), b._loop).result(timeout=2)


def result(usage):
    return ResultMessage("success", 1, 1, False, 1, "sid", usage=usage)


def request_start(input_tokens, cache_read=0):
    usage = {"input_tokens": input_tokens, "cache_read_input_tokens": cache_read}
    event = {"type": "message_start", "message": {"usage": usage}}
    return StreamEvent(uuid="u", session_id="s", event=event, parent_tool_use_id=None)


def test_the_tokens_of_each_answer_are_added_up(make_bridge):
    b = make_bridge("deepseek")
    handle(b, result({"input_tokens": 1000, "output_tokens": 50}))
    handle(b, result({"input_tokens": 2000, "output_tokens": 70, "cache_read_input_tokens": 500}))
    assert (b.tokens[-1].sent, b.tokens[-1].output) == (3500, 120)


def test_a_new_chat_a_resumed_one_and_another_provider_start_the_count_again(make_bridge):
    b = make_bridge("deepseek")
    handle(b, result({"input_tokens": 1000, "output_tokens": 50}))
    b.new_session()
    assert b.tokens[-1] == Tokens()
    handle(b, result({"input_tokens": 10, "output_tokens": 5}))
    assert b.tokens[-1].sent == 10  # from zero, not 1010
    b.resume("old-chat")
    assert b.tokens[-1] == Tokens()
    handle(b, result({"input_tokens": 7, "output_tokens": 1}))
    b.set_provider("kimi", "kimi-k3", "high")
    assert b.tokens[-1] == Tokens() and b._prompt_tokens == 0


def test_a_late_result_of_the_previous_conversation_is_ignored(make_bridge):
    b = make_bridge("deepseek")
    old = b.usage_generation
    handle(b, request_start(50_000))
    b.set_provider("kimi", "kimi-k3", "high")
    assert b.tokens[-1] == Tokens() and b._prompt_tokens == 0
    handle(b, request_start(99_000), old)  # queued by the old turn while the provider changed
    handle(b, result({"input_tokens": 1000, "output_tokens": 50}), old)
    assert b.tokens[-1] == Tokens() and b.contexts == [] and b._prompt_tokens == 0
    old = b.usage_generation
    b.resume("old-chat")
    handle(b, result({"input_tokens": 1000, "output_tokens": 50}), old)  # queued before retaking another chat
    assert b.tokens[-1] == Tokens() and b.contexts == [] and b._prompt_tokens == 0


def test_a_third_party_gets_its_context_from_the_last_request_without_asking_the_cli(make_bridge):
    b = make_bridge("deepseek")

    class Boom:
        async def get_context_usage(self):
            raise AssertionError("the CLI would send the provider a burst of token counts")

    b._client = Boom()
    handle(b, request_start(60_000, cache_read=18_643))  # the request that went last: 78 643 tokens
    handle(b, result({"input_tokens": 99_999, "output_tokens": 5}))  # the sum of the turn is not the context
    assert b.contexts[-1].percent == pytest.approx(78_643 * 100 / 786_432)
    assert b.contexts[-1].detail == "78.643 de 786.432 tokens"


def test_a_subagent_request_is_not_the_context(make_bridge):
    b = make_bridge("kimi")
    handle(b, request_start(1_000))
    sub = StreamEvent(uuid="u", session_id="s", event=request_start(900_000).event, parent_tool_use_id="tool")
    handle(b, sub)
    handle(b, result({"input_tokens": 1, "output_tokens": 1}))
    assert b.contexts[-1].percent == pytest.approx(1_000 * 100 / 1_000_000)


@pytest.mark.parametrize("provider", ["claude", "claude-api"])
def test_claude_keeps_asking_the_cli_for_its_context(make_bridge, provider):
    b = make_bridge(provider)

    class Client:
        async def get_context_usage(self):
            return {"totalTokens": 5000, "maxTokens": 200_000, "percentage": 2.5}

    b._client = Client()
    handle(b, result({"input_tokens": 1, "output_tokens": 1}))
    assert b.contexts[-1].percent == 2.5 and b.contexts[-1].detail == "5.000 de 200.000 tokens"


def test_a_third_party_without_a_window_shows_no_context(make_bridge):
    b = make_bridge("deepseek")
    b.provider = dataclasses.replace(b.provider, compact_window=None)
    handle(b, request_start(5000))
    handle(b, result({"input_tokens": 1, "output_tokens": 1}))
    assert b.contexts == []


# ------------------------------------------------------------ F5: the strip and the window
def shown(widget, root):
    return widget.isVisibleTo(root)


def test_the_strip_has_the_plan_limits_only_with_the_subscription(qapp):
    strip = UsageStrip()
    assert all(shown(bar, strip) for bar in strip.bars.values()) and not shown(strip.tokens, strip)
    strip.set_subscription(False)
    assert not any(shown(bar, strip) for bar in strip.bars.values()) and shown(strip.tokens, strip)
    strip.set_limits({"five_hour": Gauge(50), "seven_day": Gauge(60)})  # a late event of claude.ai: nothing
    assert all(bar.value is None for bar in strip.bars.values())
    strip.set_subscription(True)
    assert all(shown(bar, strip) for bar in strip.bars.values()) and not shown(strip.tokens, strip)


def test_the_tokens_label_shows_the_text_and_the_arrows_take_the_accent(qapp):
    strip = UsageStrip()
    strip.set_subscription(False)
    strip.set_tokens(Tokens(12_000, 1_400, 300, 0))
    text = strip.tokens.text()
    assert "12,3 k" in text and "1,4 k" in text and "Tokens" in text
    assert "Enviados: 12.300" in strip.tokens.toolTip()
    assert palette.ACCENT in text


@pytest.mark.parametrize("provider", ["claude-api", "deepseek", "kimi", "glm", "minimax"])
def test_no_provider_but_the_subscription_shows_5h_and_week(make_window, keychain, provider):  # noqa: F811
    keychain.put(provider, KEY)
    win = make_window({"provider": provider})
    assert not any(shown(bar, win.usage) or bar.value is not None for bar in win.usage.bars.values())
    assert shown(win.usage.tokens, win.usage) and shown(win.usage.context, win.usage)


def test_the_subscription_shows_5h_and_week_and_no_tokens(make_window):  # noqa: F811
    win = make_window()
    assert all(shown(bar, win.usage) for bar in win.usage.bars.values()) and not shown(win.usage.tokens, win.usage)


@pytest.mark.parametrize("provider", ["deepseek", "claude-api"])
def test_nothing_of_claudeai_is_asked_outside_the_subscription(
    make_window,  # noqa: F811
    keychain,
    monkeypatch,
    tmp_path,
    provider,
):
    keychain.put(provider, KEY)
    cache = tmp_path / "claude-uso.json"  # what the statusline of Claude Code writes, maybe for another account
    cache.write_text(json.dumps({"five_hour": {"used_percentage": 77}, "seven_day": {"used_percentage": 77}}))
    monkeypatch.setattr(config, "USAGE_CACHE", cache, raising=False)
    reads = []
    monkeypatch.setattr(window, "read_cache", lambda *args, **kwargs: reads.append(args) or {}, raising=False)
    win = make_window({"provider": provider})
    getattr(win, "_refresh_limits_from_cache", lambda: None)()
    win._on_rate_limits({"five_hour": Gauge(80)}, 1.0)
    assert reads == [] and win._last_limits_event == 0.0
    assert all(bar.value is None for bar in win.usage.bars.values())
    win._switch_provider("claude")  # nor with the subscription: the bars wait for the first data of Estrela
    assert reads == []
    assert all(bar.value is None for bar in win.usage.bars.values())


def test_switching_providers_swaps_the_limits_for_the_tokens_and_back(make_window, keychain):  # noqa: F811
    keychain.put("deepseek", KEY)
    win = make_window()
    win._switch_provider("deepseek")
    assert shown(win.usage.tokens, win.usage) and not shown(win.usage.bars["five_hour"], win.usage)
    win._switch_provider("claude")
    assert not shown(win.usage.tokens, win.usage) and shown(win.usage.bars["seven_day"], win.usage)


def test_the_tokens_of_the_bridge_reach_the_strip_and_a_new_chat_clears_them(make_window, keychain):  # noqa: F811
    keychain.put("deepseek", KEY)
    win = make_window({"provider": "deepseek"})
    bridge = win._ensure_bridge()
    old = bridge.usage_generation
    bridge.token_usage.emit(Tokens(12_000, 1_400, 300, 0), old)
    assert "12,3 k" in win.usage.tokens.text()
    win.new_chat()
    assert win.usage.tokens.tokens == Tokens() and "12,3 k" not in win.usage.tokens.text()
    bridge.context_usage.emit(Gauge(99), old)  # queued before the new chat too
    assert win.usage.context.value is None
    bridge.token_usage.emit(Tokens(5, 5), old)  # queued before the new chat: dropped
    assert win.usage.tokens.tokens == Tokens()
    bridge.token_usage.emit(Tokens(5, 5), bridge.usage_generation)  # the new chat's own answer
    assert win.usage.tokens.tokens == Tokens(5, 5)
    win._switch_provider("claude")  # another provider: the count starts again
    assert win.usage.tokens.tokens == Tokens()


def test_retaking_a_chat_starts_the_tokens_and_the_context_again(make_window, keychain):  # noqa: F811
    keychain.put("deepseek", KEY)
    win = make_window({"provider": "deepseek"})
    win._ensure_bridge()
    win.usage.context.set_gauge(Gauge(42))
    win.usage.set_tokens(Tokens(12_000, 1_400))
    win.open_session("another-chat")
    assert win.usage.context.value is None and win.usage.tokens.tokens == Tokens()


def bar_pixel(bar: UsageBar) -> str:
    pixmap = QPixmap(bar.size())
    pixmap.fill(Qt.transparent)
    bar.render(pixmap)
    return pixmap.toImage().pixelColor(20, bar._text_h + 7).name()


def test_a_gauge_never_says_more_than_100_percent(qapp):
    bar = UsageBar("Contexto")
    bar.set_gauge(Gauge(150, "150 de 100 tokens"))
    assert bar.value == 100 and "100% usado" in bar.toolTip() and "150%" not in bar.toolTip()


def test_the_context_bar_keeps_level_colours_and_the_plan_bars_take_the_accent(qapp):
    strip = UsageStrip()
    assert strip.context.levels and not any(bar.levels for bar in strip.bars.values())
    limit = strip.bars[FIVE_HOUR]
    limit.resize(100, limit.height())
    limit.set_gauge(Gauge(50))
    assert bar_pixel(limit) == palette.ACCENT
    strip.context.resize(100, strip.context.height())
    strip.context.set_gauge(Gauge(50))
    assert bar_pixel(strip.context) == palette.level_color(50)


# ------------------------------------------------------------ with the real CLI (slow)
def _sse(events):
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


@pytest.mark.slow
@pytest.mark.parametrize(("provider_id", "model"), [("minimax", "MiniMax-M4"), ("deepseek", "deepseek-flash")])
def test_the_real_cli_gets_the_output_limit_and_returns_the_usage_of_the_answer(provider_id, model, tmp_path, real_cli):
    """A local server stands for the provider: the variable reaches the request and `usage` comes back summed."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    seen = {"max_tokens": [], "models": []}
    usage = {
        "input_tokens": 1234,
        "output_tokens": 1,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 10,
    }
    message = {"id": "m", "type": "message", "role": "assistant", "model": model, "content": [], "usage": usage}
    message.update(stop_reason=None, stop_sequence=None)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            self.send_response(200)
            if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")
                return
            seen["max_tokens"].append(body.get("max_tokens"))
            seen["models"].append(body.get("model"))
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "listo"}
            events = [
                ("message_start", {"type": "message_start", "message": message}),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": block}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                (
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                        "usage": {"output_tokens": 56},
                    },
                ),
                ("message_stop", {"type": "message_stop"}),
            ]
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(_sse(events))

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    provider = providers.get(provider_id)
    env = providers.provider_env(provider, model)
    env[providers.BASE_URL] = f"http://127.0.0.1:{httpd.server_port}"  # the test's own server
    settings = {"env": env, "apiKeyHelper": "printf sk-fake-0123456789"}

    async def run():
        options = ClaudeAgentOptions(
            cli_path=real_cli,
            cwd=str(tmp_path),
            env=env,
            settings=json.dumps(settings),
            model=model,
            setting_sources=["project"],
        )
        async with ClaudeSDKClient(options) as client:
            await client.query("hola")
            async for msg in client.receive_response():
                if isinstance(msg, ResultMessage):
                    return msg

    try:
        done = asyncio.run(asyncio.wait_for(run(), 90))
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert seen["models"] and set(seen["models"]) == {model}
    assert set(seen["max_tokens"]) == ({64_000} if provider_id == "minimax" else {32_000})  # MiniMax asked for room
    summed = Tokens.from_usage(done.usage)
    assert (summed.input, summed.output, summed.cache_read, summed.cache_creation) == (1234, 56, 100, 10)
