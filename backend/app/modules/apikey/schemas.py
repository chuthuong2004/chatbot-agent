"""Pydantic schemas for the API key module."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator


class ApiKeyCreate(BaseModel):
    name: str
    rate_limit_per_minute: int | None = None
    #: Agents this key may use. Empty (the default) means the key can reach
    #: nothing — see ``ApiKey`` for why the default is closed.
    agent_ids: list[uuid.UUID] = []
    #: Deliberate wildcard for an internal tool that legitimately needs every
    #: agent. Off by default; the value is stored on the row so it shows up in a
    #: key listing instead of being invisible.
    all_agents: bool = False

    @field_validator("agent_ids")
    @classmethod
    def _unique_agent_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        # De-duplicate rather than reject: the composite primary key on
        # ``api_key_agents`` would turn a repeated id into a 500, and a caller
        # sending the same agent twice means the same thing as sending it once.
        seen: list[uuid.UUID] = []
        for agent_id in value:
            if agent_id not in seen:
                seen.append(agent_id)
        return seen


class SetApiKeyAgents(BaseModel):
    """Body of ``PUT /api/api-keys/{id}/agents`` — mirrors ``SetAgentIds`` on
    the domain side, so setting a scope reads the same from either end."""

    agent_ids: list[uuid.UUID] = []


class ApiKeyRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    key_prefix: str
    rate_limit_per_minute: int | None = None
    agent_ids: list[uuid.UUID] = []
    all_agents: bool = False
    created_at: datetime
    revoked_at: datetime | None = None

    @classmethod
    def from_api_key(cls, api_key) -> "ApiKeyRead":  # noqa: ANN001
        """Same shape as ``AgentRead.from_agent``: the relationship is flattened
        to ids here rather than by ``model_validate``, which would silently
        return an empty ``agent_ids`` because the ORM attribute is ``agents``."""
        return cls(
            id=api_key.id,
            name=api_key.name,
            key_prefix=api_key.key_prefix,
            rate_limit_per_minute=api_key.rate_limit_per_minute,
            agent_ids=[a.id for a in api_key.agents],
            all_agents=api_key.all_agents,
            created_at=api_key.created_at,
            revoked_at=api_key.revoked_at,
        )


class ApiKeyCreateResponse(BaseModel):
    id: uuid.UUID
    name: str
    key: str
