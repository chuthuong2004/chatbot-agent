"""An API key reaches only the agents it was issued for.

Why this exists
---------------
``require_api_key`` checked one thing: that the key was active. All three public
endpoints then called ``resolve_agent_or_404(session, agent_id)`` — a *lookup*,
not an authorization — on whatever ``agent_id`` the caller named. So every valid
key could talk to every agent, and through
``GET /api/conversations/{agent_id}/{session_id}/messages`` read that agent's
stored history too: a key issued to a public website widget could ask the HR
agent about salaries and then read back what anyone else had asked it.

The 2026-08-09 log entry flagged exactly this ("`ApiKey` has no agent/domain
scoping") and left it open.

Shape of the fix
----------------
``api_key_agents`` M2M plus an explicit ``api_keys.all_agents`` wildcard, and one
enforcement point — ``apikey/deps.py::authorize_agent`` — that every public
endpoint goes through. The key is a **required argument** there, and the function
was renamed from ``resolve_agent_or_404``: the old name read like a lookup, and
that is precisely how three call sites ended up doing no check at all.

``all_agents`` is False by default, so a key created without a scope reaches
nothing. The wildcard exists because an internal ops tool genuinely wants that
reach — but it now has to be asked for by name, where it can be audited and
revoked, instead of being implied by the absence of a check.

This scope is **independent of** the document scope (``documents_write`` +
``api_key_domains``). Neither implies the other: a key that may sync a corpus has
no business chatting, and a chat key has no business deleting documents. There is
a test for both directions at the bottom.
"""

from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.usefixtures("db_session")


class FakePubSub:
    """Just enough for the SSE endpoint's subscribe-before-enqueue dance. The
    stream's *content* is `test_chat_stream_api.py`'s business; here the only
    question is whether the request got past authorization at all."""

    async def subscribe(self, *channels: str) -> None:
        return None

    async def unsubscribe(self, *channels: str) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def listen(self):
        return
        yield  # pragma: no cover - makes this an async generator


