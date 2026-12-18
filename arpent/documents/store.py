"""Checking, storing and reading the PDFs people send (THREAT_MODEL T11).

- **Type by content, never by name or declared type**: a file is a PDF when
  it starts with `%PDF-`. Files that are also something else (an HTML page,
  a ZIP archive glued behind the PDF: « polyglots ») are refused, so a stored
  document can never be served back as a page or an archive.
- **Stored outside the web root**, one directory per person, under a name
  the server chose (`<id>.pdf`); the name the person gave is only displayed.
- **Text pulled out in a bounded child process** (`extract.py`): memory, CPU
  and wall-clock limits, so a decompression bomb costs a killed child.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess  # nosec B404 — fixed argv, our own module, no shell
import sys
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .. import paths

MAX_BYTES = 10 * 1024 * 1024
MAX_DOCUMENTS = 100  # per person
EXTRACT_TIMEOUT_S = 30.0
_ID = re.compile(r"^[a-f0-9]{32}$")
# Markers of a second format inside the file: HTML a browser would render,
# or the end-of-archive record a ZIP reader looks for from the end.
_HTML = re.compile(rb"<\s*(html|script|body|svg|iframe|!doctype)", re.IGNORECASE)
_ZIP_END = b"PK\x05\x06"
# Extraction is CPU-bound: two at a time, whoever sends them.
_slots = threading.BoundedSemaphore(2)
# The child is run by path, not `-m`: `-I` ignores PYTHONPATH and the current
# directory, so `-m` could import another installed copy of the package than
# the one running here (a worktree, an editable install elsewhere).
_CHILD = Path(__file__).with_name("extract.py")
_log = logging.getLogger(__name__)
_warned_uncapped = False


class Rejected(ValueError):
    """A file the site refuses; the message is shown to the person."""


@dataclass(frozen=True)
class Extracted:
    pages: int = 0
    text: str = ""
    truncated: bool = False
    error: Optional[str] = None


def check(data: bytes) -> None:
    if not data:
        raise Rejected("fichier vide")
    if len(data) > MAX_BYTES:
        raise Rejected("fichier trop gros (10 Mo au plus)")
    if not data.startswith(b"%PDF-"):
        raise Rejected("ce fichier n'est pas un PDF")
    if _HTML.search(data[:4096]) or _ZIP_END in data[-65_557:]:
        raise Rejected("fichier refusé : il contient autre chose qu'un PDF")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def clean_name(filename: Optional[str]) -> str:
    """The displayed name: last path component, printable, 120 characters."""
    name = re.split(r"[\\/]", filename or "")[-1]
    # Control and format characters go (a right-to-left override can make
    # « fdp.exe » read « exe.pdf »); every other kind of space becomes one.
    kinds = ((c, unicodedata.category(c)[0]) for c in unicodedata.normalize("NFC", name))
    name = "".join(" " if k == "Z" else c for c, k in kinds if k != "C").strip(" .")
    return name[:120] or "document.pdf"


def clean_note(note: str) -> str:
    """The person's note on a document: one line, printable, 200 characters."""
    # Line breaks and spaces become one space; format characters (a
    # right-to-left override) and other controls go.
    kinds = ((c, unicodedata.category(c)) for c in unicodedata.normalize("NFC", note))
    kept = "".join(" " if k[0] == "Z" or k == "Cc" else c for c, k in kinds if k[0] != "C" or k == "Cc")
    return " ".join(kept.split())[:200]


def root() -> Path:
    return Path(os.getenv("ARPENT_DOCUMENTS_DIR") or paths.data_home() / "documents")


def path_for(user_id: str, doc_id: str) -> Path:
    # Both ids are server-made hex; checked anyway, since they make a path.
    if not (_ID.match(user_id) and _ID.match(doc_id)):
        raise ValueError("identifiant invalide")
    return root() / user_id / f"{doc_id}.pdf"


def save(user_id: str, doc_id: str, data: bytes) -> None:
    target = path_for(user_id, doc_id)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    tmp.replace(target)


def remove(user_id: str, doc_id: str) -> None:
    path_for(user_id, doc_id).unlink(missing_ok=True)


def extract(data: bytes, timeout: float = EXTRACT_TIMEOUT_S) -> Extracted:
    with _slots:
        try:
            done = subprocess.run(  # nosec B603 — argv is ours, the PDF goes in on stdin
                [sys.executable, "-I", str(_CHILD)],
                input=data, capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return Extracted(error="PDF trop long à lire")
    if done.returncode != 0:  # killed by its own memory or CPU limit
        return Extracted(error="PDF trop lourd à lire")
    try:
        out = json.loads(done.stdout)
    except ValueError:
        return Extracted(error="PDF illisible")
    if out.get("memory_capped") is False:
        _warn_uncapped()
    if out.get("error"):
        return Extracted(error=str(out["error"])[:120])
    return Extracted(pages=int(out["pages"]), text=str(out["text"]),
                     truncated=bool(out["truncated"]))


def _warn_uncapped() -> None:
    global _warned_uncapped
    if not _warned_uncapped:
        _warned_uncapped = True
        _log.warning("documents: this system refuses the extraction child's memory cap "
                     "(macOS, Windows); the %.0f s timeout and, where it exists, the CPU cap remain",
                     EXTRACT_TIMEOUT_S)


def remove_folder(user_id: str) -> None:
    """A deleted account's folder, once its files are gone (left if not empty)."""
    if not _ID.match(user_id):
        raise ValueError("identifiant invalide")
    try:
        (root() / user_id).rmdir()
    except OSError:  # absent, or something unexpected left inside
        pass
