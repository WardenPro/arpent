"""Untrusted listing URLs must not redirect an adapter to another host."""

import pytest

from mcp_scraper.adapters import registry
from mcp_scraper.url_safety import public_http_url


@pytest.mark.parametrize("url", [
    "https://leboncoin.fr.evil.example/ad",
    "https://leboncoin.fr@evil.example/ad",
    "https://evil.example/ad?next=leboncoin.fr",
    "file:///tmp/leboncoin.fr",
    "https://leboncoin.fr@127.0.0.1/ad",
])
def test_marketplace_resolution_rejects_domain_in_the_wrong_part(url):
    with pytest.raises(ValueError, match="no adapter"):
        registry.resolve(url)


def test_marketplace_resolution_accepts_real_subdomains():
    assert registry.resolve("https://www.leboncoin.fr/ad").id == "leboncoin"
    assert registry.resolve("http://api.seloger.com/search").id == "seloger"


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/",
    "http://10.0.0.1/", "http://localhost/", "http://service.internal/",
    "http://service/", "ftp://example.com/", "https://user:pass@example.com/",
])
def test_generic_proxy_rejects_non_public_targets(url):
    with pytest.raises(ValueError):
        public_http_url(url)


def test_generic_proxy_accepts_public_marketplace():
    assert public_http_url("https://www.leboncoin.fr/ad") == "https://www.leboncoin.fr/ad"
