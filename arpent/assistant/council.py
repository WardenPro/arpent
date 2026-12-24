"""The general agent's one tool: ask the provided specialists, then synthesise.

`consult_agents` runs up to `MAX_AGENTS` specialists (`agents.offered`) as
sub-agents, in parallel. Each one is an ordinary loop turn with its own role
and its own tool ceiling, and the same guard rails as a chat with it:

- never a paid tool — a sub-agent's policy is built here with
  `allow_paid=False`, whoever asked (THREAT_MODEL T1); the general agent's own
  allowlist holds no MCP tool at all. The site itself reads the page of an ad
  stored in part (`mcp_bridge.ToolBox`), which no model asks for;
- fewer model calls per sub-agent (`SUB_MAX_CALLS`), a wall-clock ceiling
  for each consultation (`TIMEOUT_S`) and at most `MAX_ROUNDS` consultations
  per question (a second round when the first one opens a question another
  specialist must settle: a price found → can it be borrowed?), so one
  question costs at most `MAX_ROUNDS × MAX_AGENTS × SUB_MAX_CALLS + a few`
  model calls;
- the specialists' answers come back to the general agent as data, cut to
  `MAX_ANSWER_CHARS` each; their token usage is reported like any other.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Optional

from . import agents, loop, mcp_bridge, ui_tools
from .providers.base import Message, Provider, ToolSpec

MAX_AGENTS = 3
MAX_ROUNDS = 2
SUB_MAX_CALLS = 8
TIMEOUT_S = 360.0
MAX_ANSWER_CHARS = 4000

def _roster() -> str:
    """Who holds which tool: the general agent has none, so this is how it knows that
    a loan is the budget adviser's `borrowing_capacity` and not a sum to do itself."""
    return "\n".join(f"- {s.slug} : {s.description} Outils : {', '.join(s.tools)}."
                     for s in agents.offered())


def consult_agents() -> ToolSpec:
    """The tool as offered now: its specialists follow `agents.offered`."""
    return ToolSpec(
        "consult_agents",
        "Pose une question à 1 à 3 agents spécialisés du site, en parallèle, et renvoie "
        "leurs réponses. Eux seuls ont les données et les calculateurs : tout chiffre "
        f"(crédit, budget, prix, rendement) passe par eux. {MAX_ROUNDS} appels au plus "
        "par question. Agents :\n" + _roster(),
        {
            "type": "object",
            "properties": {
                "consultations": {
                    "type": "array", "minItems": 1, "maxItems": MAX_AGENTS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "agent": {"type": "string",
                                      "enum": [s.slug for s in agents.offered()]},
                            "question": {"type": "string", "maxLength": 2000,
                                         "description": "question autonome, avec le lieu, "
                                                        "le budget, etc."},
                        },
                        "required": ["agent", "question"],
                    },
                },
            },
            "required": ["consultations"],
        },
    )


ToolsFactory = Callable[[mcp_bridge.ToolPolicy], Any]  # service.ToolsFactory
Consult = Callable[[dict[str, Any]], Awaitable[tuple[str, list[loop.LoopEvent]]]]


def system_prompt(seed: agents.Seed) -> str:
    """Same shape as a chat with the specialist (`service.system_prompt`),
    never the paid rule nor the search form: no person reads a specialist."""
    # equivalent mutant: form=None is as falsy as False
    return (f"{loop.system_prompt(form=False)}\n\n# Ton rôle : {seed.name}\n\n"
            f"{agents.instructions(seed)}\n\nUn autre agent te consulte : réponds "
            "en points courts et chiffrés, sans formule de politesse.")


