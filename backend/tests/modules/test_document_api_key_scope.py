"""The documents surface accepts a **scoped API key**, not only the root admin.

Why this exists
---------------
Every endpoint under ``document/router.py`` used to sit behind
``dependencies=[Depends(require_admin)]`` — HTTP Basic with
``ADMIN_USERNAME``/``ADMIN_PASSWORD``. That credential is root on this platform:
the same header authorizes ``DELETE /api/domains/{id}``, ``POST /api/domains``,
``PUT /api/domains/{id}/agents`` and ``GET /api/analytics``. So an integration
that only needs to keep one knowledge base in sync had to hold a credential that
can wipe every corpus on the deployment.

The scope is deliberately **two** independent conditions, both required:

* ``api_keys.documents_write`` — the capability, and
* ``api_key_domains`` — which knowledge bases it applies to.

Neither implies the other, and a key with neither reaches nothing. The obvious
cheaper design — derive document access from the agents a key may already chat
with — was rejected on purpose: it would silently turn "may talk to the HR agent"
into "may delete the HR corpus", which is the same privilege path this platform
already had to close once for chat.

Failures answer **404, never 403**. A distinct 403 for "exists but not yours"
would turn these endpoints into a directory of domain and document ids.
"""

from __future__ import annotations

import uuid

import pytest


@pytest.fixture(autouse=True)
def stub_enqueue(monkeypatch):
    """Ingestion is async; the job itself is not what these tests are about."""
    calls: list[str] = []

    async def _fake_enqueue(document_id) -> None:
        calls.append(str(document_id))

    monkeypatch.setattr("app.modules.document.service.enqueue_ingest_job", _fake_enqueue)
    return calls


async def _create_domain(client, admin_auth_header, name="Scoped Domain"):
    resp = await client.post("/api/domains", json={"name": name}, headers=admin_auth_header)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_key(client, admin_auth_header, **body):
    resp = await client.post(
        "/api/api-keys", json={"name": "Workspace Sync", **body}, headers=admin_auth_header
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _scoped_key_header(client, admin_auth_header, domain_id):
    """A key shaped exactly like the one wg-workspace needs: may write documents
    in one domain, and nothing else."""
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )
    return {"X-API-Key": created["key"]}


