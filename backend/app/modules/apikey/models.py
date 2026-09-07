"""ORM models for the API key module.

An ``ApiKey`` row is the identity of one integration app (mobile app,
website widget, bot, ...) calling the public webhook.

A key is linked to the **agents** it may use (``api_key_agents``, plus the
explicit ``all_agents`` wildcard). Before that link existed, ``require_api_key``
checked only that a key was active and the routers then loaded whatever
``agent_id`` the caller named: every valid key could talk to every agent, and
through ``GET /api/conversations/{agent_id}/{session_id}/messages`` read that
agent's stored history as well — a website-widget key could ask the HR agent
about salaries and read back what anyone else had asked it. The scope is
enforced in ``deps.authorize_agent``, the one place all three public endpoints
(webhook, chat/stream, conversations) go through.

Keys are NOT linked to a domain for **chat** — the agent searches across the
domains it is itself assigned to, so the caller never names one.

Document management is the exception, and it is scoped (``documents_write`` +
``api_key_domains``). Before that scope existed, every endpoint in
``document/router.py`` sat behind ``require_admin`` — HTTP Basic with
``ADMIN_USERNAME``/``ADMIN_PASSWORD``, which is root on this platform: the same
credential also authorizes ``POST``/``DELETE /api/domains``, ``PUT
/api/domains/{id}/agents`` and ``GET /api/analytics``. An integration that only
needs to keep one knowledge base in sync had to be handed the ability to wipe
every corpus on the deployment.

The two fields are **independent and both required**:

* ``documents_write`` — may this key manage documents at all, and
* ``domains`` — in which knowledge bases.

A key with one but not the other reaches nothing, and so does a key created
without asking for either: closed by default, since an open default is what made
the chat surface exploitable in the first place.

Deliberately NOT derived from the agents a key may chat with. That would have
needed no new columns, but it silently turns "may talk to the HR agent" into
"may delete the HR corpus" — the same privilege path, re-opened through a
different verb.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base

api_key_agents = Table(
    "api_key_agents",
    Base.metadata,
    Column(
        "api_key_id",
        UUID(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "agent_id",
        UUID(as_uuid=True),
        ForeignKey("agents.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

api_key_domains = Table(
    "api_key_domains",
    Base.metadata,
    Column(
        "api_key_id",
        UUID(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "domain_id",
        UUID(as_uuid=True),
        ForeignKey("domains.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(8), nullable=False)
    rate_limit_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The chat wildcard. False by default so a key created without a scope
    # reaches nothing — the open default is what made this exploitable. Unlike
    # the document scope, existing keys WERE migrated to True: they already had
    # that reach, and the migration only writes down what was already true, in a
    # place an operator can audit and revoke.
    all_agents: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    documents_write: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # ``selectin`` because the scope is read on the request path, inside
    # ``key_may_write_documents``: a lazy load there would either be a query per
    # authorization check or, under the async session, raise.
    # Both ``selectin``: the scopes are read on the request path, inside
    # ``key_may_use_agent``/``key_may_write_documents``. A lazy load there would
    # be a query per authorization check, or would raise under the async session.
    agents: Mapped[list["Agent"]] = relationship(  # noqa: F821
        "Agent", secondary=api_key_agents, lazy="selectin"
    )
    domains: Mapped[list["Domain"]] = relationship(  # noqa: F821
        "Domain", secondary=api_key_domains, lazy="selectin"
    )
