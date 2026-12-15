from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import threading
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.exceptions import AKBError, NotFoundError, ValidationError
from app.services.asset_service import claim_document_assets, extract_asset_ids, inspect_image


ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_inspect_image_uses_bytes_and_reads_dimensions() -> None:
    assert inspect_image(ONE_PIXEL_PNG) == ("image/png", 1, 1)


def test_inspect_image_rejects_truncated_or_unknown_content() -> None:
    with pytest.raises(AKBError) as truncated:
        inspect_image(ONE_PIXEL_PNG[:-12])
    assert truncated.value.status_code == 415

    with pytest.raises(AKBError) as unknown:
        inspect_image(b"<svg><script>alert(1)</script></svg>")
    assert unknown.value.status_code == 415

    corrupt = bytearray(ONE_PIXEL_PNG)
    corrupt[-16] ^= 0xFF  # corrupt the IDAT CRC while preserving PNG/IEND markers
    with pytest.raises(AKBError) as bad_crc:
        inspect_image(bytes(corrupt))
    assert bad_crc.value.status_code == 415


def test_safe_filename_uses_supported_format_metadata() -> None:
    from app.services import asset_service

    assert asset_service._safe_filename("\x7f", "image/webp") == "image.webp"
    assert asset_service._safe_filename(".", "image/png") == "image.png"
    assert asset_service._safe_filename("..", "image/jpeg") == "image.jpg"


@pytest.mark.asyncio
async def test_cancelled_upload_waits_for_decoder_before_releasing_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    decode_started = threading.Event()
    finish_decode = threading.Event()
    storage_touched = False

    def blocking_inspect(_body):
        decode_started.set()
        finish_decode.wait(timeout=2)
        return "image/png", 1, 1

    def unexpected_storage(*_args):
        nonlocal storage_touched
        storage_touched = True
        raise AssertionError("cancelled inspection must not reach storage")

    monkeypatch.setattr(asset_service, "measurement_enabled", lambda: False)
    monkeypatch.setattr(asset_service, "inspect_image", blocking_inspect)
    monkeypatch.setattr(asset_service.s3_adapter, "ensure_bucket", unexpected_storage)

    upload = asyncio.create_task(asset_service.create_image_asset(
        vault_id=uuid.uuid4(),
        vault_name="team",
        filename="diagram.png",
        declared_mime="image/png",
        body=ONE_PIXEL_PNG,
        actor_id="alice",
    ))
    assert await asyncio.to_thread(decode_started.wait, 1)
    upload.cancel()
    await asyncio.sleep(0)
    assert not upload.done()

    finish_decode.set()
    with pytest.raises(asyncio.CancelledError):
        await upload
    assert storage_touched is False


def test_extract_asset_ids_is_conservative_around_code() -> None:
    visible = uuid.uuid4()
    titled = uuid.uuid4()
    referenced = uuid.uuid4()
    fenced = uuid.uuid4()
    inline = uuid.uuid4()
    ordinary_link = uuid.uuid4()
    external = uuid.uuid4()
    markdown = f"""
![diagram](/api/assets/{visible})
![diagram with title](/api/assets/{titled} "Architecture")
![reference image][asset]

[asset]: /api/assets/{referenced}

`![not rendered](/api/assets/{inline})`

```markdown
![example only](/api/assets/{fenced})
```

[ordinary link](/api/assets/{ordinary_link})
![remote](https://example.com/{external})
"""

    assert extract_asset_ids(markdown) == {visible, titled, referenced}


def test_asset_urls_accept_case_variants_and_normalize_to_one_uuid() -> None:
    asset_id = uuid.uuid4()
    assert extract_asset_ids(f"![ok](/api/assets/{asset_id})") == {asset_id}
    assert extract_asset_ids(f"![prefix](/API/assets/{asset_id})") == {asset_id}
    assert extract_asset_ids(f"![uuid](/api/assets/{str(asset_id).upper()})") == {asset_id}


@pytest.mark.asyncio
async def test_copy_file_to_attachment_reads_confirmed_file_bytes_into_new_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    vault_id = uuid.uuid4()
    file_id = uuid.uuid4()
    body = b"immutable-image-bytes"
    source = {
        "id": file_id,
        "vault_id": vault_id,
        "kind": "file",
        "upload_state": "confirmed",
        "name": "source.png",
        "collection": "notes",
        "s3_key": "team/notes/source.png",
        "mime_type": "image/png",
    }

    class _Pool:
        def acquire(self):
            class _Acquire:
                async def __aenter__(self):
                    return object()

                async def __aexit__(self, *_args):
                    return None

            return _Acquire()

    async def _pool():
        return _Pool()

    async def _find(_conn, _vault_id, _file_id):
        return source

    async def _create(**kwargs):
        assert kwargs["body"] == body
        assert kwargs["declared_mime"] == "image/png"
        return {
            "kind": "attachment",
            "id": str(uuid.uuid4()),
            "target": "/api/assets/attachment-id",
            "url": "/api/assets/attachment-id",
        }

    monkeypatch.setattr(asset_service, "get_pool", _pool)
    monkeypatch.setattr(asset_service.vault_files_repo, "find_by_id", _find)
    monkeypatch.setattr(
        asset_service.s3_adapter,
        "head",
        lambda _key: {"ContentLength": len(body)},
    )
    monkeypatch.setattr(asset_service.s3_adapter, "get_bytes", lambda _key: body)
    monkeypatch.setattr(asset_service, "inspect_image", lambda _body: ("image/png", 1, 1))
    monkeypatch.setattr(asset_service, "create_image_asset", _create)

    result = await asset_service.copy_file_to_attachment(
        vault_id=vault_id,
        vault_name="team",
        file_id=str(file_id),
        actor_id="alice",
    )

    assert result["kind"] == "attachment"
    assert result["target"] == "/api/assets/attachment-id"
    assert result["source_file_uri"] == f"akb://team/coll/notes/file/{file_id}"


