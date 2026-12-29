"""Uploaded documents, kept in memory and separated by visitor session."""

import io
import secrets
import time
from dataclasses import dataclass, field
from pathlib import PurePath

from pypdf import PdfReader

MAX_FILES = 5
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_TEXT_CHARS = 300_000
SESSION_SECONDS = 2 * 60 * 60
MAX_SESSIONS = 100
TEXT_SUFFIXES = {".txt", ".md"}


class DocumentError(ValueError):
    """A problem with an upload, worded so it can be shown to the visitor."""


@dataclass(frozen=True)
class Document:
    id: str
    name: str
    kind: str  # "pdf" or "text"
    data: bytes
    pages: int | None = None
    text: str | None = None

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "pages": self.pages, "size": len(self.data)}


def read_document(filename: str, data: bytes) -> Document:
    """Validates an upload. The content decides what is accepted, not only the name."""
    name = PurePath(filename.replace("\\", "/")).name.strip()[:120] or "Untitled"
    suffix = PurePath(name).suffix.lower()
    if not data:
        raise DocumentError(f"{name} is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise DocumentError(f"{name} is larger than {MAX_FILE_BYTES // 1024 // 1024} MB.")
    if suffix == ".pdf":
        return _read_pdf(name, data)
    if suffix in TEXT_SUFFIXES:
        return _read_text(name, data)
    raise DocumentError("Only PDF, TXT and MD files are supported.")


def _read_pdf(name: str, data: bytes) -> Document:
    if not data.startswith(b"%PDF-"):
        raise DocumentError(f"{name} is not a valid PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        encrypted = reader.is_encrypted
        pages = 0 if encrypted else len(reader.pages)
        has_text = not encrypted and pages <= MAX_PDF_PAGES and any(
            (page.extract_text() or "").strip() for page in reader.pages
        )
    except Exception as error:  # pypdf raises many types on damaged files
        raise DocumentError(f"{name} could not be read. The file may be damaged.") from error
    if encrypted:
        raise DocumentError(f"{name} is password protected.")
    if pages > MAX_PDF_PAGES:
        raise DocumentError(f"{name} has {pages} pages. The limit is {MAX_PDF_PAGES}.")
    if not has_text:
        raise DocumentError(f"{name} has no readable text. Scanned pages can't be cited.")
    return Document(id=secrets.token_urlsafe(9), name=name, kind="pdf", data=data, pages=pages)


def _read_text(name: str, data: bytes) -> Document:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DocumentError(f"{name} is not UTF-8 text.") from error
    if "\x00" in text:
        raise DocumentError(f"{name} is not a text file.")
    if not text.strip():
        raise DocumentError(f"{name} is empty.")
    if len(text) > MAX_TEXT_CHARS:
        raise DocumentError(f"{name} is longer than {MAX_TEXT_CHARS:,} characters.")
    return Document(id=secrets.token_urlsafe(9), name=name, kind="text", data=data, text=text)


@dataclass
class Session:
    id: str
    documents: dict[str, Document] = field(default_factory=dict)
    question_times: list[float] = field(default_factory=list)
    last_used: float = field(default_factory=time.monotonic)

    def add(self, document: Document) -> None:
        if len(self.documents) >= MAX_FILES:
            raise DocumentError(f"You can add up to {MAX_FILES} documents. Remove one first.")
        self.documents[document.id] = document

    def allow_question(self, limit: int = 30, window: float = 3600) -> bool:
        """Caps questions per hour, because each one costs money."""
        now = time.monotonic()
        self.question_times = [t for t in self.question_times if now - t < window]
        if len(self.question_times) >= limit:
            return False
        self.question_times.append(now)
        return True


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def get(self, session_id: str | None) -> Session:
        """Returns the visitor's session. Unknown ids get a new one, never the id they sent."""
        now = time.monotonic()
        for old in [s.id for s in self._sessions.values() if now - s.last_used > SESSION_SECONDS]:
            del self._sessions[old]
        session = self._sessions.get(session_id or "")
        if session is None:
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions.values(), key=lambda s: s.last_used)
                del self._sessions[oldest.id]
            session = Session(id=secrets.token_urlsafe(32))
            self._sessions[session.id] = session
        session.last_used = now
        return session
