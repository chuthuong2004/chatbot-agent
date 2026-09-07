"""Admin REST endpoints for managing API keys."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.security import require_admin
from app.modules.apikey import service
from app.modules.apikey.schemas import (
    ApiKeyCreate,
    ApiKeyCreateResponse,
    ApiKeyRead,
    SetAgentIds,
    SetDomainIds,
)

router = APIRouter(
    prefix="/api/api-keys", tags=["api-keys"], dependencies=[Depends(require_admin)]
)


@router.post("", response_model=ApiKeyCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    data: ApiKeyCreate, session: AsyncSession = Depends(get_session)
) -> ApiKeyCreateResponse:
    try:
        api_key, raw_key = await service.create_api_key(session, data)
    except service.ApiKeyValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ApiKeyCreateResponse(id=api_key.id, name=api_key.name, key=raw_key)


@router.get("", response_model=list[ApiKeyRead])
async def list_api_keys(session: AsyncSession = Depends(get_session)) -> list[ApiKeyRead]:
    api_keys = await service.list_api_keys(session)
    return [ApiKeyRead.from_api_key(k) for k in api_keys]


@router.post("/{api_key_id}/revoke", response_model=ApiKeyRead)
async def revoke_api_key(
    api_key_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> ApiKeyRead:
    try:
        api_key = await service.revoke_api_key(session, api_key_id)
    except service.ApiKeyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found") from exc
    return ApiKeyRead.from_api_key(api_key)


@router.put("/{api_key_id}/domains", response_model=ApiKeyRead)
async def set_api_key_domains(
    api_key_id: uuid.UUID, data: SetDomainIds, session: AsyncSession = Depends(get_session)
) -> ApiKeyRead:
    """Which knowledge bases this key may manage documents in.

    Mirrors ``PUT /api/domains/{id}/agents``: full replacement, 422 for an id
    the body names but the database does not have.

    Admin-only, like every route on this router — a key must not be able to
    widen its own scope, which is why this lives here and not on the
    API-key-authenticated surface.
    """
    try:
        api_key = await service.set_api_key_domains(session, api_key_id, data.domain_ids)
    except service.ApiKeyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found") from exc
    except service.ApiKeyValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ApiKeyRead.from_api_key(api_key)


@router.put("/{api_key_id}/agents", response_model=ApiKeyRead)
async def set_api_key_agents(
    api_key_id: uuid.UUID, data: SetAgentIds, session: AsyncSession = Depends(get_session)
) -> ApiKeyRead:
    """Which agents this key may chat with and read history from.

    Mirrors ``PUT /api/domains/{id}/agents``: full replacement, 422 for an id
    the body names but the database does not have.

    Admin-only, like every route on this router — a key must not be able to
    widen its own reach.
    """
    try:
        api_key = await service.set_api_key_agents(session, api_key_id, data.agent_ids)
    except service.ApiKeyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found") from exc
    except service.ApiKeyValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ApiKeyRead.from_api_key(api_key)