@pytest.mark.asyncio
async def test_create_asset_decodes_off_loop_and_records_pending_before_s3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    events: list[tuple] = []
    main_thread = threading.get_ident()

    class _Transaction:
        async def __aenter__(self):
            events.append(("tx_enter",))
            return None

        async def __aexit__(self, *_args):
            events.append(("tx_exit",))
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def fetchval(self, *_args):
            events.append(("lock_vault",))
            return uuid.uuid4()

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    def fake_inspect(_body):
        events.append(("inspect", threading.get_ident()))
        return "image/png", 1, 1

    def fake_ensure(_bucket):
        events.append(("ensure",))

    def fake_put(_key, _body, _mime):
        events.append(("put",))

    async def fake_insert(_conn, **_kwargs):
        events.append(("insert_pending",))

    async def fake_finalize(_conn, **_kwargs):
        events.append(("finalize",))
        return True

    monkeypatch.setattr(asset_service, "measurement_enabled", lambda: False)
    monkeypatch.setattr(asset_service, "get_pool", fake_get_pool)
    monkeypatch.setattr(asset_service, "inspect_image", fake_inspect)
    monkeypatch.setattr(asset_service.s3_adapter, "ensure_bucket", fake_ensure)
    monkeypatch.setattr(asset_service.s3_adapter, "put_bytes", fake_put)
    monkeypatch.setattr(
        asset_service.vault_files_repo, "insert_pending_attachment", fake_insert,
    )
    monkeypatch.setattr(
        asset_service.vault_files_repo, "finalize_attachment", fake_finalize,
    )

    result = await asset_service.create_image_asset(
        vault_id=uuid.uuid4(),
        vault_name="team",
        filename="diagram.png",
        declared_mime="image/png",
        body=ONE_PIXEL_PNG,
        actor_id="alice",
    )

    names = [event[0] for event in events]
    assert events[names.index("inspect")][1] != main_thread
    lock_indexes = [i for i, name in enumerate(names) if name == "lock_vault"]
    tx_enter_indexes = [i for i, name in enumerate(names) if name == "tx_enter"]
    tx_exit_indexes = [i for i, name in enumerate(names) if name == "tx_exit"]
    assert len(lock_indexes) == 2
    assert (
        lock_indexes[0]
        < names.index("insert_pending")
        < names.index("put")
        < lock_indexes[1]
        < names.index("finalize")
    )
    assert tx_exit_indexes[0] < names.index("put") < tx_enter_indexes[1]
    assert result["kind"] == "attachment"
    assert result["target"] == f"/api/assets/{result['id']}"
    assert result["url"] == result["target"]
    assert result["unclaimed_expires_at"]


@pytest.mark.asyncio
async def test_create_asset_rejects_vault_deleted_while_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def fetchval(self, *_args):
            return None

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    async def unexpected_insert(*_args, **_kwargs):
        raise AssertionError("a deleted vault must not receive a pending asset row")

    def unexpected_put(*_args, **_kwargs):
        raise AssertionError("a deleted vault must not receive object bytes")

    monkeypatch.setattr(asset_service, "measurement_enabled", lambda: False)
    monkeypatch.setattr(asset_service, "get_pool", fake_get_pool)
    monkeypatch.setattr(
        asset_service, "inspect_image", lambda _body: ("image/png", 1, 1),
    )
    monkeypatch.setattr(asset_service.s3_adapter, "ensure_bucket", lambda _bucket: None)
    monkeypatch.setattr(asset_service.s3_adapter, "put_bytes", unexpected_put)
    monkeypatch.setattr(
        asset_service.vault_files_repo, "insert_pending_attachment", unexpected_insert,
    )

    with pytest.raises(AKBError) as exc_info:
        await asset_service.create_image_asset(
            vault_id=uuid.uuid4(),
            vault_name="deleted",
            filename="diagram.png",
            declared_mime="image/png",
            body=ONE_PIXEL_PNG,
            actor_id="alice",
        )

    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_cancelled_upload_settles_put_before_enqueuing_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    events: list[str] = []
    put_started = threading.Event()
    allow_put_to_finish = threading.Event()

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def fetchval(self, *_args):
            events.append("lock_vault")
            return uuid.uuid4()

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    def fake_put(_key, _body, _mime):
        events.append("put_started")
        put_started.set()
        assert allow_put_to_finish.wait(timeout=2)
        events.append("put_finished")

    async def fake_insert(_conn, **_kwargs):
        events.append("insert_pending")

    async def fake_delete(_conn, **_kwargs):
        events.append("delete_metadata")
        return {"s3_key": "team/.akb-assets/id/image.png"}

    async def fake_enqueue(_conn, _key):
        events.append("enqueue_delete")

    monkeypatch.setattr(asset_service, "measurement_enabled", lambda: False)
    monkeypatch.setattr(asset_service, "get_pool", fake_get_pool)
    monkeypatch.setattr(
        asset_service, "inspect_image", lambda _body: ("image/png", 1, 1),
    )
    monkeypatch.setattr(asset_service.s3_adapter, "ensure_bucket", lambda _bucket: None)
    monkeypatch.setattr(asset_service.s3_adapter, "put_bytes", fake_put)
    monkeypatch.setattr(
        asset_service.vault_files_repo, "insert_pending_attachment", fake_insert,
    )
    monkeypatch.setattr(
        asset_service.vault_files_repo, "delete_failed_pending_attachment", fake_delete,
    )
    monkeypatch.setattr(asset_service, "enqueue_delete", fake_enqueue)

    upload = asyncio.create_task(
        asset_service.create_image_asset(
            vault_id=uuid.uuid4(),
            vault_name="team",
            filename="diagram.png",
            declared_mime="image/png",
            body=ONE_PIXEL_PNG,
            actor_id="alice",
        )
    )
    assert await asyncio.to_thread(put_started.wait, 1)
    upload.cancel()
    await asyncio.sleep(0)
    assert "delete_metadata" not in events

    allow_put_to_finish.set()
    with pytest.raises(asyncio.CancelledError):
        await upload

    assert events.index("put_finished") < events.index("delete_metadata")
    assert events.index("delete_metadata") < events.index("enqueue_delete")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delete_name", "expected_state"),
    [
        ("delete_unclaimed_attachment", "confirmed"),
        ("delete_failed_pending_attachment", "pending"),
    ],
)
async def test_user_discard_and_failed_upload_cleanup_have_separate_state_guards(
    delete_name: str,
    expected_state: str,
) -> None:
    from app.repositories import vault_files_repo

    captured: dict[str, object] = {}

    class _Conn:
        async def fetchrow(self, query, *args):
            captured.update(query=" ".join(query.split()), args=args)
            return None

    await getattr(vault_files_repo, delete_name)(
        _Conn(),
        vault_id=uuid.uuid4(),
        file_id=uuid.uuid4(),
        created_by="alice",
    )

    assert f"upload_state = '{expected_state}'" in str(captured["query"])


@pytest.mark.asyncio
async def test_public_asset_requires_counted_page_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from app.api.routes import public

    resolved = False

    async def unexpected_resolve(*_args, **_kwargs):
        nonlocal resolved
        resolved = True
        raise AssertionError("an ungranted image must not resolve or spend a view")

    monkeypatch.setattr(public, "_extract_view_grant", lambda _request: None)
    monkeypatch.setattr(public, "_verify_view_grant", lambda _slug, _grant: False)
    monkeypatch.setattr(public, "_resolve_with_access", unexpected_resolve)

    with pytest.raises(HTTPException) as exc:
        await public.publication_document_asset("share", str(uuid.uuid4()), object())
    assert exc.value.status_code == 404
    assert resolved is False


