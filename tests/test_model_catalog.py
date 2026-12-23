"""Lista de modelos siempre al día: the catalogue (core/model_catalog.py), without window or bridges.

The name of each test starts with the criterion it checks (.pipeline/features/modelos-al-dia.md).
"""

import dataclasses
import json
import os
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

import claude_panel
from claude_panel.core import providers
from models_fakes import (
    CLI_IDS,
    CLI_LIST,
    CODEX_IDS,
    CODEX_LIST,
    DEEPSEEK_LIST,
    HOSTS,
    HTTP_CASES,
    KEY,
    PATHS,
    catalog,
    cli_model,
    codex_model,
    effort_values,
    later,
    model_cache,  # noqa: F401 - autouse fixture
    net,  # noqa: F401 - the fixture
)

FACTORY = (*providers.PROVIDERS,)
CLI_PROVIDERS = (providers.CLAUDE, providers.CLAUDE_API)
FORBIDDEN_EFFORTS = {"ultra", "persistent"}


def ids(infos) -> list[str]:
    return [each.id for each in infos]


def info(model: str, label: str | None = None, images=None, efforts=None):
    return catalog().ModelInfo(model, label or model, images, efforts)


def from_claude(provider=providers.CLAUDE, models=CLI_LIST):
    return catalog().merge(provider, catalog().from_claude(models))


def from_codex(provider=providers.GPT, data=CODEX_LIST):
    return catalog().merge(provider, catalog().from_codex(data))


def from_http(provider, payload):
    return catalog().merge(provider, catalog().from_http(provider, payload))


def labels(provider) -> dict[str, str]:
    return {value: label for label, value in provider.models}


# ------------------------------------------------------------ C1, C2: Claude
@pytest.mark.parametrize("provider", CLI_PROVIDERS, ids=lambda p: p.id)
def test_c1_c2_the_aliases_of_the_cli_replace_the_factory_list(provider):
    merged = from_claude(provider)
    assert sorted(merged.model_ids()) == sorted(CLI_IDS)  # neither «default» nor full ids
    assert labels(merged) == {
        "opus": "Opus 5.6",
        "fable": "Fable 5.2",
        "sonnet": "Sonnet 5.6",
        "haiku": "Haiku 5.5",
        "mythos": "Mythos 6",
    }
    assert merged.id == provider.id and merged.default_model in merged.model_ids()


def test_c2_the_label_is_the_version_the_cli_resolves_not_its_display_name():
    merged = from_claude(models=[cli_model("opus", "claude-opus-6-1", "Opus (1M context)")])
    assert labels(merged) == {"opus": "Opus 6.1"}


def test_c2_the_date_of_a_resolved_model_is_not_part_of_its_label():
    merged = from_claude(models=[cli_model("haiku", "claude-haiku-4-5-20251001", "Haiku")])
    assert labels(merged) == {"haiku": "Haiku 4.5"}


@pytest.mark.parametrize("provider", CLI_PROVIDERS, ids=lambda p: p.id)
def test_c5_a_new_alias_of_claude_sees_images(provider):
    assert from_claude(provider).sees_images("mythos")


def test_c1_the_factory_lists_of_claude_name_the_current_versions():
    for provider in CLI_PROVIDERS:
        assert labels(provider)["opus"] == "Opus 5.6" and labels(provider)["sonnet"] == "Sonnet 5.6"


# ------------------------------------------------------------ C1, C5: GPT
@pytest.mark.parametrize("provider", providers.CODEX_PROVIDERS, ids=lambda p: p.id)
def test_c1_c5_the_list_of_codex_replaces_the_factory_one_without_the_hidden(provider):
    merged = from_codex(provider)
    assert sorted(merged.model_ids()) == sorted(CODEX_IDS)  # gpt-5.5 is gone, gpt-7-secret never came
    assert labels(merged)["gpt-7-nova"] == "GPT-7 Nova"
    assert merged.default_model in merged.model_ids()


def test_c1_the_default_is_still_valid_when_codex_no_longer_lists_it():
    merged = from_codex(data=[codex_model("gpt-7-nova", "GPT-7 Nova")])
    assert merged.default_model == "gpt-7-nova" and merged.valid_model("gpt-6.3-astra") == "gpt-7-nova"


