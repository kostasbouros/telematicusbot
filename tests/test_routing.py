import datetime

import pytest

import config
import routing


def _enable(monkeypatch, *ids):
    models = {k: dict(v) for k, v in config.MODELS.items()}
    for model_id in ids:
        models[model_id]["enabled"] = True
    monkeypatch.setattr(config, "MODELS", models)
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", True)  # tests of cost order, not of the guard


def test_simple_turn_goes_to_cheapest_claude_and_complex_to_tier_two():
    assert routing.rank(1, 1000, 100) == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert routing.rank(2, 1000, 100) == ["claude-sonnet-5-5"]


def test_cheapest_enabled_model_wins(monkeypatch):
    _enable(monkeypatch, "gemini-test", "ollama-test")
    assert routing.rank(1, 1000, 100)[0] == "ollama-test"  # free and the prompt fits its context
    assert routing.rank(2, 1000, 100) == ["gemini-test", "claude-sonnet-5-5"]  # Ollama is tier 1 only


def test_context_filter_drops_a_small_local_model(monkeypatch):
    _enable(monkeypatch, "ollama-test")
    assert "ollama-test" not in routing.rank(1, 50_000, 100)  # the manual-sized seed overflows 32K


def test_warm_cache_keeps_the_conversation_on_its_claude_model(monkeypatch):
    _enable(monkeypatch, "gemini-test")
    seed = 50_000
    assert routing.rank(2, seed, 500)[0] == "gemini-test"  # cold Sonnet cache: Gemini is cheaper
    assert routing.rank(2, seed, 500, last_model="claude-sonnet-5-5")[0] == "claude-sonnet-5-5"


def test_no_capable_model_falls_back_to_the_main_model(monkeypatch):
    monkeypatch.setattr(config, "MODELS", {k: v | {"enabled": False} for k, v in config.MODELS.items()})
    assert routing.rank(1, 10, 10) == [config.MODEL]


def test_cost():
    usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000, "cache_read_tokens": 1_000_000,
             "cache_write_tokens": 1_000_000}
    assert round(routing.cost("claude-sonnet-5-5", usage), 4) == round(2 + 10 + 0.10 + 2 * 1.25, 4)


def test_explain_names_the_choice_costs_and_exclusions(monkeypatch):
    _enable(monkeypatch, "gemini-test")
    ranked = routing.rank(2, 50_000, 500)
    reason = routing.explain("complex", 2, 50_000, 500, None, ranked)
    assert reason.startswith("Screen: complex → tier 2 needed. Chose gemini-test (est. $0.0164)")
    assert "over claude-sonnet-5-5 (est. $0.1310)" in reason
    assert "claude-haiku-5-5 (tier 1)" in reason and "ollama-test (off)" in reason

    warm = routing.explain("complex", 2, 50_000, 500, "claude-sonnet-5-5",
                           routing.rank(2, 50_000, 500, "claude-sonnet-5-5"))
    assert "Chose claude-sonnet-5-5 (est. $0.0110 warm cache)" in warm


def test_explain_context_exclusion_and_screen_off(monkeypatch):
    _enable(monkeypatch, "ollama-test")
    reason = routing.explain("screen off", 1, 50_000, 100, None, routing.rank(1, 50_000, 100))
    assert reason.startswith("Screen: screen off → tier 1 needed. Chose claude-haiku-5-5")
    assert "ollama-test (context 32K < needed 52K)" in reason


def test_gemini_is_never_ranked_until_the_paid_tier_is_confirmed(monkeypatch):
    _enable(monkeypatch, "gemini-test")
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", False)
    ranked = routing.rank(2, 50_000, 500)  # Gemini would be cheapest here (see the warm-cache test)
    assert "gemini-test" not in ranked and ranked == ["claude-sonnet-5-5"]
    assert "gemini-test (off: paid tier not confirmed)" in routing.explain("complex", 2, 50_000, 500, None, ranked)


TODAY = datetime.date(2026, 12, 6)


@pytest.mark.parametrize("days_left, expected", [(91, None), (90, "retires"), (89, "retires"), (-1, "retired")])
def test_retirement_warning_window(monkeypatch, days_left, expected):
    retire = (TODAY + datetime.timedelta(days=days_left)).isoformat()
    models = {k: dict(v) for k, v in config.MODELS.items()}
    models["claude-haiku-5-5"]["retire_after"] = retire
    models["gemini-test"]["retire_after"] = retire  # disabled: never warned about
    monkeypatch.setattr(config, "MODELS", models)
    warnings = routing.retirement_warnings(today=TODAY)
    if expected is None:
        assert warnings == []
    else:
        assert len(warnings) == 1 and "claude-haiku-5-5" in warnings[0]
        assert f"{expected} on {retire}" in warnings[0] and "Replacement:" in warnings[0]


def test_every_model_has_a_replacement():
    assert all(m["replacement"] for m in config.MODELS.values())
    known = list(config._CLAUDE_PRICES) + [config.GEMINI_MODEL, config.OLLAMA_MODEL]
    assert all(config._with_lifecycle({mid: {}})[mid]["replacement"] for mid in known)
    assert "claude-sonnet-4-5" not in config._CLAUDE_PRICES  # retired 2026-11-30