@pytest.mark.asyncio
async def test_public_asset_grant_never_increments_publication_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.responses import Response
    from app.api.routes import public

    file_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    captured: dict = {}

    request = object()

    async def fake_resolve(slug, resolved_request, **kwargs):
        captured.update(slug=slug, request=resolved_request, **kwargs)
        return {"resource_type": public.ResourceType.DOCUMENT, "vault_id": vault_id}

    async def fake_asset_ids(_publication):
        return frozenset({file_id})

    async def fake_load(requested, requested_vault):
        captured.update(file_id=requested, vault_id=requested_vault)
        return {"id": file_id}

    async def fake_response(_row, *, public: bool, request=None):
        captured["public"] = public
        return Response(content=b"image", media_type="image/png")

    monkeypatch.setattr(public, "_extract_view_grant", lambda _request: "grant")
    monkeypatch.setattr(public, "_verify_view_grant", lambda _slug, _grant: True)
    monkeypatch.setattr(public, "_resolve_with_access", fake_resolve)
    monkeypatch.setattr(
        public.publication_service,
        "resolve_document_publication_asset_ids",
        fake_asset_ids,
    )
    monkeypatch.setattr(public.assets, "load_asset_row", fake_load)
    monkeypatch.setattr(public.assets, "image_asset_response", fake_response)

    response = await public.publication_document_asset("share", str(file_id), request)

    assert response.body == b"image"
    assert captured == {
        "slug": "share",
        "request": request,
        "increment_view": False,
        "enforce_view_cap": False,
        "file_id": str(file_id),
        "vault_id": vault_id,
        "public": True,
    }


@pytest.mark.asyncio
async def test_public_asset_grant_does_not_bypass_password_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from app.api.routes import public

    file_id = uuid.uuid4()

    async def require_password(*_args, **_kwargs):
        raise public.PublicationPasswordRequired()

    monkeypatch.setattr(public, "_extract_view_grant", lambda _request: "grant")
    monkeypatch.setattr(public, "_verify_view_grant", lambda _slug, _grant: True)
    monkeypatch.setattr(public, "_resolve_with_access", require_password)

    with pytest.raises(HTTPException) as exc:
        await public.publication_document_asset("share", str(file_id), object())
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_public_asset_manifest_cache_does_not_retain_document_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import publication_service

    visible = uuid.uuid4()
    hidden = uuid.uuid4()
    reads = 0

    class _DocService:
        """Only the document-service interface — deliberately no `.git`.

        The previous stub was a `SimpleNamespace(git=...)`, which modelled the
        Git arm's storage handle instead of the interface. The publication
        path reached for that attribute and passed here while failing on every
        PostgreSQL-authoritative deployment, where the composed service has
        none. `.content` is the frontmatter-stripped body, as both real
        services return.
        """

        async def get_at_commit(self, vault, path, commit):
            nonlocal reads
            reads += 1
            assert (vault, path, commit) == ("team", "weekly.md", "a" * 40)
            return SimpleNamespace(
                content=(
                    f"# Public\n\n![shown](/api/assets/{visible})\n\n"
                    f"# Private\n\n![hidden](/api/assets/{hidden})\n"
                ),
                current_commit="a" * 40,
            )

    row = {
        "path": "weekly.md",
        "title": "Weekly",
        "doc_type": "note",
        "summary": None,
        "domain": None,
        "updated_at": None,
        "tags": [],
        "current_commit": "a" * 40,
        "vault_name": "team",
        "created_by_name": "Alice",
    }
    publication = {
        "resource_type": publication_service.ResourceType.DOCUMENT,
        "section_filter": "Public",
        "vault_id": str(uuid.uuid4()),
    }

    async def fake_find(_publication):
        return row

    publication_service._PINNED_DOCUMENT_ASSET_CACHE.clear()
    monkeypatch.setattr(
        publication_service,
        "_get_doc_service",
        lambda: _DocService(),
    )
    monkeypatch.setattr(publication_service, "_find_published_document", fake_find)
    try:
        rendered = await publication_service.resolve_document_publication(publication)
        asset_ids = await publication_service.resolve_document_publication_asset_ids(
            publication,
        )
        repeated_asset_ids = await asyncio.gather(
            *(
                publication_service.resolve_document_publication_asset_ids(publication)
                for _ in range(8)
            )
        )
    finally:
        publication_service._PINNED_DOCUMENT_ASSET_CACHE.clear()

    # Page resolution seeds the compact UUID manifest, so subordinate image
    # requests neither reread Git nor retain the complete body.
    assert reads == 1
    assert str(visible) in rendered["content"]
    assert str(hidden) not in rendered["content"]
    assert asset_ids == frozenset({visible})
    assert repeated_asset_ids == [asset_ids] * 8


@pytest.mark.asyncio
async def test_legacy_public_document_resolves_head_into_pinned_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import publication_service

    visible = uuid.uuid4()
    reads = 0
    heads = 0

    class _DocService:
        """Interface-shaped stub; see the note on the sibling test.

        A row with a NULL `current_commit` used to send the publication path
        to `.git.current_commit` for a vault-wide HEAD. It now asks the
        service for the document, so `get` is what resolves the commit and
        `heads` counts those calls.
        """

        async def get(self, vault, path):
            nonlocal heads
            heads += 1
            assert (vault, path) == ("team", "legacy.md")
            return SimpleNamespace(
                content=f"![shown](/api/assets/{visible})", current_commit="c" * 40,
            )

        async def get_at_commit(self, vault, path, commit):
            nonlocal reads
            reads += 1
            assert (vault, path, commit) == ("team", "legacy.md", "c" * 40)
            return SimpleNamespace(
                content=f"![shown](/api/assets/{visible})", current_commit="c" * 40,
            )

    row = {
        "path": "legacy.md",
        "title": "Legacy",
        "doc_type": "note",
        "summary": None,
        "domain": None,
        "updated_at": None,
        "tags": [],
        "current_commit": None,
        "vault_name": "team",
        "created_by_name": "Alice",
    }
    publication = {
        "resource_type": publication_service.ResourceType.DOCUMENT,
        "section_filter": None,
        "vault_id": str(uuid.uuid4()),
    }

    async def fake_find(_publication):
        return row

    publication_service._PINNED_DOCUMENT_ASSET_CACHE.clear()
    monkeypatch.setattr(
        publication_service,
        "_get_doc_service",
        lambda: _DocService(),
    )
    monkeypatch.setattr(publication_service, "_find_published_document", fake_find)
    try:
        await publication_service.resolve_document_publication(publication)
        asset_ids = await publication_service.resolve_document_publication_asset_ids(
            publication,
        )
    finally:
        publication_service._PINNED_DOCUMENT_ASSET_CACHE.clear()

    assert heads == 2
    assert reads == 1
    assert asset_ids == frozenset({visible})


def test_publication_view_grant_is_short_lived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import public

    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    grant = public._make_view_grant("share")

    now += 599
    assert public._verify_view_grant("share", grant) is True
    now += 2
    assert public._verify_view_grant("share", grant) is False