class FakeRedis:
    """Enough of the arq/redis pool for ``check_rate_limit`` (INCR/EXPIRE/TTL)
    plus the pubsub handle `/api/chat/stream` opens."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self._counts[key] = self._counts.get(key, 0) + 1
        return self._counts[key]

    async def expire(self, key: str, seconds: int) -> None:
        return None

    async def ttl(self, key: str) -> int:
        return 60

    def pubsub(self) -> FakePubSub:
        return FakePubSub()


@pytest.fixture(autouse=True)
def stubs(monkeypatch):
    """Patch the queue and the pool. `enqueued` is load-bearing for the refusal
    tests: "answers 404" is only half the contract — a refused request must also
    leave nothing on the queue for a worker to pick up."""
    enqueued: list[dict] = []

    async def _fake_enqueue(**kwargs) -> str:
        enqueued.append(kwargs)
        return "job-123"

    fake_redis = FakeRedis()

    async def _fake_get_arq_pool():
        return fake_redis

    # BOTH job modules. The webhook and the SSE endpoint enqueue through
    # different functions in different modules, so patching only the webhook one
    # makes `assert enqueued == []` vacuously true for every stream test — it
    # could never have recorded a stream enqueue in the first place.
    monkeypatch.setattr("app.modules.webhook.jobs.enqueue_chat_job", _fake_enqueue)
    monkeypatch.setattr("app.modules.webhook.jobs.get_arq_pool", _fake_get_arq_pool)
    monkeypatch.setattr("app.modules.chat.jobs.enqueue_chat_stream_job", _fake_enqueue)
    monkeypatch.setattr("app.modules.chat.jobs.get_arq_pool", _fake_get_arq_pool)
    return enqueued


async def _create_domain(client, admin_auth_header, name="Support"):
    resp = await client.post("/api/domains", json={"name": name}, headers=admin_auth_header)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_agent(client, admin_auth_header, domain_id, *, name="Agent"):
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
    return resp.json()["id"]


async def _create_key(client, admin_auth_header, **body):
    resp = await client.post(
        "/api/api-keys", json={"name": "Widget", **body}, headers=admin_auth_header
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _key_header(client, admin_auth_header, **body):
    return {"X-API-Key": (await _create_key(client, admin_auth_header, **body))["key"]}


async def _ask(client, headers, agent_id, text="hi"):
    return await client.post(
        "/api/webhooks/generic",
        json={"agent_id": agent_id, "session_id": "s-1", "message": text},
        headers=headers,
    )


async def _stream(client, headers, agent_id):
    return await client.post(
        "/api/chat/stream",
        json={"agent_id": agent_id, "session_id": "s-1", "message": "hi"},
        headers=headers,
    )


async def _history(client, headers, agent_id):
    return await client.get(f"/api/conversations/{agent_id}/s-1/messages", headers=headers)


# ---------------------------------------------------------------------------
# The rule, without HTTP in the way.
# ---------------------------------------------------------------------------


class _FakeAgent:
    def __init__(self, agent_id: uuid.UUID) -> None:
        self.id = agent_id


class _FakeKey:
    def __init__(self, all_agents: bool, agent_ids: list[uuid.UUID]) -> None:
        self.all_agents = all_agents
        self.agents = [_FakeAgent(a) for a in agent_ids]


def test_wildcard_reaches_any_agent():
    from app.modules.apikey import service

    key = _FakeKey(all_agents=True, agent_ids=[])
    assert service.key_may_use_agent(key, uuid.uuid4()) is True


def test_listed_agent_is_allowed():
    from app.modules.apikey import service

    agent_id = uuid.uuid4()
    key = _FakeKey(all_agents=False, agent_ids=[agent_id])
    assert service.key_may_use_agent(key, agent_id) is True


def test_unlisted_agent_is_refused():
    from app.modules.apikey import service

    mine, theirs = uuid.uuid4(), uuid.uuid4()
    key = _FakeKey(all_agents=False, agent_ids=[mine])
    assert service.key_may_use_agent(key, theirs) is False


def test_key_with_no_scope_reaches_nothing():
    """Closed by default. The open default *was* the vulnerability, so a key
    created without asking for anything must reach zero agents — not all of
    them, which is what "no scope recorded" used to mean."""
    from app.modules.apikey import service

    key = _FakeKey(all_agents=False, agent_ids=[])
    assert service.key_may_use_agent(key, uuid.uuid4()) is False


# ---------------------------------------------------------------------------
# Webhook
# ---------------------------------------------------------------------------


async def test_scoped_key_can_ask_its_own_agent(client, admin_auth_header, stubs):
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    headers = await _key_header(client, admin_auth_header, agent_ids=[agent_id])

    resp = await _ask(client, headers, agent_id)

    assert resp.status_code == 202, resp.text
    assert len(stubs) == 1
    assert stubs[0]["agent_id"] == agent_id


async def test_out_of_scope_agent_is_404_and_enqueues_nothing(client, admin_auth_header, stubs):
    """The actual vulnerability: a widget key reaching the HR agent.

    Asserting the empty queue matters as much as the status. A 404 that still
    enqueued would mean the worker answers the question anyway and writes it to
    the agent's history — the refusal would be cosmetic.
    """
    domain_id = await _create_domain(client, admin_auth_header)
    mine = await _create_agent(client, admin_auth_header, domain_id, name="Widget Agent")
    theirs = await _create_agent(client, admin_auth_header, domain_id, name="HR Agent")
    headers = await _key_header(client, admin_auth_header, agent_ids=[mine])

    resp = await _ask(client, headers, theirs, text="what is the salary band?")

    assert resp.status_code == 404
    assert stubs == []


async def test_unscoped_key_reaches_no_agent(client, admin_auth_header, stubs):
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    headers = await _key_header(client, admin_auth_header)

    assert (await _ask(client, headers, agent_id)).status_code == 404
    assert stubs == []


async def test_wildcard_key_reaches_any_agent_over_http(client, admin_auth_header, stubs):
    """Positive control for the wildcard. Without this, "refuse everything"
    would satisfy every other test here — and that is the shape that breaks
    every existing integration."""
    domain_id = await _create_domain(client, admin_auth_header)
    first = await _create_agent(client, admin_auth_header, domain_id, name="First")
    second = await _create_agent(client, admin_auth_header, domain_id, name="Second")
    headers = await _key_header(client, admin_auth_header, all_agents=True)

    assert (await _ask(client, headers, first)).status_code == 202
    assert (await _ask(client, headers, second)).status_code == 202
    assert len(stubs) == 2


# ---------------------------------------------------------------------------
# SSE chat — same rule, second door
# ---------------------------------------------------------------------------


async def test_chat_stream_refuses_out_of_scope_agent(client, admin_auth_header, stubs):
    domain_id = await _create_domain(client, admin_auth_header)
    mine = await _create_agent(client, admin_auth_header, domain_id, name="Mine")
    theirs = await _create_agent(client, admin_auth_header, domain_id, name="Theirs")
    headers = await _key_header(client, admin_auth_header, agent_ids=[mine])

    resp = await _stream(client, headers, theirs)

    assert resp.status_code == 404
    assert stubs == []


async def test_chat_stream_allows_own_agent(client, admin_auth_header, stubs):
    """Positive control for the SSE door: without it, "refuse every stream
    request" would satisfy the refusal test above."""
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    headers = await _key_header(client, admin_auth_header, agent_ids=[agent_id])

    resp = await _stream(client, headers, agent_id)

    assert resp.status_code == 200, resp.text
    # And it really reached the queue — the stream content is another test's
    # business, but "got past authorization" has to be observable here.
    assert len(stubs) == 1
    assert stubs[0]["agent_id"] == agent_id


