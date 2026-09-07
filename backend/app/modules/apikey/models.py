"""ORM models for the API key module.

An ``ApiKey`` row is the identity of one integration app (mobile app,
website widget, bot, ...) calling the public webhook. Keys are NOT linked
to a domain for **chat** — the app picks the domain per-message in the webhook
payload, same as today.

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
    domains: Mapped[list["Domain"]] = relationship(  # noqa: F821
        "Domain", secondary=api_key_domains, lazy="selectin"
    )
