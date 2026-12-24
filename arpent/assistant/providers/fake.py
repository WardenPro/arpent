"""A scripted LLM for tests and the E2E demo: same events as a real provider,
no network, fully deterministic.

A script is a list of turns; each `stream()` call plays the next one. A turn is
`{"text": "..."}`, `{"tool_calls": [{"name": ..., "arguments": {...}}]}`, or
both; `{"error": "..."}` makes the provider fail; `"pace_s": 0.3` waits that long
after each word, as a real model does. The last turn repeats once the script runs
out, so a short script can drive a long conversation.

A script may also be `{"default": [...], "roles": {"<agent name>": [...]}}`:
a call whose system prompt says « # Ton rôle : <agent name> » plays that
role's own turns. That is how the demo scripts the general agent and the
specialists it consults in parallel, each on its own counter.

A role may also be `{"questions": [[...], [...]]}`: one script per question
of the conversation, the first for its first question, and so on (the last
one for any question after). A provider lives for one answer, so its
counters start again at each question: this is how the demo scripts a
conversation that goes on, such as the search form and the search it asks for.

A script may also hold `"asks": [["favoris", [...]], ...]`: the first word found
in the person's last message plays its own turns, whoever answers. That is how
the demo acts on what is asked (« ajoute-la aux favoris ») in any conversation.

A question that carries images gets, outside the script, a reply that counts
them: the demo shows that a pasted image reached the model.

The loop's end-of-reply check (`loop.CHECK`) is answered « NON » outside the
script too: it does not use up a turn.
"""
from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from .base import (
    CHECK_MARK,
    Done,
    Event,
    Message,
    ProviderError,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
)

DEFAULT_SCRIPT: list[dict[str, Any]] = [{"text": "Bonjour ! (réponse du modèle factice)"}]


class FakeProvider:
    def __init__(self, script: list[dict[str, Any]] | dict[str, Any]) -> None:
        roles: dict[str, list[dict[str, Any]] | dict[str, Any]] = {}
        asks: list[tuple[str, list[dict[str, Any]]]] = []
        if isinstance(script, dict):
            roles = dict(script.get("roles") or {})
            asks = [(word.casefold(), turns) for word, turns in script.get("asks") or []]
            script = list(script.get("default") or [])
        self.script = script or DEFAULT_SCRIPT
        self.roles = roles
        self.asks = asks
        self.ask_turn = 0
        self.turn = 0
        self.role_turns: dict[str, int] = {}
        self.seen: list[list[Message]] = []  # what each call received, for assertions
        self.offered: list[list[str]] = []  # the tool names each call was offered
        # Whether each call forbade tools. The script's tool calls are played all
        # the same: a provider may ignore it, and the loop must hold anyway.
        self.answer_only: list[bool] = []

    def _step(self, messages: list[Message]) -> dict[str, Any]:
        said = next((m.content.casefold() for m in reversed(messages) if m.role == "user"), "")
        asked = next((turns for word, turns in self.asks if word in said), None)
        if asked:
            self.ask_turn += 1
            return asked[min(self.ask_turn, len(asked)) - 1]
        system = messages[0].content if messages and messages[0].role == "system" else ""
        role = next((r for r in self.roles if f"# Ton rôle : {r}\n" in system), None)
        if role is None:
            script, n = self.script, self.turn
            self.turn += 1
        else:
            script, n = _for_question(self.roles[role], messages), self.role_turns.get(role, 0)
            self.role_turns[role] = n + 1
        return script[min(n, len(script) - 1)]

    @classmethod
    def from_env(cls) -> FakeProvider:
        path = os.environ.get("ARPENT_FAKE_LLM_SCRIPT")
        return cls(json.loads(Path(path).read_text()) if path else DEFAULT_SCRIPT)

    async def stream(self, messages: list[Message], tools: list[ToolSpec],
                     max_tokens: int = 4096, answer_only: bool = False) -> AsyncIterator[Event]:
        if messages and messages[0].content.startswith(CHECK_MARK):
            # The loop's end-of-reply check: a scripted reply never promises work.
            yield TextDelta("NON")
            yield Done()
            return
        self.seen.append(list(messages))
        self.offered.append([t.name for t in tools])
        self.answer_only.append(answer_only)
        last = messages[-1] if messages else None
        seen = len(last.images) if last is not None and last.role == "user" else 0
        step: dict[str, Any] = ({"text": f"Je vois {seen} image{'s' if seen > 1 else ''} (modèle factice)."}
                if seen else self._step(messages))
        if "error" in step:
            raise ProviderError(step["error"])
        text = step.get("text", "")
        # Word by word, like a real stream, so the UI's incremental rendering is exercised.
        words = text.split(" ") if text else []
        for i, word in enumerate(words):
            yield TextDelta(word if i == len(words) - 1 else word + " ")
            if "pace_s" in step:
                await asyncio.sleep(step["pace_s"])
        calls: list[dict[str, Any]] = list(step.get("tool_calls") or [])
        for i, c in enumerate(calls):
            yield ToolCall(c.get("id", f"fake_{self.turn}_{i}"), c["name"], c.get("arguments", {}))
        yield Usage(sum(len(m.content) for m in messages) // 4, len(text) // 4)
        yield Done("tool_use" if calls else "end")


def _for_question(script: list[dict[str, Any]] | dict[str, Any],
                  messages: list[Message]) -> list[dict[str, Any]]:
    """A role's script, or the one for this question of the conversation."""
    if not isinstance(script, dict):
        return script
    scripts: list[list[dict[str, Any]]] = list(script.get("questions") or [DEFAULT_SCRIPT])
    asked = sum(1 for m in messages if m.role == "user")
    return scripts[min(max(asked, 1), len(scripts)) - 1]
