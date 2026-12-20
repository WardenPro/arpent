"""La mesure du cache (`scripts/mesure_cache.py`, #9) reste juste : à entrée égale, le
cache coûte moins cher sur chaque run, et la facture lue en base est celle du code."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mesure_cache.py"


def _measure_script():
    spec = importlib.util.spec_from_file_location("mesure_cache", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses cherche le module par son nom
    spec.loader.exec_module(module)
    return module


async def test_the_cache_makes_every_run_cheaper_on_the_same_input():
    result = await _measure_script().measure()
    assert len(result["runs"]) == 6  # 3 scénarios × 2 modèles
    for run in result["runs"]:
        cold, sans = run["avec_cache"], run["sans_cache"]
        assert cold["input_tokens"] == sans["input_tokens"]  # même entrée, autre facturation
        assert 0 < cold["cache_rate"] < 1 and cold["cache_write_tokens"] > 0
        assert cold["cost_usd"] < sans["cost_usd"]
        # Mesuré le 09/12/2026 : ×1,65 à ×3,33 à froid, ×3,5 à ×4,3 préfixe déjà écrit.
        # Le 11/12/2026 : ×3,9 à ×4,95 préfixe déjà écrit (×5,02 sur la CI). Le facteur
        # chaud croît avec le préfixe mis en cache, dont la doc des outils MCP : une
        # doc plus longue le pousse vers le haut sans que rien ne soit faux. La borne
        # haute n'attrape qu'un calcul aberrant. Le 20/12/2026, avec la règle et l'outil
        # de la carte de recherche : ×3,62 à froid, ×6,02 préfixe déjà écrit.
        assert 1.5 < run["facteur"] < 4
        assert run["facteur"] < run["facteur_chaud"] < 7


async def test_a_consultation_is_charged_to_the_specialist_who_made_it():
    result = await _measure_script().measure()
    general = next(r for r in result["runs"]
                   if r["scenario"] == "general" and r["model"] == "claude-sonnet-5-5")
    billed = {line["agent"] for line in general["avec_cache"]["par_agent"]}
    assert billed == {"L'Agent général", "L'Analyste foncier", "Le Clerc de contexte",
                      "L'Analyste de zone"}
