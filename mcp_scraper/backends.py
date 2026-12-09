"""Canonical scrape-backend names and alias normalization.

Two BrightData transports exist and they are easy to confuse because both
bill to the same account. Give them distinct, self-describing names so the
LLM (and humans) can tell which one a request means:

  - "proxy"     residential rotating IP + Chrome headers. $/GB, fast (~1.5s),
                no server-side captcha solve. Pin this for bulk indexing.
  - "unlocker"  BrightData Web Unlocker /request API. $/successful-request,
                server-side anti-bot + captcha. Slower (~5-30s). Safety net.
  - "browser"   local patchright. Free, slow cold-start, needs DISPLAY.
  - "auto"      try the cheapest fast configured path, fall back on block.

`"brd"` is kept as a legacy alias for "unlocker" so old callers/configs do
not break, but new requests should say "unlocker" (web) or "proxy" (resi).
"""

CANONICAL = ("auto", "proxy", "unlocker", "browser")

_ALIASES = {
    # residential proxy
    "proxy": "proxy",
    "residential": "proxy",
    "resi": "proxy",
    # web unlocker
    "unlocker": "unlocker",
    "web": "unlocker",
    "webunlocker": "unlocker",
    "web_unlocker": "unlocker",
    "web-unlocker": "unlocker",
    "brd": "unlocker",  # legacy alias
    # local browser
    "browser": "browser",
    "local": "browser",
    # auto
    "auto": "auto",
    "": "auto",
}


def normalize_backend(backend: str | None) -> str:
    """Map a user-supplied backend name to its canonical form.

    Unknown values pass through lowercased so callers can still raise a
    clear "unknown backend" error rather than silently coercing.
    """
    key = (backend or "auto").strip().lower()
    return _ALIASES.get(key, key)
