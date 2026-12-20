"""`/api/v1/chats` — conversations with the assistant, streamed over SSE.

A message is answered as a `text/event-stream`: `token`, `tool_start`,
`tool_end`, `ui_block`, `usage`, then `done`, `error` or `stopped` (the person
asked `POST /chats/{id}/stop`). Everything is
written to the app database as it happens, so reloading the page mid-answer
shows what was already said.

The turn runs on its own (`assistant/turns.py`): the stream follows it, and
a browser that leaves does not stop it. `GET /chats/{id}` then says it is
still `pending`, since when, until the answer is stored.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...appdb import quota
from ...appdb.db import get_db
from ...appdb.models import Chat, ChatMessage, Document, User
from ...assistant import agents, runs, service, turns, ui_tools
from ...documents import store as doc_store
from ..auth import current_user
from ..ratelimit import CHAT
from ..schemas import (
    ApiError,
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
    """Une conversation, avec un agent (`agent_id`) ou l'assistant général."""
    if body.agent_id and agents.get_visible(db, user.id, body.agent_id) is None:
        raise HTTPException(status_code=404, detail="agent introuvable")
    chat = Chat(user_id=user.id, agent_id=body.agent_id,
                **({"title": body.title} if body.title else {}))
    db.add(chat)
    db.commit()
    return chat


def _display(row: ChatMessage) -> ChatMessageOut | None:
    """What the page redraws: the user's words and the assistant's answers;
    tool plumbing stays in the database."""
    if row.role == "user" or (row.role == "assistant" and (row.content or row.meta)):
        meta = json.loads(row.meta or "{}")
        return ChatMessageOut(id=row.id, role=row.role, content=row.content,
                              tools=meta.get("tools", []), blocks=meta.get("blocks", []),
                              documents=meta.get("documents", []),
                              search_form=meta.get("search_form"),
                              stopped=bool(meta.get("stopped")), created_at=row.created_at)
    return None


@router.get("/chats/{chat_id}", response_model=ChatDetail, responses=_404)
def get_chat(chat_id: ChatId, db: DB, user: CurrentUser) -> Any:
    chat = _own_chat(db, user, chat_id)
    rows = db.scalars(select(ChatMessage).where(ChatMessage.chat_id == chat.id)
                      .order_by(ChatMessage.id)).all()
    runs.sweep(db)
    run = turns.pending(db, chat.id)
    return ChatDetail(
        chat=_out(chat, run is not None), messages=[m for m in map(_display, rows) if m],
        pending=PendingOut(status=run.status, created_at=run.created_at,
                           started_at=run.started_at) if run else None)


@router.patch("/chats/{chat_id}", response_model=ChatOut, responses={**_400, **_404})
def rename_chat(chat_id: ChatId, body: ChatIn, db: DB, user: CurrentUser) -> Any:
    chat = _own_chat(db, user, chat_id)
    if body.title:
        chat.title = body.title.strip()
        db.commit()
    return chat


@router.delete("/chats/{chat_id}", status_code=204, responses=_404)
def delete_chat(chat_id: ChatId, db: DB, user: CurrentUser) -> Response:
    chat = _own_chat(db, user, chat_id)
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
    responses={**_400, **_404, 409: {"model": ApiError}, 429: {"model": ApiError},
               200: {"content": {"text/event-stream": {}}, "description": "Flux SSE"}},
)
def post_message(chat_id: ChatId, body: MessageIn, request: Request, db: DB,
                 user: CurrentUser) -> StreamingResponse:
    """Envoie un message ; la réponse arrive en flux SSE, et continue si on part."""
    chat = _own_chat(db, user, chat_id)
    if len(_own_documents(db, user.id, body.document_ids)) != len(set(body.document_ids)):
        raise HTTPException(status_code=404, detail="document introuvable")
    if CHAT.blocked(user.id):
        raise HTTPException(status_code=429, detail="trop de messages, réessayez dans quelques minutes")
    CHAT.hit(user.id)
    # Soft block (lot 10): checked before a turn starts, never during one.
    month = quota.month(db, user)
    if month.exhausted:
        raise HTTPException(status_code=429, detail=quota.refusal(month))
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
    return StreamingResponse(_stream(running(request), helper, run.id, user.id, chat_id, body,
                                     form),
                             media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no"})


async def _stream(pool: turns.Turns, helper: service.Assistant, run_id: str, user_id: str,
                  chat_id: str, body: MessageIn,
                  form: Optional[dict[str, Any]] = None) -> AsyncIterator[str]:
    # The turn is its own task: when the browser leaves, this generator is
    # closed and the turn goes on, writing to the database.
    follower = pool.start(helper, run_id, user_id, chat_id, body.text, body.model,
                          list(dict.fromkeys(body.document_ids)), form)
    async for ev in follower.events():
        yield _sse(ev.type, ev.data)


def _criteria(body: MessageIn) -> Optional[dict[str, Any]]:
    """The search form's criteria, tidied as the tool tidies its own (blank
    ones dropped); None when there are none, as for a typed message."""
    if body.search_form is None:
        return None
    form = ui_tools.criteria(body.search_form.model_dump())
    if isinstance(form, str):  # the schema has the same bounds: kept as a last guard
        raise HTTPException(status_code=400, detail=form)
    return form or None


def _own_documents(db: Session, user_id: str, ids: list[str]) -> list[Document]:
    """The person's documents among `ids`, in the order given (T4)."""
    if not ids:
        return []
    found = {d.id: d for d in db.scalars(select(Document).where(
        Document.id.in_(ids), Document.user_id == user_id))}
    return [found[i] for i in dict.fromkeys(ids) if i in found]


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
