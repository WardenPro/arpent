"""Keeps the demo away from the real configuration of the machine it runs on.

The demo (`e2e/server.py`, `arpent-serve demo`) signs in as an administrator
whose password is in the docs, so it may be shown to anyone. It must hold
nothing real: importing `arpent.server` reads the `.env` of the checkout
— in a Coder workspace the real one, with the BrightData token and the model
keys — and a variable exported in the shell or set by the workspace template
would reach it too. Its public admin could then run billed BrightData tests
from /admin, or its alerts go out through the real mail server.

`isolate` runs before anything of `arpent` is imported: it turns the
`.env` loader off and drops every credential already in the environment.
"""
from __future__ import annotations

import re
from collections.abc import MutableMapping

# BrightData, the browser's residential proxy and the mail server: every
# setting, not only the passwords — a zone or a host alone is real too.
PREFIXES = ("BRD_", "PROXY_", "ARPENT_SMTP_")
# Credentials by their name: OPENROUTER_API_KEY, ARPENT_SECRET_KEY, ARPENT_MCP_TOKEN,
# POSTGRES_PASSWORD… and whatever a providers.yaml names with `{env:…}`.
# ARPENT_QUOTA_TOKENS (a number, ends in _TOKENS) is not one of them.
CREDENTIAL = re.compile(r"(^|_)(API_?KEY|KEY|TOKEN|SECRET|PASSWORD|PASS|PASSWD)$")
# Where the real site's other services and data live: the demo has its own.
# ARPENT_REDIS_URL carries a password too, and would have the demo count its
# rate limits, and copy its answers, in the real site's Redis.
NAMES = frozenset({"ARPENT_MCP_URL", "ARPENT_PROVIDERS", "ARPENT_SECRETS_FILE", "ARPENT_REDIS_URL"})


def is_real(name: str) -> bool:
    return name.startswith(PREFIXES) or name in NAMES or bool(CREDENTIAL.search(name))


def isolate(environ: MutableMapping[str, str]) -> list[str]:
    """Turn the `.env` loader off and drop the real settings; returns the
    names dropped (never their values)."""
    environ["ARPENT_DOTENV"] = "0"
    dropped = sorted(name for name in environ if is_real(name))
    for name in dropped:
        del environ[name]
    return dropped
