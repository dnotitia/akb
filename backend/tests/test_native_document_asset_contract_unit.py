"""Parsing contract; transactional proofs live in concurrency tests."""

import uuid

import pytest

from app.exceptions import ValidationError
from app.services import asset_service
from app.services.native_document_assets import image_ids, publish


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", ["inline", "reference", "metadata", "code", "empty"])
async def test_native_asset_plan_matches_rendered_body(shape):
    asset = uuid.uuid4()
    url = f"/api/assets/{asset}"
    payload = {
        "inline": f"![photo]({url})",
        "reference": f"![photo][image]\n\n[image]: {url}",
        "metadata": f"---\nsummary: '![photo]({url})'\n---\nno image",
        "code": f"`![photo]({url})`",
        "empty": "",
    }[shape]
    assert await image_ids(payload) == ({asset} if shape in {"inline", "reference"} else set())


@pytest.mark.asyncio
async def test_publish_names_only_the_newly_referenced_unavailable_images(monkeypatch):
    kept_broken, available = uuid.uuid4(), uuid.uuid4()
    missing = [uuid.uuid4(), uuid.uuid4()]

    async def find_available(_conn, *, vault_id, asset_ids, strict):
        assert strict is False
        return {available}

    monkeypatch.setattr(asset_service, "claim_document_asset_ids", find_available)

    with pytest.raises(ValidationError, match="unavailable image reference") as exc:
        await publish(
            object(),
            namespace_id=uuid.uuid4(),
            resource_id=uuid.uuid4(),
            path="notes/a.md",
            revision_id="r2",
            asset_ids={kept_broken, available, *missing},
            previous_ids={kept_broken},
        )

    assert exc.value.status_code == 422
    assert exc.value.code == "unavailable_image_reference"
    assert exc.value.details == {"asset_ids": sorted(str(i) for i in missing)}