def test_publication_grant_emission_stays_legacy_during_rolling_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import public

    monkeypatch.setattr(public.settings, "publication_view_grant_emit_legacy", True)
    grant = public._make_view_grant("share", issued_at=1_000_000)

    assert len(grant.split(".")) == 2
    assert public._parse_view_grant("share", grant) == (1_000_000, 1_000_600)


def test_legacy_publication_view_grant_remains_valid_during_rollout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import public

    now = 1_000_000
    monkeypatch.setattr(public.time, "time", lambda: float(now))
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    message = f"grant:share:{now}".encode()
    signature = hmac.new(
        public.settings.system_hmac_secret.encode(), message, hashlib.sha256,
    ).hexdigest()
    legacy_grant = f"{now}.{signature}"

    assert public._verify_view_grant("share", legacy_grant) is True
    assert public._parse_view_grant("other", legacy_grant) is None


def test_non_ascii_hmac_inputs_fail_closed() -> None:
    from app.api.routes import public

    assert public._verify_view_grant("share", "1000000.é") is False
    assert public._verify_view_grant("share", "1000000.1000600.é") is False
    assert public._verify_token("share", "1000000.é") is False


def test_bounded_publication_view_grant_has_a_fixed_session_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import public

    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    monkeypatch.setattr(public.settings, "publication_view_grant_emit_legacy", False)
    grant = public._make_view_grant("share")

    now += 3599
    assert public._validate_view_grant_renewal("share", grant) is not None

    now += 2
    assert public._validate_view_grant_renewal("share", grant) is None


def test_grant_lifetime_reports_the_signed_remaining_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import public

    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    grant = public._make_bounded_view_grant("share", issued_at=int(now) - 3_500)

    assert public._view_grant_remaining_seconds("share", grant) == 100
    assert public._view_grant_session_remaining_seconds("share", grant) == 100


