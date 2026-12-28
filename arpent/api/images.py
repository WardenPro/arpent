"""Photo proxy behind `/api/v1/img`: fetch from an allow-listed CDN, cache on disk.

Why proxy at all, when the CSP would let the browser load the CDN directly:
the users' IP addresses and browsing do not reach the marketplace, a photo
seen once keeps loading after the ad is taken down, and the allowlist keeps
`<img src>` from ever pointing anywhere else.

SSRF surface: only https, only hosts in `allowed_domains()`, no redirects
followed, a byte cap, and only raster image types (SVG can carry script).
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import paths, url_safety

DEFAULT_DOMAINS = ("img.leboncoin.fr", "seloger.com")
MAX_BYTES = 5 * 1024 * 1024
MAX_ENTRIES = 5000
TIMEOUT_S = 10.0
RASTER_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif")


class ImageRejected(ValueError):
    """The URL or the upstream answer is not something we will relay (→ 4xx/502)."""


@dataclass(frozen=True)
class Image:
    body: bytes
    content_type: str


def allowed_domains() -> tuple[str, ...]:
    extra = os.getenv("ARPENT_IMAGE_HOSTS", "")
    return DEFAULT_DOMAINS + tuple(h.strip().lower() for h in extra.split(",") if h.strip())


def cache_dir() -> Path:
    default = paths.data_home() / "img"
    return Path(os.path.expanduser(os.getenv("ARPENT_IMAGE_CACHE", str(default))))


def check_url(url: str) -> str:
    if not url.startswith("https://"):
        raise ImageRejected("https only")
    if not url_safety.marketplace_url(url, allowed_domains()):
        raise ImageRejected("host not allowed")
    return url


def _key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _read_cache(url: str) -> Image | None:
    base = cache_dir() / _key(url)
    try:
        return Image(base.with_suffix(".bin").read_bytes(),
                     base.with_suffix(".type").read_text())
    except OSError:
        return None


def _put(path: Path, data: bytes) -> None:
    """Whole or not there: another API process may read this file while it is
    written, and half a photo must not be served as the photo."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_cache(url: str, img: Image) -> None:
    d = cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    base = d / _key(url)
    _put(base.with_suffix(".bin"), img.body)
    _put(base.with_suffix(".type"), img.content_type.encode())
    _prune(d)


def _prune(d: Path) -> None:
    """Drop the oldest tenth once over MAX_ENTRIES — bounded disk, no daemon."""
    bins = list(d.glob("*.bin"))
    if len(bins) <= MAX_ENTRIES:
        return
    bins.sort(key=lambda p: p.stat().st_mtime)
    for p in bins[: max(1, len(bins) // 10)]:
        p.unlink(missing_ok=True)
        p.with_suffix(".type").unlink(missing_ok=True)


async def _download(url: str, client: httpx.AsyncClient) -> Image:
    async with client.stream("GET", url) as r:
        if r.status_code != 200:
            raise ImageRejected(f"upstream answered {r.status_code}")
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype not in RASTER_TYPES:
            raise ImageRejected(f"not a raster image ({ctype or 'no type'})")
        body = bytearray()
        async for chunk in r.aiter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise ImageRejected("image too large")
    return Image(bytes(body), ctype)


async def fetch(url: str, client: httpx.AsyncClient | None = None) -> Image:
    check_url(url)
    cached = _read_cache(url)
    if cached:
        return cached
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_S, follow_redirects=False)
    try:
        img = await _download(url, client)
    except httpx.HTTPError as e:
        raise ImageRejected(f"upstream unreachable ({type(e).__name__})") from e
    finally:
        if own:
            await client.aclose()
    _write_cache(url, img)
    return img
