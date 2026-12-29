"""Tables of the app database. Times are epoch seconds (ints), as in listings.db."""
from __future__ import annotations

import time
import uuid
from typing import Optional

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    text as sql_text,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> int:
    return int(time.time())


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # Stored lower-cased: « Alice@x.fr » and « alice@x.fr » are one account.
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    # Monthly assistant quota (lot 10); None = the site's default
    # (ARPENT_QUOTA_USD / ARPENT_QUOTA_TOKENS), 0 = no limit on that measure.
    quota_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    quota_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The same for the questions asked: None = what the offer gives (appdb/plan.py).
    quota_questions: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # « Abonné » : opened and closed by an admin. A new account starts on the free offer.
    subscribed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The one ad whose suggested offer price a free account chose to see.
    offer_listing_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    # « Mon profil » : what the person tells the assistant about themselves
    # (salaire, apport, crédits…), read in every conversation as data.
    profile: Mapped[str] = mapped_column(Text, default="", server_default="")
    profile_updated_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The favourites' price drops and removals in the e-mail digest too: asked
    # for, like a saved search's `alert_email`.
    favorites_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class UserSession(Base):
    """A login. The cookie holds a random token; only its SHA-256 is stored,
    so a leaked database does not hand out live sessions."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    last_seen_at: Mapped[int] = mapped_column(Integer, default=now)
    expires_at: Mapped[int] = mapped_column(Integer)
    user_agent: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)


class Invite(Base):
    """A single-use registration link. Stored hashed, like sessions."""

    __tablename__ = "invites"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    expires_at: Mapped[int] = mapped_column(Integer)
    used_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    used_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class PasswordReset(Base):
    """A single-use link an admin hands to someone locked out of their
    account (no SMTP needed). Stored hashed, like sessions and invites."""

    __tablename__ = "password_resets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    expires_at: Mapped[int] = mapped_column(Integer)
    used_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Favorite(Base):
    __tablename__ = "favorites"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    listing_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # What the sidebar draws (« vignette, prix, titre ») without a lookup per row.
    snapshot: Mapped[str] = mapped_column(Text)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    # The purchase project (page « Favoris »): how far this ad has got, and the
    # person's own words on it. The note is private: never logged.
    stage: Mapped[str] = mapped_column(String(16), default="to_review", server_default="to_review")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    visit_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    offer_amount: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class PriceReading(Base):
    """When the site last paid to re-read a favourite, or a saved search's area
    (worker/prices.py): what spaces the readings and counts them per person.

    One row per target, however many people keep it: it is read once for all.
    `user_id` is whose daily allowance the last reading was taken from. The row
    outlives the favourite, so removing and adding it back reads nothing again.
    """

    __tablename__ = "price_readings"

    # A listing id, or « search: » and a digest of the area and its filters.
    target: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # 0 = never read on its own page yet.
    tried_at: Mapped[int] = mapped_column(Integer, default=0)
    # Readings in a row that did not find it: each one spaces the next further.
    misses: Mapped[int] = mapped_column(Integer, default=0)
    # A search page shared with other favourites missed it: own page until then.
    alone_until: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class PriceWatchDay(Base):
    """What the price re-reading did and spent on a UTC day: its daily ceiling
    holds across restarts, and the admin page reads it."""

    __tablename__ = "price_watch_days"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    usd: Mapped[float] = mapped_column(Float, default=0.0)
    favorites: Mapped[int] = mapped_column(Integer, default=0)
    areas: Mapped[int] = mapped_column(Integer, default=0)
    last_pass_at: Mapped[int] = mapped_column(Integer)
    # The worker's own ceiling, which the API's environment may not have.
    ceiling_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Why the last pass stopped (`prices.Stop`); NULL = nothing stopped it.
    stopped: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    paused_until: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class AdPageDay(Base):
    """What one member's questions had read on a UTC day of the pages of ads stored
    in part (`assistant/ad_pages.py`): their allowance, and the members' ceiling."""

    __tablename__ = "ad_page_days"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    pages: Mapped[int] = mapped_column(Integer, default=0)
    usd: Mapped[float] = mapped_column(Float, default=0.0)


class RecentView(Base):
    __tablename__ = "recent_views"
    __table_args__ = (Index("ix_recent_views_user_time", "user_id", "viewed_at"),)

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    listing_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    snapshot: Mapped[str] = mapped_column(Text)
    viewed_at: Mapped[int] = mapped_column(Integer, default=now)


