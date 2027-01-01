"""Glue between the HTTP layer and the loop: which model, which tools, and
writing what happened to the app database.

`Assistant` is held on the FastAPI app (`app.state.assistant`) so tests can
swap the provider and the tool box without patching modules.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import brd_secrets
from ..appdb.models import Agent, Chat, ChatMessage, Document, ToolCallLog, Usage, User, now
from ..documents import store as doc_store
from . import (
    actions,
    ad_pages,
    agents,
    attachments,
    compact,
    config as cfg,
    council,
    loop,
    mcp_bridge,
    memory,
    profile,
    ui_tools,
)
from .providers import Image, Message, Provider, make
from .providers.base import parse_arguments

log = logging.getLogger(__name__)
HISTORY_LIMIT = 60  # messages replayed to the model; older ones are dropped
# Images sent again with the history, the most recent first: older ones are
# only named, so a long conversation does not resend every screenshot.
MAX_IMAGES = 8
NO_VISION = "image non transmise : le modèle choisi ne lit pas les images"
TOO_OLD = "image d'un tour plus ancien, plus transmise : demande-la de nouveau si besoin"
GONE = "fichier de l'image introuvable"

ToolsFactory = Callable[[mcp_bridge.ToolPolicy], AbstractAsyncContextManager[Optional[mcp_bridge.ToolBox]]]


@asynccontextmanager
async def mcp_tools(policy: mcp_bridge.ToolPolicy) -> AsyncIterator[Optional[mcp_bridge.ToolBox]]:
    """The MCP server's tools, or None when it is down: the assistant still
    answers (and says it cannot search) rather than failing the request."""
    async with AsyncExitStack() as stack:
        box: Optional[mcp_bridge.ToolBox] = None
        try:
            box = await stack.enter_async_context(mcp_bridge.connect(policy))
        except Exception as e:  # noqa: BLE001 — any transport failure means "no tools"
            log.warning("MCP unreachable: %s", type(e).__name__)
        # Only the connection is caught: an error of the turn itself goes
        # through as it is (a second `yield` here would turn it into a
        # RuntimeError of the context manager).
        yield box


def _ids_in_cache(ids: list[str]) -> set[str]:
    from ..tools.cache_search import existing_ids
    try:
        return existing_ids(ids)
    except Exception:  # noqa: BLE001 — no cache, no card
        return set()


@dataclass
class Assistant:
    config: cfg.Config = field(default_factory=cfg.load)
    provider_for: Callable[[cfg.ProviderSpec, str], Provider] = make
    tools: ToolsFactory = mcp_tools
    exists: Callable[[list[str]], set[str]] = _ids_in_cache

    def provider(self, model_id: Optional[str]) -> tuple[str, Provider, cfg.ModelSpec]:
        name, spec, model, ms = self.config.resolve(model_id)
        return f"{name}/{model}", self.provider_for(spec, model), ms


def to_message(row: ChatMessage, docs: Optional[dict[str, Document]] = None,
               brief: bool = False, vision: bool = False,
               sent: Optional[set[int]] = None) -> Message:
    """`vision`: the model reads images; `sent`: the ids of the messages
    whose images still travel (`MAX_IMAGES`), None for all of them."""
    # Read as the model's own arguments are: a call stored before half an emoji was
    # removed would otherwise fail every later request of its conversation.
    calls = [parse_arguments(c["id"], c["name"], json.dumps(c.get("arguments") or {}))
             for c in json.loads(row.tool_calls or "[]")]
    content = row.content
    images: list[Image] = []
    if row.role == "user" and row.meta:
        # Joined documents are re-read at every turn: one deleted since is
        # said to be gone rather than replayed from an old copy.
        asked = json.loads(row.meta)
        refs = asked.get("documents", [])
        framed: list[str] = []
        for r in refs:
            doc = (docs or {}).get(r["id"])
            if not r.get("image"):
                framed.append(attachments.frame(doc, r, brief))
                continue
            why = _image(doc, vision, sent is None or row.id in sent, images)
            framed.append(attachments.frame_image(doc, r, why))
        content = attachments.with_documents(content, framed)
        if asked.get("search_form"):
            # Sent from the search form: the words for people, the criteria for the model.
            content = f"{content}\n\n{ui_tools.criteria_note(asked['search_form'])}"
    meta = json.loads(row.meta) if row.role == "assistant" and row.meta else {}
    # The cards shown under this answer: their results are masked once the turn
    # is over (`compact`), and the text leaves the figures to them.
    content = "\n\n".join(p for p in (content, ui_tools.recap(meta.get("blocks"))) if p)
    if meta.get("stopped"):
        # Never empty (providers refuse it), and the model knows it was cut short.
        content = f"{content}\n\n{STOPPED_NOTE}" if content else STOPPED_NOTE
    return Message(row.role, content, calls, row.tool_call_id, images)  # type: ignore[arg-type]


def _image(doc: Optional[Document], vision: bool, recent: bool,
           images: list[Image]) -> Optional[str]:
    """Adds the image's pixels to `images`, or says why they stay out."""
    if doc is None:
        return None  # its frame says it was deleted
    if not vision:
        return NO_VISION
    if not recent:
        return TOO_OLD
    data = doc_store.load(doc.user_id, doc.id, doc.media_type)
    if data is None:
        return GONE
    images.append(Image(doc.media_type, base64.b64encode(data).decode("ascii")))
    return None


