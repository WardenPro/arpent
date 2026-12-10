"""Child process: PDF bytes on stdin → JSON `{pages, text, truncated}` on stdout.

`store.extract` runs it as `python -I -m mcp_scraper.documents.extract`. A PDF
is a container of compressed streams written by whoever sent it: a few
kilobytes can inflate to gigabytes, and a crafted file can loop a parser. So
the parsing happens here, in a process that caps its own memory and CPU time
before it reads a byte; the worst a file can do is kill this child. The API
also keeps a wall-clock timeout, the only limit on Windows (no `resource`).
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


def _limit_self() -> None:
    try:
        import resource
    except ImportError:  # Windows: only the parent's timeout applies
        return
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))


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
    _limit_self()
    data = sys.stdin.buffer.read()
    try:
        result = extract(data)
    except MemoryError:
        result = {"error": "PDF trop lourd à lire"}
    except Exception as e:  # noqa: BLE001 — a malformed file is an answer, not a crash
        result = {"error": f"PDF illisible ({type(e).__name__})"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
