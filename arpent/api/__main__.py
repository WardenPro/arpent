"""Run the web site, or manage its accounts.

    arpent-api                                   serve (ARPENT_API_HOST/ARPENT_API_PORT)
    arpent-api --workers 4                       several processes (needs ARPENT_REDIS_URL)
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


def workers_wanted(flag: int | None = None) -> int:
    """How many API processes to run: `--workers`, else WEB_CONCURRENCY (the
    variable uvicorn and most hosts use), else one. Anything that is not a
    whole number of at least 1 stops the start: a typo must not quietly become
    one worker, nor « auto » a number nobody chose."""
    raw = str(flag) if flag is not None else os.getenv("WEB_CONCURRENCY", "").strip() or "1"
    try:
        workers = int(raw)
    except ValueError:
        workers = 0
    if workers < 1:
        sys.exit(f"nombre de workers invalide : {raw!r} (un entier, 1 ou plus)")
    return workers


def workers_problem(workers: int) -> str | None:
    """Why this many API processes must not serve. Without a shared store the
    login and chat rate limits live in the memory of each process: with four
    workers, five failed logins become twenty, and nothing would say so.
    Refused loudly instead. With ARPENT_REDIS_URL they count together
    (`ratelimit.py`), and a Redis that does not answer stops the start whatever
    the number of workers: better now than at the first login."""
    from .. import redis_store

    if workers > 1 and not redis_store.enabled():
        return (f"{workers} workers demandés sans {redis_store.ENV} : les limites de débit "
                "vivent alors dans la mémoire de chaque processus et seraient multipliées "
                f"par {workers}. Définissez {redis_store.ENV} (docs/EXPLOITATION.md, "
                "« Plusieurs processus »), ou restez à un seul worker")
    return redis_store.problem()


# `docker stop` kills after 10 s. Uvicorn waits for the open streams, and an answer
# lasts minutes: cut them first, which leaves time to close the answers being
# written (`turns.Turns.close`).
SHUTDOWN_GRACE_S = 5


def _serve(args: argparse.Namespace) -> None:
    if not 1 <= args.port <= 65535:
        sys.exit("port must be 1..65535")
    workers = workers_wanted(args.workers)
    if problem := workers_problem(workers):
        sys.exit(problem)
    from .. import logs
    from ..appdb import db

    logs.setup()
    # Migrated before the port opens, so a passing healthcheck means an app
    # database at head: compose starts the worker, and the smoke test runs
    # `create-admin`, only then (deploy/compose.yml).
    db.engine()
    # And with its provided agents: each worker brings them in line at its first
    # request (`agents.sync_system`), and several of them meeting an empty table
    # at once would each insert the same rows.
    from ..assistant import agents

    with db.session() as s:
        agents.sync_system(s)
    # log_config=None: uvicorn's own loggers then go through the handler
    # above, so its access lines are JSON too in a container.
    # proxy_headers=False: the app reads X-Forwarded-For itself, from the
    # peers ARPENT_TRUSTED_PROXIES names (main.trusted_proxies).
    # workers: always passed, uvicorn would otherwise read WEB_CONCURRENCY itself.
    # Several of them are separate processes that import `worker_app` afresh.
    uvicorn.run("arpent.api.__main__:worker_app", factory=True, host=args.host, port=args.port,
                log_config=None, proxy_headers=False, workers=workers,
                timeout_graceful_shutdown=SHUTDOWN_GRACE_S)


def worker_app() -> object:
    """The application, as each serving process builds it. A worker started by
    uvicorn's supervisor never ran `_serve`: it sets up its own logging here,
    or its lines would leave unformatted and without the access log."""
    from .. import logs
    from . import main as site

    logs.setup()
    return site.app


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
    parser.add_argument("--workers", type=int, default=None, metavar="N",
                        help="API processes (default: WEB_CONCURRENCY, else 1); "
                             "more than one needs ARPENT_REDIS_URL")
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
