"""Pydantic schemas for the API key module."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreate(BaseModel):
    name: str
    rate_limit_per_minute: int | None = None
    # Chat scope. `all_agents` is the wildcard an internal ops tool asks for by
    # name; without it, only the listed agents are reachable. Neither set means
    # this key cannot chat at all.
    all_agents: bool = False
    agent_ids: list[uuid.UUID] = Field(default_factory=list)
    # Both default to "nothing": a key created without asking for document
    # access does not get it. See `models.ApiKey` for why the capability and the
    # domain list are two separate things.
    documents_write: bool = False
    domain_ids: list[uuid.UUID] = Field(default_factory=list)


class SetAgentIds(BaseModel):
    """Body of ``PUT /api/api-keys/{id}/agents``. Full replacement, and it does
    not touch ``all_agents`` — narrowing a wildcard key is revoke-and-reissue."""

    agent_ids: list[uuid.UUID] = Field(default_factory=list)


class SetDomainIds(BaseModel):
    """Body of ``PUT /api/api-keys/{id}/domains``. Mirrors ``SetAgentIds`` on
    ``PUT /api/domains/{id}/agents`` — a full replacement, not a merge."""

    domain_ids: list[uuid.UUID] = Field(default_factory=list)


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    key_prefix: str
    rate_limit_per_minute: int | None = None
    all_agents: bool = False
    agent_ids: list[uuid.UUID] = Field(default_factory=list)
    documents_write: bool = False
    domain_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: datetime
    revoked_at: datetime | None = None

    @classmethod
    def from_api_key(cls, api_key) -> "ApiKeyRead":
        """Flatten the ``agents``/``domains`` relationships to ids.

        A hand-written constructor rather than ``model_validate``, because the
        scope has to be **visible on read**: a key's reach is the thing an
        operator audits and revokes, and a field that only exists on write is a
        permission nobody can review.
        """
        return cls(
            id=api_key.id,
            name=api_key.name,
            key_prefix=api_key.key_prefix,
            rate_limit_per_minute=api_key.rate_limit_per_minute,
            all_agents=api_key.all_agents,
            agent_ids=[a.id for a in api_key.agents],
            documents_write=api_key.documents_write,
            domain_ids=[d.id for d in api_key.domains],
            created_at=api_key.created_at,
            revoked_at=api_key.revoked_at,
        )


class ApiKeyCreateResponse(BaseModel):
    id: uuid.UUID
    name: str
    key: str
