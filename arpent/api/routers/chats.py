"""`/api/v1/chats` — conversations with the assistant, streamed over SSE.

A message is answered as a `text/event-stream`: `token`, `tool_start`,
`tool_end`, `ui_block`, `usage`, then `done`, `error` or `stopped` (the person
asked `POST /chats/{id}/stop`). Everything is
written to the app database as it happens, so reloading the page mid-answer
shows what was already said.

The turn runs on its own (`assistant/turns.py`): the stream follows it, and
a browser that leaves does not stop it. `GET /chats/{id}` then says it is
still `pending`, since when, until the answer is stored; `GET
/chats/{id}/stream` follows it again: a `turn` event with everything said so
far, then the same events as they come. A comment line every `PING_S` of
silence tells both ends that the connection still holds.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, Any, Optional

from anyio import from_thread
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...appdb import quota
from ...appdb.db import get_db
from ...appdb.models import Chat, ChatMessage, Document, User
from ...assistant import agents, loop, relay, runs, service, turns, ui_tools
from ...documents import store as doc_store
from ..auth import current_user
from ..paywall import LOCKED, a_question_left, out_of_questions, subscribers_only
from ..ratelimit import CHAT
from ..schemas import (
    ApiError,
    CashflowFigures,
    ChatCreate,
    ChatDetail,
    ChatIn,
    ChatMessageOut,
    ChatOut,
    MessageIn,
    ModelsOut,
    PendingOut,
)

router = APIRouter(prefix="/api/v1", tags=["assistant"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
ChatId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
MAX_CHATS_LISTED = 100
# Silence is long while specialists work: proxies and phone networks drop a quiet
# connection, and the page takes a longer one for lost (`SILENCE_MS`, sse.ts).
PING_S = 15.0
PING = ": ping\n\n"
_404: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}
# A body that is not JSON at all is refused before validation, with a 400.
_400: dict[int | str, dict[str, Any]] = {400: {"model": ApiError}}


def assistant(request: Request) -> service.Assistant:
    found: service.Assistant | None = getattr(request.app.state, "assistant", None)
    if found is None:
        found = request.app.state.assistant = service.Assistant()
    return found


def _own_chat(db: Session, user: User, chat_id: str) -> Chat:
    # Filtered on the session's user: another user's chat is simply not found (T4).
    chat = db.scalar(select(Chat).where(Chat.id == chat_id, Chat.user_id == user.id))
    if chat is None:
        raise HTTPException(status_code=404, detail="conversation introuvable")
    return chat


def running(request: Request) -> turns.Turns:
    found: turns.Turns | None = getattr(request.app.state, "turns", None)
    if found is None:
        found = request.app.state.turns = turns.Turns()
    return found


@router.get("/assistant/models", response_model=ModelsOut)
def models(request: Request, user: CurrentUser) -> Any:
    """Les modèles proposés dans le sélecteur (« Rapide », « Approfondi »…)."""
    config = assistant(request).config
    return ModelsOut(models=config.public_models(),  # type: ignore[arg-type]
                     council_default=config.council_model,
                     problems=config.problems if user.is_admin else [])


@router.get("/chats", response_model=list[ChatOut])
def list_chats(db: DB, user: CurrentUser) -> Any:
    chats = db.scalars(select(Chat).where(Chat.user_id == user.id)
                       .order_by(Chat.updated_at.desc()).limit(MAX_CHATS_LISTED)).all()
    busy = turns.pending_chats(db, [c.id for c in chats])
    return [_out(c, c.id in busy) for c in chats]


def _out(chat: Chat, pending: bool = False) -> ChatOut:
    return ChatOut(id=chat.id, title=chat.title, model=chat.model, agent_id=chat.agent_id,
                   council_model=chat.council_model, created_at=chat.created_at,
                   updated_at=chat.updated_at, pending=pending)


@router.post("/chats", response_model=ChatOut, status_code=201, responses={**_400, **_404})
def create_chat(body: ChatCreate, db: DB, user: CurrentUser) -> Any:
    """Une conversation : avec l'agent choisi (`agent_id`), l'agent général si le champ est
    absent, ou l'assistant seul, sans spécialiste, s'il vaut `null`."""
    if body.agent_id and agents.get_visible(db, user.id, body.agent_id) is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    chosen = body.agent_id if "agent_id" in body.model_fields_set else agents.default_id(db)
    chat = Chat(user_id=user.id, agent_id=chosen,
                **({"title": body.title} if body.title else {}))
    db.add(chat)
    db.commit()
    return chat


def _display(row: ChatMessage) -> ChatMessageOut:
    """What the page redraws of a message it shows (`turns.SHOWN`)."""
    meta = json.loads(row.meta or "{}")
    return ChatMessageOut(id=row.id, role=row.role, content=row.content,  # type: ignore[arg-type]
                          tools=meta.get("tools", []), blocks=meta.get("blocks", []),
                          documents=meta.get("documents", []),
                          search_form=meta.get("search_form"),
                          stopped=bool(meta.get("stopped")), created_at=row.created_at)


@router.get("/chats/{chat_id}", response_model=ChatDetail, responses=_404)
def get_chat(chat_id: ChatId, db: DB, user: CurrentUser) -> Any:
    chat = _own_chat(db, user, chat_id)
    runs.sweep(db)
    run = turns.pending(db, chat.id)
    # After the run: an answer that ends in between is then read whole, and only said
    # to be pending once too often. The other way round, it would be missing.
    rows = db.scalars(select(ChatMessage).where(ChatMessage.chat_id == chat.id, turns.SHOWN)
                      .order_by(ChatMessage.id)).all()
    return ChatDetail(
        chat=_out(chat, run is not None), messages=[_display(r) for r in rows],
        pending=PendingOut(status=run.status, created_at=run.created_at,
                           started_at=run.started_at) if run else None,
        failure=None if run else turns.failure(db, chat.id))


@router.patch("/chats/{chat_id}", response_model=ChatOut, responses={**_400, **_404})
def rename_chat(chat_id: ChatId, body: ChatIn, db: DB, user: CurrentUser) -> Any:
    chat = _own_chat(db, user, chat_id)
    if body.title:
        chat.title = body.title.strip()
        db.commit()
    return chat


@router.delete("/chats/{chat_id}", status_code=204, responses=_404)
def delete_chat(chat_id: ChatId, request: Request, db: DB, user: CurrentUser) -> Response:
    chat = _own_chat(db, user, chat_id)
    # Nobody will read an answer still being written: stop paying for it. A queued
    # one has cost nothing, and ends by itself when claimed (`runs.execute`).
    run = turns.pending(db, chat.id)
    if run is not None and run.status == "running":
        turns.stop(db, running(request), chat.id)
    # The images pasted here and never kept live only in this conversation.
    pasted = [d for d in service.joined_documents(db, chat).values() if d.chat_only]
    for doc in pasted:
        db.delete(doc)
    db.execute(delete(ChatMessage).where(ChatMessage.chat_id == chat.id))
    db.delete(chat)
    db.commit()
    for doc in pasted:
        doc_store.remove(user.id, doc.id)
    return Response(status_code=204)


@router.post("/chats/{chat_id}/stop", status_code=204, responses={**_404, 409: {"model": ApiError}})
def stop_answer(chat_id: ChatId, request: Request, db: DB, user: CurrentUser) -> Response:
    """Arrête la réponse en cours ; ce qui est déjà écrit reste dans la conversation."""
    chat = _own_chat(db, user, chat_id)
    if not turns.stop(db, running(request), chat.id):
        raise HTTPException(status_code=409, detail="aucune réponse en cours")
    return Response(status_code=204)


@router.post(
    "/chats/{chat_id}/messages",
    responses={**_400, **LOCKED, **_404, 409: {"model": ApiError}, 429: {"model": ApiError},
               200: {"content": {"text/event-stream": {}}, "description": "Flux SSE"}},
)
def post_message(chat_id: ChatId, body: MessageIn, request: Request, db: DB,
                 user: CurrentUser) -> StreamingResponse:
    """Envoie un message ; la réponse arrive en flux SSE, et continue si on part."""
    chat = _own_chat(db, user, chat_id)
    # The detached turn reads the files in request order. Check ownership here by id only.
    requested = set(body.document_ids)
    if requested:
        subscribers_only(user, "documents")
        owned = db.scalars(select(Document.id).where(Document.user_id == user.id,
                                                     Document.id.in_(requested)))
        if set(owned) != requested:
            raise HTTPException(status_code=404, detail="document introuvable")
    if not CHAT.take(user.id):
        raise HTTPException(status_code=429, detail="trop de messages, réessayez dans quelques minutes")
    a_question_left(db, user)
    helper = assistant(request)
    try:
        helper.config.resolve(body.model)
    except (KeyError, StopIteration):
        raise HTTPException(status_code=400, detail="modèle inconnu ou assistant non configuré") from None
    if body.council_model and body.council_model not in helper.config.model_ids():
        raise HTTPException(status_code=400, detail="modèle des spécialistes inconnu")
    form = _criteria(body)
    try:
        run = turns.begin(db, chat, body.text, body.model, body.council_model)
    except turns.Busy as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except quota.Exhausted as e:  # its last question went to a request arriving with this one
        raise out_of_questions(e) from None
    # Started here, on the event loop, and not by the response: a browser gone before
    # the first byte never reads it, and the conversation stayed « en cours » with
    # nobody answering.
    follower = from_thread.run_sync(partial(
        running(request).start, helper, run.id, user.id, chat_id, body.text, body.model,
        list(dict.fromkeys(body.document_ids)), form))
    return _streamed(_events(follower))


@router.get("/chats/{chat_id}/stream",
            responses={**_404, 200: {"content": {"text/event-stream": {}}, "description": "Flux SSE"},
                       204: {"description": "Aucune réponse à suivre ici"}})
def follow_answer(chat_id: ChatId, request: Request, db: DB, user: CurrentUser) -> Response:
    """Reprend le flux de la réponse en cours : d'abord tout ce qu'elle a déjà dit (`turn`),
    puis la suite. 204 quand ce processus n'écrit rien dans cette conversation : réponse
    terminée, ou écrite par le worker ; `GET /chats/{id}` dit alors où elle en est."""
    chat = _own_chat(db, user, chat_id)
    run = turns.pending(db, chat.id)
    if run is None:
        return Response(status_code=204)
    live: turns.Live | relay.Remote | None = running(request).live.get(run.id)
    if live is None:
        # Written by another API process: followed through Redis, when there is one.
        live = relay.open(run.id, partial(runs.answering, run.id))
    if live is None:
        return Response(status_code=204)
    head = {"question": run.question, "started_at": run.started_at, "baseline": live.baseline}
    db.rollback()  # the stream lasts as long as the answer: no database connection held for it
    if isinstance(live, relay.Remote):
        return _streamed(_relayed(live, head))
    return _streamed(_rejoin(live, head))


def _streamed(chunks: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(chunks, media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no"})


async def _events(follower: turns.Follower) -> AsyncIterator[str]:
    # When the browser leaves, this generator is closed and the turn goes on.
    async for ev in follower.events(PING_S):
        yield PING if ev.type == "ping" else _sse(ev.type, ev.data)


async def _rejoin(live: turns.Live, head: dict[str, Any]) -> AsyncIterator[str]:
    follower, said = live.follow(), live.said()  # no await between them: nothing falls in the gap
    yield _turn(head, said)
    async for chunk in _events(follower):
        yield chunk


async def _relayed(remote: relay.Remote, head: dict[str, Any]) -> AsyncIterator[str]:
    yield _turn(head, remote.said())
    async for ev in remote.events(PING_S):
        yield PING if ev.type == "ping" else _sse(ev.type, ev.data)


def _turn(head: dict[str, Any], said: list[loop.LoopEvent]) -> str:
    return _sse("turn", {**head, "events": [{"event": e.type, "data": e.data} for e in said]})


# A figure the calculator refuses (charges above the rent, 60 % of upkeep…): a 400
# saying which, in French. A body of the wrong shape is FastAPI's own 422.
_REFUSED: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiError, "description": "Corps illisible, ou chiffre refusé par le calcul"}}


@router.post("/cashflow", response_model=dict[str, Any], responses={**_REFUSED, **LOCKED})
def cashflow(body: CashflowFigures, user: CurrentUser) -> Any:
    """Le cash-flow locatif d'un bien, calculé comme par l'outil `rental_cashflow`
    et la carte de l'assistant : chaque chiffre absent prend sa valeur par défaut,
    dite dans `assumptions` ; `figures` donne chacun des chiffres retenus. Les
    `lots` sont ceux de la personne (source « utilisateur ») : aucune annonce
    ne les vérifie ici."""
    subscribers_only(user, "cashflow")
    try:
        return ui_tools.calculate(body.model_dump(exclude_none=True), checked=())
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=ui_tools.readable(str(e))) from None


MessageId = Annotated[int, Path(ge=1)]
BlockIndex = Annotated[int, Path(ge=0, le=50)]
ItemIndex = Annotated[int, Path(ge=0, lt=ui_tools.MAX_RENTALS)]
_CARD = "/chats/{chat_id}/messages/{message_id}/blocks/{index}/items/{item}"
_EDIT: dict[int | str, dict[str, Any]] = {
    **_REFUSED, **_404, 409: {"model": ApiError, "description": "Carte non modifiable"}}


@router.put(_CARD, response_model=dict[str, Any], responses={**_EDIT, **LOCKED})
def edit_cashflow(chat_id: ChatId, message_id: MessageId, index: BlockIndex, item: ItemIndex,
                  body: CashflowFigures, db: DB, user: CurrentUser) -> Any:
    """Les chiffres d'un bien de la carte de cash-flow, changés par la personne :
    le site recalcule la carte, la garde, et l'assistant la lit au tour suivant
    avec ces chiffres marqués comme les siens. Renvoie la carte recalculée."""
    subscribers_only(user, "cashflow")
    return _set_figures(db, user, chat_id, message_id, index, item,
                        body.model_dump(exclude_none=True))


@router.delete(_CARD, response_model=dict[str, Any], responses=_EDIT)
def reset_cashflow(chat_id: ChatId, message_id: MessageId, index: BlockIndex, item: ItemIndex,
                   db: DB, user: CurrentUser) -> Any:
    """Revient au calcul de l'assistant pour ce bien. Renvoie la carte recalculée."""
    return _set_figures(db, user, chat_id, message_id, index, item, None)


