"""What the assistant spent, per agent and per run: the admin's cost figures.

Read from the `usage` rows, one per model call. `input_tokens` counts every token
the model read, cached or not, so the cache rate is the cache reads over that
total. A run's cost is the calls charged to it; the people who asked are not shown.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Agent, AgentRun, Usage

RUNS_SHOWN = 50
_SUMS = (func.count(Usage.id), func.coalesce(func.sum(Usage.input_tokens), 0),
         func.coalesce(func.sum(Usage.cache_read_tokens), 0),
         func.coalesce(func.sum(Usage.cache_write_tokens), 0),
         func.coalesce(func.sum(Usage.output_tokens), 0),
         func.coalesce(func.sum(Usage.cost_usd), 0.0))


@dataclass(frozen=True)
class Spend:
    label: str
    calls: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float

    @property
    def cache_rate(self) -> float:
        return self.cache_read_tokens / self.input_tokens if self.input_tokens else 0.0


@dataclass(frozen=True)
class RunSpend:
    id: str
    status: str
    created_at: int
    spend: Spend  # labelled with the agent the run was asked of


@dataclass(frozen=True)
class Report:
    total: Spend
    agents: list[Spend]  # most expensive first
    runs: list[RunSpend]  # most recent first


def _spend(label: str, row: Sequence[Any]) -> Spend:
    calls, tokens_in, read, write, out, cost = row
    return Spend(label, int(calls), int(tokens_in), int(read), int(write), int(out), float(cost))


def report(db: Session, since: int) -> Report:
    """Spend since the given instant (UTC seconds): the whole, per agent, per run."""
    names = dict(db.execute(select(Agent.id, Agent.name)).all())

    def label(agent_id: str | None) -> str:
        if agent_id is None:
            return "Sans agent"
        return names.get(agent_id, "Agent supprimé")

    total = _spend("Total", db.execute(select(*_SUMS).where(Usage.at >= since)).one())
    per_agent = [_spend(label(aid), row) for aid, *row in db.execute(
        select(Usage.agent_id, *_SUMS).where(Usage.at >= since).group_by(Usage.agent_id)).all()]
    per_agent.sort(key=lambda s: s.cost_usd, reverse=True)

    runs = db.scalars(select(AgentRun).where(AgentRun.created_at >= since)
                      .order_by(AgentRun.created_at.desc(), AgentRun.id).limit(RUNS_SHOWN)).all()
    by_run: dict[str, Sequence[Any]] = {}
    if runs:
        by_run = {rid: row for rid, *row in db.execute(
            select(Usage.run_id, *_SUMS).where(Usage.run_id.in_([r.id for r in runs]))
            .group_by(Usage.run_id)).all() if rid is not None}
    shown = [RunSpend(r.id, r.status, r.created_at,
                      _spend(label(r.agent_id), by_run.get(r.id, (0, 0, 0, 0, 0, 0.0))))
             for r in runs]
    return Report(total=total, agents=per_agent, runs=shown)
