"""Checking, storing and reading the PDFs and images people send (THREAT_MODEL T11).

- **Type by content, never by name or declared type**: a file is a PDF when
  it starts with `%PDF-`, an image when it starts with the signature of a PNG,
  JPEG, GIF or WebP (the four the models read). Files that are also something else (an HTML page,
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
import tempfile
import threading
import time
import unicodedata
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .. import paths

try:
    import fcntl
except ImportError:  # pragma: no cover — Windows
    fcntl = None  # type: ignore[assignment]

MAX_BYTES = 10 * 1024 * 1024
# What a provider takes in one image: 5 MB (Anthropic), 8000 px a side. The
# page shrinks a pasted image well below that before sending it.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 8000
PDF = "application/pdf"
# Media type -> the file's suffix on disk.
SUFFIXES = {PDF: ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif",
            "image/webp": ".webp"}
MAX_DOCUMENTS = 100  # per person
EXTRACT_TIMEOUT_S = 30.0
_ID = re.compile(r"^[a-f0-9]{32}$")
# Markers of a second format inside the file: HTML a browser would render,
# or the end-of-archive record a ZIP reader looks for from the end.
_HTML = re.compile(rb"<\s*(html|script|body|svg|iframe|!doctype)", re.IGNORECASE)
_ZIP_END = b"PK\x05\x06"
# Extraction is CPU-bound, and each child may take the memory `extract.py`
# allows it: two at a time on this machine, whoever sends them and whichever
# process receives them. The semaphore holds the threads of this process, the
# file locks (`_machine_slot`) the other API processes: with four workers and
# the semaphore alone, eight children could run at once.
SLOTS = 2
SLOT_POLL_S = 0.05
_slots = threading.BoundedSemaphore(SLOTS)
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


def is_image(media_type: str) -> bool:
    return media_type.startswith("image/")


def sniff(data: bytes) -> Optional[str]:
    """The media type the bytes say, among those the site keeps; None otherwise."""
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def check(data: bytes) -> str:
    """The file's media type, or Rejected with why."""
    if not data:
        raise Rejected("fichier vide")
    if len(data) > MAX_BYTES:
        raise Rejected("fichier trop gros (10 Mo au plus)")
    kind = sniff(data)
    if kind is None:
        raise Rejected("ce fichier n'est ni un PDF ni une image (PNG, JPEG, GIF, WebP)")
    if _HTML.search(data[:4096]) or _ZIP_END in data[-65_557:]:
        what = "un PDF" if kind == PDF else "une image"
        raise Rejected(f"fichier refusé : il contient autre chose qu'{what}")
    if kind != PDF:
        _check_image(data, kind)
    return kind


def _check_image(data: bytes, kind: str) -> None:
    if len(data) > MAX_IMAGE_BYTES:
        raise Rejected("image trop lourde (5 Mo au plus)")
    size = image_size(data, kind)
    if size is None:
        raise Rejected("image illisible")
    if max(size) > MAX_IMAGE_SIDE or min(size) < 1:
        raise Rejected(f"image trop grande ({MAX_IMAGE_SIDE} pixels de côté au plus)")


def image_size(data: bytes, kind: str) -> Optional[tuple[int, int]]:
    """Width and height read from the image's header, without decoding it;
    None when the header is not there."""
    if kind == "image/png":
        if data[12:16] != b"IHDR" or len(data) < 24:
            return None
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if kind == "image/gif":
        if len(data) < 10:
            return None
        return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    if kind == "image/webp":
        return _webp_size(data)
    return _jpeg_size(data)


def _webp_size(data: bytes) -> Optional[tuple[int, int]]:
    chunk = data[12:16]
    if len(data) < (25 if chunk == b"VP8L" else 30):
        return None
    if chunk == b"VP8 ":
        return (int.from_bytes(data[26:28], "little") & 0x3FFF,
                int.from_bytes(data[28:30], "little") & 0x3FFF)
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    return None


# JPEG start-of-frame markers: they carry the size (not DHT 0xC4, JPG 0xC8, DAC 0xCC).
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(data: bytes) -> Optional[tuple[int, int]]:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # padding
            i += 1
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in _SOF:
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    return None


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


def path_for(user_id: str, doc_id: str, media_type: str = PDF) -> Path:
    # Both ids are server-made hex; checked anyway, since they make a path.
    if not (_ID.match(user_id) and _ID.match(doc_id)):
        raise ValueError("identifiant invalide")
    return root() / user_id / f"{doc_id}{SUFFIXES[media_type]}"


def save(user_id: str, doc_id: str, data: bytes, media_type: str = PDF) -> None:
    target = path_for(user_id, doc_id, media_type)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    tmp.replace(target)


def remove(user_id: str, doc_id: str) -> None:
    """The file, whatever its type."""
    for media_type in SUFFIXES:
        path_for(user_id, doc_id, media_type).unlink(missing_ok=True)


def load(user_id: str, doc_id: str, media_type: str) -> Optional[bytes]:
    """The stored bytes, or None when the file is gone."""
    try:
        return path_for(user_id, doc_id, media_type).read_bytes()
    except FileNotFoundError:
        return None


def _slot_dir() -> Path:
    """Where the slot files live: the temporary directory, which is per machine
    (or container), as the CPU and the memory are."""
    return Path(tempfile.gettempdir())


def _slot_files() -> list[Path]:
    """One file per slot, named after the user: another account's files could
    not be opened."""
    return [_slot_dir() / f"arpent-extract-{os.getuid()}-{i}.lock" for i in range(SLOTS)]


@contextmanager
def _machine_slot() -> Iterator[None]:
    """Hold one of the machine's `SLOTS` while a child runs; waits for one. A lock
    belongs to its open file: a process that dies gives its slot back."""
    if fcntl is None:  # pragma: no cover — Windows: one process at a time, as before
        yield
        return
    with ExitStack() as opened:
        try:
            files = [opened.enter_context(open(path, "a")) for path in _slot_files()]
        except OSError as e:
            # A temporary directory that cannot be written must not refuse every
            # upload: the semaphore of this process still holds, and it is said.
            _log.warning("documents: no extraction slot file (%s), limit held per process only",
                         type(e).__name__)
            yield
            return
        while True:
            for held in files:
                try:
                    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    yield
                finally:
                    fcntl.flock(held, fcntl.LOCK_UN)
                return
            time.sleep(SLOT_POLL_S)


def extract(data: bytes, timeout: float = EXTRACT_TIMEOUT_S) -> Extracted:
    with _slots, _machine_slot():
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
