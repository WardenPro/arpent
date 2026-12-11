"""Untrusted listing URLs must not redirect an adapter to another host."""

import ipaddress

import pytest
from hypothesis import given, strategies as st

from arpent.adapters import registry
from arpent.url_safety import marketplace_url, public_http_url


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


# ------------------------------------------------- SSRF guard: properties
# The networks below are the specification (RFC 6890 and the IANA special-purpose
# registries), written out here rather than read from `ipaddress`, so the
# properties do not restate the implementation.

NON_PUBLIC_V4 = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "172.16.0.0/12", "192.0.0.0/29", "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15",
    "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
]
NON_PUBLIC_V6 = [
    "::/128", "::1/128", "::/96",  # unspecified, loopback, IPv4-compatible (deprecated)
    "100::/64", "2001:db8::/32", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
    # Translation to IPv4, whatever address they carry: NAT64 (RFC 6052) and its
    # local-use prefix (RFC 8215), 6to4 (RFC 3056), Teredo (RFC 4380), and
    # IPv4-translated (RFC 2765). The guard does not follow them to their IPv4.
    "64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32", "::ffff:0:0:0/96",
]
PUBLIC_V4 = ["1.1.1.0/24", "8.8.8.0/24", "9.9.9.0/24", "93.184.216.0/24", "151.101.0.0/16"]
PUBLIC_V6 = ["2001:4860::/32", "2606:4700::/32", "2a00:1450::/32"]


def addresses(networks: list[str]) -> st.SearchStrategy:
    def pick(net: str):
        n = ipaddress.ip_network(net)
        return st.integers(0, n.num_addresses - 1).map(lambda i: n[i])
    return st.sampled_from(networks).flatmap(pick)


def spell(value: int, form: str) -> str:
    return {"dec": str(value), "oct": "0" + format(value, "o"), "hex": "0x" + format(value, "x")}[form]


@st.composite
def legacy_ipv4(draw, networks: list[str]) -> str:
    """An IPv4 address the way inet_aton and curl still read it: 127.1, 0x7f.0.0.1, 0177.0.0.1."""
    n = int(draw(addresses(networks)))
    parts = draw(st.sampled_from([
        [n >> 24, (n >> 16) & 255, (n >> 8) & 255, n & 255],
        [n >> 24, (n >> 16) & 255, n & 0xFFFF],
        [n >> 24, n & 0xFFFFFF],
    ]))
    forms = draw(st.lists(st.sampled_from(["dec", "oct", "hex"]), min_size=len(parts),
                          max_size=len(parts)))
    host = ".".join(spell(v, f) for v, f in zip(parts, forms, strict=True))
    return host + draw(st.sampled_from(["", "."]))


schemes = st.sampled_from(["http", "https", "HTTP"])
paths = st.sampled_from(["", "/", "/ad/123", "/?q=1", "/a#b"])
# The reason the caller is given, whole: an address that is not public, or a
# host that is neither an address nor a public DNS name.
NOT_PUBLIC = "^private or special-use addresses are not allowed$"
NOT_A_DNS_NAME = "^a public DNS name is required$"


@pytest.mark.parametrize("url", [
    "http://127.1/", "http://0177.0.0.1/", "http://0x7f.0.0.1/", "http://10.1/",
    "http://192.168.1/", "http://169.254.169.254./", "http://１２７．１/",
    "http://224.0.0.1/", "http://[ff02::1]/", "http://[fec0::1]/", "http://[::127.0.0.1]/",
])
def test_generic_proxy_rejects_every_spelling_of_a_local_address(url):
    with pytest.raises(ValueError):
        public_http_url(url)


# The IPv4 each carries is public (8.8.8.8, 1.1.1.1), or private (10.0.0.1): the
# guard refuses them all, and never judges them by what a translator would reach.
@pytest.mark.parametrize("host", [
    "64:ff9b::808:808", "64:ff9b::101:101", "64:ff9b::a00:1",  # NAT64
    "64:ff9b:1::808:808",  # local-use NAT64
    "2002:808:808::1", "2002:101:101::", "2002:a00:1::1",  # 6to4
    "2001:0:4136:e378:8000:63bf:f7f7:f7f7",  # Teredo, client 8.8.8.8 (bits inverted)
    "::ffff:0:808:808",  # IPv4-translated
])
def test_an_address_translated_to_ipv4_is_refused_whatever_it_carries(host):
    with pytest.raises(ValueError, match=NOT_PUBLIC):
        public_http_url(f"http://[{host}]/")


