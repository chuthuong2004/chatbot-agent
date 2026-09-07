"""REST endpoints for documents.

Reachable by the root admin Basic credential **or** an API key scoped to the
domain (``documents_write`` + ``api_key_domains``). See ``deps.py`` for why, and
for why every refusal is a 404.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.document import service
from app.modules.document.deps import (
    DocumentsPrincipal,
    authorize_document,
    authorize_domain,
    require_documents_principal,
)
from app.modules.document.schemas import DocumentRead

# The router-level dependency is **authentication** and nothing else: it
# guarantees no route here can be reached anonymously, even one added later that
# forgets to take `principal`. Authorization is per-endpoint below, because it
# needs the principal's value and the id the request is about.
#
# Both layers resolve the same dependency, which FastAPI caches per request, so
# this costs one lookup, not two. Keeping the router-level guard is worth that:
# the alternative — authorization-only, per endpoint — is exactly how the chat
# surface ended up with three endpoints that authenticated and never authorized.
router = APIRouter(tags=["documents"], dependencies=[Depends(require_documents_principal)])


@router.post(
    "/api/domains/{domain_id}/documents",
    response_model=DocumentRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    domain_id: uuid.UUID,
    file: UploadFile,
    session: AsyncSession = Depends(get_session),
    principal: DocumentsPrincipal = Depends(require_documents_principal),
) -> DocumentRead:
    authorize_domain(principal, domain_id)
    content = await file.read()
    try:
        document = await service.create_document(
            session, domain_id, file.filename or "upload", content
        )
    except service.DomainNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found") from exc
    except service.UnsupportedFileTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc
    return DocumentRead.model_validate(document)


@router.get("/api/domains/{domain_id}/documents", response_model=list[DocumentRead])
async def list_documents(
    domain_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    principal: DocumentsPrincipal = Depends(require_documents_principal),
) -> list[DocumentRead]:
    authorize_domain(principal, domain_id)
    documents = await service.list_documents(session, domain_id)
    return [DocumentRead.model_validate(d) for d in documents]


@router.get("/api/documents/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    principal: DocumentsPrincipal = Depends(require_documents_principal),
) -> DocumentRead:
    # `authorize_document` loads the row (it has to, to know the domain) and
    # hands it back, so there is no second fetch here.
    document = await authorize_document(session, principal, document_id)
    return DocumentRead.model_validate(document)


@router.delete("/api/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    principal: DocumentsPrincipal = Depends(require_documents_principal),
) -> None:
    await authorize_document(session, principal, document_id)
    try:
        await service.delete_document(session, document_id)
    except service.DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found") from exc
