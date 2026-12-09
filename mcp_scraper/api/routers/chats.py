"""`/api/v1/chats` — conversations with the assistant, streamed over SSE.

A message is answered as a `text/event-stream`: `token`, `tool_start`,
`tool_end`, `ui_block`, `usage`, then `done` or `error`. Everything is
written to the app database as it happens, so reloading the page mid-answer
shows what was already said.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...appdb import db as appdb, quota
from ...appdb.db import get_db
from ...appdb.models import Chat, ChatMessage, Document, User
from ...assistant import agents, service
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


@router.get("/assistant/models", response_model=ModelsOut)
def models(request: Request, user: CurrentUser) -> Any:
    """Les modèles proposés dans le sélecteur (« Rapide », « Approfondi »…)."""
    config = assistant(request).config
    return ModelsOut(models=config.public_models(),  # type: ignore[arg-type]
                     problems=config.problems if user.is_admin else [])


@router.get("/chats", response_model=list[ChatOut])
def list_chats(db: DB, user: CurrentUser) -> Any:
    return db.scalars(select(Chat).where(Chat.user_id == user.id)
                      .order_by(Chat.updated_at.desc()).limit(MAX_CHATS_LISTED)).all()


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
                              documents=meta.get("documents", []), created_at=row.created_at)
    return None


@router.get("/chats/{chat_id}", response_model=ChatDetail, responses=_404)
def get_chat(chat_id: ChatId, db: DB, user: CurrentUser) -> Any:
    chat = _own_chat(db, user, chat_id)
    rows = db.scalars(select(ChatMessage).where(ChatMessage.chat_id == chat.id)
                      .order_by(ChatMessage.id)).all()
    return ChatDetail(chat=ChatOut.model_validate(chat, from_attributes=True),
                      messages=[m for m in map(_display, rows) if m])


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
    db.execute(delete(ChatMessage).where(ChatMessage.chat_id == chat.id))
    db.delete(chat)
    db.commit()
    return Response(status_code=204)


@router.post(
    "/chats/{chat_id}/messages",
    responses={**_400, **_404, 429: {"model": ApiError},
               200: {"content": {"text/event-stream": {}}, "description": "Flux SSE"}},
)
def post_message(chat_id: ChatId, body: MessageIn, request: Request, db: DB,
                 user: CurrentUser) -> StreamingResponse:
    """Envoie un message ; la réponse arrive en flux SSE."""
    _own_chat(db, user, chat_id)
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
    return StreamingResponse(_stream(helper, user.id, chat_id, body, request),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _stream(helper: service.Assistant, user_id: str, chat_id: str, body: MessageIn,
                  request: Request) -> AsyncIterator[str]:
    # Its own session: the request's is closed once the response starts.
    with appdb.session() as db:
        chat = db.scalar(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id))
        if chat is None:  # deleted between the check and the stream
            yield _sse("error", {"message": "conversation introuvable"})
            return
        docs = tuple(_own_documents(db, user_id, body.document_ids))
        async for ev in service.answer(helper, db, chat, body.text, body.model,
                                       disconnected=request.is_disconnected, documents=docs):
            yield _sse(ev.type, ev.data)


def _own_documents(db: Session, user_id: str, ids: list[str]) -> list[Document]:
    """The person's documents among `ids`, in the order given (T4)."""
    if not ids:
        return []
    found = {d.id: d for d in db.scalars(select(Document).where(
        Document.id.in_(ids), Document.user_id == user_id))}
    return [found[i] for i in dict.fromkeys(ids) if i in found]


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
