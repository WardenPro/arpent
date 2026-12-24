"""Run the web site, or manage its accounts.

    arpent-api                                   serve (ARPENT_API_HOST/ARPENT_API_PORT)
    arpent-api create-admin --email a@b.fr       first account (password prompted,
                                              or ARPENT_ADMIN_PASSWORD)
    arpent-api invite [--email x@y.fr] [--days 7]  print a registration link
    arpent-api reset-link --email a@b.fr         print a password reset link (24 h)
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

import uvicorn


def single_worker_problem() -> str | None:
    """Why this process must not serve, if WEB_CONCURRENCY asks for more
    than one worker. The login and chat rate limits live in the memory of
    the process: with four workers, five failed logins become twenty, and
    nothing would say so. Refused loudly instead (move the limiter into
    app.db first, if one day the site needs several workers)."""
    raw = os.getenv("WEB_CONCURRENCY", "").strip()
    if not raw or raw == "1":
        return None
    return (f"WEB_CONCURRENCY={raw} : le site tourne avec un seul worker (limites de "
            "débit en mémoire du processus) ; retirez la variable ou mettez 1")


# `docker stop` kills after 10 s. Uvicorn waits for the open streams, and an answer
# lasts minutes: cut them first, which leaves time to close the answers being
# written (`turns.Turns.close`).
SHUTDOWN_GRACE_S = 5


def _serve(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65535:
        sys.exit("port must be 1..65535")
    if problem := single_worker_problem():
        sys.exit(problem)
    from .. import logs
    from ..appdb import db

    logs.setup()
    # Migrated before the port opens, so a passing healthcheck means an app
    # database at head: compose starts the worker, and the smoke test runs
    # `create-admin`, only then (deploy/compose.yml).
    db.engine()
    # log_config=None: uvicorn's own loggers then go through the handler
    # above, so its access lines are JSON too in a container.
    # proxy_headers=False: the app reads X-Forwarded-For itself, from the
    # peers ARPENT_TRUSTED_PROXIES names (main.trusted_proxies).
    # workers=1: uvicorn would otherwise read WEB_CONCURRENCY itself.
    uvicorn.run("arpent.api.main:app", host=args.host, port=args.port, log_config=None,
                proxy_headers=False, workers=1,
                timeout_graceful_shutdown=SHUTDOWN_GRACE_S)


def _create_admin(args: argparse.Namespace) -> None:
    from ..appdb import accounts, db

    password = os.getenv("ARPENT_ADMIN_PASSWORD") or getpass.getpass("Mot de passe : ")
    with db.session() as s:
        try:
            user = accounts.create_user(s, args.email, args.name or "", password, is_admin=True)
        except accounts.AccountError as e:
            sys.exit(f"refusé : {e}")
        accounts.audit(s, "admin_created", user_id=user.id, via="cli")
        s.commit()
    print(f"administrateur créé : {user.email}")


def _invite(args: argparse.Namespace) -> None:
    from ..appdb import accounts, db
    from .routers.admin import invite_url

    with db.session() as s:
        try:
            token, invite = accounts.create_invite(s, None, args.email, args.days)
        except accounts.AccountError as e:
            sys.exit(f"refusé : {e}")
        accounts.audit(s, "invite_created", via="cli", email=invite.email)
        s.commit()
    print(invite_url(token))


def _reset_link(args: argparse.Namespace) -> None:
    """For the one person the admin page cannot help: the admin who lost
    their own password, with a shell on the server."""
    from sqlalchemy import select

    from ..appdb import accounts, db
    from ..appdb.models import User
    from .routers.admin import reset_url

    with db.session() as s:
        user = s.scalar(select(User).where(User.email == args.email.strip().lower()))
        if user is None or user.disabled:
            sys.exit("refusé : aucun compte actif pour cette adresse")
        token, _ = accounts.create_reset(s, None, user)
        accounts.audit(s, "reset_link_created", via="cli", target=user.id)
        s.commit()
    print(reset_url(token))


def main(argv: list[str] | None = None) -> None:
    # The same `.env` as `arpent-serve` and the MCP: without it `create-admin`
    # would write to the SQLite default while the site uses ARPENT_APP_DB_URL.
    from ..dotenv import load

    load()
    parser = argparse.ArgumentParser(description="Serve the Arpent web site and manage its accounts")
    parser.add_argument("--host", default=os.getenv("ARPENT_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("ARPENT_API_PORT", "8003")))
    parser.set_defaults(run=_serve)
    sub = parser.add_subparsers(dest="command")
    admin = sub.add_parser("create-admin", help="create an administrator account")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", default="")
    admin.set_defaults(run=_create_admin)
    inv = sub.add_parser("invite", help="print a single-use registration link")
    inv.add_argument("--email", default=None, help="reserve the invite for this address")
    inv.add_argument("--days", type=int, default=7, choices=range(1, 31), metavar="1..30")
    inv.set_defaults(run=_invite)
    rst = sub.add_parser("reset-link", help="print a single-use password reset link")
    rst.add_argument("--email", required=True)
    rst.set_defaults(run=_reset_link)
    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