@pytest.mark.asyncio
async def test_default_page_open_renews_as_a_new_counted_legacy_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rolling default keeps a legacy fetch grant without disabling refresh."""
    from starlette.requests import Request
    from app.api.routes import public

    assert public.settings.publication_view_grant_emit_legacy is True
    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)

    resolve_calls: list[dict] = []

    async def fake_resolve(*_args, **kwargs):
        resolve_calls.append(kwargs)
        return {"resource_type": public.ResourceType.DOCUMENT, "vault_id": uuid.uuid4()}

    async def fake_document(_publication):
        return {"content": "![image](/api/assets/00000000-0000-4000-8000-000000000000)"}

    monkeypatch.setattr(public, "_resolve_with_access", fake_resolve)
    monkeypatch.setattr(
        public.publication_service, "resolve_document_publication", fake_document,
    )
    request = Request({
        "type": "http", "method": "GET", "path": "/", "headers": [],
        "query_string": b"",
    })

    opened = await public.get_public_publication("share", request)

    assert len(opened["view_grant"].split(".")) == 2
    session_grant = opened["view_grant_session"]
    assert len(session_grant.split(".")) == 3

    now += 601
    renewal_request = Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": f"grant={session_grant}".encode(),
    })
    renewed = await public.renew_publication_view_grant("share", renewal_request)

    # The renewed fetch capability stays readable by old pods while legacy
    # emission is enabled.  The bounded three-field capability remains a
    # separate renewal proof for the new frontend.
    assert len(renewed["view_grant"].split(".")) == 2
    assert len(renewed["view_grant_session"].split(".")) == 3
    assert public._verify_view_grant("share", renewed["view_grant"]) is True
    assert renewed["expires_in"] == 600
    assert renewed["session_expires_in"] == 3600
    assert resolve_calls[-1]["increment_view"] is True
    assert resolve_calls[-1]["enforce_view_cap"] is True


@pytest.mark.asyncio
async def test_view_grant_renewal_enforces_the_publication_view_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.routes import public
    from app.services.publication_service import PublicationViewLimitReached

    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    session_grant = public._make_bounded_view_grant("share")

    async def capped(*_args, **kwargs):
        assert kwargs["increment_view"] is True
        assert kwargs["enforce_view_cap"] is True
        raise PublicationViewLimitReached()

    monkeypatch.setattr(public, "_resolve_with_access", capped)
    request = Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": f"grant={session_grant}".encode(),
    })

    with pytest.raises(HTTPException) as exc:
        await public.renew_publication_view_grant("share", request)

    assert exc.value.status_code == 410


@pytest.mark.asyncio
async def test_post_rollout_renewal_emits_one_bounded_grant_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from starlette.requests import Request
    from app.api.routes import public

    now = 1_000_000.0
    monkeypatch.setattr(public.time, "time", lambda: now)
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    monkeypatch.setattr(public.settings, "publication_view_grant_emit_legacy", False)
    session_grant = public._make_bounded_view_grant("share")

    async def resolved(*_args, **_kwargs):
        return {"slug": "share"}

    monkeypatch.setattr(public, "_resolve_with_access", resolved)
    request = Request({
        "type": "http", "method": "POST", "path": "/", "headers": [],
        "query_string": f"grant={session_grant}".encode(),
    })

    renewed = await public.renew_publication_view_grant("share", request)

    assert len(renewed["view_grant"].split(".")) == 3
    assert renewed["view_grant_session"] == renewed["view_grant"]
    assert renewed["expires_in"] == 600
    assert renewed["session_expires_in"] == 3600


@pytest.mark.asyncio
async def test_legacy_view_grant_cannot_be_promoted_to_a_longer_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.api.routes import public

    now = 1_000_000
    monkeypatch.setattr(public.time, "time", lambda: float(now))
    monkeypatch.setattr(public.settings, "publication_view_grant_ttl_secs", 600)
    monkeypatch.setattr(public.settings, "publication_view_grant_session_secs", 3600)
    signature = hmac.new(
        public.settings.system_hmac_secret.encode(),
        f"grant:share:{now}".encode(),
        hashlib.sha256,
    ).hexdigest()
    old_grant = f"{now}.{signature}"
    now += 601
    resolve_called = False

    async def fake_resolve(slug, request, increment_view=True, enforce_view_cap=True):
        nonlocal resolve_called
        resolve_called = True
        return {"slug": slug}

    monkeypatch.setattr(public, "_resolve_with_access", fake_resolve)
    request = Request({
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [],
        "query_string": f"grant={old_grant}".encode(),
    })

    with pytest.raises(HTTPException) as exc:
        await public.renew_publication_view_grant("share", request)

    assert exc.value.status_code == 404
    assert resolve_called is False


@pytest.mark.asyncio
async def test_asset_response_heads_then_streams_without_buffering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.responses import StreamingResponse
    from app.api.routes import assets

    calls: list[tuple] = []

    def fake_head(key):
        calls.append(("head", key))
        return {"ContentLength": 5}

    def fake_stream(key, *, max_bytes):
        calls.append(("stream", key, max_bytes))
        yield b"im"
        yield b"age"

    def unexpected_buffer(*_args, **_kwargs):
        raise AssertionError("image responses must not buffer the full object")

    monkeypatch.setattr(assets.file_service, "head_object", fake_head)
    monkeypatch.setattr(assets.file_service, "iter_object_chunks", fake_stream)
    monkeypatch.setattr(assets.file_service, "get_object_bytes", unexpected_buffer)

    response = await assets.image_asset_response(
        {
            "id": uuid.uuid4(),
            "s3_key": "team/.akb-assets/id/image.png",
            "mime_type": "image/png",
            "size_bytes": 5,
        }
    )

    assert isinstance(response, StreamingResponse)
    assert b"".join([chunk async for chunk in response.body_iterator]) == b"image"
    assert calls == [
        ("head", "team/.akb-assets/id/image.png"),
        (
            "stream",
            "team/.akb-assets/id/image.png",
            assets.asset_service.IMAGE_ASSET_MAX_BYTES,
        ),
    ]
    # `no-cache` is "cache, and revalidate every time", not "do not cache".
    # Authorization still runs on every request; what it buys is a 304 in
    # place of re-sending the object.
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.headers["vary"] == "Authorization"


@pytest.mark.asyncio
async def test_document_asset_claim_rejects_missing_or_cross_vault_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visible = uuid.uuid4()
    foreign = uuid.uuid4()
    captured: dict = {}

    async def fake_claim(_conn, vault_id, file_ids, *, strict):
        captured.update(vault_id=vault_id, file_ids=file_ids, strict=strict)
        return {visible}

    from app.services import asset_service

    monkeypatch.setattr(
        asset_service.vault_files_repo,
        "claim_attachment_references",
        fake_claim,
    )
    vault_id = uuid.uuid4()
    markdown = (
        f"![local](/api/assets/{visible})\n"
        f"![foreign](/api/assets/{foreign})"
    )

    with pytest.raises(AKBError) as exc:
        await claim_document_assets(
            object(), vault_id=vault_id, markdown=markdown,
        )

    assert exc.value.status_code == 422
    assert isinstance(exc.value, ValidationError)
    assert exc.value.code == "unavailable_image_reference"
    assert exc.value.details == {"asset_ids": [str(foreign)]}
    assert captured == {
        "vault_id": vault_id,
        "file_ids": {visible, foreign},
        "strict": True,
    }


@pytest.mark.asyncio
async def test_strict_asset_id_claim_names_every_unavailable_id_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    visible = uuid.uuid4()
    missing = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]

    async def find_visible(_conn, _vault_id, _file_ids, *, strict):
        return {visible}

    monkeypatch.setattr(
        asset_service.vault_files_repo,
        "claim_attachment_references",
        find_visible,
    )

    with pytest.raises(ValidationError, match="unavailable image reference") as exc:
        await asset_service.claim_document_asset_ids(
            object(), vault_id=uuid.uuid4(), asset_ids={visible, *missing},
        )

    assert exc.value.code == "unavailable_image_reference"
    assert exc.value.details == {"asset_ids": sorted(str(i) for i in missing)}


@pytest.mark.asyncio
async def test_document_asset_claim_rejects_only_new_unavailable_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_service

    existing_broken = uuid.uuid4()
    newly_missing = uuid.uuid4()

    async def find_none(_conn, _vault_id, _file_ids, *, strict):
        assert strict is False
        return set()

    monkeypatch.setattr(
        asset_service.vault_files_repo,
        "claim_attachment_references",
        find_none,
    )
    previous = f"![old](/api/assets/{existing_broken})"
    assert await claim_document_assets(
        object(),
        vault_id=uuid.uuid4(),
        markdown=previous,
        strict=False,
        previous_markdown=previous,
    ) == set()

    with pytest.raises(AKBError) as exc:
        await claim_document_assets(
            object(),
            vault_id=uuid.uuid4(),
            markdown=previous + f"\n![new](/api/assets/{newly_missing})",
            strict=False,
            previous_markdown=previous,
        )
    assert exc.value.status_code == 422
    # The reference the document already carried is not reported.
    assert exc.value.code == "unavailable_image_reference"
    assert exc.value.details == {"asset_ids": [str(newly_missing)]}


@pytest.mark.asyncio
async def test_discard_route_deletes_only_through_transactional_outbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import assets

    file_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    calls: list[tuple] = []

    class _Transaction:
        async def __aenter__(self):
            calls.append(("tx_enter",))

        async def __aexit__(self, *_args):
            calls.append(("tx_exit",))

    class _Connection:
        def transaction(self):
            return _Transaction()

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_actor(_request, _vault, _user):
        return {"vault_id": vault_id}, "alice", None

    async def fake_delete(_conn, *, vault_id, file_id, created_by):
        calls.append(("delete", vault_id, file_id, created_by))
        return {"id": file_id, "s3_key": "vault/.akb-assets/object"}

    async def fake_state(_conn, *, vault_id, file_id, created_by):
        calls.append(("state", vault_id, file_id, created_by))
        return {
            "id": file_id,
            "s3_key": "vault/.akb-assets/object",
            "upload_state": "confirmed",
            "attachment_claimed_at": None,
        }

    async def fake_enqueue(_conn, key):
        calls.append(("enqueue", key))

    async def fake_get_pool():
        return _Pool()

    monkeypatch.setattr(assets, "resolve_file_write_context", fake_actor)
    monkeypatch.setattr(assets, "get_pool", fake_get_pool)
    monkeypatch.setattr(
        assets.vault_files_repo,
        "find_owned_attachment_for_discard",
        fake_state,
    )
    monkeypatch.setattr(
        assets.vault_files_repo,
        "delete_unclaimed_attachment",
        fake_delete,
    )
    monkeypatch.setattr(assets, "enqueue_delete", fake_enqueue)

    response = await assets.discard_document_image(
        object(), "vault", str(file_id), SimpleNamespace(),
    )

    assert response == {"discarded": True}
    assert calls == [
        ("tx_enter",),
        ("state", vault_id, file_id, "alice"),
        ("delete", vault_id, file_id, "alice"),
        ("enqueue", "vault/.akb-assets/object"),
        ("tx_exit",),
    ]


@pytest.mark.asyncio
async def test_discard_route_reports_non_disclosing_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes import assets

    vault_id = uuid.uuid4()

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_actor(_request, _vault, _user):
        return {"vault_id": vault_id}, "alice", None

    async def fake_state(*_args, **_kwargs):
        return None

    async def fake_get_pool():
        return _Pool()

    monkeypatch.setattr(assets, "resolve_file_write_context", fake_actor)
    monkeypatch.setattr(assets, "get_pool", fake_get_pool)
    monkeypatch.setattr(
        assets.vault_files_repo,
        "find_owned_attachment_for_discard",
        fake_state,
    )

    response = await assets.discard_document_image(
        object(), "vault", str(uuid.uuid4()), SimpleNamespace(),
    )

    assert response == {"discarded": False}


@pytest.mark.asyncio
async def test_regular_file_confirm_rejects_attachment_before_storage_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The generic File confirm endpoint must not mutate editor assets."""
    from app.services import file_service

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    async def fake_lease(_conn, _vault_id, _file_id):
        # The repository predicate excludes kind='attachment'.
        return None

    storage_touched = False

    def unexpected_head(_key):
        nonlocal storage_touched
        storage_touched = True
        raise AssertionError("attachment storage must not be touched")

    monkeypatch.setattr(file_service, "get_pool", fake_get_pool)
    monkeypatch.setattr(file_service, "measurement_enabled", lambda: False)
    monkeypatch.setattr(
        file_service.vault_files_repo,
        "lease_file_upload_confirmation",
        fake_lease,
    )
    monkeypatch.setattr(file_service.vault_files_repo, "find_by_id_for_update", fake_lease)
    monkeypatch.setattr(file_service.s3_adapter, "head", unexpected_head)

    with pytest.raises(NotFoundError):
        await file_service.FileService().confirm_upload(
            uuid.uuid4(), str(uuid.uuid4()), actor_id="tester",
        )

    assert storage_touched is False


