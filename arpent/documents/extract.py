"""Child process: PDF bytes on stdin → JSON `{pages, text, truncated}` on stdout.

`store.extract` runs this very file as `python -I <path>/extract.py`. A PDF
is a container of compressed streams written by whoever sent it: a few
kilobytes can inflate to gigabytes, and a crafted file can loop a parser. So
the parsing happens here, in a process that caps its own memory and CPU time
before it reads a byte; the worst a file can do is kill this child. The API
also keeps a wall-clock timeout, the only limit on Windows (no `resource`).

macOS refuses an address-space cap below what a Python process has already
reserved (`setrlimit(RLIMIT_AS)` raises `ValueError`): there, and only there,
the child goes on with its CPU cap and the parent's timeout, and says so in
its answer (`memory_capped: false`) for the API to log. Linux, where the
server runs, keeps the cap or fails loudly.
"""
from __future__ import annotations

import io
import json
import sys
from typing import Any

MAX_PAGES = 500
MAX_TEXT = 400_000  # characters kept; past that the document is « tronqué »
PAGE_BREAK = "\n\f\n"
MEMORY_BYTES = 768 * 1024 * 1024
CPU_SECONDS = 20


def _limit_self() -> bool:
    """Cap this process; True when the memory cap is in force."""
    try:
        import resource
    except ImportError:  # Windows: only the parent's timeout applies
        return False
    capped = True
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    except (ValueError, OSError):
        if sys.platform != "darwin":
            raise
        capped = False  # macOS: see the module docstring
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    return capped


def _clean(text: str) -> str:
    # NUL bytes are refused by Postgres text columns; the rest of the control
    # characters only confuse the model.
    return "".join(c for c in text if c in "\n\t" or c >= " ")


def extract(data: bytes) -> dict[str, Any]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted and not reader.decrypt(""):
        return {"error": "PDF protégé par un mot de passe"}
    pages = len(reader.pages)
    parts: list[str] = []
    size = 0
    for i, page in enumerate(reader.pages):
        if i >= MAX_PAGES or size >= MAX_TEXT:
            break
        text = _clean(page.extract_text() or "").strip()
        parts.append(text)
        size += len(text) + 2
    # One line holding a form feed between two pages, empty pages kept: the
    # assistant's grep counts them to say « page 3 » (`assistant.attachments`).
    # A scan without any text stays empty, so it is still told apart.
    text = PAGE_BREAK.join(parts) if any(parts) else ""
    truncated = len(parts) < pages or len(text) > MAX_TEXT
    return {"pages": pages, "text": text[:MAX_TEXT], "truncated": truncated}


def main() -> int:
    capped = _limit_self()
    data = sys.stdin.buffer.read()
    try:
        result = extract(data)
    except MemoryError:
        result = {"error": "PDF trop lourd à lire"}
    except Exception as e:  # noqa: BLE001 — a malformed file is an answer, not a crash
        result = {"error": f"PDF illisible ({type(e).__name__})"}
    if not capped:
        result["memory_capped"] = False
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
