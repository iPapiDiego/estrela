"""Lista de modelos siempre al día, seen from the window: the real bridges against a CLI, a Codex and providers that
are doubles (models_fakes.py).

The name of each test starts with the criterion it checks (.pipeline/features/modelos-al-dia.md).
"""

import asyncio
import threading

import pytest

from claude_panel import config
from claude_panel.core import bridge as bridge_mod
from claude_panel.core import codex_bridge, providers, window_size
from claude_panel.theme.palette import SHADOW
from claude_panel.ui import window
from claude_panel.ui.components.composer import Composer
from codex_harness import wait_until
from conftest import settle, stop_bridge, wait_for
from models_fakes import (
    CLI,
    CLI_IDS,
    CLI_LIST,
    CODEX_IDS,
    CODEX_LIST,
    HOSTS,
    HTTP_CASES,
    KEY,
    ModelsCodex,
    catalog,
    cli_model,
    codex_model,
    later,
    model_cache,  # noqa: F401 - autouse fixture
    net,  # noqa: F401 - the fixture
)
from test_memory_window import make_window, notes  # noqa: F401 - the fixture
from test_settings_layout import scaled  # noqa: F401 - the fixture

REAL_CLAUDE_BRIDGE, REAL_CODEX_BRIDGE = bridge_mod.ClaudeBridge, codex_bridge.CodexBridge
CLI_PROVIDERS = ["claude", "claude-api"]
GPT_PROVIDERS = ["gpt", "gpt-api"]
FACTORY_EFFORTS = ["low", "medium", "high", "xhigh", "max"]


@pytest.fixture
def cli(monkeypatch):
    """The fake CLI. It connects only once the window has wired the bridge (`app` sets `wired`): a real CLI takes far
    longer than that, and this one answering at once would emit a list nobody hears yet on a loaded machine."""
    fake = CLI()
    fake.wired = threading.Event()

    class Client(fake.client):
        async def connect(self):
            await asyncio.to_thread(fake.wired.wait, 20)

    monkeypatch.setattr(bridge_mod, "ClaudeSDKClient", Client)
    return fake


@pytest.fixture
def codex(tmp_path, monkeypatch):
    fake = ModelsCodex(tmp_path, monkeypatch)
    fake.play()
    fake.set(models=CODEX_LIST)
    return fake


@pytest.fixture
def app(make_window, cli, codex, net, keychain, monkeypatch, tmp_path):  # noqa: F811
    """Makes windows with the real bridges; a window made with no preferences of its own gets the saved ones."""
    monkeypatch.setattr(bridge_mod, "ClaudeBridge", REAL_CLAUDE_BRIDGE)
    monkeypatch.setattr(codex_bridge, "CodexBridge", REAL_CODEX_BRIDGE)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(window.MainWindow, "_post_notification", lambda *_: None)
    for provider in providers.PROVIDERS:
        if provider.uses_key:
            keychain.put(provider.id, KEY)
    windows, bridges = [], []

    def make(prefs=None):
        win = make_window(dict(make_window.disk) if prefs is None else prefs)
        ensure = win._ensure_bridge

        def recorded():
            if win._bridge is None:
                cli.wired.clear()
            bridge = ensure()
            cli.wired.set()
            if bridge not in bridges:
                bridges.append(bridge)
            return bridge

        win._ensure_bridge = recorded
        windows.append(win)
        return win

    make.disk, make.cli, make.codex, make.net = make_window.disk, cli, codex, net
    yield make
    net.release()
    for bridge in bridges:
        if isinstance(bridge, REAL_CODEX_BRIDGE):
            bridge.retire()
            wait_until(lambda bridge=bridge: bridge.stopped, 20)
        else:
            stop_bridge(bridge)


def offered(win) -> list[str]:
    combo = win.composer.model
    return [combo.itemData(i) for i in range(combo.count())]


def names(win) -> list[str]:
    combo = win.composer.model
    return [combo.itemText(i) for i in range(combo.count())]


def effort_items(composer) -> list[str]:
    return [composer.effort.itemData(i) for i in range(composer.effort.count())]


def chosen(win) -> str:
    return win.composer.model.currentData()


def connected(win):
    """Start the engine and wait for its connection; the list may still be on its way."""
    bridge = win._ensure_bridge()
    bridge._connection.result(20)
    if win._provider.uses_key:  # the window asks the keychain in a thread: until then it sends nothing
        assert wait_for(lambda: win._key_state is True)
    wait_for(lambda: True)
    return bridge