class SavedSearch(Base):
    __tablename__ = "saved_searches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    # The explorer's URL query (`city=La+Ciotat&q=vue+mer`): exactly what to
    # reopen, and what the alert worker (Lot 9) will run.
    query: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    # Alerts (lot 9): what the worker watches for, and up to when it looked.
    alert_new: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    alert_price_drop: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    alert_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    checked_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Veille IA (worker/watch.py): every `watch_every_h` hours the search is run
    # live on leboncoin, then the new ads and price drops are ranked and only the
    # best few notified. Off, the plain alerts above notify every event.
    watch: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    watch_every_h: Mapped[int] = mapped_column(Integer, default=24, server_default="24")
    watched_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class AuditLog(Base):
    """Who did what, when (T14). Append-only from the application's side."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_at", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[int] = mapped_column(Integer, default=now)
    user_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(40))
    ip: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Agent(Base):
    """A specialised assistant: its own instructions, tools and default model.

    `owner_id` NULL = provided with the site (seeded from `assistant/agents.py`,
    read-only, visible to everyone); otherwise a person's own agent.
    """

    __tablename__ = "agents"
    __table_args__ = (Index("ix_agents_owner", "owner_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    # Stable key of a provided agent, so a reseed updates it rather than duplicating it.
    slug: Mapped[Optional[str]] = mapped_column(String(40), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(80))
    initials: Mapped[str] = mapped_column(String(3))
    color: Mapped[str] = mapped_column(String(7))
    description: Mapped[str] = mapped_column(String(300), default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    # JSON list of MCP tool names; NULL = every tool the site allows.
    tools: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=100)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    updated_at: Mapped[int] = mapped_column(Integer, default=now)


class Chat(Base):
    """A conversation with the assistant."""

    __tablename__ = "chats"
    __table_args__ = (Index("ix_chats_user_updated", "user_id", "updated_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(120), default="Nouvelle conversation")
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # The model the general agent's specialists run on, as chosen in this conversation;
    # NULL = providers.yaml's `council_model`, else the conversation's model.
    council_model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # The agent the chat was started with; the chat survives the agent's deletion.
    agent_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL", name="fk_chats_agent_id_agents"), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    updated_at: Mapped[int] = mapped_column(Integer, default=now)


class ChatMessage(Base):
    """One message as the model sees it (user, assistant, tool result), plus
    what the page needs to redraw it: tool chips and listing cards (`meta`)."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_chat", "chat_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[str] = mapped_column(ForeignKey("chats.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(Text, default="")
    tool_calls: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON list
    tool_call_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    meta: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON: tools, blocks
    created_at: Mapped[int] = mapped_column(Integer, default=now)


