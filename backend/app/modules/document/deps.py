"""Authentication and authorization for the documents surface.

This is the **one** place the documents endpoints get their caller from, and the
one place a caller's reach is checked. It exists because those endpoints used to
be admin-only: ``dependencies=[Depends(require_admin)]`` on the router, HTTP
Basic with ``ADMIN_USERNAME``/``ADMIN_PASSWORD``. That credential is root on
this platform — the same header authorizes ``POST``/``DELETE /api/domains``,
``PUT /api/domains/{id}/agents``, ``GET /api/analytics`` and the API-key
registry itself — so an integration whose whole job is keeping one knowledge
base in sync had to hold the ability to delete every corpus here.

Two principals, one surface
---------------------------
``require_documents_principal`` accepts either. It is **not** a fallback chain
in the "try until something works" sense: a request that presents an
``X-API-Key`` is judged as that key and never silently re-tried as admin, so a
revoked key gets 401 rather than quietly falling through to a Basic prompt.

Authorization then differs by principal, and the asymmetry is deliberate:

* **admin** — unchanged, and checked nowhere below. Adding a domain lookup for
  admin's sake would change existing behaviour: ``list_documents`` has never
  verified that the domain exists (it answers ``200 []``), and turning that into
  a 404 would break the admin UI for a scope check admin does not need.
* **api key** — must satisfy ``key_may_write_documents`` for the domain the
  request touches.

Everything answers 404
----------------------
Out-of-scope, unknown, and malformed all get the same 404 with the same body. A
403 for "exists but not yours" would turn these endpoints into a directory: a
key could enumerate which domain and document ids exist by watching the status
code change. The by-id endpoints are where this actually matters, because they
have to load the row before they can know its domain — see
``authorize_document``.

Why the FastAPI security classes
--------------------------------
``APIKeyHeader``/``HTTPBasic`` with ``auto_error=False`` rather than reading
headers by hand (as ``apikey/deps.py`` does): both schemes then appear in the
generated OpenAPI. That document is not decoration here — the wg-workspace
client was written against it, and its ``security: [{HTTPBasic: []}]`` on these
paths is exactly what sent that integration down the admin-credential route.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader, HTTPBasic, HTTPBasicCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.modules.apikey import service as apikey_service
from app.modules.apikey.models import ApiKey
from app.modules.document import service as document_service
from app.modules.document.models import Document

_basic = HTTPBasic(auto_error=False)
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class AdminPrincipal:
    """The root Basic credential. Carries the username only so a handler can log
    who acted; it grants everything, so there is nothing else to carry."""

    username: str


DocumentsPrincipal = AdminPrincipal | ApiKey


async def require_documents_principal(
    api_key_value: str | None = Depends(_api_key_header),
    credentials: HTTPBasicCredentials | None = Depends(_basic),
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_session),
) -> DocumentsPrincipal:
    """Resolve the caller, or 401.

    ``X-API-Key`` is checked first and is **terminal**: presenting a key means
    being judged as that key. Falling through to Basic on a bad key would make a
    revoked key indistinguishable from no credential at all, and would let a
    caller holding both quietly keep working after its key was revoked — the
    revocation would appear to have taken effect and would not have.
    """
    if api_key_value:
        api_key = await apikey_service.get_active_key_by_raw(session, api_key_value)
        if api_key is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or revoked API key"
            )
        return api_key

    if credentials is not None:
        # `compare_digest` on both halves, and both are evaluated before the
        # `and` — same as `core.security.require_admin`, whose behaviour this
        # must not diverge from.
        valid_username = secrets.compare_digest(credentials.username, settings.ADMIN_USERNAME)
        valid_password = secrets.compare_digest(credentials.password, settings.ADMIN_PASSWORD)
        if valid_username and valid_password:
            return AdminPrincipal(username=credentials.username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing credentials",
        headers={"WWW-Authenticate": "Basic"},
    )


def authorize_domain(principal: DocumentsPrincipal, domain_id: uuid.UUID) -> None:
    """May this caller manage documents in ``domain_id``?

    Takes no session and does no lookup on purpose. The domain's *existence* is
    the endpoint's business — ``create_document`` raises for a missing domain,
    ``list_documents`` returns an empty list — and pulling that decision in here
    would change admin behaviour to serve a check admin is exempt from.
    """
    if isinstance(principal, AdminPrincipal):
        return
    if not apikey_service.key_may_write_documents(principal, domain_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Domain not found")


async def authorize_document(
    session: AsyncSession, principal: DocumentsPrincipal, document_id: uuid.UUID
) -> Document:
    """Load a document and check the caller may reach it.

    Order matters and is the reason this returns the row: the caller's scope is
    defined per domain, and a document's domain is only knowable after loading
    it. So the row is fetched first and *then* judged — which is precisely why
    both failures have to be the same 404. Returning the loaded row lets the
    handler reuse it instead of fetching twice.
    """
    try:
        document = await document_service.get_document(session, document_id)
    except document_service.DocumentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        ) from exc

    if isinstance(principal, AdminPrincipal):
        return document

    if not apikey_service.key_may_write_documents(principal, document.domain_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document