# ---------------------------------------------------------------------------
# Conversation history — the read half of the same hole
# ---------------------------------------------------------------------------


async def test_history_of_another_agent_is_refused(client, admin_auth_header):
    """This is the endpoint that made the hole a disclosure rather than just a
    misuse: the caller reads back turns it never sent."""
    domain_id = await _create_domain(client, admin_auth_header)
    mine = await _create_agent(client, admin_auth_header, domain_id, name="Mine")
    theirs = await _create_agent(client, admin_auth_header, domain_id, name="Theirs")
    headers = await _key_header(client, admin_auth_header, agent_ids=[mine])

    assert (await _history(client, headers, theirs)).status_code == 404
    assert (await _history(client, headers, mine)).status_code == 200


# ---------------------------------------------------------------------------
# One 404 for everything, so the endpoint is not an agent directory
# ---------------------------------------------------------------------------


async def test_every_refusal_is_indistinguishable(client, admin_auth_header):
    """Malformed id, unknown agent, inactive agent and out-of-scope agent must
    answer the same status *and* the same body. A distinct 403 for the last case
    would let a caller enumerate which agent ids exist by watching the code
    change — turning the endpoint into a directory of the deployment.
    """
    domain_id = await _create_domain(client, admin_auth_header)
    mine = await _create_agent(client, admin_auth_header, domain_id, name="Mine")
    theirs = await _create_agent(client, admin_auth_header, domain_id, name="Theirs")
    retired = await _create_agent(client, admin_auth_header, domain_id, name="Retired")
    assert (
        await client.delete(f"/api/agents/{retired}", headers=admin_auth_header)
    ).status_code in (200, 204)

    headers = await _key_header(client, admin_auth_header, agent_ids=[mine])

    responses = {
        "malformed": await _ask(client, headers, "not-a-uuid"),
        "unknown": await _ask(client, headers, str(uuid.uuid4())),
        "inactive": await _ask(client, headers, retired),
        "out_of_scope": await _ask(client, headers, theirs),
    }

    for label, resp in responses.items():
        assert resp.status_code == 404, f"{label} -> {resp.status_code}"
    bodies = {label: resp.json() for label, resp in responses.items()}
    assert len(set(map(str, bodies.values()))) == 1, bodies


# ---------------------------------------------------------------------------
# Admin surface
# ---------------------------------------------------------------------------


async def test_created_key_defaults_to_no_agents(client, admin_auth_header):
    created = await _create_key(client, admin_auth_header)

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(k for k in listed.json() if k["id"] == created["id"])

    assert row["all_agents"] is False
    assert row["agent_ids"] == []