def _with_images(rows: list[ChatMessage]) -> set[int]:
    """The most recent user messages whose images, MAX_IMAGES in all, are sent again."""
    kept: set[int] = set()
    count = 0
    for row in reversed(rows):
        if row.role != "user" or not row.meta:
            continue
        n = sum(1 for r in json.loads(row.meta).get("documents", []) if r.get("image"))
        if n and count + n > MAX_IMAGES:
            break
        if n:
            kept.add(row.id)
            count += n
    return kept


def joined_documents(db: Session, chat: Chat) -> dict[str, Document]:
    """The documents joined to this conversation that still exist — and are
    the chat owner's: an id in a message never reaches someone else's file."""
    ids: set[str] = set()
    for meta in db.scalars(select(ChatMessage.meta).where(
            ChatMessage.chat_id == chat.id, ChatMessage.role == "user",
            ChatMessage.meta.is_not(None))):
        ids.update(d["id"] for d in json.loads(meta or "{}").get("documents", []))
    if not ids:
        return {}
    rows = db.scalars(select(Document).where(Document.id.in_(ids),
                                             Document.user_id == chat.user_id))
    return {d.id: d for d in rows}


def system_prompt(agent: Optional[Agent], paid: bool = False, acts: bool = False) -> str:
    """The site's rules first, then the agent's role: an agent's
    instructions add to the rules, they cannot lift them."""
    base = loop.system_prompt(paid, delegate=agents.is_general(agent), acts=acts)
    if agent is None or not agent.instructions:
        return base
    return f"{base}\n\n# Ton rôle : {agent.name}\n\n{agent.instructions}"


def window(db: Session, chat: Chat) -> list[ChatMessage]:
    """The stored messages replayed to the model, oldest first: the last
    `HISTORY_LIMIT`, widened back to the question that opened the earliest of
    them. One turn of many tool calls fills the limit by itself; cut there, the
    window would start on a tool result, and `history` drops everything before
    the next question: « continue » would then reach a model that has no idea
    what to continue."""
    mine = ChatMessage.chat_id == chat.id
    ids = db.scalars(select(ChatMessage.id).where(mine)
                     .order_by(ChatMessage.id.desc()).limit(HISTORY_LIMIT)).all()
    if not ids:
        return []
    oldest = min(ids)
    opened = db.scalar(select(func.max(ChatMessage.id)).where(
        mine, ChatMessage.role == "user", ChatMessage.id <= oldest))
    start = oldest if opened is None else opened
    return list(db.scalars(select(ChatMessage).where(mine, ChatMessage.id >= start)
                           # equivalent mutant: SQLite (the tests' database) returns rows by
                           # primary key without ORDER BY; Postgres does not promise it.
                           .order_by(ChatMessage.id)))


