"""`/api/v1/documents` — the PDFs a person sends, for the assistant to read (lot 8),
and keeps « en mémoire » for every conversation (knowledge base, lot 16); and
the images pasted in a chat, which a model with vision sees (never in memory).
Those stay in their conversation (`chat_only`): the list leaves them out, until
the person asks the assistant to keep one (`assistant/profile.Keeper`).

Each person sees only their own (another's id answers 404). The upload is
checked by content (`documents/store.check`), its text is extracted in a
bounded child process, and the file is kept outside the web root. Getting
it back is a download (`attachment`, sandboxed), never a page of this site.
"""
from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...appdb.db import get_db
from ...appdb.models import Document, User
from ...documents import categories, store
from ..auth import current_user
from ..paywall import LOCKED, subscribers_only
from ..schemas import ApiError, DocumentCategory, DocumentOut, DocumentPatch

router = APIRouter(prefix="/api/v1/documents", tags=["documents"],
                   responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
DocId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
_404: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}
# 413 described explicitly: its default reason phrase differs between Python
# versions ("Request Entity Too Large" before 3.13), which broke the contract test.
_UPLOAD: dict[int | str, dict[str, Any]] = {
    400: {"model": ApiError},
    **LOCKED,
    413: {"model": ApiError, "description": "Fichier trop gros"},
}


_NO_IMAGE_MEMORY = "une image ne se met pas en mémoire : seuls les PDF y vont"
# The images pasted in chats, which the Documents page does not show: their own cap.
MAX_CHAT_IMAGES = 300


def out(doc: Document) -> DocumentOut:
    return DocumentOut(id=doc.id, name=doc.name, size=doc.size, pages=doc.pages,
                       chars=len(doc.text), truncated=doc.truncated, error=doc.error,
                       created_at=doc.created_at, memory=doc.memory,
                       category=cast(DocumentCategory, doc.category), note=doc.note,
                       media_type=doc.media_type, chat_only=doc.chat_only)


def _own(db: Session, user: User, doc_id: str) -> Document:
    doc = db.scalar(select(Document).where(Document.id == doc_id, Document.user_id == user.id))
    if doc is None:
        raise HTTPException(status_code=404, detail="document introuvable")
    return doc


@router.get("", response_model=list[DocumentOut])
def list_documents(db: DB, user: CurrentUser) -> Any:
    """Vos documents, les plus récents d'abord ; sans les images collées dans
    une conversation et que vous n'avez pas demandé à garder."""
    rows = db.scalars(select(Document).where(Document.user_id == user.id,
                                             Document.chat_only.is_(False))
                      .order_by(Document.created_at.desc(), Document.id))
    return [out(d) for d in rows]


@router.post("", response_model=DocumentOut, status_code=201, responses=_UPLOAD)
async def upload_document(db: DB, user: CurrentUser,
                          file: Annotated[UploadFile, File(
                              description="un PDF (10 Mo au plus) ou une image PNG, JPEG, "
                                          "GIF ou WebP (5 Mo au plus)")],
                          memory: Annotated[bool, Form(
                              description="le garder en mémoire pour toutes les conversations")
                          ] = False,
                          chat_only: Annotated[bool, Form(
                              description="une image collée dans une conversation : elle y "
                                          "reste, hors de la liste des documents")
                          ] = False,
                          ) -> Any:
    """Envoie un PDF, dont le texte est extrait pour l'assistant et la catégorie
    devinée, ou une image, que voit un modèle qui lit les images."""
    subscribers_only(user, "documents")
    data = await file.read(store.MAX_BYTES + 1)
    if len(data) > store.MAX_BYTES:
        raise HTTPException(status_code=413, detail="fichier trop gros (10 Mo au plus)")
    try:
        kind = store.check(data)
    except store.Rejected as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if memory and store.is_image(kind):
        raise HTTPException(status_code=400, detail=_NO_IMAGE_MEMORY)
    image = store.is_image(kind)
    # Only an image stays in its conversation: a PDF is one of the person's documents.
    chat_only = chat_only and image
    count = db.scalar(select(func.count()).select_from(Document)
                      .where(Document.user_id == user.id,
                             Document.chat_only.is_(chat_only))) or 0
    if chat_only and count >= MAX_CHAT_IMAGES:
        raise HTTPException(status_code=400, detail="trop d'images dans vos conversations : "
                                                    "supprimez-en d'anciennes d'abord")
    if not chat_only and count >= store.MAX_DOCUMENTS:
        raise HTTPException(status_code=400, detail="trop de documents : supprimez-en un d'abord")
    text = store.Extracted() if image else await run_in_threadpool(store.extract, data)
    name = store.clean_name(file.filename)
    doc = Document(user_id=user.id, name=name, size=len(data),
                   sha256=store.sha256(data), pages=text.pages, text=text.text,
                   truncated=text.truncated, error=text.error, memory=memory,
                   category="autre" if image else categories.guess(name, text.text),
                   media_type=kind, chat_only=chat_only)
    db.add(doc)
    db.flush()  # the id names the file
    store.save(user.id, doc.id, data, kind)
    db.commit()
    return out(doc)


@router.get("/{doc_id}", response_model=DocumentOut, responses=_404)
def get_document(doc_id: DocId, db: DB, user: CurrentUser) -> Any:
    return out(_own(db, user, doc_id))


@router.patch("/{doc_id}", response_model=DocumentOut,
               responses={**_404, 400: {"model": ApiError}, **LOCKED})
def update_document(doc_id: DocId, body: DocumentPatch, db: DB, user: CurrentUser) -> Any:
    """Met un document en mémoire (ou l'en retire), change sa catégorie ou sa note."""
    doc = _own(db, user, doc_id)
    if body.memory and store.is_image(doc.media_type):
        raise HTTPException(status_code=400, detail=_NO_IMAGE_MEMORY)
    if body.memory:
        subscribers_only(user, "documents")
    if body.memory is not None:
        doc.memory = body.memory
    if body.category is not None:
        doc.category = body.category
    if body.note is not None:
        doc.note = store.clean_note(body.note)
    db.commit()
    return out(doc)


@router.get("/{doc_id}/file", response_class=FileResponse, responses={
    **_404, 200: {"content": {t: {} for t in store.SUFFIXES},
                  "description": "Le fichier envoyé"}})
def download_document(doc_id: DocId, db: DB, user: CurrentUser) -> FileResponse:
    """Le fichier tel qu'envoyé, en téléchargement ; une image s'affiche aussi
    dans la conversation (`<img>` ne regarde pas `attachment`)."""
    doc = _own(db, user, doc_id)
    path = store.path_for(user.id, doc.id, doc.media_type)
    if not path.exists():
        raise HTTPException(status_code=404, detail="fichier introuvable")
    # Never rendered as a page of this origin, whatever the bytes are.
    return FileResponse(path, media_type=doc.media_type, filename=doc.name,
                        content_disposition_type="attachment",
                        headers={"Content-Security-Policy": "sandbox; default-src 'none'",
                                 "Cache-Control": "private, no-store"})


@router.delete("/{doc_id}", status_code=204, responses=_404)
def delete_document(doc_id: DocId, db: DB, user: CurrentUser) -> Response:
    """Supprime le fichier et son texte ; les conversations gardent son nom."""
    doc = _own(db, user, doc_id)
    db.delete(doc)
    db.commit()
    store.remove(user.id, doc_id)
    return Response(status_code=204)
