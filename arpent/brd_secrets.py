"""BrightData credentials typed on the site, kept encrypted on the server.

The owner can set the BrightData token, proxy zones and daily ceiling from
the admin page instead of `deploy/.env`. They land in one file, encrypted
with a key derived from `ARPENT_SECRET_KEY`, which stays in `.env`: a copy of
`/data` or of a backup gives nothing without it (threat T25).

Every module reads these names through `get()`, never `os.getenv`, so the
MCP server, the indexer and the API agree on one rule:

- a variable set (non-empty) in the environment wins, so `.env` keeps the
  last word and an operator can always override the site;
- otherwise the value typed on the site, re-read whenever the file changes,
  so a key saved on `/admin` reaches the running MCP server without a restart.

A missing master key or a file that does not decrypt (the key changed) reads
as an empty vault: scraping falls back to the free backends and the admin
page says why, rather than a crash at every tool call.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path
from typing import Literal, Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import paths

# Secrets are never shown again once saved; the other names are settings,
# not credentials, and the admin page shows them in full.
SECRETS = frozenset({"BRD_TOKEN", "BRD_RESIDENTIAL_PASSWORD", "BRD_DATACENTER_PASSWORD"})
MANAGED = (
    "BRD_TOKEN", "BRD_ZONE",
    "BRD_CUSTOMER",
    "BRD_RESIDENTIAL_ZONE", "BRD_RESIDENTIAL_PASSWORD",
    "BRD_DATACENTER_ZONE", "BRD_DATACENTER_PASSWORD",
    "BRD_MAX_USD_PER_DAY",
)
MIN_KEY_CHARS = 32
# Key-derivation label: part of the key, so it keeps the name the project had
# when the vault format was set. Changing it makes every existing vault unreadable.
_INFO = b"lbc brightdata vault v1"
Source = Literal["env", "site"]


class VaultError(RuntimeError):
    """The vault cannot be written: its message is safe to show an admin."""


def path() -> Path:
    explicit = os.getenv("ARPENT_SECRETS_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    cache = os.getenv("ARPENT_CACHE_DB", "").strip()
    base = Path(cache).expanduser().parent if cache else paths.data_home()
    return base / "brightdata.secret"


def _fernet() -> Optional[Fernet]:
    master = os.getenv("ARPENT_SECRET_KEY", "")
    if len(master) < MIN_KEY_CHARS:
        return None
    # HKDF rather than the raw string: any long random text works as the
    # master key, and the same key could later derive others (by `info`).
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(master.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def ready() -> bool:
    """True when the site can save credentials (a master key is set)."""
    return _fernet() is not None


_lock = threading.Lock()
_write_lock = threading.Lock()
_cache: tuple[Optional[tuple[int, int, str]], dict[str, str], bool] = (None, {}, True)


def _stamp(p: Path) -> Optional[tuple[int, int, str]]:
    try:
        st = p.stat()
    except FileNotFoundError:
        return None
    # The key is part of the stamp: changing ARPENT_SECRET_KEY re-reads the file.
    return st.st_mtime_ns, st.st_size, os.getenv("ARPENT_SECRET_KEY", "")


def _decrypt(p: Path) -> tuple[dict[str, str], bool]:
    """(values, readable). Unreadable = no key, or a key that does not open it."""
    f = _fernet()
    if f is None:
        return {}, False
    try:
        data = json.loads(f.decrypt(p.read_bytes()))
    except (InvalidToken, OSError, ValueError):
        return {}, False
    if not isinstance(data, dict):
        return {}, False
    return {k: str(v) for k, v in data.items() if k in MANAGED and v not in (None, "")}, True


def stored() -> tuple[dict[str, str], bool]:
    """What the site saved: (values, readable). A missing file is readable and empty."""
    global _cache
    p = path()
    stamp = _stamp(p)
    with _lock:
        if stamp is not None and stamp == _cache[0]:
            return dict(_cache[1]), _cache[2]
        values, readable = _decrypt(p) if stamp is not None else ({}, True)
        _cache = (stamp, values, readable)
        return dict(values), readable


def get(name: str, default: Optional[str] = None) -> Optional[str]:
    """The environment's value if set, else the site's, else `default`.

    Any name may be asked: one the site does not manage (`BRD_MOBILE_ZONE`,
    `BRD_PROXY_ZONE`…) simply comes from the environment.
    """
    value = os.getenv(name, "")
    if value:
        return value
    if name in MANAGED:
        site = stored()[0].get(name)
        if site:
            return site
    return default


def source(name: str) -> Optional[Source]:
    if os.getenv(name, ""):
        return "env"
    return "site" if stored()[0].get(name) else None


def update(changes: dict[str, str]) -> list[str]:
    """Merge `changes` into the vault ('' clears a name); return the names changed.

    Written to a temporary file then renamed, so a crash mid-write never
    leaves a half file that would read as « illisible ».
    """
    unknown = set(changes) - set(MANAGED)
    if unknown:
        raise VaultError(f"champs inconnus : {', '.join(sorted(unknown))}")
    f = _fernet()
    if f is None:
        raise VaultError("ARPENT_SECRET_KEY manquante (32 caractères au moins) dans .env")
    # Read-modify-write: two admins saving different fields at once must
    # not lose one of them (FastAPI runs sync routes in a thread pool).
    with _write_lock:
        return _merge(f, changes)


def _merge(f: Fernet, changes: dict[str, str]) -> list[str]:
    values, readable = stored()
    if not readable:
        raise VaultError("le fichier existant ne s'ouvre pas avec cette ARPENT_SECRET_KEY")
    changed = sorted(k for k, v in changes.items() if values.get(k, "") != v)
    for k, v in changes.items():
        if v:
            values[k] = v
        else:
            values.pop(k, None)
    _write(path(), f.encrypt(json.dumps(values).encode()))
    _forget()
    return changed


def _forget() -> None:
    global _cache
    with _lock:
        _cache = (None, {}, True)


def _write(p: Path, blob: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(blob)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def hint(name: str, value: str) -> str:
    """What the admin page may show of a value: the last 4 characters of a
    secret (enough to tell two keys apart), a setting in full."""
    if name not in SECRETS:
        return value
    return f"…{value[-4:]}" if len(value) >= 12 else "…"


def proxy_ready(kind: str) -> bool:
    k = kind.upper()
    return bool(get("BRD_CUSTOMER")
                and (get(f"BRD_{k}_ZONE") or get("BRD_PROXY_ZONE"))
                and (get(f"BRD_{k}_PASSWORD") or get("BRD_PROXY_PASSWORD")))


def backends() -> dict[str, bool]:
    """Which paid backends have what they need to run."""
    return {"unlocker": bool(get("BRD_TOKEN")),
            "residential": proxy_ready("residential"),
            "datacenter": proxy_ready("datacenter")}


def backend_for(site: str) -> Optional[str]:
    """The one paid backend a site's pages are asked of; None = not readable."""
    ready = backends()
    if site == "leboncoin" and ready["unlocker"]:
        return "unlocker"
    return "proxy" if site in ("leboncoin", "seloger") and ready["residential"] else None


def search_ready() -> bool:
    """Can a live `search` run on a paid backend? The Web Unlocker or the
    residential zone; the datacenter zone only serves `proxy_fetch`."""
    b = backends()
    return b["unlocker"] or b["residential"]