def history(db: Session, chat: Chat, agent: Optional[Agent] = None,
            docs: Optional[dict[str, Document]] = None, paid: bool = False,
            remembered: Optional[list[Document]] = None, vision: bool = False,
            acts: bool = False) -> list[Message]:
    rows = window(db, chat)
    docs = joined_documents(db, chat) if docs is None else docs
    # A document joined to an earlier message was read then: only its
    # reference is replayed, not its first part again (`attachments.frame`).
    last_user = max((i for i, r in enumerate(rows) if r.role == "user"), default=-1)
    sent = _with_images(rows)
    msgs = [to_message(r, docs, brief=i < last_user, vision=vision, sent=sent)
            for i, r in enumerate(rows)]
    # Never start on an orphan tool result: providers reject it.
    while msgs and msgs[0].role != "user":
        msgs.pop(0)
    msgs = well_formed(msgs)
    # The person's profile and knowledge base head the conversation, framed
    # as data (lot 16).
    user = db.get_one(User, chat.user_id)
    kept = "\n\n".join(b for b in (
        profile.block(user.profile, user.profile_updated_at),
        memory.block(memory.load(db, chat.user_id) if remembered is None else remembered),
    ) if b)
    if kept and msgs:
        first = msgs[0]
        msgs[0] = Message(first.role, f"{kept}\n\n{first.content}", first.tool_calls,
                          first.tool_call_id, first.images)
    return [Message("system", system_prompt(agent, paid, acts)), *msgs]


@dataclass
class Recorder:
    """Writes the turn as it streams, so a dropped connection loses nothing
    that was already said."""

    db: Session
    chat: Chat
    model_id: str
    model: cfg.ModelSpec
    meta: dict[str, Any] = field(default_factory=lambda: {"tools": [], "blocks": []})
    # Whom the usage is charged to: the provided agents by slug. A consulted
    # specialist's calls are its own; the rest belong to the conversation's agent.
    specialists: dict[str, str] = field(default_factory=dict)
    # The prices of the other models this turn may call, by id: the specialists'
    # model can differ from the conversation's. Each call is billed at its own model.
    priced: dict[str, cfg.ModelSpec] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.priced.setdefault(self.model_id, self.model)

    def save_new(self, msgs: list[Message]) -> None:
        for m in msgs:
            self.db.add(ChatMessage(
                chat_id=self.chat.id, role=m.role, content=m.content, tool_call_id=m.tool_call_id,
                tool_calls=json.dumps([{"id": c.id, "name": c.name, "arguments": c.arguments}
                                       for c in m.tool_calls]) if m.tool_calls else None,
                meta=json.dumps(self.meta, ensure_ascii=False)
                if m.role == "assistant" and not m.tool_calls else None))
        self.chat.updated_at = now()
        self.db.commit()

    def save_user(self, text: str, documents: list[Document],
                  form: Optional[dict[str, Any]] = None) -> None:
        """`form`: the criteria, when the message was sent from the search form."""
        refs = [{"id": d.id, "name": d.name, **({"image": True} if doc_store.is_image(d.media_type)
                                                else {})} for d in documents]
        meta: dict[str, Any] = {"documents": refs} if refs else {}
        if form:
            meta["search_form"] = form
        self.db.add(ChatMessage(chat_id=self.chat.id, role="user", content=text,
                                meta=json.dumps(meta, ensure_ascii=False) if meta else None))  # equivalent mutant: ensure_ascii=None is as falsy as False
        self.chat.updated_at = now()
        self.db.commit()

    def event(self, ev: loop.LoopEvent, pending_args: dict[str, Any]) -> None:
        d = ev.data
        if ev.type == "tool_start":
            pending_args[d["id"]] = d["arguments"]
        elif ev.type == "tool_end":
            self.meta["tools"].append({k: d[k] for k in ("name", "ok", "duration_ms", "consulted")
                                       if k in d})
            self.db.add(ToolCallLog(user_id=self.chat.user_id, chat_id=self.chat.id, name=d["name"],
                                    arguments=json.dumps(pending_args.pop(d["id"], {}))[:4000],
                                    ok=d["ok"], duration_ms=d["duration_ms"]))
        elif ev.type == "ui_block":
            self.meta["blocks"].append(d)
        elif ev.type == "usage":
            slug = d.get("agent")
            # The model that made the call (`loop.Turn.model`), and its own prices.
            model_id = d.get("model") or self.model_id
            self.db.add(Usage(
                user_id=self.chat.user_id, chat_id=self.chat.id, model=model_id,
                input_tokens=d["input_tokens"], output_tokens=d["output_tokens"],
                cache_read_tokens=int(d.get("cache_read", 0)),
                cache_write_tokens=int(d.get("cache_write", 0)),
                agent_id=self.specialists.get(slug) if slug else self.chat.agent_id,
                cost_usd=billed(self.priced[model_id], d)))


