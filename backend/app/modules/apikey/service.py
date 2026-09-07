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

from app.modules.apikey.models import ApiKey
from app.modules.apikey.schemas import ApiKeyCreate
from app.modules.agent.models import Agent
from app.modules.domain.models import Domain

KEY_PREFIX = "cba_"


class ApiKeyNotFoundError(Exception):
    pass


class ApiKeyValidationError(Exception):
    pass


def key_may_use_agent(api_key: ApiKey, agent_id: uuid.UUID) -> bool:
    """The whole chat-authorization rule, in one place.

    ``all_agents`` is the deliberate wildcard; otherwise the agent must be in
    the key's list. A key with neither reaches nothing — closed by default,
    because the open default was the vulnerability.

    Note the asymmetry with ``key_may_write_documents``: there the capability
    and the target list are two separate fields, both required. Here the
    wildcard *replaces* the list. That is not inconsistency — a chat key's
    reach is "which agents", one dimension, and `all_agents` says "all of that
    dimension". Documents needed two because "may write" and "where" are
    genuinely independent questions.
    """
    if api_key.all_agents:
        return True
    return any(agent.id == agent_id for agent in api_key.agents)


def key_may_write_documents(api_key: ApiKey, domain_id: uuid.UUID) -> bool:
    """The whole document-authorization rule, in one place.

    Two conditions, both required — the capability (``documents_write``) and the
    knowledge base it applies to (``domains``). Either one alone reaches
    nothing, and so does a key that asked for neither: closed by default,
    because an open default is what made the chat surface exploitable.

    There is deliberately **no wildcard** here, unlike the agent scope's
    ``all_agents``. Nothing needs one yet, and a wildcard is the exact shape of
    the problem this scope exists to fix — an internal tool that genuinely wants
    every corpus can list them, and then the list is something an operator can
    read off the key.
    """
    if not api_key.documents_write:
        return False
    return any(domain.id == domain_id for domain in api_key.domains)


async def _resolve_agents(session: AsyncSession, agent_ids: list[uuid.UUID]) -> list[Agent]:
    """Load every requested agent, or refuse — same contract as
    ``_resolve_domains``. An unknown id is an error, not a smaller scope."""
    if not agent_ids:
        return []
    result = await session.execute(select(Agent).where(Agent.id.in_(agent_ids)))
    found = list(result.scalars().all())
    missing = set(agent_ids) - {a.id for a in found}
    if missing:
        raise ApiKeyValidationError(
            f"Unknown agent id(s): {', '.join(str(m) for m in sorted(missing, key=str))}"
        )
    return found


async def _resolve_domains(session: AsyncSession, domain_ids: list[uuid.UUID]) -> list[Domain]:
    """Load every requested domain, or refuse.

    A missing id is an error, not a smaller scope: silently dropping it leaves
    the caller believing a key has access it does not have, and that belief is
    only discovered when a sync starts 404-ing in production.
    """
    if not domain_ids:
        return []
    result = await session.execute(select(Domain).where(Domain.id.in_(domain_ids)))
    found = list(result.scalars().all())
    missing = set(domain_ids) - {d.id for d in found}
    if missing:
        raise ApiKeyValidationError(
            f"Unknown domain id(s): {', '.join(str(m) for m in sorted(missing, key=str))}"
        )
    return found


def generate_raw_key() -> str:
    return f"{KEY_PREFIX}{secrets.token_hex(16)}"


def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def create_api_key(session: AsyncSession, data: ApiKeyCreate) -> tuple[ApiKey, str]:
    # Resolved BEFORE the key exists, so a typo'd id creates no key at all
    # rather than a key with a scope narrower than the caller asked for.
    agents = await _resolve_agents(session, data.agent_ids)
    domains = await _resolve_domains(session, data.domain_ids)
    raw_key = generate_raw_key()
    api_key = ApiKey(
        name=data.name,
        key_hash=hash_key(raw_key),
        key_prefix=raw_key[: len(KEY_PREFIX) + 4],
        rate_limit_per_minute=data.rate_limit_per_minute,
        all_agents=data.all_agents,
        agents=agents,
        documents_write=data.documents_write,
        domains=domains,
    )
    session.add(api_key)
    await session.commit()
    await session.refresh(api_key)
    return api_key, raw_key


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


async def set_api_key_domains(
    session: AsyncSession, api_key_id: uuid.UUID, domain_ids: list[uuid.UUID]
) -> ApiKey:
    """Replace a key's document scope wholesale.

    Replacement, not a merge — same contract as ``PUT
    /api/domains/{id}/agents``. Merging would make removing a domain impossible
    through this endpoint, and "revoke access to one corpus" is the operation an
    operator reaches for first.

    Resolution happens before the write, so a body with one bad id leaves the
    existing scope untouched instead of half-applying.
    """
    api_key = await session.get(ApiKey, api_key_id)
    if api_key is None:
        raise ApiKeyNotFoundError(str(api_key_id))
    api_key.domains = await _resolve_domains(session, domain_ids)
    await session.commit()
    await session.refresh(api_key)
    return api_key


async def set_api_key_agents(
    session: AsyncSession, api_key_id: uuid.UUID, agent_ids: list[uuid.UUID]
) -> ApiKey:
    """Replace which agents a key may talk to.

    Wholesale replacement, mirroring ``set_api_key_domains`` and ``PUT
    /api/domains/{id}/agents``. Does **not** touch ``all_agents``: a wildcard
    key keeps its wildcard, so setting a list on one does not silently narrow
    it. Clearing the wildcard is a different operation and does not exist yet —
    revoke and reissue, which is also the honest thing to make an operator do
    for a key that was given blanket reach.
    """
    api_key = await session.get(ApiKey, api_key_id)
    if api_key is None:
        raise ApiKeyNotFoundError(str(api_key_id))
    api_key.agents = await _resolve_agents(session, agent_ids)
    await session.commit()
    await session.refresh(api_key)
    return api_key
