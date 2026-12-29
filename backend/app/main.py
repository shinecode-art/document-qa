"""HTTP API for Document Q&A. Also serves the built frontend when it exists."""

import json
import logging
import os
from collections.abc import AsyncIterator
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

import anthropic
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .answers import Turn, stream_answer
from .documents import MAX_FILE_BYTES, DocumentError, Session, SessionStore, read_document

log = logging.getLogger(__name__)
COOKIE = "docqa_session"

app = FastAPI(title="Document Q&A")
store = SessionStore()


def get_session(request: Request, response: Response) -> Session:
    session = store.get(request.cookies.get(COOKIE))
    response.set_cookie(
        COOKIE, session.id, httponly=True, samesite="lax", secure=os.getenv("COOKIE_SECURE") == "1"
    )
    return session


@lru_cache
def shared_client() -> anthropic.AsyncAnthropic:
    """Finds credentials in the environment, or in an `ant auth login` profile."""
    return anthropic.AsyncAnthropic()


def get_client() -> anthropic.AsyncAnthropic:
    try:
        return shared_client()
    except anthropic.AnthropicError as problem:
        log.error("No usable Claude API credentials: %s", problem)
        raise HTTPException(503, "The server has no Claude API credentials yet. See the README.") from problem


CurrentSession = Annotated[Session, Depends(get_session)]
Client = Annotated[anthropic.AsyncAnthropic, Depends(get_client)]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2_000)
    history: list[Turn] = Field(default_factory=list, max_length=20)


@app.get("/api/documents")
def list_documents(session: CurrentSession) -> list[dict]:
    return [d.summary() for d in session.documents.values()]


@app.post("/api/documents", status_code=201)
async def add_document(session: CurrentSession, file: Annotated[UploadFile, File()]) -> dict:
    data = await file.read(MAX_FILE_BYTES + 1)
    try:
        document = await run_in_threadpool(read_document, file.filename or "Untitled", data)
        session.add(document)
    except DocumentError as problem:
        raise HTTPException(422, str(problem)) from problem
    return document.summary()


@app.delete("/api/documents/{document_id}", status_code=204)
def remove_document(session: CurrentSession, document_id: str) -> None:
    if session.documents.pop(document_id, None) is None:
        raise HTTPException(404, "That document no longer exists.")


@app.get("/api/documents/{document_id}/file")
def open_document(session: CurrentSession, document_id: str) -> Response:
    document = session.documents.get(document_id)
    if document is None:
        raise HTTPException(404, "That document no longer exists.")
    if document.kind == "pdf":
        content, media_type = document.data, "application/pdf"
    else:
        content, media_type = document.text, "text/plain; charset=utf-8"
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(document.name)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@app.post("/api/ask")
async def ask(session: CurrentSession, client: Client, body: Question) -> StreamingResponse:
    question = body.question.strip()
    if not question:
        raise HTTPException(422, "Type a question first.")
    if not session.documents:
        raise HTTPException(409, "Add a document first.")
    if not session.allow_question():
        raise HTTPException(429, "You've reached the hourly question limit. Please come back later.")
    documents = list(session.documents.values())

    async def events() -> AsyncIterator[str]:
        try:
            async for event in stream_answer(client, documents, body.history, question):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception:
            log.exception("Answering failed")
            failure = {"type": "error", "message": "The server isn't set up to answer yet. See its log for details."}
            yield f"data: {json.dumps(failure)}\n\n"

    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
