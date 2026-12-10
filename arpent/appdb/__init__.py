"""The web site's own database: accounts and per-user data.

Kept apart from `listings.db` on purpose (threat model T12): the scraper
writes that file and the site only ever reads it, so nothing a visitor does
can take its write lock. This one is the site's: SQLite by default, Postgres
when `ARPENT_APP_DB_URL` says so, the same schema on both through Alembic.
"""
