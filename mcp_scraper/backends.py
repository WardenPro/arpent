"""Canonical scrape-backend names and alias normalization.

Two BrightData transports exist and they are easy to confuse because both
bill to the same account. Give them distinct, self-describing names so the
LLM (and humans) can tell which one a request means:

  - "unlocker"  BrightData Web Unlocker /request API. $/successful request,
                server-side anti-bot + captcha, ~5-30s. First tier of "auto":
                the cheapest page that lands, so it is the default.
  - "proxy"     residential rotating IP + Chrome headers. $/GB (~$0.0033 a
                page), ~1.5s when it lands, but DataDome refuses most exits.
                Second tier of "auto", reached only on a miss.
  - "browser"   local patchright. Free, slow cold-start, needs DISPLAY. Last
                tier of "auto".
  - "auto"      unlocker, then proxy, then browser. Each tier is asked only
                when the one before missed: an error, a timeout, a block page,
                or an empty page inside the count leboncoin announced. A page
                that leboncoin reports as zero results is an answer, not a
                miss. The rule is `_is_hit` in adapters/leboncoin.py.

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
