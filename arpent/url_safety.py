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
# A host whose last label is a number is an IPv4 address to resolvers and to
# the URL standard, written the legacy way: 127.1, 10.0.1, 0x7f.0.0.1,
# 0177.0.0.1. No top-level domain is numeric, so it is never a DNS name.
_NUMERIC_LABEL = re.compile(r"^(?:[0-9]+|0x[0-9a-f]*)$")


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


def _is_public(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Globally reachable unicast, also behind an IPv4-mapped IPv6 address.

    `is_global` alone lets multicast (224.0.0.1, ff0e::1), the deprecated
    site-local fec0::/10 and the reserved ::/8 (IPv4-compatible ::127.0.0.1)
    through, depending on the Python version. Addresses that carry an IPv4 to
    be translated are refused whatever it is: NAT64 (64:ff9b::/96, global to
    `ipaddress`) falls in the reserved ::/8, as IPv4-translated ::ffff:0:0:0/96;
    6to4 (2002::/16) and Teredo (2001::/32) are not global.
    """
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return _is_public(addr.ipv4_mapped)
        if addr.is_site_local:
            return False
    return addr.is_global and not addr.is_multicast and not addr.is_reserved


def public_http_url(url: str) -> str:
    """Reject local, private and special-use targets of the generic proxy tool."""
    host = http_host(url)
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (
            "." not in host
            or host == "localhost"
            or host.endswith(_LOCAL_SUFFIXES)
            or _NUMERIC_LABEL.fullmatch(labels[-1])
            or not all(_HOST_LABEL.fullmatch(label) for label in labels)
        ):
            raise ValueError("a public DNS name is required") from None
    else:
        if not _is_public(addr):
            raise ValueError("private or special-use addresses are not allowed")
    return url