def test_c5_images_come_from_codex_and_a_new_model_without_that_data_is_blind():
    merged = from_codex(
        data=[
            codex_model("gpt-7-nova", "Nova", images=True),
            codex_model("gpt-7-mini", "Mini", images=False),
            codex_model("gpt-7-mute", "Mute", images=None),
            codex_model("gpt-6.3-astra", "Astra", images=None),  # known: what the factory says
        ]
    )
    seen = {model: merged.sees_images(model) for model in merged.model_ids()}
    assert seen == {"gpt-7-nova": True, "gpt-7-mini": False, "gpt-7-mute": False, "gpt-6.3-astra": True}


# ------------------------------------------------------------ C1, C5: the lists asked by HTTP
@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c1_c5_an_http_list_adds_the_new_chat_models_and_keeps_the_factory_ones(provider_id):
    provider = providers.get(provider_id)
    payload, new, never = HTTP_CASES[provider_id]
    merged = from_http(provider, payload)
    offered = merged.model_ids()
    assert new in offered and not set(never) & set(offered), offered
    assert set(provider.model_ids()) <= set(offered) and len(offered) == len(set(offered))
    assert merged.default_model == provider.default_model


def test_c1_the_new_models_of_an_http_list_have_their_name():
    assert labels(from_http(providers.DEEPSEEK, DEEPSEEK_LIST))["deepseek-v5"] == "DeepSeek V5"
    payload = HTTP_CASES["minimax"][0]
    assert labels(from_http(providers.MINIMAX, payload))["MiniMax-M5"] == "MiniMax M5"
    kimi = from_http(providers.KIMI, HTTP_CASES["kimi"][0])  # it gives no names
    assert 0 < len(labels(kimi)["kimi-k4"]) <= 40


def test_c5_images_come_from_the_provider_then_from_the_factory_and_else_there_are_none():
    deepseek = from_http(providers.DEEPSEEK, DEEPSEEK_LIST)
    assert deepseek.sees_images("deepseek-v5")  # it says so
    assert not deepseek.sees_images("deepseek-v5-mini")  # new and silent
    assert deepseek.sees_images("deepseek-flash") and not deepseek.sees_images("deepseek-v4-pro")  # the factory
    minimax = from_http(providers.MINIMAX, {"data": [{"id": "MiniMax-M4"}, {"id": "MiniMax-M5"}]})
    assert minimax.sees_images("MiniMax-M4") and not minimax.sees_images("MiniMax-M5")
    changed = {"data": [{"id": "deepseek-v4-pro", "input_modalities": ["text", "image"]}]}
    assert from_http(providers.DEEPSEEK, changed).sees_images("deepseek-v4-pro")


def test_c4_glm_keeps_the_factory_list():
    assert from_http(providers.GLM, {"data": [{"id": "glm-9"}]}).models == providers.GLM.models


# ------------------------------------------------------------ C5: efforts
def test_c5_the_factory_has_no_efforts_per_model():
    for provider in FACTORY:
        assert not provider.model_efforts
        for model in provider.model_ids():
            assert effort_values(provider, model) == [value for _, value in provider.efforts]


def test_c5_a_model_offers_the_efforts_it_takes_among_those_of_its_provider():
    claude = from_claude()
    assert effort_values(claude, "sonnet") == ["low", "medium", "high"]
    assert effort_values(claude, "opus") == ["low", "medium", "high", "xhigh", "max"]
    assert effort_values(claude, "haiku") == [value for _, value in providers.CLAUDE.efforts]  # it says nothing
    gpt = from_codex()
    assert effort_values(gpt, "gpt-7-mini") == ["low", "medium"]
    assert effort_values(gpt, "gpt-7-nova") == ["low", "medium", "high", "xhigh"]  # no max, ultra nor persistent
    assert effort_values(from_http(providers.DEEPSEEK, DEEPSEEK_LIST), "deepseek-v5") == ["low", "high"]


@pytest.mark.parametrize("efforts", [(), ("ultra", "persistent"), ("minimal",)])
def test_c5_with_no_usable_effort_a_model_keeps_those_of_its_provider(efforts):
    merged = from_codex(data=[codex_model("gpt-7-odd", "Odd", efforts=efforts)])
    offered = effort_values(merged, "gpt-7-odd")
    assert offered == [value for _, value in providers.GPT.efforts] and not FORBIDDEN_EFFORTS & set(offered)


def test_c5_an_effort_the_model_does_not_take_is_not_valid_for_it():
    claude = from_claude()
    assert claude.valid_effort("max", "opus") == "max"
    assert claude.valid_effort("high", "sonnet") == "high"
    assert claude.valid_effort("max", "sonnet") in ("low", "medium", "high")
    low_only = from_codex(data=[codex_model("gpt-7-low", "Low", efforts=("low",))])
    assert low_only.valid_effort("xhigh", "gpt-7-low") == "low"
    assert low_only.valid_effort(None, "gpt-7-low") == "low"