@pytest.mark.parametrize("arm", ["document_id", "native_document_id"])
@pytest.mark.asyncio
async def test_sync_references_retains_previous_and_publishes_current(arm) -> None:
    """The same sequence runs for either arm, against that arm's column.

    Parametrized rather than duplicated: the Native arm regressed precisely
    because its half of this behaviour did not exist, and a test that only ever
    exercised `document_id` could not notice.
    """
    from app.repositories import vault_files_repo
    from app.repositories.vault_files_repo import DocumentAssetOwner

    document_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    retain_until = datetime.now(timezone.utc)
    calls: list[tuple[str, tuple]] = []

    class _Connection:
        async def execute(self, sql, *args):
            calls.append((" ".join(sql.split()), args))

    owner = DocumentAssetOwner(vault_id=vault_id, **{arm: document_id})
    await vault_files_repo.sync_document_asset_references(
        _Connection(),
        owner=owner,
        document_path="new/doc.md",
        commit_hash="b" * 40,
        asset_ids={asset_id},
        retain_until=retain_until,
        previous_commit="a" * 40,
        previous_path="old/doc.md",
    )

    assert len(calls) == 4
    assert "SELECT live.vault_id" in calls[0][0]
    assert calls[0][1][2:4] == ("old/doc.md", "a" * 40)
    assert "DELETE FROM document_asset_refs" in calls[1][0]
    assert "INSERT INTO document_asset_refs" in calls[2][0]
    assert "INSERT INTO document_asset_revision_refs" in calls[3][0]
    assert calls[3][1][1:4] == ("new/doc.md", "b" * 40, [asset_id])

    # Every statement that selects the document's own rows must do so through
    # the arm it was given, and never through the other one.
    other = "native_document_id" if arm == "document_id" else "document_id"
    for sql, args in calls[:3]:
        assert f"live.{arm}" in sql or f" {arm} =" in sql or f"({arm}," in sql, sql
        assert f"live.{other}" not in sql and f" {other} =" not in sql, sql
        assert args[0] == document_id


@pytest.mark.asyncio
async def test_a_document_asset_owner_names_exactly_one_arm() -> None:
    """Neither column and both columns are equally meaningless."""
    from app.repositories.vault_files_repo import DocumentAssetOwner

    vault_id = uuid.uuid4()
    with pytest.raises(ValueError):
        DocumentAssetOwner(vault_id=vault_id)
    with pytest.raises(ValueError):
        DocumentAssetOwner(
            vault_id=vault_id,
            document_id=uuid.uuid4(),
            native_document_id=uuid.uuid4(),
        )
    native = DocumentAssetOwner(vault_id=vault_id, native_document_id=uuid.uuid4())
    assert native.column == "native_document_id"
    assert native.document_key == native.native_document_id


@pytest.mark.asyncio
async def test_private_asset_lookup_carries_live_owner_and_revision_scope() -> None:
    from app.repositories import vault_files_repo

    file_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    captured: dict = {}

    class _Connection:
        async def fetchrow(self, sql, *args):
            captured.update(sql=" ".join(sql.split()), args=args)
            return None

    result = await vault_files_repo.find_authorized_attachment(
        _Connection(),
        vault_id=vault_id,
        file_id=file_id,
        created_by="alice",
        document_path="notes/weekly.md",
        commit_prefix="abcdef1",
    )

    assert result is None
    assert "document_asset_refs live" in captured["sql"]
    assert "document_asset_revision_refs rev" in captured["sql"]
    assert "rev.retain_until > NOW()" in captured["sql"]
    assert captured["args"] == (
        file_id, vault_id, "alice", "notes/weekly.md", "abcdef1",
        timedelta(hours=vault_files_repo.settings.document_asset_unclaimed_ttl_hours),
    )


@pytest.mark.asyncio
async def test_private_preview_uses_the_delegated_upload_actor(monkeypatch) -> None:
    from app.api.routes import assets

    file_id = uuid.uuid4()
    vault_id = uuid.uuid4()
    captured: dict = {}

    class _Acquire:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_access(*_args, **_kwargs):
        return {"vault_id": vault_id}

    async def fake_actor(request, vault, user):
        assert vault == "team"
        return "delegated-human"

    actors: list[str] = []

    async def fake_find(_conn, **kwargs):
        actors.append(kwargs["created_by"])
        captured.update(kwargs)
        if kwargs["created_by"] == "service":
            return None
        return {"id": file_id, "s3_key": "key", "size_bytes": 1}

    async def fake_response(row, *, request=None):
        return row

    async def fake_pool():
        return _Pool()

    monkeypatch.setattr(assets, "check_vault_access", fake_access)
    monkeypatch.setattr(assets, "resolve_file_read_actor", fake_actor)
    monkeypatch.setattr(assets, "get_pool", fake_pool)
    monkeypatch.setattr(assets.vault_files_repo, "find_authorized_attachment", fake_find)
    monkeypatch.setattr(assets, "image_asset_response", fake_response)

    request = SimpleNamespace(headers={"x-akb-delegated-authorization": "Bearer session"})
    result = await assets.read_document_image(
        request,
        str(file_id),
        vault="team",
        document=None,
        commit=None,
        user=SimpleNamespace(user_id="service", username="service"),
    )

    assert result["id"] == file_id
    assert captured["created_by"] == "delegated-human"
    assert actors == ["service", "delegated-human"]


