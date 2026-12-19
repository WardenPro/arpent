"""Le coût d'un appel : celui que le fournisseur facture quand il le dit, sinon le prix du
fichier. Le fournisseur fait foi : c'est lui qui connaît la facture."""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select

from arpent.appdb import accounts, db
from arpent.appdb.models import Chat, Usage
from arpent.assistant import config, loop, service
from arpent.assistant.providers.base import Done, Message, ToolSpec, Usage as ProviderUsage

PRICED = config.ModelSpec(cost_in=2.0, cost_out=10.0)  # 2 $ le million de tokens d'entrée


def _recorded_cost(data: dict[str, Any]) -> float:
    with db.session() as s:
        user = accounts.create_user(s, "facture@x.fr", "Facture", "Facture-2026-cache!")
        chat = Chat(user_id=user.id, title="Facture")
        s.add(chat)
        s.commit()
        service.Recorder(s, chat, "anthropic/modele", PRICED).event(
            loop.LoopEvent("usage", data), {})
        s.commit()
        return s.scalar(select(Usage.cost_usd).where(Usage.chat_id == chat.id))


def test_the_provider_bill_is_recorded_as_it_is():
    cost = _recorded_cost({"input_tokens": 1_000_000, "output_tokens": 0, "cache_read": 0,
                           "cache_write": 0, "cost_usd": 0.42})
    assert cost == pytest.approx(0.42)  # et non 2 $ au prix du fichier


def test_without_a_bill_the_call_is_priced_from_the_file():
    cost = _recorded_cost({"input_tokens": 1_000_000, "output_tokens": 0, "cache_read": 0,
                           "cache_write": 0})
    assert cost == pytest.approx(2.0)


class _Billed:
    """Un fournisseur qui répond une fois, en disant ou non ce que la réponse coûte."""

    def __init__(self, cost: float | None) -> None:
        self.cost = cost

    async def stream(self, messages: list[Message], tools: list[ToolSpec],
                     max_tokens: int = 4096, answer_only: bool = False) -> AsyncIterator[Any]:
        yield ProviderUsage(1_000, 10, cost_usd=self.cost)
        yield Done("end")


async def _usage_data(cost: float | None) -> dict[str, Any]:
    turn = loop.Turn(_Billed(cost), None, lambda ids: set())
    events = [ev async for ev in loop.run(turn, [Message("user", "Bonjour")])]
    return next(ev.data for ev in events if ev.type == "usage")


async def test_the_loop_hands_the_bill_on_only_when_the_provider_sent_one():
    assert (await _usage_data(0.42))["cost_usd"] == pytest.approx(0.42)
    assert "cost_usd" not in await _usage_data(None)