async def test_scope_is_echoed_back_on_read(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    created = await _create_key(client, admin_auth_header, agent_ids=[agent_id])

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(k for k in listed.json() if k["id"] == created["id"])

    assert row["all_agents"] is False
    assert row["agent_ids"] == [agent_id]


async def test_put_agents_replaces_the_scope(client, admin_auth_header, stubs):
    domain_id = await _create_domain(client, admin_auth_header)
    first = await _create_agent(client, admin_auth_header, domain_id, name="First")
    second = await _create_agent(client, admin_auth_header, domain_id, name="Second")
    created = await _create_key(client, admin_auth_header, agent_ids=[first])
    headers = {"X-API-Key": created["key"]}

    resp = await client.put(
        f"/api/api-keys/{created['id']}/agents",
        json={"agent_ids": [second]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["agent_ids"] == [second]

    # Replaced, not appended — the old agent is out of reach immediately.
    assert (await _ask(client, headers, first)).status_code == 404
    assert (await _ask(client, headers, second)).status_code == 202


async def test_unknown_agent_in_scope_is_rejected(client, admin_auth_header):
    """422, matching ``PUT /api/domains/{id}/agents``. A silently smaller scope
    is worse than an error — the caller believes a key has reach it does not."""
    resp = await client.post(
        "/api/api-keys",
        json={"name": "Typo", "agent_ids": [str(uuid.uuid4())]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 422, resp.text

    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    created = await _create_key(client, admin_auth_header, agent_ids=[agent_id])

    bad = await client.put(
        f"/api/api-keys/{created['id']}/agents",
        json={"agent_ids": [str(uuid.uuid4())]},
        headers=admin_auth_header,
    )
    assert bad.status_code == 422, bad.text

    listed = await client.get("/api/api-keys", headers=admin_auth_header)
    row = next(k for k in listed.json() if k["id"] == created["id"])
    assert row["agent_ids"] == [agent_id]


async def test_put_agents_on_unknown_key_is_404(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    resp = await client.put(
        f"/api/api-keys/{uuid.uuid4()}/agents",
        json={"agent_ids": [agent_id]},
        headers=admin_auth_header,
    )
    assert resp.status_code == 404


async def test_a_key_cannot_widen_itself(client, admin_auth_header):
    domain_id = await _create_domain(client, admin_auth_header)
    mine = await _create_agent(client, admin_auth_header, domain_id, name="Mine")
    theirs = await _create_agent(client, admin_auth_header, domain_id, name="Theirs")
    created = await _create_key(client, admin_auth_header, agent_ids=[mine])

    resp = await client.put(
        f"/api/api-keys/{created['id']}/agents",
        json={"agent_ids": [mine, theirs]},
        headers={"X-API-Key": created["key"]},
    )
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# The two scopes are independent
# ---------------------------------------------------------------------------


async def test_document_scope_grants_no_chat_access(client, admin_auth_header, stubs):
    """A corpus-sync key must not be able to chat. If document access implied
    chat access, the wg-workspace sync key would silently become a chat client
    for every agent serving that domain."""
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    headers = await _key_header(
        client, admin_auth_header, documents_write=True, domain_ids=[domain_id]
    )

    assert (await _ask(client, headers, agent_id)).status_code == 404
    assert (await _stream(client, headers, agent_id)).status_code == 404
    assert (await _history(client, headers, agent_id)).status_code == 404
    assert stubs == []


async def test_chat_scope_grants_no_document_access(client, admin_auth_header):
    """And the other direction — including for an ``all_agents`` key, which is
    the most powerful chat key there is and still must not touch the corpus."""
    domain_id = await _create_domain(client, admin_auth_header)
    agent_id = await _create_agent(client, admin_auth_header, domain_id)
    headers = await _key_header(client, admin_auth_header, all_agents=True, agent_ids=[])

    # Chatting works...
    assert (await _ask(client, headers, agent_id)).status_code == 202
    # ...documents do not.
    upload = await client.post(
        f"/api/domains/{domain_id}/documents",
        files={"file": ("a.txt", b"x", "text/plain")},
        headers=headers,
    )
    assert upload.status_code == 404
    assert (
        await client.get(f"/api/domains/{domain_id}/documents", headers=headers)
    ).status_code == 404