@dataclass
class Council:
    """`provider` is the specialists' own: the model they run on (`model`, "provider/model")
    need not be the conversation's, so their calls are priced from that model's file entry."""

    provider: Provider
    tools: ToolsFactory
    exists: ui_tools.Exists
    max_tokens: int = 2048
    model: Optional[str] = None
    # Ad pages the site may read for each specialist (`mcp_bridge.ToolPolicy`).
    read_pages: int = 0
    claim: Optional[Callable[[str], bool]] = None
    # Consultations already run for this question: one Council per answer (`service._council`).
    rounds: int = 0

    async def consult(self, args: dict[str, Any]) -> tuple[str, list[loop.LoopEvent]]:
        if self.rounds >= MAX_ROUNDS:
            return json.dumps({"error": f"déjà {MAX_ROUNDS} consultations pour cette question : "
                                        "fais la synthèse avec leurs réponses"},
                              ensure_ascii=False), []
        asks = _asks(args)
        if isinstance(asks, str):
            return json.dumps({"error": asks}, ensure_ascii=False), []
        self.rounds += 1
        runs = [self._one(seed, q) for seed, q in asks]
        try:
            done = await asyncio.wait_for(asyncio.gather(*runs), TIMEOUT_S)
        except asyncio.TimeoutError:
            return json.dumps({"error": f"consultation trop longue ({TIMEOUT_S:.0f} s)"}), []
        answers, events = [], []
        consulted = []  # shown under the answer: the proof of who was really asked
        # equivalent mutant: `gather` has one answer per question, strict or not
        for (seed, question), (answer, evs) in zip(asks, done, strict=True):
            answers.append({"agent": seed.name, **answer})
            consulted.append({**agents.card(seed, question), "ok": answer["ok"],
                              "tools": list(dict.fromkeys(answer["tools"]))})
            events.extend(evs)
        events = [loop.LoopEvent("consulted", {"agents": consulted}), *events]
        return json.dumps({"answers": answers}, ensure_ascii=False), events

    async def _one(self, seed: agents.Seed,
                   question: str) -> tuple[dict[str, Any], list[loop.LoopEvent]]:
        # equivalent mutant: left out, `allow_paid` is False by default
        policy = mcp_bridge.ToolPolicy(allow_paid=False, allowlist=frozenset(seed.tools),
                                       read_pages=self.read_pages, claim=self.claim)
        history = [Message("system", system_prompt(seed)), Message("user", question)]
        used: list[str] = []
        shown: list[str] = []  # the ads it presented: the general agent may show them
        events: list[loop.LoopEvent] = []
        result: dict[str, Any] = {"ok": False, "answer": "pas de réponse"}
        async with self.tools(policy) as box:
            turn = loop.Turn(self.provider, box, self.exists, max_tokens=self.max_tokens,
                             max_calls=SUB_MAX_CALLS, model=self.model,
                             trace_id=f"specialist={seed.slug}")
            async for ev in loop.run(turn, history):
                if ev.type == "usage":
                    # Charged to this specialist, not to the general agent (`service.Recorder`).
                    events.append(loop.LoopEvent("usage", {**ev.data, "agent": seed.slug}))
                elif ev.type == "tool_end":
                    used.append(ev.data["name"])
                elif ev.type == "ui_block" and ev.data.get("type") == "listings":
                    shown.extend(ev.data["listing_ids"])
                elif ev.type == "ui_block" and ev.data.get("type") == "cashflow":
                    # Computed by the site from the specialist's figures: shown as is,
                    # and the general agent is told so (`loop.SECOND_CASHFLOW`).
                    events.append(ev)
                elif ev.type == "done":
                    result = {"ok": True, "answer": mcp_bridge.clip(ev.data["text"],
                                                                    MAX_ANSWER_CHARS)}
                elif ev.type == "error":
                    result = {"ok": False, "answer": f"échec : {ev.data['message']}"}
        if shown:
            result["presented"] = list(dict.fromkeys(shown))
        if any(ev.type == "ui_block" for ev in events):
            result["cashflow_shown"] = "carte de cash-flow affichée à l'utilisateur"
        return {**result, "tools": used}, events


def asked(args: dict[str, Any]) -> list[dict[str, Any]]:
    """Who a consultation is about to ask, for the page to say it while they work; empty
    when it will be refused."""
    asks = _asks(args)
    return [] if isinstance(asks, str) else [agents.card(seed, q) for seed, q in asks]


def _asks(args: dict[str, Any]) -> list[tuple[agents.Seed, str]] | str:
    items = args.get("consultations")
    if not isinstance(items, list) or not items:
        return "consultations : au moins un agent"
    if len(items) > MAX_AGENTS:
        return f"au plus {MAX_AGENTS} agents par question : garde les plus utiles"
    out: list[tuple[agents.Seed, str]] = []
    for item in items:
        slug = item.get("agent") if isinstance(item, dict) else None
        seed: Optional[agents.Seed] = agents.specialist(str(slug))
        question = str(item.get("question") or "").strip()[:2000] if isinstance(item, dict) else ""
        if seed is None:
            return f"agent inconnu : {slug}"
        if not question:
            return f"question vide pour {slug}"
        if any(s.slug == seed.slug for s, _ in out):
            return f"{slug} demandé deux fois"
        out.append((seed, question))
    return out
