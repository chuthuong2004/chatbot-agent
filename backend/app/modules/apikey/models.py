"""ORM models for the API key module.

An ``ApiKey`` row is the identity of one integration app (mobile app,
website widget, bot, ...) calling the public webhook. Keys are NOT linked
to a domain — the app picks the domain per-message in the webhook payload,
same as today.

A key IS linked to the **agents** it may use (``api_key_agents``). Before that
link existed, ``require_api_key`` checked only that a key was active and the
router then loaded whatever ``agent_id`` the caller named: every valid key could
talk to every agent, and through it read every domain that agent is assigned to
— a website-widget key could ask the HR agent about salaries. The scope is
enforced in ``deps.authorize_agent``, the one place all three public endpoints
(webhook, chat/stream, conversations) go through.

``all_agents`` keeps that old reach available where it is genuinely wanted (an
internal ops tool), but only when asked for by name: it is ``False`` by default,
so a key created without a scope can reach nothing. Existing keys were migrated
to ``all_agents = True`` — the same power they already had, now written down on
the row where it can be audited and revoked, instead of being implied by the
absence of a check.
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
        "api_key_id", UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("agent_id", UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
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
    all_agents: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    agents: Mapped[list["Agent"]] = relationship(  # noqa: F821
        "Agent", secondary=api_key_agents, lazy="selectin"
    )