def billed(model: cfg.ModelSpec, d: dict[str, Any]) -> float:
    """What a model call cost: the provider's own bill when it sent one, else the
    prices of the file. The provider's figure is the one that counts."""
    if d.get("cost_usd") is not None:
        return float(d["cost_usd"])
    return usage_cost(model, d)


def usage_cost(model: cfg.ModelSpec, d: dict[str, Any]) -> float:
    """Dollars for one model call. `input_tokens` counts every token the model
    read, cached or not: the cached part is taken out and billed at its own price."""
    read, write = int(d.get("cache_read", 0)), int(d.get("cache_write", 0))
    fresh = max(0, int(d["input_tokens"]) - read - write)
    return (fresh * model.cost_in + read * model.cache_read_price()
            + write * model.cache_write_price() + int(d["output_tokens"]) * model.cost_out) / 1e6


def _agent_model(assistant: Assistant, agent: Optional[Agent]) -> Optional[str]:
    """The agent's model while the configuration still offers it; else the default."""
    if agent is None or not agent.model:
        return None
    return agent.model if agent.model in assistant.config.model_ids() else None


@dataclass(frozen=True)
class Routine:
    """A scheduled occurrence (`runs.execute`): what is wanted is what is NEW
    since `since` (the previous occurrence), not what the cache already held."""

    since: int


ROUTINE_RULE = """

# Tâche répétée
Cette demande revient à intervalle régulier ; sa dernière exécution date du
{since}. Ce qu'on attend : les biens NOUVEAUX depuis, pas ceux déjà vus.
{how}
- Retiens au plus 3 biens, les plus intéressants pour la demande (décote par
  rapport au marché DVF, risques, rendement), et montre-les avec
  present_listings, le meilleur d'abord : ils sont envoyés en notification.
- Rien de nouveau, ou rien qui vaille d'être signalé : dis-le simplement, sans
  present_listings."""

ROUTINE_LIVE = """- Ne te contente pas du cache : lance `search` EN DIRECT sur leboncoin avec les
  critères de la demande (une page suffit, c'est payant), puis compare avec
  search_cache (seen_days={days}) pour la décote. Cette règle passe avant
  « search_cache d'abord »."""
ROUTINE_LIVE_DELEGATE = """- Pour cette tâche tu disposes aussi de `search` : lance-le EN DIRECT sur
  leboncoin avec les critères de la demande (une page suffit, c'est payant),
  puis fais évaluer par les agents les annonces trouvées (décote, risques,
  rendement), en leur demandant de se limiter aux annonces vues depuis {days}
  jour(s) (seen_days={days})."""
ROUTINE_CACHE = """- Cherche avec search_cache en passant seen_days={days} : seules les annonces
  apparues depuis la dernière exécution comptent{delegate}."""


