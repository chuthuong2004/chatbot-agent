"""Business logic for API keys.

Raw keys have the shape ``cba_<32 hex chars>`` and are only ever returned to
the caller once, at creation time. Only the SHA-256 hash is persisted.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agent.models import Agent
from app.modules.apikey.models import ApiKey
from app.modules.apikey.schemas import ApiKeyCreate

KEY_PREFIX = "cba_"


class ApiKeyNotFoundError(Exception):
    pass


class ApiKeyValidationError(Exception):
    """An agent id in a key's scope does not exist."""


async def _resolve_agents(session: AsyncSession, agent_ids: list[uuid.UUID]) -> list[Agent]:
    """Same shape as ``agent.service._resolve_domains``: unknown ids are a
    validation error, not a silently smaller scope. A key created with a typo'd
    agent id would otherwise look scoped while reaching nothing, and the mistake
    would only surface as a 404 at chat time."""
    if not agent_ids:
        return []
    result = await session.execute(select(Agent).where(Agent.id.in_(agent_ids)))
    found = list(result.scalars().all())
    missing = set(agent_ids) - {a.id for a in found}
    if missing:
        raise ApiKeyValidationError(f"Unknown agent id(s): {', '.join(str(m) for m in missing)}")
    return found


def key_may_use_agent(api_key: ApiKey, agent_id: uuid.UUID) -> bool:
    """The whole authorization rule, in one place.

    ``all_agents`` is the deliberate wildcard; otherwise the agent must be in the
    key's list. A key with neither reaches nothing — closed by default, because
    the open default was the vulnerability.
    """
    if api_key.all_agents:
        return True
    return any(agent.id == agent_id for agent in api_key.agents)


def generate_raw_key() -> str:
    return f"{KEY_PREFIX}{secrets.token_hex(16)}"


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def create_api_key(session: AsyncSession, data: ApiKeyCreate) -> tuple[ApiKey, str]:
    agents = await _resolve_agents(session, data.agent_ids)
    raw_key = generate_raw_key()
    api_key = ApiKey(
        name=data.name,
        key_hash=hash_key(raw_key),
        key_prefix=raw_key[: len(KEY_PREFIX) + 4],
        rate_limit_per_minute=data.rate_limit_per_minute,
        all_agents=data.all_agents,
        agents=agents,
    )
    session.add(api_key)
    await session.commit()
    await session.refresh(api_key)
    return api_key, raw_key


async def set_api_key_agents(
    session: AsyncSession, api_key_id: uuid.UUID, agent_ids: list[uuid.UUID]
) -> ApiKey:
    """Replace a key's scope. Replace, not merge: "these are the agents this app
    may use" is the whole statement, and a merge would make removing one agent
    impossible through this endpoint."""
    api_key = await session.get(ApiKey, api_key_id)
    if api_key is None:
        raise ApiKeyNotFoundError(str(api_key_id))
    api_key.agents = await _resolve_agents(session, agent_ids)
    await session.commit()
    await session.refresh(api_key)
    return api_key


async def list_api_keys(session: AsyncSession) -> list[ApiKey]:
    result = await session.execute(select(ApiKey).order_by(ApiKey.created_at))
    return list(result.scalars().all())


async def revoke_api_key(session: AsyncSession, api_key_id: uuid.UUID) -> ApiKey:
    api_key = await session.get(ApiKey, api_key_id)
    if api_key is None:
        raise ApiKeyNotFoundError(str(api_key_id))
    api_key.revoked_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(api_key)
    return api_key


async def get_active_key_by_raw(session: AsyncSession, raw_key: str) -> ApiKey | None:
    key_hash = hash_key(raw_key)
    stmt = select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    result = await session.execute(stmt)
    return result.scalars().first()