async def _upload(client, domain_id, headers, filename="notes.txt"):
    return await client.post(
        f"/api/domains/{domain_id}/documents",
        files={"file": (filename, b"hello world", "text/plain")},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# The rule itself, without HTTP in the way.
# ---------------------------------------------------------------------------


class _FakeDomain:
    def __init__(self, domain_id: uuid.UUID) -> None:
        self.id = domain_id


class _FakeKey:
    def __init__(self, documents_write: bool, domain_ids: list[uuid.UUID]) -> None:
        self.documents_write = documents_write
        self.domains = [_FakeDomain(d) for d in domain_ids]


def test_capability_without_domain_reaches_nothing():
    from app.modules.apikey import service

    key = _FakeKey(documents_write=True, domain_ids=[])
    assert service.key_may_write_documents(key, uuid.uuid4()) is False


def test_domain_without_capability_reaches_nothing():
    """The half that a "just add the domains" shortcut would get wrong: being
    listed against a domain is not the same as being allowed to write there."""
    from app.modules.apikey import service

    domain_id = uuid.uuid4()
    key = _FakeKey(documents_write=False, domain_ids=[domain_id])
    assert service.key_may_write_documents(key, domain_id) is False


def test_capability_plus_domain_is_allowed():
    from app.modules.apikey import service

    domain_id = uuid.uuid4()
    key = _FakeKey(documents_write=True, domain_ids=[domain_id])
    assert service.key_may_write_documents(key, domain_id) is True


def test_capability_does_not_leak_to_other_domains():
    from app.modules.apikey import service

    mine, theirs = uuid.uuid4(), uuid.uuid4()
    key = _FakeKey(documents_write=True, domain_ids=[mine])
    assert service.key_may_write_documents(key, theirs) is False


def test_key_with_no_scope_at_all_reaches_nothing():
    """Closed by default. The open default is what made the chat surface
    exploitable, so a key created without asking for anything gets nothing."""
    from app.modules.apikey import service

    key = _FakeKey(documents_write=False, domain_ids=[])
    assert service.key_may_write_documents(key, uuid.uuid4()) is False


# ---------------------------------------------------------------------------
# A scoped key can do the four things wg-workspace actually calls.
# ---------------------------------------------------------------------------


async def test_scoped_key_can_upload(client, admin_auth_header, stub_enqueue):
    domain_id = await _create_domain(client, admin_auth_header)
    headers = await _scoped_key_header(client, admin_auth_header, domain_id)

    resp = await _upload(client, domain_id, headers)

    assert resp.status_code == 202, resp.text
    assert resp.json()["domain_id"] == domain_id
    assert len(stub_enqueue) == 1


async def test_scoped_key_can_list(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    headers = await _scoped_key_header(client, admin_auth_header, domain_id)
    await _upload(client, domain_id, headers)

    resp = await client.get(f"/api/domains/{domain_id}/documents", headers=headers)

    assert resp.status_code == 200, resp.text
    assert [d["filename"] for d in resp.json()] == ["notes.txt"]


async def test_scoped_key_can_read_status(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    headers = await _scoped_key_header(client, admin_auth_header, domain_id)
    document_id = (await _upload(client, domain_id, headers)).json()["id"]

    resp = await client.get(f"/api/documents/{document_id}", headers=headers)

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending"


async def test_scoped_key_can_delete(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    headers = await _scoped_key_header(client, admin_auth_header, domain_id)
    document_id = (await _upload(client, domain_id, headers)).json()["id"]

    resp = await client.delete(f"/api/documents/{document_id}", headers=headers)

    assert resp.status_code == 204, resp.text
    assert (await client.get(f"/api/documents/{document_id}", headers=headers)).status_code == 404


# ---------------------------------------------------------------------------
# ...and nothing else.
# ---------------------------------------------------------------------------


async def test_key_without_documents_write_is_refused(client, admin_auth_header):
    """A chat key — the shape every existing key has — must not gain document
    access just because this endpoint now speaks ``X-API-Key``."""
    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(client, admin_auth_header, domain_ids=[domain_id])
    headers = {"X-API-Key": created["key"]}

    assert (await _upload(client, domain_id, headers)).status_code == 404
    assert (
        await client.get(f"/api/domains/{domain_id}/documents", headers=headers)
    ).status_code == 404


async def test_key_scoped_to_another_domain_is_refused(client, admin_auth_header):
    mine = await _create_domain(client, admin_auth_header, name="Mine")
    theirs = await _create_domain(client, admin_auth_header, name="Theirs")
    headers = await _scoped_key_header(client, admin_auth_header, mine)

    assert (await _upload(client, theirs, headers)).status_code == 404
    assert (await client.get(f"/api/domains/{theirs}/documents", headers=headers)).status_code == 404


async def test_document_of_another_domain_answers_404_not_403(client, admin_auth_header):
    """The by-id endpoints have to load the row before they can know its domain,
    so this is the case where a careless implementation leaks existence: it must
    answer the same 404 as a document that does not exist at all."""
    mine = await _create_domain(client, admin_auth_header, name="Mine")
    theirs = await _create_domain(client, admin_auth_header, name="Theirs")
    mine_headers = await _scoped_key_header(client, admin_auth_header, mine)

    # Upload into `theirs` as admin — the scoped key must not be able to.
    foreign = await _upload(client, theirs, admin_auth_header, filename="theirs.txt")
    assert foreign.status_code == 202, foreign.text
    foreign_id = foreign.json()["id"]

    real = await client.get(f"/api/documents/{foreign_id}", headers=mine_headers)
    missing = await client.get(f"/api/documents/{uuid.uuid4()}", headers=mine_headers)

    assert real.status_code == 404
    assert missing.status_code == 404
    # Indistinguishable: same status AND same body, or the difference is the leak.
    assert real.json() == missing.json()

    assert (
        await client.delete(f"/api/documents/{foreign_id}", headers=mine_headers)
    ).status_code == 404


async def test_revoked_key_is_refused(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )
    headers = {"X-API-Key": created["key"]}
    assert (await _upload(client, domain_id, headers)).status_code == 202

    revoke = await client.post(f"/api/api-keys/{created['id']}/revoke", headers=admin_auth_header)
    assert revoke.status_code == 200, revoke.text

    assert (await _upload(client, domain_id, headers)).status_code == 401


async def test_unknown_key_is_refused(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    resp = await _upload(client, domain_id, {"X-API-Key": "cba_deadbeef"})
    assert resp.status_code == 401


async def test_presenting_a_key_is_terminal_even_alongside_admin_basic(client, admin_auth_header):
    """A bad key must NOT fall through to Basic.

    This is the realistic migration shape: an integration switches to
    ``X-API-Key`` while its ``ADMIN_USERNAME``/``ADMIN_PASSWORD`` config is still
    in place, so both headers go out on every request. If the key path fell
    through on failure, revoking that key would look like it worked and would
    not have — the caller keeps its full root access, and the audit trail says
    the key was revoked.

    So a request carrying a key is judged as that key, full stop.
    """
    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )
    both = {**admin_auth_header, "X-API-Key": created["key"]}

    # Valid key + admin Basic: fine, and it is the key that is being used.
    assert (await _upload(client, domain_id, both)).status_code == 202

    revoke = await client.post(f"/api/api-keys/{created['id']}/revoke", headers=admin_auth_header)
    assert revoke.status_code == 200, revoke.text

    refused = await _upload(client, domain_id, both)
    assert refused.status_code == 401, refused.text

    # An unknown key behaves the same — not just a revoked one.
    unknown = await _upload(client, domain_id, {**admin_auth_header, "X-API-Key": "cba_nope"})
    assert unknown.status_code == 401

    # ...and dropping the key header leaves plain admin working, so the test is
    # about precedence and not about admin having been broken.
    assert (await _upload(client, domain_id, admin_auth_header)).status_code == 202


async def test_out_of_scope_key_is_not_rescued_by_admin_basic(client, admin_auth_header):
    """Same precedence rule, one step further in: the key authenticates *and*
    fails authorization. Admin Basic sitting in the same request must not
    upgrade it — otherwise the scope is decorative for any caller that also
    holds the root credential."""
    mine = await _create_domain(client, admin_auth_header, name="Mine")
    theirs = await _create_domain(client, admin_auth_header, name="Theirs")
    created = await _create_key(client, admin_auth_header, documents_write=True, domain_ids=[mine])
    both = {**admin_auth_header, "X-API-Key": created["key"]}

    assert (await _upload(client, theirs, both)).status_code == 404


async def test_scoped_key_cannot_reach_the_admin_surface(client, admin_auth_header):
    """The whole point. A document-scoped key is not a smaller admin — it must
    not touch domains, agents, analytics, or the key registry itself."""
    domain_id = await _create_domain(client, admin_auth_header)
    headers = await _scoped_key_header(client, admin_auth_header, domain_id)

    for method, path in (
        ("get", "/api/domains"),
        ("delete", f"/api/domains/{domain_id}"),
        ("get", "/api/agents"),
        ("get", "/api/api-keys"),
        ("get", "/api/analytics/summary"),
    ):
        resp = await getattr(client, method)(path, headers=headers)
        # 401, not 404: a 404 would mean the path does not exist, which proves
        # nothing about authorization.
        assert resp.status_code == 401, f"{method.upper()} {path} -> {resp.status_code}"


# ---------------------------------------------------------------------------
# The admin path must behave exactly as before.
# ---------------------------------------------------------------------------


async def test_admin_basic_auth_still_works_on_all_four(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)

    upload = await _upload(client, domain_id, admin_auth_header)
    assert upload.status_code == 202, upload.text
    document_id = upload.json()["id"]

    assert (await client.get(f"/api/domains/{domain_id}/documents", headers=admin_auth_header)).status_code == 200
    assert (await client.get(f"/api/documents/{document_id}", headers=admin_auth_header)).status_code == 200
    assert (await client.delete(f"/api/documents/{document_id}", headers=admin_auth_header)).status_code == 204


async def test_admin_listing_an_unknown_domain_still_answers_empty(client, admin_auth_header):
    """Pinning pre-existing behaviour, not asking for it: ``list_documents``
    never checked that the domain exists. Adding a domain lookup for the sake of
    the scope check would quietly turn this 200 into a 404 for the admin UI."""
    resp = await client.get(f"/api/domains/{uuid.uuid4()}/documents", headers=admin_auth_header)

    assert resp.status_code == 200
    assert resp.json() == []


async def test_no_credentials_at_all_is_401_on_every_documents_route(client, admin_auth_header):
    """Anti-regression for the shape of this change.

    Authentication used to be one router-level dependency; splitting the check
    per-endpoint is how a future route gets added with no check at all — which is
    exactly how the chat surface ended up with three unauthorized call sites.
    This walks the **generated OpenAPI** instead of a hand-written list, so a
    new documents endpoint is covered the moment it is registered. Reading the
    spec rather than ``app.routes`` is also version-proof: this FastAPI wraps
    included routers in ``_IncludedRouter`` objects, so ``app.routes`` is not a
    flat list of endpoints and a naive walk finds nothing — silently passing.
    Hence the ``checked == 4`` guard at the end.
    """
    from app.main import app

    domain_id = await _create_domain(client, admin_auth_header)
    document = (await _upload(client, domain_id, admin_auth_header)).json()

    checked = 0
    for path, operations in app.openapi()["paths"].items():
        for method, operation in operations.items():
            if "documents" not in (operation.get("tags") or []):
                continue
            url = path.replace("{domain_id}", domain_id).replace(
                "{document_id}", document["id"]
            )
            kwargs = {}
            if method.lower() == "post":
                kwargs["files"] = {"file": ("a.txt", b"x", "text/plain")}
            resp = await getattr(client, method.lower())(url, **kwargs)
            assert resp.status_code == 401, f"{method.upper()} {url} -> {resp.status_code}"

            # The spec must advertise BOTH ways in. The wg-workspace client was
            # written from this document, and its Basic-only `security` block is
            # what sent that integration to the root credential to begin with.
            schemes = {name for entry in (operation.get("security") or []) for name in entry}
            assert schemes == {"APIKeyHeader", "HTTPBasic"}, f"{method.upper()} {url}: {schemes}"
            checked += 1

    assert checked == 4, f"expected the four documents routes, walked {checked}"


# ---------------------------------------------------------------------------
# Managing the scope through the admin API.
# ---------------------------------------------------------------------------


async def test_created_key_defaults_to_no_document_access(client, admin_auth_header):
    created = await _create_key(client, admin_auth_header)

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    assert listed.status_code == 200, listed.text
    row = next(k for k in listed.json() if k["id"] == created["id"])

    assert row["documents_write"] is False
    assert row["domain_ids"] == []


async def test_scope_is_echoed_back_on_read(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(k for k in listed.json() if k["id"] == created["id"])

    assert row["documents_write"] is True
    assert row["domain_ids"] == [domain_id]


async def test_put_domains_replaces_the_scope(client, admin_auth_header):
    first = await _create_domain(client, admin_auth_header, name="First")
    second = await _create_domain(client, admin_auth_header, name="Second")
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[first]
    )
    headers = {"X-API-Key": created["key"]}

    resp = await client.put(
        f"/api/api-keys/{created['id']}/domains",
        json={"domain_ids": [second]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["domain_ids"] == [second]

    # Replaced, not appended — the old domain is out of reach immediately.
    assert (await _upload(client, first, headers)).status_code == 404
    assert (await _upload(client, second, headers)).status_code == 202


async def test_unknown_domain_in_scope_is_rejected_not_silently_dropped(client, admin_auth_header):
    """A scope that is quietly smaller than what was asked for is worse than an
    error: the caller believes a key has access it does not have.

    422, not 404, to match the endpoint this one mirrors: ``PUT
    /api/domains/{id}/agents`` answers 422 through ``AgentValidationError`` when
    the body names an id that does not exist. 404 belongs to the thing addressed
    in the URL; an unknown id *inside the body* is an unprocessable request.
    """
    resp = await client.post(
        "/api/api-keys",
        json={"name": "Typo", "documents_write": True, "domain_ids": [str(uuid.uuid4())]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 422, resp.text

    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )
    bad = await client.put(
        f"/api/api-keys/{created['id']}/domains",
        json={"domain_ids": [str(uuid.uuid4())]},
        headers=admin_auth_header,
    )
    assert bad.status_code == 422, bad.text

    # ...and the failed write left the existing scope alone.
    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(k for k in listed.json() if k["id"] == created["id"])
    assert row["domain_ids"] == [domain_id]


async def test_put_domains_on_unknown_key_is_404(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    resp = await client.put(
        f"/api/api-keys/{uuid.uuid4()}/domains",
        json={"domain_ids": [domain_id]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 404


async def test_managing_scope_requires_admin(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    created = await _create_key(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )

    # Not even with its own key: a key must not be able to widen itself.
    resp = await client.put(
        f"/api/api-keys/{created['id']}/domains",
        json={"domain_ids": [domain_id]},
        headers={"X-API-Key": created["key"]},
    )
    assert resp.status_code == 401