def _set_figures(db: Session, user: User, chat_id: str, message_id: int, index: int,
                 item: int, figures: dict[str, Any] | None) -> dict[str, Any]:
    chat = _own_chat(db, user, chat_id)
    row = db.scalar(select(ChatMessage).where(ChatMessage.id == message_id,
                                              ChatMessage.chat_id == chat.id,
                                              ChatMessage.role == "assistant"))
    if row is None:
        raise HTTPException(status_code=404, detail="carte introuvable")
    meta = json.loads(row.meta or "{}")
    blocks = meta.get("blocks")
    if not isinstance(blocks, list) or index >= len(blocks) or not isinstance(blocks[index], dict):
        raise HTTPException(status_code=404, detail="carte introuvable")
    try:
        block = ui_tools.edit_cashflow(blocks[index], item, figures)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except ui_tools.NotEditable as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=ui_tools.readable(str(e))) from None
    blocks[index] = block
    row.meta = json.dumps(meta, ensure_ascii=False)  # equivalent mutant: ensure_ascii=None is as falsy as False
    db.commit()
    return block


def _criteria(body: MessageIn) -> Optional[dict[str, Any]]:
    """The search form's criteria, tidied as the tool tidies its own (blank
    ones dropped); None when there are none, as for a typed message."""
    if body.search_form is None:
        return None
    form = ui_tools.criteria(body.search_form.model_dump())
    if isinstance(form, str):  # the schema has the same bounds: kept as a last guard
        raise HTTPException(status_code=400, detail=form)
    return form or None


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
