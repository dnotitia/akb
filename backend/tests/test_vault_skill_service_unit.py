import asyncio

import pytest

from app.services import vault_skill_service as vss


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    # Startup refuses to boot without this secret, so the signed challenge is
    # the only path a deployment ever takes; the tests take it too.
    monkeypatch.setattr(
        vss.settings, "system_hmac_secret", "test-system-hmac-secret"  # pragma: allowlist secret
    )
    vss.reset()
    yield
    vss.reset()


def _fake_fetch(content="# skill body", version="abc12345"):
    async def fetch(vault, vault_id=None):
        return {"content": content, "version": version}
    return fetch


@pytest.mark.asyncio
async def test_first_touch_injects(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    p = await vss.injection_payload("sess1", "v1")
    assert p is not None
    assert p["reason"] == "first_touch"
    assert p["vault"] == "v1"
    assert p["body"] == "# skill body"
    assert p["truncated"] is False


@pytest.mark.asyncio
async def test_same_version_not_reinjected(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    assert await vss.injection_payload("sess1", "v1") is not None
    assert await vss.injection_payload("sess1", "v1") is None


@pytest.mark.asyncio
async def test_explicit_help_read_is_not_followed_by_a_second_copy(monkeypatch):
    """`akb_help(topic="vault-skill")` returns the guide itself, so the attach
    that follows in the same dispatch must find nothing to add."""
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-1"))

    vss.note_explicit_delivery("sess1", "v1", "id-1", "v-1")

    assert await vss.injection_payload("sess1", "v1", "id-1") is None
    # Another session, and the same name under another vault id, are untouched.
    assert await vss.injection_payload("sess2", "v1", "id-1") is not None
    assert await vss.injection_payload("sess1", "v1", "id-2") is not None


@pytest.mark.asyncio
async def test_explicit_help_read_of_an_older_version_still_gets_the_update(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-2"))

    vss.note_explicit_delivery("sess1", "v1", "id-1", "v-1")

    payload = await vss.injection_payload("sess1", "v1", "id-1")
    assert payload is not None
    assert payload["version"] == "v-2"
    assert payload["reason"] == "updated"


@pytest.mark.asyncio
async def test_explicit_help_read_does_not_acknowledge_a_write(monkeypatch):
    """Reading is not applying: the strict write challenge still needs its token."""
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-1"))

    vss.note_explicit_delivery("sess1", "v1", "id-1", "v-1")

    challenge = await vss.preflight_payload("sess1", "v1", "id-1")
    assert challenge is not None
    assert challenge["ack_token"]
    assert await vss.preflight_payload(
        "sess1", "v1", "id-1", acknowledgement=challenge["ack_token"]
    ) is None


def test_explicit_help_note_is_ignored_when_the_feature_is_off(monkeypatch):
    monkeypatch.setattr(vss.settings.vault_skill, "enabled", False)

    vss.note_explicit_delivery("sess1", "v1", "id-1", "v-1")

    assert ("sess1", "v1", "id-1") not in vss._session_map


@pytest.mark.asyncio
async def test_same_session_concurrent_legacy_first_touch_all_receive_guide(monkeypatch):
    """A v1 arrival cohort must not let its first waiter release the rest."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(vault, vault_id=None):
        started.set()
        await release.wait()
        return {"content": "# body", "version": "abc12345"}

    monkeypatch.setattr(vss, "_fetch_skill", slow)
    tasks = [
        asyncio.create_task(vss.injection_payload("same-session", "v1"))
        for _ in range(12)
    ]
    await started.wait()
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(*tasks)

    assert all(result is not None for result in results)
    assert {result["version"] for result in results} == {"abc12345"}
    # A genuinely later retry keeps the legacy sequential contract.
    assert await vss.injection_payload("same-session", "v1") is None


@pytest.mark.asyncio
async def test_strict_preflight_blocks_parallel_writes_until_matching_ack(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())

    challenges = await asyncio.gather(*[
        vss.preflight_payload("same-session", "v1", "vault-id")
        for _ in range(12)
    ])

    assert all(challenge is not None for challenge in challenges)
    assert len({challenge["ack_token"] for challenge in challenges}) == 1
    token = challenges[0]["ack_token"]

    # Missing, malformed, and unrelated acknowledgements remain fail-closed.
    assert await vss.preflight_payload("same-session", "v1", "vault-id") is not None
    assert await vss.preflight_payload(
        "same-session", "v1", "vault-id", acknowledgement="wrong"
    ) is not None
    assert await vss.preflight_payload(
        "same-session", "v1", "vault-id", acknowledgement=object()  # type: ignore[arg-type]
    ) is not None

    assert await vss.preflight_payload(
        "same-session", "v1", "vault-id", acknowledgement=token
    ) is None
    assert await vss.preflight_payload("same-session", "v1", "vault-id") is None


@pytest.mark.asyncio
async def test_strict_ack_is_bound_to_session_vault_identity_and_version(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-old"))
    challenge = await vss.preflight_payload("s", "v1", "id-1")
    token = challenge["ack_token"]

    assert await vss.preflight_payload(
        "other-session", "v1", "id-1", acknowledgement=token
    ) is not None
    assert await vss.preflight_payload(
        "s", "v1", "id-2", acknowledgement=token
    ) is not None

    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-new"))
    vss.invalidate("v1")
    updated = await vss.preflight_payload(
        "s", "v1", "id-1", acknowledgement=token
    )
    assert updated is not None
    assert updated["version"] == "v-new"
    assert updated["ack_token"] != token


@pytest.mark.asyncio
async def test_an_acknowledgement_verifies_on_a_replica_that_never_issued_it(monkeypatch):
    """The challenge has to outlive the process that answered the first call.

    `reset()` empties every per-process map, which is exactly what a second
    pod holds: it never saw the token. When the challenge lived in
    `_challenge_map` this retry minted a fresh one instead of verifying, the
    client retried with that, landed back on the first pod, and the loop never
    closed — which is what two replicas did to every MCP document write.
    """
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())

    challenge = await vss.preflight_payload("sess", "v1", "vault-id")
    token = challenge["ack_token"]
    # A signed challenge is derived, so there is nothing to have remembered.
    assert not vss._challenge_map

    vss.reset()  # a different replica

    assert await vss.preflight_payload(
        "sess", "v1", "vault-id", acknowledgement=token
    ) is None


@pytest.mark.asyncio
async def test_replicas_issue_one_challenge_for_one_key_and_version(monkeypatch):
    """Two pods must hand the same client the same token, not two tokens."""
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())

    first = await vss.preflight_payload("sess", "v1", "vault-id")
    vss.reset()
    second = await vss.preflight_payload("sess", "v1", "vault-id")

    assert first["ack_token"] == second["ack_token"]
    # Still opaque: a different secret is a different challenge.
    monkeypatch.setattr(
        vss.settings, "system_hmac_secret", "other-deployment"  # pragma: allowlist secret
    )
    vss.reset()
    assert (await vss.preflight_payload("sess", "v1", "vault-id"))["ack_token"] != first[
        "ack_token"
    ]


def test_signed_fields_are_length_prefixed_so_two_bindings_cannot_collide():
    """Two different bindings must never sign the same message.

    `session_id` is client input and `vault_id`/`version` are opaque strings.
    Joining them with a separator lets one binding's fields spell another's:
    these two keys differ only in which side of the boundary a separator falls
    on, so a joined message is byte-identical for both and one token would
    verify for the other. Real session ids and git oids make that unreachable
    today; length-prefixing makes it unrepresentable, which is the property
    worth pinning rather than the reachability.
    """
    assert vss._challenge_token(("a", "b", "c\x1fd"), "e") != vss._challenge_token(
        ("a", "b", "c"), "d\x1fe"
    )


@pytest.mark.asyncio
async def test_without_a_shared_secret_the_challenge_is_still_issued(monkeypatch):
    """The fallback is test-only, but it must not be broken code."""
    monkeypatch.setattr(vss.settings, "system_hmac_secret", "")
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())

    challenge = await vss.preflight_payload("sess", "v1", "vault-id")
    assert challenge is not None
    assert vss._challenge_map  # this one IS remembered — per process
    assert await vss.preflight_payload(
        "sess", "v1", "vault-id", acknowledgement=challenge["ack_token"]
    ) is None


@pytest.mark.asyncio
async def test_a_replica_behind_on_the_guide_still_accepts_the_newer_token(monkeypatch):
    """The 60-second window a guide edit opens between replicas.

    The token is a function of the guide version, so a replica still serving
    the previous one derives a different token and the retry can never match
    until its cache expires. `_CACHE_TTL` is 60 seconds, and a guide is edited
    roughly every other day across the corpus — small, but the failure it
    produces is the same ping-pong that made MCP writes impossible before the
    token was derived at all.

    Here the "other replica" is simulated by deriving the token while the
    service sees the new guide, then putting the service back on the old one.
    """
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-new"))
    issued = await vss.preflight_payload("s", "v1", "id")
    token = issued["ack_token"]

    # This replica is behind: its cache holds the previous version.
    vss.reset()
    monkeypatch.setattr(
        vss.settings, "system_hmac_secret", "test-system-hmac-secret"  # pragma: allowlist secret
    )
    fetched = {"n": 0}

    async def drifting(vault, vault_id=None):
        fetched["n"] += 1
        # First read is the stale guide; the forced re-read sees the new one.
        version = "v-old" if fetched["n"] == 1 else "v-new"
        return {"content": "# skill body", "version": version}

    monkeypatch.setattr(vss, "_fetch_skill", drifting)

    assert await vss.preflight_payload(
        "s", "v1", "id", acknowledgement=token
    ) is None, "a replica behind on the guide rejected a valid acknowledgement"
    assert fetched["n"] == 2, "the mismatch did not force a re-read"


@pytest.mark.asyncio
async def test_wrong_acknowledgements_cannot_force_a_read_per_call(monkeypatch):
    """The re-read is a repair path, not an amplifier a caller can drive."""
    fetched = {"n": 0}

    async def counting(vault, vault_id=None):
        fetched["n"] += 1
        return {"content": "# skill body", "version": "v-stable"}

    monkeypatch.setattr(vss, "_fetch_skill", counting)
    for _ in range(8):
        assert await vss.preflight_payload(
            "s", "v1", "id", acknowledgement="x" * 32
        ) is not None
    # One initial resolve plus at most one forced re-read inside the interval.
    assert fetched["n"] <= 2, f"{fetched['n']} guide reads for 8 wrong tokens"


@pytest.mark.asyncio
async def test_a_first_touch_does_not_force_a_read(monkeypatch):
    """No acknowledgement presented means nothing to be behind on."""
    fetched = {"n": 0}

    async def counting(vault, vault_id=None):
        fetched["n"] += 1
        return {"content": "# skill body", "version": "v1"}

    monkeypatch.setattr(vss, "_fetch_skill", counting)
    assert await vss.preflight_payload("s", "v1", "id") is not None
    assert fetched["n"] == 1


@pytest.mark.asyncio
async def test_version_change_reinjects(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-old"))
    assert (await vss.injection_payload("s", "v1"))["reason"] == "first_touch"
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(version="v-new"))
    vss.invalidate("v1")  # simulate the write-through hook
    p = await vss.injection_payload("s", "v1")
    assert p is not None and p["reason"] == "updated"


@pytest.mark.asyncio
async def test_missing_skill_injects_nothing(monkeypatch):
    async def fetch(vault, vault_id=None):
        return None  # mirror vault / absent
    monkeypatch.setattr(vss, "_fetch_skill", fetch)
    assert await vss.injection_payload("s", "mirror") is None


@pytest.mark.asyncio
async def test_fetch_error_injects_nothing(monkeypatch):
    async def fetch(vault, vault_id=None):
        raise RuntimeError("db down")
    monkeypatch.setattr(vss, "_fetch_skill", fetch)
    assert await vss.injection_payload("s", "v1") is None  # never raises


@pytest.mark.asyncio
async def test_body_clipped(monkeypatch):
    big = "x" * (vss._BODY_MAX + 100)
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch(content=big))
    p = await vss.injection_payload("s", "v1")
    assert p["truncated"] is True
    assert len(p["body"].encode("utf-8")) <= vss._BODY_MAX + 200  # clip + pointer suffix


@pytest.mark.asyncio
async def test_mirror_vault_never_injected_or_fetched(monkeypatch):
    """Mirror exclusion is a security control, so exercise the REAL
    `_fetch_skill` — every other test stubs it away. An external-git mirror
    must yield no payload AND must never reach the document read: upstream
    markdown may not enter agent context through the automatic channel.
    """
    import uuid

    import app.db.postgres as pg
    import app.repositories.vault_external_git_repo as veg
    import app.repositories.vault_repo as vr
    import app.services.revision_backend as rb

    vault_id = uuid.uuid4()

    async def fake_pool():
        return "POOL"

    class FakeVaultRepo:
        def __init__(self, pool):
            pass

        async def get_id_by_name(self, name):
            return vault_id

    class FakeExtRepo:
        def __init__(self, pool):
            pass

        async def exists(self, vid):
            assert vid == vault_id
            return True

    def _never():
        raise AssertionError("mirror vault must not reach the document service")

    monkeypatch.setattr(pg, "get_pool", fake_pool)
    monkeypatch.setattr(vr, "VaultRepository", FakeVaultRepo)
    monkeypatch.setattr(veg, "VaultExternalGitRepository", FakeExtRepo)
    monkeypatch.setattr(rb, "get_document_service", _never)

    assert await vss._fetch_skill("mirror") is None
    assert await vss.injection_payload("s", "mirror") is None


@pytest.mark.asyncio
async def test_name_reuse_identity_mismatch_never_reads_the_new_vault(monkeypatch):
    import uuid

    import app.db.postgres as pg
    import app.repositories.vault_external_git_repo as veg
    import app.repositories.vault_repo as vr
    import app.services.revision_backend as rb

    new_id = uuid.uuid4()

    async def fake_pool():
        return "POOL"

    class FakeVaultRepo:
        def __init__(self, pool):
            pass

        async def get_id_by_name(self, name):
            return new_id

    class FakeExtRepo:
        def __init__(self, pool):
            pass

        async def exists(self, vid):
            raise AssertionError("identity mismatch must stop before mirror/doc reads")

    def never_document_service():
        raise AssertionError("identity mismatch must not read the new vault")

    monkeypatch.setattr(pg, "get_pool", fake_pool)
    monkeypatch.setattr(vr, "VaultRepository", FakeVaultRepo)
    monkeypatch.setattr(veg, "VaultExternalGitRepository", FakeExtRepo)
    monkeypatch.setattr(rb, "get_document_service", never_document_service)

    assert await vss._fetch_skill("reused-name", str(uuid.uuid4())) is None


@pytest.mark.asyncio
async def test_recreate_during_document_read_discards_replacement_body(monkeypatch):
    import uuid
    from types import SimpleNamespace

    import app.db.postgres as pg
    import app.repositories.vault_external_git_repo as veg
    import app.repositories.vault_repo as vr
    import app.services.revision_backend as rb

    old_id, new_id = uuid.uuid4(), uuid.uuid4()
    ids = iter((old_id, new_id))

    async def fake_pool():
        return "POOL"

    class FakeVaultRepo:
        def __init__(self, pool):
            pass

        async def get_id_by_name(self, name):
            return next(ids)

    class FakeExtRepo:
        def __init__(self, pool):
            pass

        async def exists(self, vid):
            return False

    class FakeDocs:
        async def get(self, vault, path):
            return SimpleNamespace(
                content="NEW VAULT PRIVATE GUIDE",
                content_hash="a" * 64,
                current_commit="b" * 40,
            )

    monkeypatch.setattr(pg, "get_pool", fake_pool)
    monkeypatch.setattr(vr, "VaultRepository", FakeVaultRepo)
    monkeypatch.setattr(veg, "VaultExternalGitRepository", FakeExtRepo)
    monkeypatch.setattr(rb, "get_document_service", lambda: FakeDocs())

    assert await vss._fetch_skill("reused-name", str(old_id)) is None


@pytest.mark.asyncio
async def test_session_map_bounded(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    monkeypatch.setattr(vss, "_SESSION_MAP_MAX", 3)
    for i in range(5):
        await vss.injection_payload(f"s{i}", "v1")
    assert len(vss._session_map) <= 3


@pytest.mark.asyncio
async def test_vault_cache_bounded(monkeypatch):
    """Negative entries are the cheap ones to create, so bound on those."""
    async def absent(vault, vault_id=None):
        return None
    monkeypatch.setattr(vss, "_fetch_skill", absent)
    monkeypatch.setattr(vss, "_VAULT_CACHE_MAX", 3)
    for i in range(20):
        await vss.injection_payload("s", f"v{i}")
    assert len(vss._vault_cache) <= 3
    # LRU, not "clear when full": the most recent misses are what survives.
    assert ("v19", None) in vss._vault_cache


@pytest.mark.asyncio
async def test_overlong_vault_name_never_reaches_the_cache(monkeypatch):
    """The clamp must not depend on the authorization coupling upstream."""
    calls: list[str] = []

    async def counting(vault, vault_id=None):
        calls.append(vault)
        return {"content": "x", "version": "v"}

    monkeypatch.setattr(vss, "_fetch_skill", counting)
    assert await vss.injection_payload("s", "n" * 257) is None
    assert calls == []
    assert vss._vault_cache == {}


@pytest.mark.asyncio
async def test_concurrent_misses_single_flight(monkeypatch):
    """N concurrent first-touches on one vault produce ONE fetch."""
    started = 0
    release = asyncio.Event()

    async def slow(vault, vault_id=None):
        nonlocal started
        started += 1
        await release.wait()
        return {"content": "# body", "version": "abc12345"}

    monkeypatch.setattr(vss, "_fetch_skill", slow)

    tasks = [
        asyncio.create_task(vss.injection_payload(f"s{i}", "v1")) for i in range(8)
    ]
    await asyncio.sleep(0)  # let every task reach the fetch
    release.set()
    results = await asyncio.gather(*tasks)

    assert started == 1
    # Distinct sessions, so every waiter still gets its own first-touch payload.
    assert sum(1 for r in results if r is not None) == 8


def _blocking_fetch(release: asyncio.Event, started: asyncio.Event):
    async def slow(vault, vault_id=None):
        started.set()
        await release.wait()
        return {"content": "# body", "version": "abc12345"}
    return slow


async def _park_follower(vault: str):
    """Start a follower and let it reach the `shield` await."""
    task = asyncio.create_task(vss.injection_payload("follower", vault))
    for _ in range(3):
        await asyncio.sleep(0)
    return task


@pytest.mark.asyncio
async def test_cancelled_leader_hands_followers_a_miss(monkeypatch):
    """A cancelled leader must not abort the tool calls waiting behind it."""
    started, release = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(vss, "_fetch_skill", _blocking_fetch(release, started))

    leader = asyncio.create_task(vss.injection_payload("leader", "v1"))
    await started.wait()
    follower = await _park_follower("v1")
    assert ("v1", None) in vss._pending

    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader

    # The follower completes normally — "no injection this time", not a crash.
    assert await follower is None
    assert vss._vault_cache == {}
    assert vss._pending == {}

    # Nothing was cached, so the next call is a fresh fetch.
    release.set()
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    assert await vss.injection_payload("later", "v1") is not None


@pytest.mark.asyncio
async def test_cancelled_follower_propagates_and_spares_the_leader(monkeypatch):
    """A follower's OWN cancellation is its caller's — it must still raise.

    The two cases are told apart by the shared future's state: a leader
    outcome always arrives as a COMPLETED future (result or exception), while
    the follower's own cancellation raises out of `shield` with the inner
    future untouched — so the leader's fetch survives it.
    """
    started, release = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(vss, "_fetch_skill", _blocking_fetch(release, started))

    leader = asyncio.create_task(vss.injection_payload("leader", "v1"))
    await started.wait()
    follower = await _park_follower("v1")
    fut = vss._pending[("v1", None)]

    follower.cancel()
    with pytest.raises(asyncio.CancelledError):
        await follower

    # `shield` kept the shared fetch alive: not done, not cancelled.
    assert not fut.done()
    release.set()
    assert await leader is not None
    assert fut.result() == ("abc12345", "# body")


@pytest.mark.asyncio
async def test_fetch_timeout_yields_none_and_caches_nothing(monkeypatch):
    """A transient stall must not become a TTL-long negative entry."""
    monkeypatch.setattr(vss, "_FETCH_TIMEOUT", 0.01)
    hung = asyncio.Event()

    async def hang(vault, vault_id=None):
        await hung.wait()
        return {"content": "# body", "version": "abc12345"}

    monkeypatch.setattr(vss, "_fetch_skill", hang)
    assert await vss.injection_payload("s", "v1") is None
    assert vss._vault_cache == {}
    assert vss._pending == {}
    hung.set()

    # The next call is a fresh attempt, not a cache hit on the failure.
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    assert await vss.injection_payload("s", "v1") is not None


@pytest.mark.asyncio
async def test_invalidation_during_fetch_cannot_restore_stale_body(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    bodies = iter(("OLD PRIVATE GUIDE", "NEW GUIDE"))

    async def fetch(vault, vault_id=None):
        body = next(bodies)
        if body.startswith("OLD"):
            started.set()
            await release.wait()
        return {"content": body, "version": body[:3]}

    monkeypatch.setattr(vss, "_fetch_skill", fetch)
    first = asyncio.create_task(vss.injection_payload("s", "v1", "id-1"))
    await started.wait()
    vss.invalidate("v1")
    release.set()

    assert await first is None
    fresh = await vss.injection_payload("s", "v1", "id-1")
    assert fresh is not None
    assert fresh["body"] == "NEW GUIDE"


@pytest.mark.asyncio
async def test_same_name_different_vault_id_has_separate_session_state(monkeypatch):
    monkeypatch.setattr(vss, "_fetch_skill", _fake_fetch())
    assert await vss.injection_payload("s", "v1", "old-id") is not None
    assert await vss.injection_payload("s", "v1", "old-id") is None
    assert await vss.injection_payload("s", "v1", "new-id") is not None