def routine_rule(routine: Routine, live: bool, delegate: bool, at: Optional[int] = None) -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    at = now() if at is None else at
    days = min(3650, max(1, -(-(at - routine.since) // 86400)))
    if live:
        how = (ROUTINE_LIVE_DELEGATE if delegate else ROUTINE_LIVE).format(days=days)
    else:
        how = ROUTINE_CACHE.format(
            days=days, delegate=" (demande-le aux agents que tu consultes)" if delegate else "")
    when = datetime.fromtimestamp(routine.since, ZoneInfo("Europe/Paris"))
    return ROUTINE_RULE.format(since=when.strftime("%d/%m/%Y à %H:%M"), how=how)


def paid_allowed(db: Session, chat: Chat) -> bool:
    """May this conversation be offered the paid tools? Only an admin's, and
    only once a paid backend is configured. The daily ceiling is still
    enforced by the MCP server itself (`budget`), whoever asks."""
    user = db.get(User, chat.user_id)
    return bool(user and user.is_admin and brd_secrets.search_ready())


def _offers_search(policy: mcp_bridge.ToolPolicy) -> bool:
    return any(policy.permits(name) for name in mcp_bridge.PAID)


def _specialists_model(assistant: Assistant, chat: Chat) -> Optional[str]:
    """The model the general agent's specialists run on: the conversation's choice while
    the configuration still offers it, else providers.yaml's `council_model` (checked when
    the file loads), else None: the conversation's own model, as before."""
    if chat.council_model in assistant.config.model_ids():
        return chat.council_model
    return assistant.config.council_model


def _council(assistant: Assistant, agent: Optional[Agent], name: str, provider: Provider,
             spec: cfg.ModelSpec,
             policy: mcp_bridge.ToolPolicy) -> Optional[tuple[loop.ToolSpec, loop.Consult]]:
    """The general agent's sub-agents, on the model `name` (its provider and specs)."""
    if not agents.is_general(agent):
        return None
    # The model's own longest reply: a model that thinks before it writes spent a
    # 2 048-token cap on its reasoning and its specialists came back empty.
    c = council.Council(provider, assistant.tools, assistant.exists,
                        max_tokens=spec.max_output, model=name, read_pages=policy.read_pages,
                        claim=policy.claim)
    return council.consult_agents(), c.consult


def _keeper(db: Session, chat: Chat, docs: dict[str, Document],
            routine: Optional[Routine]) -> Optional[profile.Keeper]:
    """The profile and keep tools, for a person's question only: a scheduled
    occurrence has nobody asking it to remember anything."""
    if routine is not None:
        return None
    return profile.Keeper(db, db.get_one(User, chat.user_id), docs)


def _actions(db: Session, chat: Chat, interactive: bool) -> Optional[actions.Actions]:
    """The favourites and alerts tools, for the person writing in this chat
    right now. `said` is their last messages as typed: no joined file, no ad."""
    if not interactive:
        return None
    said = db.scalars(select(ChatMessage.content).where(
        ChatMessage.chat_id == chat.id, ChatMessage.role == "user")
        .order_by(ChatMessage.id.desc()).limit(actions.SAID_MESSAGES)).all()
    return actions.Actions(db, db.get_one(User, chat.user_id), "\n".join(said))


async def answer(assistant: Assistant, db: Session, chat: Chat, text: str,
                 model_id: Optional[str],
                 disconnected: Callable[[], Awaitable[bool]] | None = None,
                 documents: tuple[Document, ...] = (),
                 routine: Optional[Routine] = None,
                 budget: Optional[float] = None,
                 form: Optional[dict[str, Any]] = None,
                 interactive: bool = False,
                 ) -> AsyncIterator[loop.LoopEvent]:
    """Store the user's message, run the loop, store everything it produced.
    A `routine` (a scheduled occurrence) looks for what is new since the last
    one, live when the person may pay for it: the agent then also gets `search`.
    `budget`: seconds the turn's tools may take in all (`loop.Turn.deadline`).
    `form`: the criteria of a message sent from the search form (`ui_tools.criteria`).
    `interactive`: the person is in the conversation (`turns.py`), so what they ask may
    be done on their account (`actions.py`); a run in the background never says so."""
    deadline = None if budget is None else time.monotonic() + budget
    agent = agents.of_chat(db, chat)
    own = chat.model if chat.model in assistant.config.model_ids() else None
    model_name, provider, spec = assistant.provider(
        model_id or own or _agent_model(assistant, agent))
    # Only a model asked for is kept as the conversation's own: keeping the agent's
    # or the file's default would freeze it, and a later change of either would
    # never reach this conversation.
    if model_id:
        chat.model = model_name
    if chat.title == "Nouvelle conversation":
        chat.title = " ".join(text.split())[:60] or chat.title
    chosen = _specialists_model(assistant, chat) if agents.is_general(agent) else None
    s_name, s_provider, s_spec = ((model_name, provider, spec) if chosen is None
                                  else assistant.provider(chosen))
    rec = Recorder(db, chat, model_name, spec, specialists=agents.provided_ids(db),
                   priced={} if chosen is None else {s_name: s_spec})
    rec.save_user(text, list(documents), form)
    docs = joined_documents(db, chat)
    remembered = memory.load(db, chat.user_id)
    # What read_document and grep_documents may reach: this conversation's
    # documents and the person's memory, nothing else of theirs.
    library = {**docs, **{d.id: d for d in remembered}}
    # Paid live search for admins only (lot 14), when BrightData is set up;
    # an agent narrows the rest to its own tools.
    policy = agents.policy(agent, paid_allowed(db, chat))
    if not policy.allow_paid and brd_secrets.search_ready():
        # No paid tool for a member, but the page of an ad they ask about.
        policy = replace(policy, read_pages=mcp_bridge.READ_PAGES,
                         claim=ad_pages.member(db, chat.user_id))
    live = routine is not None and policy.allow_paid
    if live and policy.allowlist is not None and "search" not in policy.allowlist:
        # A scheduled occurrence wants NEW ads: the cache only knows the old ones.
        policy = replace(policy, allowlist=policy.allowlist | {"search"})
    prompt = history(db, chat, agent, docs, policy.allow_paid and _offers_search(policy),
                     # equivalent mutant: left out, `history` reads the same memory again
                     remembered, vision=spec.vision, acts=interactive)
    if routine is not None:
        prompt[0] = Message("system", prompt[0].content + routine_rule(
            routine, live, agents.is_general(agent)))
    msgs, shelf = compact.compact(prompt)
    saved = start = len(msgs)
    pending: dict[str, Any] = {}
    draft = ""  # the reply being streamed, not yet in `msgs`
    try:
        async with assistant.tools(policy) as box:
            turn = loop.Turn(provider, box, assistant.exists, max_tokens=spec.max_output,
                             model=model_name,
                             documents=attachments.Library(library) if library else None,
                             keeper=_keeper(db, chat, docs, routine),
                             actions=_actions(db, chat, interactive),
                             consult=_council(assistant, agent, s_name, s_provider, s_spec,
                                              policy),
                             asked=council.asked,
                             shelf=shelf, deadline=deadline, check=True,
                             # A scheduled run has nobody to fill in a form.
                             form=routine is None,
                             trace_id=f"chat={chat.id} agent={agent.name if agent else '-'}")
            async for ev in loop.run(turn, msgs):
                rec.event(ev, pending)
                if ev.type == "token":
                    draft += str(ev.data.get("text") or "")
                elif ev.type in ("tool_start", "done", "error"):
                    draft = ""  # the reply ended: it is in `msgs` (or failed)
                # Stored as soon as each reply is whole: the words said before
                # a long tool call survive a process killed during it.
                if ev.type in ("tool_start", "tool_end", "done", "error"):
                    rec.save_new(msgs[saved:])
                    saved = len(msgs)
                yield ev
                if disconnected and await disconnected():
                    break
    except asyncio.CancelledError:
        # Stopped (or timed out) mid-turn: keep what was said, and leave a
        # history the provider accepts on the next turn. No rollback: the usage
        # already recorded is billed all the same.
        rec.meta["stopped"] = True
        rec.save_new(interrupted(msgs, start, draft)[saved:])
        raise
    rec.save_new(msgs[saved:])


STOPPED_TOOL = '{"error": "interrompu : la réponse a été arrêtée"}'
STOPPED_NOTE = "[Réponse interrompue avant la fin.]"


def well_formed(msgs: list[Message]) -> list[Message]:
    """The stored conversation as a provider accepts it. A turn whose process
    was killed (an API redeployed or restarted mid-answer) never ran the
    cleanup of `interrupted`: a tool call left without its result, or a reply
    left empty, then made every later message of the conversation fail with a
    400 (« Provider returned error » through OpenRouter). Each call gets a
    result before the next message, a result without its call is dropped, and
    an empty reply says it was cut short."""
    out: list[Message] = []
    waiting: list[str] = []  # calls of the last assistant message without a result yet
    for m in msgs:
        if m.role == "tool":
            if m.tool_call_id in waiting:
                waiting.remove(m.tool_call_id)
                out.append(m)
            continue
        out.extend(Message("tool", STOPPED_TOOL, tool_call_id=i) for i in waiting)
        waiting = []
        if m.role == "assistant" and m.tool_calls:
            waiting = [c.id for c in m.tool_calls]
        elif m.role == "assistant" and not m.content.strip():
            m = Message("assistant", STOPPED_NOTE)
        out.append(m)
    out.extend(Message("tool", STOPPED_TOOL, tool_call_id=i) for i in waiting)
    return out


def interrupted(msgs: list[Message], start: int, draft: str) -> list[Message]:
    """`msgs` closed after a turn cut short at `start`: every tool call the model
    asked for gets an answer (providers reject one left without), and the turn ends
    on an answer — what was being written, maybe nothing — marked as stopped."""
    asked = [c.id for m in msgs[start:] if m.role == "assistant" for c in m.tool_calls]
    answered = {m.tool_call_id for m in msgs[start:] if m.role == "tool"}
    msgs.extend(Message("tool", STOPPED_TOOL, tool_call_id=i) for i in asked if i not in answered)
    msgs.append(Message("assistant", draft))
    return msgs