def listed(win, model: str):
    assert wait_for(lambda: model in offered(win), 20), offered(win)


def send(win, codex, text="hola") -> dict:
    """A turn of GPT from the window; the params of its turn/start."""
    before = len(codex.received("turn/start"))
    win.send(text, [])
    assert wait_for(lambda: len(codex.received("turn/start")) > before and not win.composer.busy, 20)
    return codex.received("turn/start")[-1]


def reconnect(win):
    win.new_chat()
    win.bridge._connection.result(20)
    settle()


def pref(provider_id: str) -> str:
    return f"provider_model:{provider_id}"


def save(provider_id: str, *models):
    module = catalog()
    module.save(provider_id, [module.ModelInfo(*each) for each in models])


def infos_of_claude(models):
    return catalog().from_claude(models)


# ------------------------------------------------------------ C1, C2: a new model shows up
@pytest.mark.parametrize("provider_id", CLI_PROVIDERS)
def test_c1_c2_claude_shows_the_models_its_cli_lists(app, provider_id):
    win = app({"provider": provider_id})
    connected(win)
    listed(win, "mythos")
    assert sorted(offered(win)) == sorted(CLI_IDS)
    assert sorted(names(win)) == sorted(["Opus 5.6", "Fable 5.2", "Sonnet 5.6", "Haiku 5.5", "Mythos 6"])
    assert chosen(win) == "opus" and len(app.cli.made) == 1  # asked to the connection there already is
    assert app.net.requests == []


@pytest.mark.parametrize("provider_id", GPT_PROVIDERS)
def test_c1_c5_gpt_shows_the_models_codex_lists(app, provider_id):
    win = app({"provider": provider_id})
    connected(win)
    listed(win, "gpt-7-nova")
    assert sorted(offered(win)) == sorted(CODEX_IDS) and "GPT-7 Nova" in names(win)
    assert len(app.codex.starts()) == 1 and app.net.requests == []


@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c1_a_third_party_shows_the_new_model_of_its_list(app, provider_id):
    payload, new, never = HTTP_CASES[provider_id]
    app.net.answer(provider_id, payload)
    win = app({"provider": provider_id})
    connected(win)
    listed(win, new)
    assert not set(never) & set(offered(win))
    assert set(providers.get(provider_id).model_ids()) <= set(offered(win))
    (request,) = app.net.requests
    assert request.host == HOSTS[provider_id]


def test_c1_glm_asks_nobody(app):
    payload, new, _never = HTTP_CASES["kimi"]
    app.net.answer("kimi", payload)
    win = app({"provider": "glm"})
    connected(win)
    settle(0.3)
    assert app.net.requests == [] and offered(win) == providers.GLM.model_ids()
    win._switch_provider("kimi")  # the same window does ask for another one
    connected(win)
    listed(win, new)
    assert [each.host for each in app.net.requests] == [HOSTS["kimi"]]


def test_c1_the_new_model_can_be_chosen_and_is_what_the_cli_of_a_third_party_gets(app):
    app.net.answer("deepseek", HTTP_CASES["deepseek"][0])
    win = app({"provider": "deepseek"})
    bridge = connected(win)
    listed(win, "deepseek-v5")
    win.composer.model.select_data("deepseek-v5")
    assert wait_for(lambda: app.cli.made[-1].options.model == "deepseek-v5", 20)
    bridge._connection.result(20)
    assert app.cli.made[-1].options.env["ANTHROPIC_MODEL"] == "deepseek-v5"
    assert app.disk[pref("deepseek")] == "deepseek-v5"


def test_c1_the_new_model_of_gpt_is_what_the_turn_uses(app):
    win = app({"provider": "gpt-api"})
    connected(win)
    listed(win, "gpt-7-nova")
    win.composer.model.select_data("gpt-7-nova")
    assert send(win, app.codex)["model"] == "gpt-7-nova"
    assert app.disk[pref("gpt-api")] == "gpt-7-nova"


def test_c1_gpt_does_not_wait_for_the_list_to_answer(app):
    app.codex.set(modelListSilent=True)
    win = app({"provider": "gpt-api"})
    connected(win)
    assert send(win, app.codex)["model"] == "gpt-6.3-astra"
    assert wait_for(lambda: app.codex.received("model/list") != [])
    assert offered(win) == providers.GPT_API.model_ids()