@given(addresses(NON_PUBLIC_V4), schemes, paths)
def test_any_non_public_ipv4_is_refused(addr, scheme, path):
    with pytest.raises(ValueError, match=NOT_PUBLIC):
        public_http_url(f"{scheme}://{addr}{path}")


@given(legacy_ipv4(NON_PUBLIC_V4 + PUBLIC_V4), schemes, paths)
def test_an_ipv4_written_the_legacy_way_is_refused(host, scheme, path):
    try:
        ipaddress.IPv4Address(host.rstrip("."))
    except ValueError:
        with pytest.raises(ValueError, match=NOT_A_DNS_NAME):
            public_http_url(f"{scheme}://{host}{path}")


def embedded(prefix: str, shift: int, networks: list[str]):
    """An IPv4 carried in an IPv6 address: in its low 32 bits behind `::ffff:` or
    NAT64's `64:ff9b::`, in bits 16-48 for 6to4's `2002::`."""
    base = int(ipaddress.IPv6Address(prefix))
    return addresses(networks).map(lambda a: ipaddress.IPv6Address(base | int(a) << shift))


# A mapped address is its IPv4; a translated one is refused whatever it carries.
@given(addresses(NON_PUBLIC_V6) | embedded("::ffff:0:0", 0, NON_PUBLIC_V4)
       | embedded("64:ff9b::", 0, NON_PUBLIC_V4 + PUBLIC_V4)
       | embedded("2002::", 80, NON_PUBLIC_V4 + PUBLIC_V4), st.booleans(), schemes, paths)
def test_any_non_public_ipv6_is_refused(addr, exploded, scheme, path):
    host = addr.exploded if exploded else str(addr)
    with pytest.raises(ValueError, match=NOT_PUBLIC):
        public_http_url(f"{scheme}://[{host}]{path}")


@given(addresses(PUBLIC_V4 + PUBLIC_V6), schemes, paths, st.none() | st.integers(1, 65535))
def test_a_public_address_is_accepted_unchanged(addr, scheme, path, port):
    host = f"[{addr}]" if addr.version == 6 else str(addr)
    url = f"{scheme}://{host}{'' if port is None else f':{port}'}{path}"
    assert public_http_url(url) == url


label = st.from_regex(r"[a-z0-9](?:[a-z0-9-]{0,20}[a-z0-9])?", fullmatch=True)
tld = st.from_regex(r"[a-z]{2,10}", fullmatch=True).filter(
    lambda t: t not in {"localhost", "local", "internal", "test", "invalid"})


@given(st.lists(label, min_size=1, max_size=3), tld, schemes, paths)
def test_a_public_dns_name_is_accepted_unchanged(labels, top, scheme, path):
    url = f"{scheme}://{'.'.join([*labels, top])}{path}"
    assert public_http_url(url) == url


@given(st.from_regex(r"[a-zA-Z][a-zA-Z0-9+.-]{0,10}", fullmatch=True).filter(
    lambda s: s.lower() not in {"http", "https"}))
def test_any_other_scheme_is_refused(scheme):
    with pytest.raises(ValueError):
        public_http_url(f"{scheme}://example.com/")


@given(st.from_regex(r"[A-Za-z0-9._~!$&'()*+,;=-]*(?::[A-Za-z0-9._~!$&'()*+,;=-]*)?",
                     fullmatch=True), schemes)
def test_any_url_with_credentials_is_refused(userinfo, scheme):
    with pytest.raises(ValueError):
        public_http_url(f"{scheme}://{userinfo}@example.com/")


@given(st.text() | st.builds(lambda s: "http://" + s, st.text())
       | st.builds(lambda s: f"https://[{s}]/", st.text()))
def test_any_text_is_either_returned_unchanged_or_refused_with_a_value_error(url):
    try:
        assert public_http_url(url) == url
    except ValueError:
        pass
    assert marketplace_url(url, ("leboncoin.fr", "seloger.com")) in (True, False)
