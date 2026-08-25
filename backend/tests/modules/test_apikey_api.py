from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from app.modules.apikey.models import ApiKey

pytestmark = pytest.mark.usefixtures("db_session")


async def test_create_requires_auth(client):
    resp = await client.post("/api/api-keys", json={"name": "Website widget"})
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Basic"


async def test_list_requires_auth(client):
    resp = await client.get("/api/api-keys")
    assert resp.status_code == 401


async def test_create_returns_plaintext_key_once(client, admin_auth_header, session_maker):
    resp = await client.post(
        "/api/api-keys",
        json={"name": "Website widget"},
        headers=admin_auth_header,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["name"] == "Website widget"
    assert "id" in body
    assert body["key"].startswith("cba_")
    # cba_ + 32 hex chars
    assert len(body["key"]) == len("cba_") + 32

    # DB stores only the hash, never the plaintext key.
    async with session_maker() as session:
        result = await session.execute(select(ApiKey))
        rows = result.scalars().all()
    assert len(rows) == 1
    stored = rows[0]
    assert stored.key_hash == hashlib.sha256(body["key"].encode()).hexdigest()
    assert stored.key_prefix == body["key"][:8]
    # never store the raw key itself anywhere on the row
    for value in (stored.key_hash, stored.key_prefix):
        assert value != body["key"]


async def test_create_with_custom_rate_limit(client, admin_auth_header):
    resp = await client.post(
        "/api/api-keys",
        json={"name": "High-volume app", "rate_limit_per_minute": 500},
        headers=admin_auth_header,
    )
    assert resp.status_code == 201, resp.text

    list_resp = await client.get("/api/api-keys", headers=admin_auth_header)
    assert list_resp.status_code == 200
    items = list_resp.json()
    assert len(items) == 1
    assert items[0]["rate_limit_per_minute"] == 500
    assert "key" not in items[0]
    assert "key_hash" not in items[0]


async def test_list_does_not_leak_raw_key(client, admin_auth_header):
    create_resp = await client.post(
        "/api/api-keys", json={"name": "App A"}, headers=admin_auth_header
    )
    raw_key = create_resp.json()["key"]

    list_resp = await client.get("/api/api-keys", headers=admin_auth_header)
    assert list_resp.status_code == 200
    assert raw_key not in list_resp.text
    item = list_resp.json()[0]
    assert item["key_prefix"] == raw_key[:8]
    assert item["revoked_at"] is None


async def test_revoke_sets_revoked_at(client, admin_auth_header):
    create_resp = await client.post(
        "/api/api-keys", json={"name": "App to revoke"}, headers=admin_auth_header
    )
    api_key_id = create_resp.json()["id"]

    revoke_resp = await client.post(
        f"/api/api-keys/{api_key_id}/revoke", headers=admin_auth_header
    )
    assert revoke_resp.status_code == 200, revoke_resp.text
    assert revoke_resp.json()["revoked_at"] is not None

    list_resp = await client.get("/api/api-keys", headers=admin_auth_header)
    item = next(i for i in list_resp.json() if i["id"] == api_key_id)
    assert item["revoked_at"] is not None


async def test_revoke_unknown_id_returns_404(client, admin_auth_header):
    resp = await client.post(
        "/api/api-keys/00000000-0000-0000-0000-000000000000/revoke",
        headers=admin_auth_header,
    )
    assert resp.status_code == 404


async def test_revoke_requires_auth(client, admin_auth_header):
    create_resp = await client.post(
        "/api/api-keys", json={"name": "App"}, headers=admin_auth_header
    )
    api_key_id = create_resp.json()["id"]

    resp = await client.post(f"/api/api-keys/{api_key_id}/revoke")
    assert resp.status_code == 401


# ---- Agent scope (B9(c): a key must not be able to call every agent) ----
#
# The hole this closes: `require_api_key` only checked that a key was active,
# then the router loaded whatever `agent_id` the caller named. Any valid key
# could therefore talk to every agent — and through it, read every domain that
# agent is assigned to. A key issued to a public website widget could ask the
# HR agent about salaries.


async def _create_domain(client, admin_auth_header, name="Support"):
    resp = await client.post("/api/domains", json={"name": name}, headers=admin_auth_header)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _create_agent(client, admin_auth_header, domain_id, *, name="Test Agent"):
    resp = await client.post(
        "/api/agents",
        json={
            "name": name,
            "provider": "ollama",
            "model_name": "qwen2.5",
            "domain_ids": [domain_id],
        },
        headers=admin_auth_header,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def test_create_without_scope_grants_no_agent(client, admin_auth_header):
    """Fail closed. A key created without an explicit scope may use nothing —
    the old behaviour (usable against every agent) was the vulnerability."""
    resp = await client.post(
        "/api/api-keys", json={"name": "Unscoped app"}, headers=admin_auth_header
    )
    assert resp.status_code == 201, resp.text

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = listed.json()[0]
    assert row["agent_ids"] == []
    assert row["all_agents"] is False


async def test_create_with_agent_ids_scopes_the_key(client, admin_auth_header):
    domain = await _create_domain(client, admin_auth_header)
    agent = await _create_agent(client, admin_auth_header, domain["id"])

    resp = await client.post(
        "/api/api-keys",
        json={"name": "Widget", "agent_ids": [agent["id"]]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 201, resp.text

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(r for r in listed.json() if r["name"] == "Widget")
    assert row["agent_ids"] == [agent["id"]]
    assert row["all_agents"] is False


async def test_create_with_all_agents_is_explicit(client, admin_auth_header):
    """The old power is still available, but it has to be asked for by name so
    it shows up in an audit instead of being the default."""
    resp = await client.post(
        "/api/api-keys",
        json={"name": "Internal tool", "all_agents": True},
        headers=admin_auth_header,
    )
    assert resp.status_code == 201, resp.text

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(r for r in listed.json() if r["name"] == "Internal tool")
    assert row["all_agents"] is True


async def test_create_rejects_unknown_agent_id(client, admin_auth_header):
    resp = await client.post(
        "/api/api-keys",
        json={"name": "Bad scope", "agent_ids": ["00000000-0000-0000-0000-000000000000"]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 404, resp.text

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    assert listed.json() == []


async def test_set_agents_replaces_the_scope(client, admin_auth_header):
    domain = await _create_domain(client, admin_auth_header)
    first = await _create_agent(client, admin_auth_header, domain["id"], name="First")
    second = await _create_agent(client, admin_auth_header, domain["id"], name="Second")

    created = await client.post(
        "/api/api-keys",
        json={"name": "Widget", "agent_ids": [first["id"]]},
        headers=admin_auth_header,
    )
    key_id = created.json()["id"]

    resp = await client.put(
        f"/api/api-keys/{key_id}/agents",
        json={"agent_ids": [second["id"]]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["agent_ids"] == [second["id"]]


async def test_set_agents_requires_auth(client, admin_auth_header):
    resp = await client.put(
        "/api/api-keys/00000000-0000-0000-0000-000000000000/agents",
        json={"agent_ids": []},
    )
    assert resp.status_code == 401


async def test_set_agents_unknown_key_returns_404(client, admin_auth_header):
    resp = await client.put(
        "/api/api-keys/00000000-0000-0000-0000-000000000000/agents",
        json={"agent_ids": []},
        headers=admin_auth_header,
    )
    assert resp.status_code == 404