class ToolCallLog(Base):
    """Every tool the assistant ran, for whom, how it went (T14)."""

    __tablename__ = "tool_calls"
    __table_args__ = (Index("ix_tool_calls_user_at", "user_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(32))
    chat_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[str] = mapped_column(Text)
    ok: Mapped[bool] = mapped_column(Boolean)
    duration_ms: Mapped[int] = mapped_column(Integer)
    at: Mapped[int] = mapped_column(Integer, default=now)


class Usage(Base):
    """Tokens and cost per model call: the « Votre mois » gauge and quota (lot 10),
    and the admin's spend per agent and per run.

    `input_tokens` is every token the model read, cached or not; the two cache
    counters say how many were read back from the prompt cache and how many were
    written to it. `agent_id` is who made the call (a consulted specialist, else
    the chat's agent). A run's calls are found through their conversation, see
    `assistant/runs.spend`.
    """

    __tablename__ = "usage"
    __table_args__ = (Index("ix_usage_user_at", "user_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(32))
    chat_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    model: Mapped[str] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    agent_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    at: Mapped[int] = mapped_column(Integer, default=now)


class Document(Base):
    """A PDF or an image a person sent (lot 8). The file lives on disk outside the web
    root (`documents/store.py`); its extracted text lives here, because that
    is what the assistant reads."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    pages: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    # Why there is no text (password, unreadable, too heavy); NULL = read fine.
    error: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    # The knowledge base (lot 16): a document « en mémoire » is offered to the
    # assistant in every conversation, not only the ones it was joined to.
    memory: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # One of documents.categories.CATEGORIES; guessed at upload, the person can change it.
    category: Mapped[str] = mapped_column(String(20), default="autre", server_default="autre")
    # What the person says it is (« bulletin de mars, Julie »): read by the assistant.
    note: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # What the file is, sniffed from its bytes (`documents/store.sniff`): a PDF,
    # whose text the assistant reads, or an image, which a model with vision sees.
    media_type: Mapped[str] = mapped_column(String(40), default="application/pdf",
                                            server_default="application/pdf")
    # An image pasted in a chat: seen by the model in that conversation, but not
    # one of the Documents page's, unless the person asks the assistant to keep it.
    chat_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Notification(Base):
    """« Nouvelle annonce » or « Baisse de prix » for a saved search (lot 9).

    One row per person and event: `(user_id, kind, listing_id, event_at)` is
    unique, so a worker run that is repeated, or two searches that match the
    same ad, never notify twice. `event_at` is when the ad was first seen, or
    when its new price was.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "listing_id", "event_at", name="uq_notifications_event"),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    search_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("saved_searches.id", ondelete="SET NULL", name="fk_notifications_search"),
        nullable=True)
    kind: Mapped[str] = mapped_column(String(20))  # new_listing | price_drop | ai_pick | gone
    listing_id: Mapped[str] = mapped_column(String(64))
    event_at: Mapped[int] = mapped_column(Integer)
    # A snapshot, like favourites: readable after the ad is gone.
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(String(300), default="")
    search_name: Mapped[str] = mapped_column(String(120), default="")
    emailed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Sent to the person's devices by Web Push (worker/push.py).
    pushed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    read_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class PushSubscription(Base):
    """One browser (or, later, app) where this person accepted push notifications.

    `endpoint` is the push service's URL for that device, `p256dh` and `auth`
    the keys the message is encrypted to (RFC 8291). A device is one row:
    subscribing again from it, even signed in as someone else, takes it over.
    """

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE", name="fk_push_subscriptions_user"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[int] = mapped_column(Integer, default=now)


# The statuses of `runs.PENDING`, as the predicate of a partial index.
_RUN_PENDING = "status IN ('queued', 'running')"


class AgentRun(Base):
    """A question put to an agent to be answered in the background, by the
    worker rather than during an HTTP request (long dossiers, many listings).

    The answer is an ordinary conversation (`chat_id`), created with the run:
    the person reads it, and follows up, like any other. A run is tried once:
    a worker stopped mid-run leaves it `error`, never re-run on its own — it
    may already have spent paid searches.
    """

    __tablename__ = "agent_runs"
    __table_args__ = (Index("ix_agent_runs_status_created", "status", "created_at"),
                      Index("ix_agent_runs_user_created", "user_id", "created_at"),
                      # A schedule answers each of its occurrences once, whoever runs the worker.
                      Index("uq_agent_runs_occurrence", "schedule_id", "scheduled_for", unique=True),
                      # One answer at a time in a conversation, whichever request or process
                      # asks (`turns.begin`). Runs without a conversation are not concerned:
                      # NULLs are distinct in a unique index.
                      Index("uq_agent_runs_chat_pending", "chat_id", unique=True,
                            sqlite_where=sql_text(_RUN_PENDING),
                            postgresql_where=sql_text(_RUN_PENDING)))

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    agent_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("agents.id", ondelete="SET NULL", name="fk_agent_runs_agent"), nullable=True)
    chat_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("chats.id", ondelete="SET NULL", name="fk_agent_runs_chat"), nullable=True)
    question: Mapped[str] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued|running|done|error|stopped
    error: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
    started_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The last sign of life of the process answering it (`runs.watch`): a run that
    # stops giving any was left by a process that died, and is ended (`runs.sweep`).
    alive_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    finished_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Set when a schedule made this run: the occurrence (epoch seconds) it answers.
    schedule_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("agent_schedules.id", ondelete="SET NULL", name="fk_agent_runs_schedule"),
        nullable=True)
    scheduled_for: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class AgentSchedule(Base):
    """« Chaque lundi, refais le point sur Nancy » : a question an agent answers
    at a fixed rhythm. The worker turns each occurrence into an ordinary
    `AgentRun` (`assistant/schedules.py`).

    The rhythm is deliberately simple: ISO weekdays (`days`, « 1,3 » = lundi et
    mercredi) and one local time (`at_time`, « 08:00 » in `tz`), so a schedule
    fires at most once a day. `next_run_at` is the occurrence still to fire,
    NULL while paused; it only moves by compare-and-set, so two workers, or a
    restart, never fire the same occurrence twice.
    """

    __tablename__ = "agent_schedules"
    __table_args__ = (Index("ix_agent_schedules_due", "active", "next_run_at"),
                      Index("ix_agent_schedules_user", "user_id"))

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    agent_id: Mapped[str] = mapped_column(
        ForeignKey("agents.id", ondelete="CASCADE", name="fk_agent_schedules_agent"))
    question: Mapped[str] = mapped_column(Text)
    model: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    days: Mapped[str] = mapped_column(String(13))  # ISO weekdays, "1,3,5"
    at_time: Mapped[str] = mapped_column(String(5))  # "08:00", in `tz`
    tz: Mapped[str] = mapped_column(String(64), default="Europe/Paris")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # The occurrence still to fire, in epoch seconds; NULL while paused.
    next_run_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_fired_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # The run the last occurrence made, when it made one.
    last_run_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    # Why the last occurrence made no run (quota, queue full, account off); NULL when it did.
    skipped: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now)