# ------------------------------------------------------------ C3, C4: merging never leaves the app without models
def test_c3_merging_touches_neither_the_factory_provider_nor_the_fixed_ids():
    before = dataclasses.replace(providers.GPT)
    merged = from_codex(data=[codex_model("gpt-7-nova", "Nova")])
    assert before == providers.GPT and merged is not providers.GPT
    assert (merged.small_model, merged.probe_model) == (providers.GPT.small_model, providers.GPT.probe_model)
    deepseek = from_http(providers.DEEPSEEK, DEEPSEEK_LIST)  # it says 1 048 576 of context
    assert (deepseek.small_model, deepseek.compact_window) == ("deepseek-flash", 786_432)


@pytest.mark.parametrize("weird", [[], [None], ["opus", 5], [{"id": "x"}]], ids=["empty", "none", "junk", "dicts"])
@pytest.mark.parametrize("provider", FACTORY, ids=lambda p: p.id)
def test_c4_merging_nothing_usable_gives_the_factory_list(provider, weird):
    merged = catalog().merge(provider, weird)
    assert (merged.models, merged.default_model) == (provider.models, provider.default_model)


BROKEN = [None, "", "x", 5, {}, [], [None, 1, "x", []], [{}], [{"value": 5, "id": 5}], [{"value": None, "id": None}]]


@pytest.mark.parametrize("broken", BROKEN, ids=repr)
def test_c4_a_broken_list_of_the_cli_or_of_codex_gives_nothing(broken):
    assert catalog().from_claude(broken) == [] and catalog().from_codex(broken) == []


@pytest.mark.parametrize("broken", [*BROKEN, {"data": None}, {"data": "x"}, {"data": [None, 1, {}]}], ids=repr)
@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c4_a_broken_http_answer_gives_nothing(provider_id, broken):
    assert catalog().from_http(providers.get(provider_id), broken) == []


def test_c4_a_list_with_only_hidden_or_default_models_gives_the_factory_one():
    assert from_claude(models=[cli_model("default", "claude-opus-5-6", "Default")]).models == providers.CLAUDE.models
    assert from_codex(data=[codex_model("gpt-7", "Seven", hidden=True)]).models == providers.GPT.models


def test_c4_one_broken_entry_does_not_lose_the_others():
    merged = from_claude(models=[None, {"value": "x y"}, cli_model("opus", "claude-opus-5-6", "Opus"), 7])
    assert merged.model_ids() == ["opus"]


# ------------------------------------------------------------ external data is checked
BAD_IDS = [
    "",
    "two words",
    "a;rm",
    "a/b",
    "../x",
    "a\nb",
    "m$HOME",
    "m=1",
    "modelo-ñ",
    "x" * 81,
    "opus[1m]",
    "modelo\n",
]


@pytest.mark.parametrize("bad", BAD_IDS, ids=repr)
def test_c4_an_odd_id_is_left_out(bad):
    assert bad not in ids(catalog().from_codex([codex_model(bad, "Odd"), codex_model("good", "Good")]))
    assert ids(catalog().from_claude([cli_model(bad, "claude-opus-5-6", "Odd")])) == []
    payload = {"data": [{"id": f"deepseek-{bad}" if bad else bad, "output_modalities": ["text"]}]}
    assert catalog().from_http(providers.DEEPSEEK, payload) == []


def test_c4_the_ids_the_providers_use_are_kept():
    good = ["x" * 80, "a.b_c:d-1", "MiniMax-M4"]
    assert ids(catalog().from_codex([codex_model(each, "Good") for each in good])) == good


def test_c8_no_label_is_longer_than_40():
    long = "L" * 500
    merged = [
        from_codex(data=[codex_model("gpt-7", long)]),
        from_http(providers.MINIMAX, {"data": [{"id": "MiniMax-M9", "display_name": long}]}),
        from_http(providers.DEEPSEEK, {"data": [{"id": "deepseek-v9", "name": long}]}),
        from_http(providers.KIMI, {"data": [{"id": "kimi-k9" + "-x" * 36}]}),  # 79: its label is made from the id
        from_claude(models=[cli_model("opus", "claude-" + "o" * 70, long)]),
    ]
    for provider in merged:
        assert all(0 < len(label) <= 40 for label, _ in provider.models), provider.models


