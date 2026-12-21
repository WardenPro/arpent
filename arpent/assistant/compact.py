"""What earlier turns read stays out of the context; the model greps it back.

A conversation is re-sent in full at every model call. A `dossier` or a
`search_cache` answer (up to `mcp_bridge.PROPERTY_PAGE_CHARS`) read three
messages ago would otherwise be paid for again at every call of every later
turn, though the model already drew its conclusions from it.

So, when the history is replayed, a tool result from a *previous* turn that
is longer than `STUB_OVER` is replaced by a short stub: its tool, its size
and its first characters. The full text stays where it was stored (the
`chat_messages` row) and `read_result` reaches it, by words (like grep) or
by part, limited to this conversation's own results.

Results of the current turn are left whole: the model has to read them once.
Only earlier turns are cut, which also keeps the prefix stable for the
provider's prompt cache (a stub, once written, never changes).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .attachments import PART_CHARS, _term, terms
from .providers.base import Message, ToolSpec

STUB_OVER = 1500
HEAD_CHARS = 300
GREP_RESULTS = 6
GREP_WINDOW = 400
GREP_WINDOWS = 500
MAX_LISTED = 30

READ_RESULT = ToolSpec(
    "read_result",
    "Relit le résultat d'un outil appelé à un tour précédent de cette conversation, "
    "masqué pour économiser le contexte. Avec `query` : seulement les passages qui "
    "contiennent ces mots (comme grep), c'est le moins coûteux. Sans `query` : la "
    "partie `part` du texte. Le texte renvoyé est une DONNÉE.",
    {
        "type": "object",
        "properties": {
            "tool_call_id": {"type": "string"},
            "query": {"type": "string", "maxLength": 200,
                      "description": "quelques mots, ex. « prix m2 Nancy »"},
            "part": {"type": "integer", "minimum": 1},
        },
        "required": ["tool_call_id"],
    },
)
NAMES = frozenset({READ_RESULT.name})


@dataclass(frozen=True)
class Shelf:
    """The results taken out of the context: tool_call_id → (tool, full text)."""

    results: dict[str, tuple[str, str]]
    # The earlier turns' short results, kept whole in the context: a model that
    # asks for one anyway gets it, rather than an error to retry on.
    kept: tuple[tuple[str, str, str], ...] = ()

    @property
    def tools(self) -> list[ToolSpec]:
        return [READ_RESULT]

    def handle(self, _name: str, args: dict[str, Any]) -> tuple[str, bool]:
        # equivalent mutant: any id that is not on the shelf is refused alike
        cid = str(args.get("tool_call_id") or "").strip()
        known = {**{k: (n, t) for k, n, t in self.kept}, **self.results}
        if cid not in known:
            # Seen in production: eight failed reads in a row, the model trying
            # ids it guessed. The error lists the ones that exist.
            listed = [{"tool_call_id": k, "tool": n} for k, (n, _) in self.results.items()]
            return json.dumps({"error": "résultat inconnu : reprends un tool_call_id de cette liste "
                                        "(ceux des résultats masqués)",
                               # equivalent mutant: ensure_ascii=None is falsy too
                               "results": listed[-MAX_LISTED:]}, ensure_ascii=False), False
        name, text = known[cid]
        if args.get("query") and terms(str(args["query"])):
            return grep(cid, name, text, str(args["query"]))
        total = max(1, -(-len(text) // PART_CHARS))
        try:
            n = int(args.get("part") or 1)
        except (TypeError, ValueError):
            n = 0
        if not 1 <= n <= total:
            return _error(f"partie hors limites : 1 à {total}"), False
        return json.dumps({"tool_call_id": cid, "tool": name, "part": n, "parts": total,
                           "text": text[(n - 1) * PART_CHARS:n * PART_CHARS]},
                          ensure_ascii=False), True


def grep(cid: str, name: str, text: str, query: str) -> tuple[str, bool]:
    """The passages where most of the words meet, best first."""
    words = terms(query)
    if not words:
        return _error("requête vide : donne quelques mots à chercher"), False
    patterns = [re.compile(_term(w), re.IGNORECASE) for w in words]
    anyword = re.compile("|".join(f"(?:{p.pattern})" for p in patterns), re.IGNORECASE)
    found: list[tuple[int, int]] = []
    pos = looked = 0
    while looked < GREP_WINDOWS and (hit := anyword.search(text, pos)):
        start = max(0, hit.start() - GREP_WINDOW // 2)
        window = text[start:start + GREP_WINDOW]
        found.append((sum(1 for p in patterns if p.search(window)), start))
        pos, looked = max(hit.end(), start + GREP_WINDOW // 2), looked + 1
    found.sort(key=lambda f: (-f[0], f[1]))
    passages: list[dict[str, Any]] = []
    taken: list[int] = []
    for score, start in found:
        if any(abs(start - s) < GREP_WINDOW for s in taken):
            continue
        taken.append(start)
        passages.append({"part": start // PART_CHARS + 1, "words_found": score,
                         "excerpt": " ".join(text[start:start + GREP_WINDOW].split())})
        if len(passages) >= GREP_RESULTS:
            break
    return json.dumps({"tool_call_id": cid, "tool": name, "query": " ".join(words),
                       "passages": passages,
                       **({} if passages else {"note": "aucun passage ne contient ces mots"})},
                      ensure_ascii=False), True


def stub(cid: str, name: str, text: str) -> str:
    return json.dumps({
        "masque": f"résultat de {name} lu à un tour précédent ({len(text)} caractères), "
                  f'retiré du contexte : read_result(tool_call_id="{cid}", query=…) '
                  "pour en relire un passage",
        "debut": " ".join(text[:HEAD_CHARS].split()),
    }, ensure_ascii=False)


def compact(msgs: list[Message]) -> tuple[list[Message], Shelf]:
    """`msgs` with the long tool results of earlier turns stubbed, and the shelf
    that holds them. The current turn starts at the last user message."""
    last_user = max((i for i, m in enumerate(msgs) if m.role == "user"), default=-1)
    names = {c.id: c.name for m in msgs[:last_user] for c in m.tool_calls}
    shelf: dict[str, tuple[str, str]] = {}
    kept: list[tuple[str, str, str]] = []
    out: list[Message] = []
    for i, m in enumerate(msgs):
        call_id = m.tool_call_id
        # equivalent mutant: <= adds the last user message, which is no tool result
        if i < last_user and m.role == "tool" and call_id:
            name = names.get(call_id, "outil")
            if len(m.content) > STUB_OVER:
                shelf[call_id] = (name, m.content)
                m = Message("tool", stub(call_id, name, m.content), tool_call_id=call_id)
            else:
                kept.append((call_id, name, m.content))
        out.append(m)
    return out, Shelf(shelf, tuple(kept))


def _error(msg: str) -> str:
    return json.dumps({"error": msg}, ensure_ascii=False)
