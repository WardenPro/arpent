"""Validation of URLs supplied to scraping tools.

Marketplace detail URLs have a fixed set of hosts. The diagnostic proxy tool
accepts public hosts, but must never fetch loopback or private network targets.
Redirects must be disabled for that tool after this initial validation.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.I)
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".invalid")


def http_host(url: str) -> str:
    """Return a normalized host for an HTTP URL without embedded credentials."""
    if not isinstance(url, str) or not url or url != url.strip():
        raise ValueError("a full HTTP(S) URL is required")
    if any(ord(char) < 32 or ord(char) == 127 for char in url):
        raise ValueError("URL contains control characters")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port  # Validate malformed ports as part of the URL.
    except ValueError as exc:
        raise ValueError("invalid URL") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not host:
        raise ValueError("a full HTTP(S) URL is required")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL credentials are not allowed")
    if port == 0:
        raise ValueError("invalid URL port")
    try:
        host = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise ValueError("invalid URL host") from exc
    if not host:
        raise ValueError("invalid URL host")
    return host


def marketplace_url(url: str, domains: tuple[str, ...]) -> bool:
    """Accept only a canonical marketplace domain or one of its subdomains."""
    try:
        host = http_host(url)
    except ValueError:
        return False
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def public_http_url(url: str) -> str:
    """Reject local, private and special-use targets of the generic proxy tool."""
    host = http_host(url)
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        if (
            "." not in host
            or host == "localhost"
            or host.endswith(_LOCAL_SUFFIXES)
            or not all(_HOST_LABEL.fullmatch(label) for label in host.split("."))
        ):
            raise ValueError("a public DNS name is required") from None
    else:
        if not addr.is_global:
            raise ValueError("private or special-use addresses are not allowed")
    return url