def test_c8_a_label_of_40_is_kept_whole():
    label = "A" * 40
    assert labels(from_codex(data=[codex_model("gpt-7", label)])) == {"gpt-7": label}


def test_c4_a_huge_list_is_cut_to_40_models():
    many = [codex_model(f"gpt-{n}", f"GPT {n}") for n in range(5000)]
    assert len(catalog().from_codex(many)) == 40
    assert len(from_codex(data=many).models) == 40
    assert len(catalog().from_claude([cli_model(f"m{n}", f"claude-m-{n}", "M") for n in range(5000)])) == 40
    payload = {"data": [{"id": f"kimi-k{n}"} for n in range(5000)]}
    assert len(catalog().from_http(providers.KIMI, payload)) == 40
    assert len(from_http(providers.KIMI, payload).models) <= 40 + len(providers.KIMI.models)


# ------------------------------------------------------------ C4, C7: the cache
NOVA = ("gpt-7-nova", "GPT-7 Nova", True, ("low", "medium"))


def save_nova(provider_id="gpt"):
    catalog().save(provider_id, [catalog().ModelInfo(*NOVA)])


def test_c4_without_a_cache_the_list_is_the_factory_one(net):  # noqa: F811
    for provider in FACTORY:
        assert catalog().load(provider).models == provider.models
    assert net.requests == []


def test_c3_what_was_saved_is_loaded_by_the_same_provider_without_the_network(model_cache, net):  # noqa: F811
    save_nova()
    assert model_cache.is_file()  # config.CACHE_DIR / "models.json"
    loaded = catalog().load(providers.GPT)
    assert labels(loaded) == {"gpt-7-nova": "GPT-7 Nova"} and loaded.sees_images("gpt-7-nova")
    assert effort_values(loaded, "gpt-7-nova") == ["low", "medium"]
    assert catalog().load(providers.GPT_API).models == providers.GPT_API.models
    assert net.requests == []


def test_c3_saving_one_provider_keeps_the_others():
    save_nova()
    catalog().save("kimi", [info("kimi-k9", "Kimi K9")])
    assert catalog().load(providers.GPT).model_ids() == ["gpt-7-nova"]
    assert "kimi-k9" in catalog().load(providers.KIMI).model_ids()