# ------------------------------------------------------------ C3: the chosen model is kept
@pytest.mark.parametrize("provider_id", ["claude", "claude-api", "deepseek", "kimi", "minimax"])
def test_c3_a_model_only_in_the_cache_is_kept_when_the_app_starts(app, provider_id):
    new = {"deepseek": "deepseek-v5", "kimi": "kimi-k4", "minimax": "MiniMax-M5"}.get(provider_id, "mythos")
    save(provider_id, (new, "Recién salido", None, None))
    if provider_id in HTTP_CASES:
        app.net.answer(provider_id, HTTP_CASES[provider_id][0])
    win = app({"provider": provider_id, pref(provider_id): new})
    assert chosen(win) == new  # before there is any connection
    connected(win)
    settle()
    options = app.cli.made[0].options
    assert options.model == new and chosen(win) == new and app.disk[pref(provider_id)] == new
    if provider_id in HTTP_CASES:
        assert options.env["ANTHROPIC_MODEL"] == new
        assert app.net.requests == []  # the cache is of today
    assert notes(win) == []


@pytest.mark.parametrize("provider_id", GPT_PROVIDERS)
def test_c3_a_model_of_gpt_only_in_the_cache_is_kept_when_the_app_starts(app, provider_id):
    save(provider_id, ("gpt-7-nova", "GPT-7 Nova", True, None))
    win = app({"provider": provider_id, pref(provider_id): "gpt-7-nova"})
    assert chosen(win) == "gpt-7-nova"
    bridge = connected(win)
    assert bridge.model == "gpt-7-nova"
    if provider_id == "gpt-api":
        assert send(win, app.codex)["model"] == "gpt-7-nova"


def test_c3_changing_provider_reads_its_cache_before_its_preference(app):
    save("kimi", ("kimi-k4", "Kimi K4", True, None))
    win = app({"provider": "claude", pref("kimi"): "kimi-k4"})
    connected(win)
    win._switch_provider("kimi")
    assert chosen(win) == "kimi-k4"
    connected(win)
    assert app.cli.made[-1].options.env["ANTHROPIC_MODEL"] == "kimi-k4"


def without(value: str) -> list[dict]:
    return [each for each in CLI_LIST if each["value"] != value]


def test_c3_a_retired_model_gives_way_to_the_default_with_one_note_and_keeps_the_preference(app):
    app.cli.models = without("fable")
    prefs = {pref("claude"): "fable", "model": "fable"}
    win = app(dict(prefs))
    assert chosen(win) == "fable" and notes(win) == []
    bridge = connected(win)
    assert wait_for(lambda: "fable" not in offered(win), 20)
    default = chosen(win)
    assert default in offered(win) and wait_for(lambda: bridge.model == default)
    assert len(notes(win)) == 1, notes(win)
    assert {key: app.disk[key] for key in prefs} == prefs
    reconnect(win)  # the list arrives again: it is not told twice
    assert notes(win) == [] and chosen(win) == default
    assert {key: app.disk[key] for key in prefs} == prefs


def test_c3_the_note_is_not_repeated_in_the_same_chat(app):
    app.cli.models = without("fable")
    win = app({pref("claude"): "fable"})
    bridge = connected(win)
    assert wait_for(lambda: len(notes(win)) == 1, 20)
    bridge.models_changed.emit("claude", infos_of_claude(without("fable")))
    settle()
    assert len(notes(win)) == 1


def test_c3_a_retired_model_of_gpt_is_not_sent_nor_forgotten(app):
    win = app({"provider": "gpt-api", pref("gpt-api"): "gpt-5.5"})
    assert chosen(win) == "gpt-5.5"  # of the factory, until Codex says otherwise
    connected(win)
    assert wait_for(lambda: "gpt-5.5" not in offered(win), 20)
    assert len(notes(win)) == 1, notes(win)
    default = chosen(win)
    assert send(win, app.codex)["model"] == default != "gpt-5.5"
    assert app.disk[pref("gpt-api")] == "gpt-5.5"


