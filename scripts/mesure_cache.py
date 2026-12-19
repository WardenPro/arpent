#!/usr/bin/env python3
"""Mesure : ce que le cache de prompt des agents fait gagner (#9).

Rejoue des runs d'agent représentatifs à travers le vrai code de l'assistant :
`service.answer` → `loop` → `providers/anthropic.py` (requêtes et lecture du flux
réels) → `Recorder` → table `usage`. Seul le serveur est simulé : il répond en flux
Anthropic selon un scénario, et facture chaque appel selon les règles documentées
du cache de prompt. Aucune clé API, aucun appel réseau : l'adresse du faux serveur
est en `.invalid`, qui ne se résout jamais.

Règles reproduites :
- le provider pose deux points de rupture : outils + système, et dernier message ;
- un appel relit ce que l'appel précédent de la même conversation a écrit, si la
  conversation n'a fait qu'ajouter des messages, et écrit le reste (écriture à
  1,25× le prix d'entrée, TTL de 5 minutes) ;
- le cache est froid au début de chaque run, et les appels sont espacés de
  quelques secondes : aucun TTL n'expire pendant un run.

Non reproduit : le décompte exact du tokenizer (les tokens sont estimés à partir
des caractères), le seuil minimal de cache, le partage du cache entre deux runs.
L'estimation des tokens ne change pas le facteur (toutes les tailles sont
multipliées par la même valeur) ; la taille des résultats d'outils, elle, le
change, et c'est pourquoi la sortie en montre la sensibilité.

Deux régimes par run : « avec cache » = le code tel qu'il est ; « sans cache » =
les mêmes requêtes, facturées tous les tokens au plein tarif d'entrée.

    .venv/bin/python scripts/mesure_cache.py
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import tempfile
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any

import httpx
import yaml
from sqlalchemy import select

from arpent.appdb import accounts, db
from arpent.appdb.models import Agent, Chat, Usage, User
from arpent.assistant import agents, config, mcp_bridge, service
from arpent.assistant.providers.anthropic import AnthropicProvider
from arpent.assistant.providers.base import CHECK_MARK, ToolSpec

CHARS_PER_TOKEN = 3.5  # estimation : prose française et JSON, sans le tokenizer Anthropic
LOOKBACK_BLOCKS = 20  # au-delà, un point de rupture ne retrouve plus l'entrée d'avant
KEY_VAR = "MESURE_CLE_FACTICE"  # une valeur sans valeur : le faux serveur ne vérifie rien

# Prix en $ par million de tokens, tels que la skill claude-api les donne au
# 09/12/2026 : entrée, sortie, lecture du cache (0,05× l'entrée), écriture (1,25×).
MODELS: dict[str, dict[str, float]] = {
    "claude-sonnet-5-5": {"cost_in": 2.0, "cost_out": 10.0, "cache_read_in": 0.10,
                          "cache_write_in": 2.50},
    "claude-opus-5-5": {"cost_in": 4.0, "cost_out": 20.0, "cache_read_in": 0.20,
                        "cache_write_in": 5.00},
}
# Une adresse en `.invalid` ne se résout jamais : même un transport mal branché ne
# pourrait pas sortir vers une vraie API.
CONFIG: dict[str, Any] = {
    "providers": {"anthropic": {"type": "anthropic", "baseURL": "https://simulateur.invalid",
                                "apiKey": f"{{env:{KEY_VAR}}}",
                                "models": {name: {"label": name, "context": 200_000, **prices}
                                           for name, prices in MODELS.items()}}},
    "default_model": "anthropic/claude-sonnet-5-5",
}

# Tailles des résultats d'outils, en caractères (JSON compact d'un vrai outil).
RESULT_CHARS = {"detect_underpriced": 2_500, "dossier": 6_000, "georisques": 2_000,
                "dvf_stats": 2_000, "pois": 3_000, "rental_yield": 1_000, "dvf": 4_000}
PROSE = ("Parcelle en zone urbaine, viabilisée, à proximité des commerces et des écoles. "
         "Mutation enregistrée au registre, prix au mètre carré dans la fourchette du secteur. ")


def _prose(chars: int) -> str:
    return (PROSE * (chars // len(PROSE) + 1))[:chars]


def _listings(n: int) -> str:
    """Le résultat de `search_cache` : n annonces avec leur score."""
    return json.dumps([{
        "id": f"2315{i:06d}", "titre": f"Appartement T2, {46 + i % 9} m², Nancy centre, balcon",
        "prix": 125_000 + 1_500 * i, "surface_m2": 46 + i % 9, "pieces": 2, "ville": "Nancy",
        "code_postal": "54000", "url": f"https://www.leboncoin.fr/ventes_immobilieres/2315{i:06d}.htm",
        "score": {"decote_pct": round(-3.5 + 0.4 * i, 1), "prix_m2": 2_600 + 30 * i,
                  "confiance": "moyenne", "motifs": ["décote vs DVF", "surface plancher"]},
    } for i in range(n)], ensure_ascii=False)


def result_for(name: str, scale: float) -> str:
    if name == "search_cache":
        return _listings(max(1, round(20 * scale)))
    chars = round(RESULT_CHARS.get(name, 1_500) * scale)
    return json.dumps({"outil": name, "resultat": _prose(chars)}, ensure_ascii=False)


# ─── Scénarios : ce que le modèle « répond » à chaque appel, par rôle ───────────
# Un pas est ("tool", nom, arguments) ou ("text", nombre de caractères).
@dataclass(frozen=True)
class Scenario:
    title: str
    agent_slug: str
    question: str
    script: dict[str, list[tuple[Any, ...]]]  # nom du rôle → ses pas, dans l'ordre


_CHASSEUR = "Le Chasseur d'affaires"
SCENARIOS: dict[str, Scenario] = {
    "specialiste": Scenario(
        title="Un run de spécialiste, 4 appels",
        agent_slug="chasseur-affaires",
        question="Y a-t-il une bonne affaire à Nancy pour un deux-pièces sous 150 000 € ? "
                 "Explique chaque décote.",
        script={_CHASSEUR: [
            ("tool", "search_cache", {"ville": "Nancy", "type_bien": "apartment", "prix_max": 150_000}),
            ("tool", "detect_underpriced", {"ville": "Nancy", "type_bien": "apartment"}),
            ("tool", "dossier", {"listing_id": "2315000003"}),
            ("text", 900),
        ]}),
    "dossier": Scenario(
        title="Un dossier sur cinq annonces, 8 appels (le plafond d'un tour)",
        agent_slug="chasseur-affaires",
        question="Fais le dossier des cinq meilleures annonces de Nancy sous 150 000 €.",
        script={_CHASSEUR: [
            ("tool", "search_cache", {"ville": "Nancy", "type_bien": "apartment", "prix_max": 150_000}),
            ("tool", "detect_underpriced", {"ville": "Nancy", "type_bien": "apartment"}),
            *[("tool", "dossier", {"listing_id": f"2315{i:06d}"}) for i in range(5)],
            ("text", 1_200),
        ]}),
    "general": Scenario(
        title="Un run de l'Agent général, 3 spécialistes consultés, 10 appels",
        agent_slug="agent-general",
        question="Ce terrain à Fessy (74) vaut-il son prix ? Regarde le foncier, le contexte "
                 "et les risques.",
        script={
            "L'Agent général": [
                ("tool", "consult_agents", {"consultations": [
                    {"agent": "analyste-foncier", "question": "Ce terrain à Fessy : prix, risques ?"},
                    {"agent": "clerc-de-contexte", "question": "Le contexte de Fessy : services ?"},
                    {"agent": "analyste-zone", "question": "Fessy face à ses voisines : rendement ?"},
                ]}),
                ("text", 1_600),
            ],
            "L'Analyste foncier": [
                ("tool", "georisques", {"commune": "Fessy", "code_insee": "74"}),
                ("tool", "dvf_stats", {"commune": "Fessy", "type_bien": "land"}),
                ("text", 700),
            ],
            "Le Clerc de contexte": [
                ("tool", "pois", {"commune": "Fessy", "categories": ["commerces", "ecoles"]}),
                ("text", 600),
            ],
            "L'Analyste de zone": [
                ("tool", "rental_yield", {"commune": "Fessy"}),
                ("tool", "dvf", {"commune": "Fessy", "type_bien": "land"}),
                ("text", 700),
            ],
        }),
}


# ─── Le faux serveur Anthropic ──────────────────────────────────────────────────
def _tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _canon(value: Any) -> str:
    """Le contenu tel que le cache le compare : sans les marqueurs cache_control."""
    def strip(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: strip(x) for k, x in v.items() if k != "cache_control"}
        if isinstance(v, list):
            return [strip(x) for x in v]
        return v
    return json.dumps(strip(value), ensure_ascii=False, sort_keys=True)


def _blocks(messages: list[dict[str, Any]]) -> int:
    return sum(len(m["content"]) if isinstance(m["content"], list) else 1 for m in messages)


class FakeAnthropic:
    """Répond en flux Messages API à partir d'un scénario, et facture chaque appel."""

    def __init__(self, script: dict[str, list[tuple[Any, ...]]], *, cache: bool,
                 prefixes: set[str] | None = None) -> None:
        self.script, self.cache = script, cache
        self.step: dict[str, int] = defaultdict(int)
        # conversation → (tokens, blocs, messages) au dernier appel ; préfixes déjà écrits
        # (un run précédent du même agent les a écrits, s'il est récent)
        self.last: dict[str, tuple[int, int, list[str]]] = {}
        self.prefixes: set[str] = set(prefixes or ())
        self.bills: list[dict[str, int]] = []

    def _bill(self, body: dict[str, Any]) -> dict[str, int]:
        prefix_text = _canon(body.get("tools", [])) + body["system"][0]["text"]
        messages = [_canon(m) for m in body["messages"]]
        prefix = _tokens(prefix_text)
        total = prefix + _tokens("".join(messages))
        if not self.cache:
            return {"input": total, "read": 0, "write": 0}
        key, conversation = _digest(prefix_text), _digest(prefix_text + messages[0])
        blocks = _blocks(body["messages"])
        read = prefix if key in self.prefixes else 0  # outils et système seuls
        if conversation in self.last:
            prev_total, prev_blocks, prev_messages = self.last[conversation]
            if (messages[: len(prev_messages)] == prev_messages
                    and blocks - prev_blocks <= LOOKBACK_BLOCKS):
                read = prev_total  # tout le préfixe écrit à l'appel précédent
        self.last[conversation] = (total, blocks, messages)
        self.prefixes.add(key)
        # Le point de rupture est sur le dernier bloc : rien ne reste hors du cache.
        return {"input": 0, "read": read, "write": total - read}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = body["system"][0]["text"]
        found = re.search(r"# Ton rôle : (.+?)\n", system)
        role = found.group(1) if found else ""
        step: tuple[Any, ...]
        if system.startswith(CHECK_MARK):
            # Le contrôle de fin de réponse (`loop.CHECK`) : facturé, hors scénario.
            step = ("verdict", "NON")
        else:
            steps = self.script[role]  # KeyError : le scénario ne joue pas ce rôle
            step = steps[min(self.step[role], len(steps) - 1)]
            self.step[role] += 1
        bill = self._bill(body)
        self.bills.append(bill)
        n = len(self.bills)
        events: list[tuple[str, dict[str, Any]]] = [("message_start", {
            "type": "message_start", "message": {
                "id": f"msg_{n}", "type": "message", "role": "assistant", "content": [],
                "model": body["model"], "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": bill["input"],
                          "cache_creation_input_tokens": bill["write"],
                          "cache_read_input_tokens": bill["read"], "output_tokens": 1}}})]
        if step[0] == "tool":
            _, name, args = step
            args_text = json.dumps(args, ensure_ascii=False)
            out, stop = _tokens(args_text), "tool_use"
            block: dict[str, Any] = {"type": "tool_use", "id": f"toolu_{n}", "name": name,
                                     "input": {}}
            events += [
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": block}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "input_json_delta",
                                                   "partial_json": args_text}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ]
        else:
            text = step[1] if step[0] == "verdict" else _prose(step[1])
            out, stop = _tokens(text), "end_turn"
            events += [
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": text}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            ]
        events += [
            ("message_delta", {"type": "message_delta",
                               "delta": {"stop_reason": stop, "stop_sequence": None},
                               "usage": {"output_tokens": max(1, out)}}),
            ("message_stop", {"type": "message_stop"}),
        ]
        stream = "".join(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                         for name, data in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=stream.encode())


# ─── Les outils MCP, comme le pont les offre (liste réelle, résultats factices) ──
class FakeToolBox:
    def __init__(self, policy: mcp_bridge.ToolPolicy, specs: list[ToolSpec],
                 refused: list[str], scale: float) -> None:
        self.policy = policy
        self._specs = [s for s in specs if policy.permits(s.name)]
        self._refused, self._scale = refused, scale

    async def tools(self) -> list[ToolSpec]:
        return self._specs

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        if name not in {s.name for s in self._specs}:
            self._refused.append(name)  # le scénario appelle un outil que cet agent n'a pas
            return '{"error": "outil non offert"}', False
        return result_for(name, self._scale), True


async def _tool_specs() -> list[ToolSpec]:
    from arpent import server

    return [ToolSpec(t.name, t.description or "", t.inputSchema)
            for t in await server.mcp.list_tools()]


def _factory(specs: list[ToolSpec], refused: list[str], scale: float) -> Callable[..., Any]:
    @asynccontextmanager
    async def tools(policy: mcp_bridge.ToolPolicy) -> AsyncIterator[FakeToolBox]:
        yield FakeToolBox(policy, specs, refused, scale)

    return tools


# ─── Un run, puis sa facture lue dans la table usage ────────────────────────────
def _sum(rows: list[Usage]) -> dict[str, Any]:
    tin = sum(r.input_tokens for r in rows)
    read = sum(r.cache_read_tokens for r in rows)
    return {"calls": len(rows), "input_tokens": tin, "cache_read_tokens": read,
            "cache_write_tokens": sum(r.cache_write_tokens for r in rows),
            "output_tokens": sum(r.output_tokens for r in rows),
            "cache_rate": read / tin if tin else 0.0,
            "cost_usd": sum(r.cost_usd for r in rows)}


async def _run(scenario: Scenario, model_id: str, *, fake: FakeAnthropic, scale: float,
               specs: list[ToolSpec], user_id: str, agent_ids: dict[str, str]) -> dict[str, Any]:
    refused: list[str] = []
    assistant = service.Assistant(
        config=config.parse(yaml.safe_dump(CONFIG)),
        provider_for=lambda spec, model: AnthropicProvider(spec, model,
                                                           transport=httpx.MockTransport(fake)),
        tools=_factory(specs, refused, scale), exists=lambda ids: set())
    with db.session() as s:
        chat = Chat(user_id=user_id, agent_id=agent_ids[scenario.agent_slug], title=scenario.title)
        s.add(chat)
        s.commit()
        async for ev in service.answer(assistant, s, chat, scenario.question, model_id):
            if ev.type == "error":
                raise RuntimeError(f"le run a échoué : {ev.data.get('message')}")
        assert not refused, f"scénario hors des outils de l'agent : {refused}"
        rows = list(s.scalars(select(Usage).where(Usage.chat_id == chat.id)))
        names = dict(s.execute(select(Agent.id, Agent.name)).all())
        by_agent: dict[str, list[Usage]] = defaultdict(list)
        for r in rows:
            by_agent[names.get(r.agent_id or "", "Sans agent")].append(r)
        return {**_sum(rows), "par_agent": [{"agent": name, **_sum(rs)}
                                            for name, rs in by_agent.items()]}


def _setup(s: Any) -> tuple[str, dict[str, str]]:
    agents.sync_system(s)
    user = s.scalar(select(User).where(User.email == "mesure@x.fr"))
    if user is None:
        user = accounts.create_user(s, "mesure@x.fr", "Mesure", "Mesure-cache-2026!")
        s.commit()
    agent_ids = {a.slug: a.id for a in s.scalars(select(Agent).where(Agent.owner_id.is_(None)))
                 if a.slug is not None}
    return user.id, agent_ids


async def measure(result_scale: float = 1.0) -> dict[str, Any]:
    """Chaque scénario, avec et sans cache, pour chaque modèle. Renvoie le détail."""
    os.environ.setdefault(KEY_VAR, "cle-factice-sans-valeur")
    db.upgrade()
    specs = await _tool_specs()
    with db.session() as s:
        user_id, agent_ids = _setup(s)
    runs = []
    for key, scenario in SCENARIOS.items():
        for model_id in MODELS:
            full = f"anthropic/{model_id}"
            kw = {"scale": result_scale, "specs": specs, "user_id": user_id, "agent_ids": agent_ids}
            # Une autre question au même agent, juste avant : il a déjà écrit son préfixe
            # (outils + système), que le run mesuré relit au lieu de le réécrire.
            before = FakeAnthropic(scenario.script, cache=True)
            await _run(replace(scenario, question=scenario.question + " Réponds en deux lignes."),
                       full, fake=before, **kw)
            froid = await _run(scenario, full, fake=FakeAnthropic(scenario.script, cache=True), **kw)
            chaud = await _run(scenario, full, **kw, fake=FakeAnthropic(
                scenario.script, cache=True, prefixes=before.prefixes))
            sans = await _run(scenario, full, fake=FakeAnthropic(scenario.script, cache=False), **kw)
            runs.append({"scenario": key, "title": scenario.title, "model": model_id,
                         "avec_cache": froid, "prefixe_chaud": chaud, "sans_cache": sans,
                         "facteur": sans["cost_usd"] / froid["cost_usd"],
                         "facteur_chaud": sans["cost_usd"] / chaud["cost_usd"]})
    return {"result_scale": result_scale, "runs": runs}


def _eur(v: float) -> str:
    return f"{v:.4f} $".replace(".", ",")


def _print(result: dict[str, Any]) -> None:
    print(f"Tokens estimés à {CHARS_PER_TOKEN} caractères par token ; résultats d'outils à "
          f"{result['result_scale']:g} × leur taille. Aucun appel réseau.\n")
    for r in result["runs"]:
        a, s = r["avec_cache"], r["sans_cache"]
        print(f"{r['title']} — {r['model']} — {a['calls']} appels au modèle")
        print(f"  sans cache : entrée {s['input_tokens']:>7} tokens            coût {_eur(s['cost_usd'])}")
        print(f"  avec cache : entrée {a['input_tokens']:>7} tokens, dont "
              f"{100 * a['cache_rate']:.0f} % relus du cache, "
              f"{a['cache_write_tokens']} écrits   coût {_eur(a['cost_usd'])}")
        c = r["prefixe_chaud"]
        print(f"  préfixe déjà écrit (run récent du même agent) : coût {_eur(c['cost_usd'])}")
        print(f"  facteur    : ×{r['facteur']:.2f} à froid, ×{r['facteur_chaud']:.2f} "
              "préfixe déjà écrit")
        if len(a["par_agent"]) > 1:
            for line in sorted(a["par_agent"], key=lambda x: -x["cost_usd"]):
                print(f"    · {line['agent']:<24} {line['calls']} appels, cache "
                      f"{100 * line['cache_rate']:.0f} %, {_eur(line['cost_usd'])}")
        print()


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # une ligne par appel simulé, inutile
    if not os.getenv("ARPENT_APP_DB_URL"):  # jamais la vraie base : une base jetable
        os.environ["ARPENT_APP_DB_URL"] = f"sqlite:///{tempfile.mkdtemp(prefix='mesure-cache-')}/app.db"
    _print(asyncio.run(measure()))
    print("Sensibilité du facteur (Sonnet 5.5) à la taille des résultats d'outils :")
    for scale in (0.5, 2.0):
        other = asyncio.run(measure(scale))
        print(f"  × {scale:g} : " + "   ".join(
            f"{r['scenario']} ×{r['facteur']:.2f}" for r in other["runs"]
            if r["model"] == "claude-sonnet-5-5"))


if __name__ == "__main__":
    main()
