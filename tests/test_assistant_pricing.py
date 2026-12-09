"""Le coût d'un appel : chaque token a son prix (entrée, lecture du cache, écriture)."""
from __future__ import annotations

import pytest

from mcp_scraper.assistant import config
from mcp_scraper.assistant.service import usage_cost

SONNET = config.ModelSpec(cost_in=2.0, cost_out=10.0)  # cache : multiples par défaut


def test_each_kind_of_input_token_is_billed_at_its_own_price():
    # 1 M de tokens lus : 300 k frais, 500 k relus du cache, 200 k écrits ; 100 k produits.
    cost = usage_cost(SONNET, {"input_tokens": 1_000_000, "cache_read": 500_000,
                               "cache_write": 200_000, "output_tokens": 100_000})
    assert cost == pytest.approx(0.3 * 2.0 + 0.5 * 0.2 + 0.2 * 2.5 + 0.1 * 10.0)


def test_without_cache_every_input_token_costs_the_input_price():
    assert usage_cost(SONNET, {"input_tokens": 1_000_000, "output_tokens": 0}) == pytest.approx(2.0)


def test_a_model_that_reads_cheaper_is_billed_at_the_price_its_file_gives():
    opus = config.ModelSpec(cost_in=4.0, cost_out=20.0, cache_read_in=0.20, cache_write_in=5.0)
    cost = usage_cost(opus, {"input_tokens": 1_000_000, "cache_read": 1_000_000,
                             "cache_write": 0, "output_tokens": 0})
    assert cost == pytest.approx(0.20)


def test_the_cache_prices_are_read_from_the_file_or_follow_the_documented_multiples(monkeypatch):
    monkeypatch.setenv("CLE_DE_TEST", "x")
    cfg = config.parse(
        "providers:\n"
        "  a:\n"
        "    type: anthropic\n"
        '    apiKey: "{env:CLE_DE_TEST}"\n'
        "    models:\n"
        "      explicite: {cost_in: 2, cost_out: 10, cache_read_in: 0.10}\n"
        "      defaut: {cost_in: 2, cost_out: 10}\n")
    explicite = cfg.providers["a"].models["explicite"]
    assert explicite.cache_read_price() == pytest.approx(0.10)
    assert explicite.cache_write_price() == pytest.approx(2.5)  # 1,25 × l'entrée
    defaut = cfg.providers["a"].models["defaut"]
    assert defaut.cache_read_price() == pytest.approx(0.2)  # 0,1 × l'entrée
    assert defaut.cache_write_price() == pytest.approx(2.5)