def test_c3_a_model_a_third_party_retired_gives_way_to_the_default(app, monkeypatch):
    save("deepseek", ("deepseek-v5", "DeepSeek V5", True, None))
    later(monkeypatch, 25)
    app.net.answer("deepseek", {"data": [{"id": "deepseek-v6", "output_modalities": ["text"]}]})
    win = app({"provider": "deepseek", pref("deepseek"): "deepseek-v5"})
    bridge = connected(win)
    listed(win, "deepseek-v6")
    assert "deepseek-v5" not in offered(win) and chosen(win) == "deepseek-flash"
    assert wait_for(lambda: bridge.model == "deepseek-flash")
    assert len(notes(win)) == 1, notes(win)
    assert app.disk[pref("deepseek")] == "deepseek-v5"


def test_c3_a_retired_model_comes_back_when_the_provider_lists_it_again(app):
    app.cli.models = without("fable")
    first = app({pref("claude"): "fable"})
    connected(first)
    assert wait_for(lambda: "fable" not in offered(first), 20)
    app.cli.models = CLI_LIST
    second = app()
    connected(second)
    listed(second, "fable")
    third = app()
    assert chosen(third) == "fable" and connected(third).model == "fable"


# ------------------------------------------------------------ C4: nothing to show is never an empty list nor an error
ODD_CLI = {
    "no information": None,
    "no models": [],
    "not a list": "opus",
    "junk": [None, 1, {}],
    "only default": [cli_model("default", "claude-opus-5-6", "Default")],
    "it fails": RuntimeError("boom"),
}


@pytest.mark.parametrize("answer", ODD_CLI.values(), ids=ODD_CLI.keys())
@pytest.mark.parametrize("cached", [False, True], ids=["factory", "cache"])
def test_c4_an_odd_answer_of_the_cli_leaves_the_last_good_list(app, answer, cached):
    if cached:
        save("claude", ("opus", "Opus 5.6", True, None), ("mythos", "Mythos 6", True, None))
    app.cli.models = answer
    win = app({})
    connected(win)
    settle(0.2)
    assert offered(win) == (["opus", "mythos"] if cached else providers.CLAUDE.model_ids())
    assert names(win)[0] == "Opus 5.6" and notes(win) == [] and len(app.cli.made) == 1


ODD_CODEX = {
    "an error": {"modelListError": "no model list here"},
    "no data": {"modelList": {}},
    "not a list": {"modelList": {"data": "x"}},
    "empty": {"models": []},
    "all hidden": {"models": [codex_model("gpt-7", "Seven", hidden=True)]},
    "junk": {"models": [None, 1, {}]},
}


@pytest.mark.parametrize("answer", ODD_CODEX.values(), ids=ODD_CODEX.keys())
@pytest.mark.parametrize("cached", [False, True], ids=["factory", "cache"])
def test_c4_an_odd_answer_of_codex_leaves_the_last_good_list(app, answer, cached):
    if cached:
        save("gpt-api", ("gpt-7-nova", "GPT-7 Nova", True, None))
    app.codex.set(**answer)
    win = app({"provider": "gpt-api"})
    connected(win)
    assert wait_for(lambda: app.codex.received("model/list") != [], 20)
    send(win, app.codex)  # the chat goes on
    assert offered(win) == (["gpt-7-nova"] if cached else providers.GPT_API.model_ids())
    assert not [text for text in notes(win) if "model" in text.lower() or "rror" in text]


BAD_HTTP = {
    "no network": {"down": OSError("no route")},
    "server error": {"payload": {}, "status": 500},
    "bad key": {"payload": {"error": f"bad key {KEY}"}, "status": 401, "reason": f"Bad key {KEY}"},
    "redirect": {"payload": {}, "status": 302, "headers": {"Location": "https://elsewhere.example/"}},
    "not json": {"payload": b"<html>"},
    "empty": {"payload": {"data": []}},
    "odd": {"payload": {"data": [None, 1, {"id": 5}]}},
}