@pytest.mark.asyncio
async def test_claimed_private_image_does_not_require_delegated_writer(monkeypatch) -> None:
    """A delegated header must not downgrade an ordinary reader path."""
    from app.api.routes import assets

    file_id = uuid.uuid4()
    vault_id = uuid.uuid4()

    class _Acquire:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_access(*_args, **_kwargs):
        return {"vault_id": vault_id}

    async def unexpected_actor(*_args):
        raise AssertionError("a claimed image must not require writer delegation")

    async def fake_find(_conn, **kwargs):
        assert kwargs["created_by"] == "reader-service"
        return {"id": file_id, "s3_key": "key", "size_bytes": 1}

    async def fake_response(row, *, request=None):
        return row

    async def fake_pool():
        return _Pool()

    monkeypatch.setattr(assets, "check_vault_access", fake_access)
    monkeypatch.setattr(assets, "resolve_file_read_actor", unexpected_actor)
    monkeypatch.setattr(assets, "get_pool", fake_pool)
    monkeypatch.setattr(assets.vault_files_repo, "find_authorized_attachment", fake_find)
    monkeypatch.setattr(assets, "image_asset_response", fake_response)

    result = await assets.read_document_image(
        SimpleNamespace(headers={"x-akb-delegated-authorization": "Bearer session"}),
        str(file_id),
        vault="team",
        document=None,
        commit=None,
        user=SimpleNamespace(user_id="service", username="reader-service"),
    )

    assert result["id"] == file_id


@pytest.mark.asyncio
async def test_asset_gc_deletes_metadata_and_enqueues_object_in_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import asset_gc_worker

    calls: list[tuple] = []

    class _Transaction:
        async def __aenter__(self):
            calls.append(("tx_enter",))

        async def __aexit__(self, *_args):
            calls.append(("tx_exit",))

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def execute(self, sql, *args):
            calls.append(("execute", " ".join(sql.split()), args))

        async def fetch(self, sql, *_args):
            calls.append(("fetch", " ".join(sql.split())))
            return [
                {
                    "id": uuid.uuid4(),
                    "s3_key": "vault/.akb-assets/old/image.png",
                    "kind": "attachment",
                    "upload_state": "confirmed",
                },
            ]

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    async def fake_enqueue(_conn, key):
        calls.append(("enqueue", key))

    monkeypatch.setattr(asset_gc_worker, "get_pool", fake_get_pool)
    monkeypatch.setattr(asset_gc_worker, "enqueue_delete", fake_enqueue)

    assert await asset_gc_worker.collect_once() == 1
    assert calls[0] == ("tx_enter",)
    assert ("enqueue", "vault/.akb-assets/old/image.png") in calls
    expiry_call = next(call for call in calls if call[0] == "execute")
    assert "ORDER BY retain_until LIMIT $1 FOR UPDATE SKIP LOCKED" in expiry_call[1]
    assert expiry_call[2] == (asset_gc_worker.REVISION_EXPIRE_BATCH_SIZE,)
    candidate_sql = next(call[1] for call in calls if call[0] == "fetch")
    assert "hash_verified_at IS NOT NULL" not in candidate_sql
    assert "vf.kind = 'file'" in candidate_sql
    assert "vf.upload_state = 'pending'" in candidate_sql
    assert calls[-1] == ("tx_exit",)


@pytest.mark.asyncio
async def test_pending_upload_delete_schedules_post_put_reconciliation() -> None:
    from app.services import s3_delete_worker

    calls: list[tuple[str, int]] = []

    class _Connection:
        async def fetchval(self, _sql, key, delay_seconds):
            calls.append((key, delay_seconds))
            return len(calls)

    await s3_delete_worker.enqueue_pending_upload_delete(
        _Connection(), "vault/file.bin",
    )

    assert calls == [
        ("vault/file.bin", 0),
        (
            "vault/file.bin",
            s3_delete_worker.PENDING_UPLOAD_DELETE_RECHECK_SECONDS,
        ),
    ]


@pytest.mark.parametrize("referenced", [False, True])
@pytest.mark.asyncio
async def test_s3_delete_worker_rechecks_live_key_under_shared_lock(
    monkeypatch: pytest.MonkeyPatch,
    referenced: bool,
) -> None:
    from app.services import s3_delete_worker

    calls: list[tuple] = []
    claimed = False

    class _Transaction:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *_args):
            return None

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def fetchval(self, sql, key):
            assert "SELECT EXISTS" in sql
            calls.append(("referenced", key))
            return referenced

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_get_pool():
        return _Pool()

    async def fake_claim(_conn, limit=s3_delete_worker.BATCH_SIZE):
        nonlocal claimed
        calls.append(("claim",))
        if claimed:
            return []
        claimed = True
        return [{"id": 7, "s3_key": "vault/shared.bin", "retry_count": 0}]

    async def fake_lock(_conn, key):
        calls.append(("lock", key))
        return True

    async def fake_unlock(_conn, key):
        calls.append(("unlock", key))

    async def fake_success(_conn, outbox_id):
        calls.append(("success", outbox_id))

    def fake_delete(key):
        calls.append(("delete", key))

    monkeypatch.setattr(s3_delete_worker, "get_pool", fake_get_pool)
    monkeypatch.setattr(s3_delete_worker, "_claim_batch", fake_claim)
    monkeypatch.setattr(s3_delete_worker, "_mark_success", fake_success)
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "try_lock_s3_key_for_cleanup",
        fake_lock,
    )
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "unlock_s3_key_after_cleanup",
        fake_unlock,
    )
    monkeypatch.setattr(s3_delete_worker.s3_adapter, "delete", fake_delete)

    assert await s3_delete_worker._process_deletes_once() == 1
    assert calls[:3] == [
        ("claim",),
        ("lock", "vault/shared.bin"),
        ("referenced", "vault/shared.bin"),
    ]
    if referenced:
        assert ("delete", "vault/shared.bin") not in calls
    else:
        assert calls[3] == ("delete", "vault/shared.bin")
    assert ("success", 7) in calls
    assert ("unlock", "vault/shared.bin") in calls


@pytest.mark.asyncio
async def test_s3_delete_worker_keeps_remote_io_outside_transactions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import s3_delete_worker

    transaction_depth = 0
    claimed = False

    class _Transaction:
        async def __aenter__(self):
            nonlocal transaction_depth
            transaction_depth += 1

        async def __aexit__(self, *_args):
            nonlocal transaction_depth
            transaction_depth -= 1

    class _Connection:
        def transaction(self):
            return _Transaction()

        async def fetchval(self, sql, *_args):
            if "SELECT EXISTS" in sql:
                return False
            return True

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_pool():
        return _Pool()

    async def fake_claim(_conn, limit=s3_delete_worker.BATCH_SIZE):
        nonlocal claimed
        if claimed:
            return []
        claimed = True
        return [{"id": 1, "s3_key": "vault/slow.bin", "retry_count": 0}]

    async def noop(*_args, **_kwargs):
        return None

    async def fake_lock(*_args, **_kwargs):
        return True

    def fake_delete(_key):
        assert transaction_depth == 0

    monkeypatch.setattr(s3_delete_worker, "get_pool", fake_pool)
    monkeypatch.setattr(s3_delete_worker, "_claim_batch", fake_claim)
    monkeypatch.setattr(s3_delete_worker, "_mark_success", noop)
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "try_lock_s3_key_for_cleanup",
        fake_lock,
    )
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "unlock_s3_key_after_cleanup",
        noop,
    )
    monkeypatch.setattr(s3_delete_worker.s3_adapter, "delete", fake_delete)

    assert await s3_delete_worker._process_deletes_once() == 1