DAMAGE = {
    "empty": b"",
    "cut": b'{"gpt": [',
    "not json": b"hola",
    "a list": b"[1, 2]",
    "a number": b"7",
    "odd values": b'{"gpt": 7}',
    "binary": bytes(range(256)) * 16,
    "huge": b"x" * (16 * 1024 * 1024),
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_c4_a_damaged_cache_gives_the_factory_list_and_can_be_written_again(model_cache, damage):  # noqa: F811
    catalog()
    model_cache.parent.mkdir(parents=True)
    model_cache.write_bytes(damage)
    assert catalog().load(providers.GPT).models == providers.GPT.models
    save_nova()
    assert catalog().load(providers.GPT).model_ids() == ["gpt-7-nova"]


def test_c4_what_is_read_from_the_cache_is_checked_too(model_cache):  # noqa: F811
    catalog().save("kimi", [info("kimi-k9", "Kimi K9"), info("kimi-k8", "Kimi K8")])
    text = model_cache.read_text()
    model_cache.write_text(text.replace("kimi-k9", "kimi k9; rm").replace("Kimi K8", "K" * 500))
    loaded = catalog().load(providers.KIMI)
    assert "kimi k9; rm" not in loaded.model_ids()
    assert all(len(label) <= 40 for label, _ in loaded.models)


def test_c4_a_failed_write_leaves_the_last_good_list(monkeypatch):
    save_nova()

    def full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(os, "replace", full)
        try:
            catalog().save("gpt", [info("gpt-8", "Eight")])
        except OSError:
            pass  # the caller decides what to do with it
    assert catalog().load(providers.GPT).model_ids() == ["gpt-7-nova"]


def test_c7_a_list_is_stale_without_a_cache_and_after_24_hours(monkeypatch):
    assert catalog().is_stale("deepseek")
    catalog().save("deepseek", [info("deepseek-v5")])
    assert not catalog().is_stale("deepseek") and catalog().is_stale("kimi")
    with monkeypatch.context() as patched:
        later(patched, 23)
        assert not catalog().is_stale("deepseek")
    later(monkeypatch, 25)
    assert catalog().is_stale("deepseek")


def test_c7_the_catalogue_needs_neither_qt_nor_the_sdk():
    code = (
        "import sys, claude_panel.core.model_catalog; "
        "print([m for m in sys.modules if m.split('.')[0] in ('PySide6', 'claude_agent_sdk')])"
    )
    env = os.environ | {"PYTHONPATH": str(Path(claude_panel.__file__).parents[1])}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


# ------------------------------------------------------------ C6: the request
def fetch(provider, key=KEY):
    """(models, the error): `fetch` may raise or give nothing when it cannot."""
    module = catalog()  # outside the try: a missing module is not «an error of the request»
    function = module.fetch
    try:
        return function(provider, key, timeout=5), None
    except Exception as error:  # noqa: BLE001 - either way is fine, what matters is what it says
        return [], error


def said(error) -> str:
    return "" if error is None else repr(error) + "".join(traceback.format_exception(error))


@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c6_the_key_goes_only_to_the_address_of_its_provider(net, provider_id):  # noqa: F811
    payload, new, _never = HTTP_CASES[provider_id]
    net.answer(provider_id, payload)
    infos, error = fetch(providers.get(provider_id))
    assert error is None and new in ids(infos)
    (request,) = net.requests
    assert (request.scheme, request.host, request.port, request.method) == ("https", HOSTS[provider_id], 443, "GET")
    assert request.path.split("?")[0] == PATHS[provider_id] and KEY not in request.path
    if provider_id == "minimax":
        assert request.headers["x-api-key"] == KEY
    else:
        assert request.headers["authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("provider_id", sorted(HTTP_CASES))
def test_c6_a_redirect_is_not_followed(net, provider_id, status):  # noqa: F811
    net.answer(provider_id, {}, status=status, headers={"Location": "https://elsewhere.example/models"})
    net.answer("elsewhere.example", HTTP_CASES[provider_id][0])
    infos, error = fetch(providers.get(provider_id))
    assert infos == [] and [each.host for each in net.requests] == [HOSTS[provider_id]]
    assert KEY not in said(error)


@pytest.mark.parametrize(
    "provider",
    [providers.CLAUDE, providers.CLAUDE_API, providers.GPT, providers.GPT_API, providers.GLM],
    ids=lambda p: p.id,
)
def test_c6_who_is_not_asked_by_http(net, provider):  # noqa: F811
    infos, _error = fetch(provider)
    assert infos == [] and net.requests == []


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_c6_an_error_that_repeats_the_key_does_not_carry_it(net, capfd, caplog, status):  # noqa: F811
    caplog.set_level(1)
    net.answer("deepseek", {"error": {"message": f"bad key {KEY}"}}, status=status, reason=f"Bad key {KEY}")
    infos, error = fetch(providers.DEEPSEEK)
    assert infos == [] and KEY not in said(error)
    out = capfd.readouterr()
    assert KEY not in out.out + out.err + caplog.text


def test_c6_the_key_is_not_in_the_cache(model_cache, net):  # noqa: F811
    net.answer("deepseek", DEEPSEEK_LIST)
    infos, _error = fetch(providers.DEEPSEEK)
    catalog().save("deepseek", infos)
    assert "deepseek-v5" in model_cache.read_text() and KEY not in model_cache.read_text()


def test_c6_a_huge_answer_is_not_read(net):  # noqa: F811
    pad = b'{"pad": "' + b"x" * (32 * 1024 * 1024) + b'", "data": [{"id": "deepseek-v9"}]}'
    net.answer("deepseek", pad)
    infos, _error = fetch(providers.DEEPSEEK)
    assert infos == [] and len(net.requests) == 1


@pytest.mark.parametrize("body", [b"", b"not json", b"[1]", b'{"data": "x"}', b"{}", b"\xff\xfe", b"[" * 100_000])
def test_c4_an_odd_answer_gives_nothing(net, body):  # noqa: F811
    net.answer("kimi", body)
    infos, _error = fetch(providers.KIMI)
    assert infos == [] and len(net.requests) == 1


@pytest.mark.parametrize("down", [OSError("no route"), TimeoutError("timed out"), ConnectionResetError()], ids=repr)
def test_c4_without_network_there_are_no_models_and_the_key_is_not_told(net, down):  # noqa: F811
    net.down = down
    infos, error = fetch(providers.MINIMAX)
    assert infos == [] and KEY not in said(error)


def test_c4_a_cache_file_is_json(model_cache):  # noqa: F811
    save_nova()
    json.loads(model_cache.read_text(encoding="utf-8"))