@pytest.mark.parametrize("case", BAD_HTTP.values(), ids=BAD_HTTP.keys())
@pytest.mark.parametrize("cached", [False, True], ids=["factory", "cache"])
def test_c4_c6_a_failed_list_leaves_the_last_good_one_and_says_nothing(
    app,
    monkeypatch,
    capfd,
    caplog,
    model_cache,  # noqa: F811
    case,
    cached,
):
    caplog.set_level(1)
    if cached:
        save("kimi", ("kimi-k4", "Kimi K4", True, None))
        later(monkeypatch, 25)
    case = dict(case)
    if "down" in case:
        app.net.down = case["down"]
    else:
        app.net.answer("kimi", case.pop("payload"), **case)
    asked = []
    module = catalog()
    real = module.fetch

    def spy(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            asked.append(args[0].id)

    monkeypatch.setattr(module, "fetch", spy)
    win = app({"provider": "kimi"})
    connected(win)
    assert wait_for(lambda: asked == ["kimi"], 20)
    settle(0.3)
    expected = providers.KIMI.model_ids() + (["kimi-k4"] if cached else [])
    assert sorted(offered(win)) == sorted(expected) and notes(win) == []
    out = capfd.readouterr()
    assert KEY not in out.out + out.err + caplog.text
    assert not model_cache.exists() or KEY not in model_cache.read_text()


def test_c4_c6_without_a_key_nothing_is_asked(app, keychain):
    payload, new, _never = HTTP_CASES["minimax"]
    app.net.answer("minimax", payload)
    keychain.items.clear()
    win = app({"provider": "kimi"})
    win._ensure_bridge()._connection.result(20)
    settle(0.3)
    assert app.net.requests == [] and offered(win) == providers.KIMI.model_ids()
    keychain.put("minimax", KEY)  # and with a key it is asked
    win._switch_provider("minimax")
    connected(win)
    listed(win, new)


# ------------------------------------------------------------ C6, C7: where and how often
@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c6_c7_the_list_is_asked_off_the_ui_thread_and_once_a_day(app, monkeypatch, provider_id):
    payload, new, _never = HTTP_CASES[provider_id]
    app.net.answer(provider_id, payload)
    first = app({"provider": provider_id})
    connected(first)
    listed(first, new)
    (request,) = app.net.requests
    assert request.thread is not threading.main_thread()
    reconnect(first)  # another connection
    second = app()  # another start of the app
    assert new in offered(second)
    connected(second)
    settle(0.3)
    assert len(app.net.requests) == 1
    later(monkeypatch, 25)
    settle(0.3)
    assert len(app.net.requests) == 1  # time alone asks nothing
    reconnect(second)
    assert wait_for(lambda: len(app.net.requests) == 2, 20)


def test_c7_a_provider_that_fails_is_not_asked_again_on_the_next_connection(app):
    app.net.answer("deepseek", {}, status=500)
    win = app({"provider": "deepseek"})
    connected(win)
    assert wait_for(lambda: len(app.net.requests) == 1, 20)
    reconnect(win)
    reconnect(win)
    settle(0.3)
    assert len(app.net.requests) == 1


def test_c7_a_third_party_does_not_get_the_list_of_the_claude_cli(app):
    app.net.answer("deepseek", HTTP_CASES["deepseek"][0])
    win = app({"provider": "deepseek"})
    connected(win)
    listed(win, "deepseek-v5")
    settle()
    assert not {"opus", "fable", "sonnet", "haiku", "mythos"} & set(offered(win))


# ------------------------------------------------------------ a late answer
def test_c8_the_late_answer_of_a_provider_that_was_left_is_ignored(app):
    app.net.answer("deepseek", HTTP_CASES["deepseek"][0])
    app.net.answer("kimi", HTTP_CASES["kimi"][0])
    gate = app.net.hold("deepseek")
    win = app({"provider": "deepseek"})
    connected(win)
    assert wait_for(lambda: len(app.net.to("deepseek")) == 1, 20)
    win._switch_provider("kimi")
    before = notes(win)
    gate.set()
    connected(win)
    listed(win, "kimi-k4")
    settle(0.3)
    assert not [model for model in offered(win) if model.startswith("deepseek")]
    assert chosen(win) == "kimi-k3.1-pro" and notes(win) == before


def test_c8_a_list_of_another_provider_is_not_applied(app):
    win = app({"provider": "claude"})
    bridge = connected(win)
    listed(win, "mythos")
    module = catalog()
    bridge.models_changed.emit("kimi", [module.ModelInfo("kimi-k4", "Kimi K4", True, None)])
    settle()
    assert sorted(offered(win)) == sorted(CLI_IDS)
    bridge.models_changed.emit("claude", infos_of_claude([cli_model("opus", "claude-opus-7", "Opus")]))
    assert wait_for(lambda: names(win) == ["Opus 7"])


# ------------------------------------------------------------ C8: refreshing does not get in the way
def test_c8_refreshing_changes_no_model_restarts_nothing_and_says_nothing(app, monkeypatch):
    changed = []
    win = app({pref("claude"): "sonnet"})
    monkeypatch.setattr(win, "change_model", changed.append)
    win.composer.model_changed.connect(changed.append)
    win.chat.add_user_message("hola", [])  # not an empty chat: a change of model would be noted
    before = dict(app.disk)
    bridge = connected(win)
    listed(win, "mythos")
    settle()
    assert chosen(win) == "sonnet" and bridge.model == "sonnet" and changed == [] and notes(win) == []
    (client,) = app.cli.made
    assert not client.disconnected and client.model_calls == [] and app.disk == before


def test_c8_refreshing_a_third_party_does_not_restart_its_cli(app):
    app.net.answer("deepseek", HTTP_CASES["deepseek"][0])
    gate = app.net.hold("deepseek")
    win = app({"provider": "deepseek"})
    win.chat.add_user_message("hola", [])
    bridge = connected(win)
    gate.set()
    listed(win, "deepseek-v5")
    bridge._connection.result(20)
    settle(0.2)
    (client,) = app.cli.made
    assert not client.disconnected and notes(win) == [] and chosen(win) == "deepseek-flash"


def test_c8_the_list_does_not_change_while_an_answer_is_under_way(app):
    win = app({})
    bridge = connected(win)
    listed(win, "mythos")
    before = names(win)
    win.set_busy(True)
    bridge.models_changed.emit("claude", infos_of_claude([cli_model("opus", "claude-opus-7", "Opus")]))
    settle()
    assert names(win) == before
    win._on_finished("")
    assert wait_for(lambda: names(win) == ["Opus 7"])


# ------------------------------------------------------------ C5: images, eye and effort follow the model
def sees(win) -> tuple[bool, bool, bool]:
    """(attach and capture, the eye, what the bridge says)"""
    composer = win.composer
    return composer._upload.isEnabled(), win.header.companion.isEnabled(), win.bridge.sees_images()


@pytest.mark.parametrize(
    ("model", "modalities", "expected"),
    [("deepseek-flash", ["text"], False), ("deepseek-v4-pro", ["text", "image"], True)],
    ids=["lost", "gained"],
)
def test_c5_images_and_the_eye_follow_what_the_provider_says_now(app, model, modalities, expected):
    app.net.answer("deepseek", {"data": [{"id": model, "input_modalities": modalities}]})
    gate = app.net.hold("deepseek")
    win = app({"provider": "deepseek", pref("deepseek"): model})
    connected(win)
    assert sees(win) == (not expected,) * 3
    gate.set()
    assert wait_for(lambda: sees(win) == (expected,) * 3, 20), sees(win)
    assert chosen(win) == model


def test_c5_a_blind_new_model_of_gpt_turns_images_off(app):
    win = app({"provider": "gpt-api"})
    connected(win)
    listed(win, "gpt-7-mini")
    win.composer.model.select_data("gpt-7-mini")
    assert not win.composer._upload.isEnabled() and not win.bridge.sees_images()
    win.composer.model.select_data("gpt-7-nova")
    assert win.composer._upload.isEnabled() and win.bridge.sees_images()


def test_c5_the_efforts_offered_are_those_of_the_chosen_model(app):
    win = app({})
    connected(win)
    listed(win, "mythos")
    assert effort_items(win.composer) == FACTORY_EFFORTS
    win.composer.model.select_data("sonnet")
    assert effort_items(win.composer) == ["low", "medium", "high"]
    win.composer.model.select_data("opus")
    assert effort_items(win.composer) == FACTORY_EFFORTS


def test_c5_a_saved_effort_the_model_does_not_take_is_not_used(app):
    save("claude", ("sonnet", "Sonnet 5.6", True, ("low", "medium", "high")))
    win = app({pref("claude"): "sonnet", "provider_effort:claude": "max"})
    valid = ("low", "medium", "high")
    assert effort_items(win.composer) == list(valid) and win.composer.effort.currentData() in valid
    app.cli.models = [cli_model("sonnet", "claude-sonnet-5-6", "Sonnet", efforts=valid)]
    connected(win)
    assert app.cli.made[0].options.effort in valid


def test_c5_gpt_gets_an_effort_the_model_takes_after_changing_model(app):
    win = app({"provider": "gpt-api", "provider_effort:gpt-api": "xhigh"})
    connected(win)
    listed(win, "gpt-7-mini")
    assert send(win, app.codex)["effort"] == "xhigh"
    win.composer.model.select_data("gpt-7-mini")
    assert effort_items(win.composer) == ["low", "medium"]
    params = send(win, app.codex)
    assert params["model"] == "gpt-7-mini" and params["effort"] in ("low", "medium")
    assert params["effort"] == win.composer.effort.currentData()


# ------------------------------------------------------------ C8: the composer
def merged(models):
    module = catalog()
    return module.merge(providers.CLAUDE, module.from_claude(models))


@pytest.fixture
def composer(qapp):
    made = Composer("sonnet", "max")
    made.resize(700, made.sizeHint().height())
    made.show()
    settle()
    made.changes = []
    made.model_changed.connect(lambda value: made.changes.append(("model", value)))
    made.effort_changed.connect(lambda value: made.changes.append(("effort", value)))
    yield made
    made.model.hidePopup()
    made.close()
    made.deleteLater()


def texts(composer) -> list[str]:
    return [composer.model.itemText(i) for i in range(composer.model.count())]


def test_c8_refresh_keeps_the_selection_and_tells_nobody(composer):
    composer.refresh_models(merged(CLI_LIST))
    assert "Mythos 6" in texts(composer) and composer.model.currentData() == "sonnet"
    assert composer.effort.currentData() in ("low", "medium", "high")  # max is not of this model
    assert composer.changes == []


def test_c8_refresh_waits_while_the_list_is_open(composer):
    before = texts(composer)
    composer.model.showPopup()
    settle()
    composer.refresh_models(merged(CLI_LIST))
    settle()
    assert texts(composer) == before
    composer.model.hidePopup()
    assert wait_for(lambda: "Mythos 6" in texts(composer))
    assert composer.model.currentData() == "sonnet" and composer.changes == []


def test_c8_refresh_waits_while_there_is_an_answer(composer):
    before = texts(composer)
    composer.set_busy(True)
    composer.refresh_models(merged(CLI_LIST))
    settle()
    assert texts(composer) == before
    composer.set_busy(False)
    assert wait_for(lambda: "Mythos 6" in texts(composer))
    assert composer.model.currentData() == "sonnet" and composer.changes == []


def test_c8_a_refresh_that_was_waiting_does_not_reach_another_provider(composer):
    composer.set_busy(True)
    composer.refresh_models(merged(CLI_LIST))
    composer.set_provider(providers.KIMI, "kimi-k3", "low")
    composer.set_busy(False)
    settle()
    assert texts(composer) == [label for label, _ in providers.KIMI.models]
    assert composer.model.currentData() == "kimi-k3"


def test_c5_refresh_turns_images_off_when_the_model_no_longer_sees(composer):
    module = catalog()
    told = []
    composer.vision_changed.connect(lambda value, _reason: told.append(value))
    blind = module.merge(providers.CLAUDE, [module.ModelInfo("sonnet", "Sonnet 5.6", False, None)])
    composer.refresh_models(blind)
    assert not composer._upload.isEnabled() and not composer.input.images_allowed
    assert told and told[-1] is False and composer.changes == []


@pytest.mark.parametrize("scaled", [1.0], indirect=True)  # with a large font two rows are the design
def test_c8_a_label_of_40_keeps_the_controls_on_one_row(app, scaled):  # noqa: F811
    label = "MiniMax M9 Highspeed Preview Ampliado XL"
    assert len(label) == 40
    app.net.answer("minimax", {"data": [{"id": "MiniMax-M9", "display_name": label}]})
    win = app({"provider": "minimax"})
    win.resize(window_size.MIN_WIDTH + 2 * SHADOW, 700)
    win.show()
    connected(win)
    listed(win, "MiniMax-M9")
    win.composer.model.select_data("MiniMax-M9")
    settle(0.2)
    controls = win.composer.controls
    rects = [controls.itemAt(index).geometry() for index in range(controls.count())]
    assert win._card.width() == window_size.MIN_WIDTH
    assert max(rect.top() for rect in rects) <= min(rect.bottom() for rect in rects), rects
    assert all(controls.geometry().contains(rect) for rect in rects), rects
    assert label in win.composer.model.toolTip() or not win.composer.model.is_elided()


def test_c2_the_window_without_a_cache_names_the_current_versions(app):
    win = app({})
    assert names(win) == ["Opus 5.6", "Sonnet 5.6", "Haiku 5.5", "Fable 5.2"]
    assert config.MODELS[0] == ("Opus 5.6", "opus")