@pytest.mark.asyncio
async def test_s3_delete_worker_continues_when_failure_recording_also_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import s3_delete_worker

    rows = [
        {"id": 1, "s3_key": "vault/first.bin", "retry_count": 0},
        {"id": 2, "s3_key": "vault/second.bin", "retry_count": 0},
    ]
    deletes: list[str] = []

    class _Connection:
        def transaction(self):
            class _Transaction:
                async def __aenter__(self):
                    return None

                async def __aexit__(self, *_args):
                    return None

            return _Transaction()

        async def fetchval(self, sql, *_args):
            if "SELECT EXISTS" in sql:
                return False
            return True

    class _Acquire:
        async def __aenter__(self):
            return _Connection()

        async def __aexit__(self, *_args):
            return None

    class _Pool:
        def acquire(self):
            return _Acquire()

    async def fake_pool():
        return _Pool()

    async def fake_claim(_conn, limit=s3_delete_worker.BATCH_SIZE):
        if not rows:
            return []
        if limit == 1:
            return [rows.pop(0)]
        claimed = list(rows)
        rows.clear()
        return claimed

    async def noop(*_args, **_kwargs):
        return None

    async def fake_lock(*_args, **_kwargs):
        return True

    async def broken_mark_failure(*_args, **_kwargs):
        raise ConnectionError("outcome connection closed")

    def fake_delete(key):
        deletes.append(key)
        if key.endswith("first.bin"):
            raise TimeoutError("object store timeout")

    monkeypatch.setattr(s3_delete_worker, "get_pool", fake_pool)
    monkeypatch.setattr(s3_delete_worker, "_claim_batch", fake_claim)
    monkeypatch.setattr(s3_delete_worker, "_mark_success", noop)
    monkeypatch.setattr(s3_delete_worker, "_mark_failure", broken_mark_failure)
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "try_lock_s3_key_for_cleanup",
        fake_lock,
    )
    monkeypatch.setattr(
        s3_delete_worker.vault_files_repo,
        "unlock_s3_key_after_cleanup",
        noop,
    )
    monkeypatch.setattr(s3_delete_worker.s3_adapter, "delete", fake_delete)

    assert await s3_delete_worker._process_deletes_once() == 1
    assert deletes == ["vault/first.bin", "vault/second.bin"]


# --- revalidation: keep the bytes off the wire, keep the decision on it ---


class _IfNoneMatchRequest:
    def __init__(self, value: str | None):
        self.headers = {} if value is None else {"if-none-match": value}


@pytest.mark.asyncio
async def test_a_matching_validator_answers_304_without_touching_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A revalidation that ends in 304 has no reason to cost an object HEAD.

    This is the whole point of the change: document inline images re-render
    constantly, and every one of those renders used to re-transfer the object
    through this process."""
    from app.api.routes import assets

    def _never_head(*_a, **_k):
        raise AssertionError("a 304 must not reach the object store")

    def _never_stream(*_a, **_k):
        raise AssertionError("a 304 must not stream a body")

    monkeypatch.setattr(assets.file_service, "head_object", _never_head)
    monkeypatch.setattr(assets.file_service, "iter_object_chunks", _never_stream)

    digest = "a" * 64
    response = await assets.image_asset_response(
        {
            "id": uuid.uuid4(),
            "s3_key": "team/.akb-assets/id/image.png",
            "mime_type": "image/png",
            "size_bytes": 5,
            "content_hash": digest,
        },
        request=_IfNoneMatchRequest(f'"{digest}"'),
    )

    assert response.status_code == 304
    assert response.headers["etag"] == f'"{digest}"'
    assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.asyncio
async def test_a_stale_validator_still_sends_the_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The validator is the content digest, so a mismatch means different
    bytes — and different bytes must be sent."""
    from app.api.routes import assets

    monkeypatch.setattr(
        assets.file_service, "head_object", lambda _k: {"ContentLength": 5},
    )

    def _stream(_key, max_bytes=None):
        async def _gen():
            yield b"image"
        return _gen()

    monkeypatch.setattr(assets.file_service, "iter_object_chunks", _stream)

    response = await assets.image_asset_response(
        {
            "id": uuid.uuid4(),
            "s3_key": "team/.akb-assets/id/image.png",
            "mime_type": "image/png",
            "size_bytes": 5,
            "content_hash": "b" * 64,
        },
        request=_IfNoneMatchRequest('"' + "a" * 64 + '"'),
    )

    assert response.status_code == 200
    assert response.headers["etag"] == '"' + "b" * 64 + '"'


@pytest.mark.asyncio
async def test_an_asset_without_a_digest_carries_no_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No digest, no ETag — and therefore no 304 path to get wrong."""
    from app.api.routes import assets

    monkeypatch.setattr(
        assets.file_service, "head_object", lambda _k: {"ContentLength": 5},
    )

    def _stream(_key, max_bytes=None):
        async def _gen():
            yield b"image"
        return _gen()

    monkeypatch.setattr(assets.file_service, "iter_object_chunks", _stream)

    response = await assets.image_asset_response(
        {
            "id": uuid.uuid4(),
            "s3_key": "team/.akb-assets/id/image.png",
            "mime_type": "image/png",
            "size_bytes": 5,
        },
        request=_IfNoneMatchRequest('"anything"'),
    )

    assert response.status_code == 200
    assert "etag" not in {k.lower() for k in response.headers}


@pytest.mark.parametrize(
    "header,etag,expected",
    [
        ('"abc"', '"abc"', True),
        ('W/"abc"', '"abc"', True),
        ('"abc"', 'W/"abc"', True),
        ('*', '"abc"', True),
        ('"abc", "def"', '"def"', True),
        ('"abc"', '"def"', False),
        (None, '"abc"', False),
        ('"abc"', None, False),
        ('', '"abc"', False),
    ],
)
def test_validator_comparison_follows_the_spec(header, etag, expected) -> None:
    """A browser may send a list, a weak validator, or `*`. Getting this
    wrong in the permissive direction serves a stale image; in the strict
    direction it just costs bytes."""
    from app.api.routes import assets

    assert assets._etag_matches(header, etag) is expected
