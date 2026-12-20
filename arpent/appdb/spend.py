"""What the assistant spent, per agent and per recent run: the admin's cost figures.

The totals and the agents are read from the `usage` rows, one per model call;
`input_tokens` counts every token the model read, cached or not, so the cache rate
is the cache reads over that total. A run's own figures are not computed here: they
come from `assistant/runs.spend`, the one definition of what a run used, which the
run's cost (`RunOut.cost_usd`) reads too.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Agent, AgentRun, Usage

RUNS_SHOWN = 50
USAGE_SUMS = (
    func.count(Usage.id),
    func.coalesce(func.sum(Usage.input_tokens), 0),
    func.coalesce(func.sum(Usage.cache_read_tokens), 0),
    func.coalesce(func.sum(Usage.cache_write_tokens), 0),
    func.coalesce(func.sum(Usage.output_tokens), 0),
    func.coalesce(func.sum(Usage.cost_usd), 0.0),
)


@dataclass(frozen=True)
class Line:
    """Spend over a period: the whole of it, or one agent's."""

    label: str
    calls: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class Report:
    total: Line
    agents: list[Line]  # most expensive first
    runs: list[tuple[AgentRun, str]]  # most recent first, with the label of the agent asked


def _line(label: str, row: Sequence[Any]) -> Line:
    calls, tokens_in, read, write, out, cost = row
    return Line(label, int(calls), int(tokens_in), int(read), int(write), int(out), float(cost))


def report(db: Session, since: int) -> Report:
    """Spend since the given instant (UTC seconds), and the recent runs that started since."""
    names = dict(db.execute(select(Agent.id, Agent.name)).all())

    def label(agent_id: str | None) -> str:
        if agent_id is None:
            return "Sans agent"
        return names.get(agent_id, "Agent supprimé")

    total = _line("Total", db.execute(select(*USAGE_SUMS).where(Usage.at >= since)).one())
    per_agent = [_line(label(aid), row) for aid, *row in db.execute(
        select(Usage.agent_id, *USAGE_SUMS).where(Usage.at >= since).group_by(Usage.agent_id)).all()]
    per_agent.sort(key=lambda line: line.cost_usd, reverse=True)
    runs = db.scalars(select(AgentRun).where(AgentRun.created_at >= since)
                      .order_by(AgentRun.created_at.desc(), AgentRun.id).limit(RUNS_SHOWN)).all()
    return Report(total=total, agents=per_agent,
                  runs=[(run, label(run.agent_id)) for run in runs])
