"""Phase 9 publishing tests: token security, state machine, metadata limits,
compliance gates, OAuth state, signed URLs, webhooks, and the mocked
end-to-end publication flow (never touching a real platform)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from app.core.config import Settings, get_settings
from app.models.publishing import (
    Publication,
    PublishingAccount,
    PublishingPackage,
)
from app.models.video import (
    VideoApproval,
    VideoProject,
    VideoRenderJob,
    VideoRenderOutput,
)
from app.services.publishing import worker as worker_module
from app.services.publishing.compliance import evaluate_package
from app.services.publishing.crypto import TokenCipher
from app.services.publishing.errors import PublishingError
from app.services.publishing.media import build_signed_media_url, verify_signed_media_url
from app.services.publishing.monitoring import (
    ALLOWED_TRANSITIONS,
    can_transition,
    transition,
)
from app.services.publishing.oauth.state import consume_oauth_session, create_oauth_session
from app.services.publishing.packaging import (
    disclosure_payload_for,
    merge_metadata,
    utf16_len,
    validate_metadata,
)
from app.services.publishing.providers.base import PublishResult, StatusResult
from app.services.publishing.scheduling import (
    local_to_utc,
    utc_to_local,
    validate_timezone,
)
from app.services.publishing.webhooks import compute_signature, verify_webhook_signature
from sqlalchemy import select


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


# --------------------------------------------------------------------- fakes
class FakeYouTubeProvider:
    """Deterministic YouTube stand-in — records calls, never hits the network."""

    def __init__(self) -> None:
        self.publish_calls = 0
        self.poll_states: list[str] = ["PLATFORM_PROCESSING", "PUBLISHED"]
        self.fail_next = False

    async def publish(self, request: Any, tokens: dict[str, Any], http: Any) -> PublishResult:
        self.publish_calls += 1
        if self.fail_next:
            self.fail_next = False
            raise PublishingError(
                "Quota exceeded.",
                status_code=429,
                code="quota_exceeded",
                retryable=True,
            )
        return PublishResult(
            state="UPLOADED_TO_PLATFORM",
            remote_id="yt-mock-001",
            remote_url="https://www.youtube.com/watch?v=yt-mock-001",
            provider_status="uploaded",
            raw={"upload": "ok"},
        )

    async def poll(
        self, ref: str, tokens: dict[str, Any], http: Any, *, kind: str = ""
    ) -> StatusResult:
        state = self.poll_states.pop(0) if self.poll_states else "PUBLISHED"
        return StatusResult(
            state=state,
            remote_id=ref,
            remote_url="https://www.youtube.com/watch?v=yt-mock-001",
            provider_status=state,
            message=f"mock reports {state}",
        )


# ------------------------------------------------------------------- helpers
async def seed_longform(app: Any) -> dict[str, Any]:
    """Approved documentary with final master render + real media file."""
    settings: Settings = app.state.settings
    media_rel = "publishing-tests/source.mp4"
    media_path = Path(settings.video_storage_root) / media_rel
    media_path.parent.mkdir(parents=True, exist_ok=True)
    media_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128)
    now = _utcnow()
    project_id = uuid.uuid4()
    job_id = uuid.uuid4()
    # Real upstream rows: foreign keys are enforced in tests as in Postgres.
    from tests.test_video_editing import seed_video_fixture

    upstream = await seed_video_fixture(app, scene_count=1)
    async with app.state.database.session_factory() as session:
        session.add(
            VideoProject(
                id=project_id,
                script_project_id=upstream["script_project_id"],
                script_version_id=upstream["script_version_id"],
                title="Publishing test documentary",
                status="approved",
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            VideoApproval(
                id=uuid.uuid4(),
                video_project_id=project_id,
                action="approve",
                note="human final approval",
                created_at=now,
            )
        )
        session.add(
            VideoRenderJob(
                id=job_id,
                video_project_id=project_id,
                job_type="final",
                status="completed",
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            VideoRenderOutput(
                id=uuid.uuid4(),
                render_job_id=job_id,
                video_project_id=project_id,
                output_kind="master",
                storage_key=media_rel,
                content_type="video/mp4",
                size_bytes=media_path.stat().st_size,
                sha256="a" * 64,
                duration_seconds=12.0,
                created_at=now,
            )
        )
        await session.commit()
    return {"project_id": project_id, "media_key": media_rel}


async def seed_account(app: Any, *, platform: str = "youtube") -> uuid.UUID:
    settings: Settings = app.state.settings
    cipher = TokenCipher(settings)
    now = _utcnow()
    account_id = uuid.uuid4()
    scopes = ["https://www.googleapis.com/auth/youtube.upload"] if platform == "youtube" else []
    async with app.state.database.session_factory() as session:
        session.add(
            PublishingAccount(
                id=account_id,
                platform=platform,
                platform_account_id=f"acc-{platform}-{uuid.uuid4().hex[:8]}",
                display_name="Test Channel",
                account_type="channel",
                granted_scopes=scopes,
                encrypted_token=cipher.seal(
                    {
                        "access_token": "mock-access-token-value",
                        "refresh_token": "mock-refresh-token-value",
                        "expires_in": 3600,
                    }
                ),
                token_expires_at=now + timedelta(hours=1),
                token_status="authenticated",
                refresh_state="refreshable",
                connected_at=now,
                revocation_state="active",
            )
        )
        await session.commit()
    return account_id


async def seed_platform_profiles(app: Any) -> None:
    """Mirror of the Alembic seed (tests build schema via metadata.create_all)."""
    from app.models.publishing import PublishingPlatformProfile

    verified = datetime(2026, 12, 10, 0, 0, 0)
    rows = [
        PublishingPlatformProfile(
            platform="youtube",
            display_name="YouTube",
            spec={
                "limits": {
                    "title_max_chars": 100,
                    "description_max_bytes": 5000,
                    "tags_max_chars": 500,
                    "category_id_required": True,
                    "quota_insert_per_day": 100,
                },
                "privacy_values": ["private", "unlisted", "public"],
                "schedule": {"field": "status.publishAt", "requires_private": True},
                "disclosure_field": "status.containsSyntheticMedia",
            },
            documentation_url="https://developers.google.com/youtube/v3/docs/videos/insert",
            last_verified=verified,
            updated_at=verified,
        ),
        PublishingPlatformProfile(
            platform="instagram",
            display_name="Instagram",
            spec={
                "limits": {"caption_max_chars": 2200, "hashtags_max": 30, "mentions_max": 20},
                "quota": {"posts_per_24h": 100},
            },
            documentation_url="https://developers.facebook.com/docs/instagram-platform/content-publishing/",
            last_verified=verified,
            updated_at=verified,
        ),
        PublishingPlatformProfile(
            platform="tiktok",
            display_name="TikTok",
            spec={
                "limits": {"title_max_utf16": 2200},
                "flow": {"privacy_values": ["SELF_ONLY", "PUBLIC_TO_EVERYONE"]},
                "quota": {"video_init_per_min": 6, "status_fetch_per_min": 30},
            },
            documentation_url="https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post",
            last_verified=verified,
            updated_at=verified,
        ),
    ]
    async with app.state.database.session_factory() as session:
        session.add_all(rows)
        await session.commit()


async def seed_draft_publication(app: Any) -> uuid.UUID:
    """Package + APPROVED publication without going through the API."""
    now = _utcnow()
    package_id = uuid.uuid4()
    publication_id = uuid.uuid4()
    account_id = await seed_account(app)
    async with app.state.database.session_factory() as session:
        session.add(
            PublishingPackage(
                id=package_id,
                source_type="longform",
                source_project_id=uuid.uuid4(),
                content_type="documentary",
                title="Direct seeded package",
                description="Seeded for scheduling tests",
                media_storage_key="publishing-tests/source.mp4",
                status="approved",
                created_at=now,
            )
        )
        await session.flush()
        session.add(
            Publication(
                id=publication_id,
                package_id=package_id,
                account_id=account_id,
                platform="youtube",
                content_type="documentary",
                state="APPROVED",
                idempotency_key=f"seed:{publication_id}",
                created_at=now,
            )
        )
        await session.commit()
    return publication_id


async def make_worker(app: Any, fake: FakeYouTubeProvider) -> worker_module.PublishingWorkerLoop:
    worker_module.PROVIDERS["youtube"] = fake
    return worker_module.PublishingWorkerLoop(
        app.state.settings,
        app.state.database.session_factory,
        worker_id="test-worker",
    )


async def _set_available_past(app: Any, publication_id: uuid.UUID) -> None:
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        publication.available_at = _utcnow() - timedelta(seconds=1)
        publication.lease_until = None
        publication.worker_id = None
        await session.commit()


# ---------------------------------------------------------------- security
async def test_admin_guard_blocks_publishing_without_token(client: Any) -> None:
    response = await client.get("/api/v1/publishing/dashboard")
    assert response.status_code == 401


async def test_token_cipher_roundtrip_and_production_guard() -> None:
    settings = get_settings()
    cipher = TokenCipher(settings)
    sealed = cipher.seal({"access_token": "secret-value-123"})
    assert "secret-value-123" not in sealed
    assert cipher.open(sealed)["access_token"] == "secret-value-123"

    strict = Settings(
        environment="production",
        database_url="postgresql+asyncpg://localhost/db",
        redis_url="redis://localhost:6379/0",
        admin_api_token=__import__("pydantic").SecretStr("prod-admin-token-0123456789abcdef"),
    )
    try:
        TokenCipher(strict)
    except ValueError as exc:
        assert "publishing_token_encryption_key" in str(exc)
    else:
        raise AssertionError("production must require an explicit encryption key")


async def test_account_status_never_exposes_tokens(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    await seed_account(app)
    response = await client.get("/api/v1/publishing/accounts", headers=admin_headers)
    assert response.status_code == 200
    body = response.text
    assert "mock-access-token-value" not in body
    assert "mock-refresh-token-value" not in body
    assert "encrypted_token" not in body
    payload = response.json()["data"]["items"][0]
    assert payload["token_status"] == "authenticated"
    assert payload["publishing_eligible"] is True


async def test_webhook_signature_verification() -> None:
    settings = get_settings()
    body = b'{"event_type":"video.publish.success","data":{"publication_id":"x"}}'
    signature = compute_signature(settings, "youtube", body)
    assert verify_webhook_signature(settings, "youtube", body, f"sha256={signature}")
    assert verify_webhook_signature(settings, "youtube", body, signature)
    assert not verify_webhook_signature(settings, "youtube", body + b" ", signature)
    assert not verify_webhook_signature(settings, "instagram", body, signature)


async def test_webhook_endpoint_enforces_signature(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    body = b'{"event_type":"video.publish.success"}'
    bad = await client.post("/api/v1/publishing/webhooks/youtube", content=body)
    assert bad.status_code == 401

    settings = app.state.settings
    good = await client.post(
        "/api/v1/publishing/webhooks/youtube",
        content=body,
        headers={"X-Signature": compute_signature(settings, "youtube", body)},
    )
    assert good.status_code == 200
    assert good.json()["data"]["received"] is True


async def test_signed_media_url_valid_and_expired(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    settings = app.state.settings
    media_path = Path(settings.video_storage_root) / "publishing-tests/media-clip.mp4"
    media_path.parent.mkdir(parents=True, exist_ok=True)
    media_path.write_bytes(b"fake-video-bytes")

    url = build_signed_media_url(settings, "publishing-tests/media-clip.mp4", ttl_seconds=300)
    query = parse_qs(urlparse(url).query)
    key, exp, sig = query["key"][0], query["exp"][0], query["sig"][0]
    assert verify_signed_media_url(settings, key=key, exp=exp, sig=sig)
    assert not verify_signed_media_url(settings, key=key, exp=exp, sig="0" * 64)
    assert not verify_signed_media_url(settings, key="other/key.mp4", exp=exp, sig=sig)
    assert not verify_signed_media_url(settings, key=key, exp="1", sig=sig)

    # Signed media endpoint is exempt from the admin header (providers fetch
    # it with only the signature) but must enforce the signature itself.
    path = urlparse(url).path + "?" + urlparse(url).query
    ok = await client.get(path)
    assert ok.status_code == 200
    assert ok.content == b"fake-video-bytes"

    tampered = await client.get(f"{urlparse(url).path}?key={key}&exp={exp}&sig=" + "0" * 64)
    assert tampered.status_code == 403

    # Expired signature (negative TTL) is rejected.
    expired_url = build_signed_media_url(
        settings, "publishing-tests/media-clip.mp4", ttl_seconds=-10
    )
    expired_query = parse_qs(urlparse(expired_url).query)
    expired = await client.get(
        f"{urlparse(expired_url).path}"
        f"?key={expired_query['key'][0]}&exp={expired_query['exp'][0]}"
        f"&sig={expired_query['sig'][0]}"
    )
    assert expired.status_code == 403


# ------------------------------------------------------------- state machine
async def test_state_machine_valid_and_invalid_transitions(app: Any) -> None:
    publication_id = await seed_draft_publication(app)
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        assert can_transition("DRAFT", "APPROVED")
        assert not can_transition("DRAFT", "PUBLISHED")
        assert not can_transition("PUBLISHED", "UPLOAD_QUEUED")
        assert "REQUIRES_MANUAL_ACTION" in ALLOWED_TRANSITIONS
        with pytest.raises(PublishingError) as exc:
            await transition(session, publication, "PUBLISHED")
        assert exc.value.status_code == 409

        await transition(session, publication, "SCHEDULED_IN_NEURO", reason="unit test")
        await session.commit()
        assert publication.state == "SCHEDULED_IN_NEURO"

    async with app.state.database.session_factory() as session:
        from app.models.publishing import PublicationStateHistory

        rows = (
            await session.scalars(
                select(PublicationStateHistory).where(
                    PublicationStateHistory.publication_id == publication_id
                )
            )
        ).all()
        assert len(rows) == 1
        assert rows[0].from_state == "APPROVED"
        assert rows[0].to_state == "SCHEDULED_IN_NEURO"


# ------------------------------------------------------------------- OAuth
async def test_oauth_state_single_use_and_expiry(app: Any) -> None:
    async with app.state.database.session_factory() as session:
        state_value, _ = await create_oauth_session(
            session,
            platform="youtube",
            redirect_uri="http://localhost/api/v1/publishing/oauth/youtube/callback",
            scopes=["youtube.upload"],
        )
        await session.commit()

        consumed = await consume_oauth_session(session, state=state_value, platform="youtube")
        assert consumed.platform == "youtube"
        await session.commit()

        with pytest.raises(PublishingError) as exc:
            await consume_oauth_session(session, state=state_value, platform="youtube")
        assert exc.value.code in {"oauth_state_used", "oauth_state_replayed"}

        state2, _ = await create_oauth_session(
            session,
            platform="instagram",
            redirect_uri="http://localhost/cb",
            scopes=[],
        )
        from app.models.publishing import OauthSession

        row2 = (
            await session.scalars(select(OauthSession).where(OauthSession.state == state2))
        ).first()
        assert row2 is not None
        row2.expires_at = _utcnow() - timedelta(minutes=1)
        await session.commit()
        with pytest.raises(PublishingError) as exc:
            await consume_oauth_session(session, state=state2, platform="instagram")
        assert exc.value.code in {"oauth_state_expired", "oauth_state_replayed"}


# ---------------------------------------------------------------- metadata
async def test_metadata_validation_limits() -> None:
    yt_issues = validate_metadata(
        "youtube",
        {"title": "x" * 150, "description": "ok", "privacy": "private", "category_id": "28"},
        {"limits": {"title_max_chars": 100, "description_max_bytes": 5000}},
    )
    assert any(i["code"] == "title_too_long" for i in yt_issues)

    angle = validate_metadata(
        "youtube",
        {"title": "bad <title>", "description": "d", "privacy": "private"},
        {},
    )
    assert any(i["code"] == "unsupported_characters" for i in angle)

    long_desc = "a" * 5100
    desc_issues = validate_metadata(
        "youtube",
        {"title": "t", "description": long_desc, "privacy": "private"},
        {},
    )
    assert any(i["code"] == "description_too_long" for i in desc_issues)

    tt_issues = validate_metadata(
        "tiktok",
        {"title": "a" * 2201, "privacy": "SELF_ONLY", "post_mode": "DIRECT_POST"},
        {"flow": {"privacy_values": ["SELF_ONLY", "PUBLIC_TO_EVERYONE"]}},
    )
    assert any(i["code"] == "title_too_long" for i in tt_issues)
    assert utf16_len("a" * 2201) == 2201

    bad_privacy = validate_metadata(
        "tiktok",
        {"title": "ok", "privacy": "PUBLIC", "post_mode": "DIRECT_POST"},
        {"flow": {"privacy_values": ["SELF_ONLY"]}},
    )
    assert any(i["code"] == "invalid_privacy" for i in bad_privacy)

    ig_issues = validate_metadata(
        "instagram",
        {"caption": "hello " + " ".join(f"#tag{i}" for i in range(31))},
        {"limits": {"caption_max_chars": 2200, "hashtags_max": 30}},
    )
    assert any(i["code"] == "too_many_hashtags" for i in ig_issues)


async def test_metadata_merge_user_edits_win() -> None:
    merged = merge_metadata(
        "Base title",
        "Base description",
        content_type="short",
        existing={"tiktok": {"title": "Edited by human"}},
    )
    assert merged["tiktok"]["title"] == "Edited by human"
    assert merged["youtube"]["title"] == "Base title"
    assert "privacy" in merged["youtube"]


async def test_disclosure_mapping_per_platform() -> None:
    required = {"ai_content_decision": "disclosure_required"}
    yt = disclosure_payload_for("youtube", required)
    assert yt == {"contains_synthetic_media": True}
    tt = disclosure_payload_for("tiktok", required)
    assert tt == {"is_aigc": True}
    ig = disclosure_payload_for("instagram", required)
    assert ig == {}
    not_applicable = {"ai_content_decision": "not_applicable"}
    assert disclosure_payload_for("youtube", not_applicable) == {"contains_synthetic_media": False}


# --------------------------------------------------------------- scheduling
async def test_timezone_roundtrip_and_validation() -> None:
    local = datetime(2027, 6, 5, 14, 30)
    utc = local_to_utc(local, "Africa/Nairobi")
    assert utc == datetime(2027, 6, 5, 11, 30)
    assert utc_to_local(utc, "Africa/Nairobi") == local
    assert validate_timezone("Africa/Nairobi") == "Africa/Nairobi"
    with pytest.raises(PublishingError) as exc:
        validate_timezone("Not/AZone")
    assert exc.value.code == "invalid_timezone"


async def test_schedule_publication_api(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    publication_id = await seed_draft_publication(app)
    url = f"/api/v1/publishing/publications/{publication_id}/schedule"

    past = await client.put(
        url,
        json={"scheduled_local": "2020-01-01T10:00:00", "timezone": "Africa/Nairobi"},
        headers=admin_headers,
    )
    assert past.status_code == 400
    assert past.json()["error"]["code"] == "schedule_in_past"

    future_local = (_utcnow() + timedelta(days=2)).replace(microsecond=0)
    ok = await client.put(
        url,
        json={
            "scheduled_local": future_local.isoformat(),
            "timezone": "Africa/Nairobi",
        },
        headers=admin_headers,
    )
    assert ok.status_code == 200
    data = ok.json()["data"]
    assert data["state"] == "SCHEDULED_IN_NEURO"
    # Stored UTC is Nairobi-minus-3 in June/December (EAT is UTC+3 year-round).
    stored = datetime.fromisoformat(data["scheduled_at"])
    assert stored == future_local - timedelta(hours=3)

    # Duplicate schedule within 15 minutes for the same account → 409.
    second_id = await seed_draft_publication(app)
    # Reuse the same account as first publication for conflict semantics.
    async with app.state.database.session_factory() as session:
        first = await session.get(Publication, publication_id)
        second = await session.get(Publication, second_id)
        assert first is not None and second is not None
        second.account_id = first.account_id
        await session.commit()
    conflict = await client.put(
        f"/api/v1/publishing/publications/{second_id}/schedule",
        json={
            "scheduled_local": (future_local + timedelta(minutes=5)).isoformat(),
            "timezone": "Africa/Nairobi",
        },
        headers=admin_headers,
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "schedule_conflict"


# --------------------------------------------------------------- compliance
async def test_compliance_blocks_unapproved_and_unresolved(app: Any) -> None:
    now = _utcnow()
    package_id = uuid.uuid4()
    async with app.state.database.session_factory() as session:
        session.add(
            PublishingPackage(
                id=package_id,
                source_type="longform",
                source_project_id=uuid.uuid4(),
                content_type="documentary",
                title="No approval yet",
                status="draft",
                disclosures={"ai_content_decision": "unresolved"},
                created_at=now,
            )
        )
        await session.commit()

        package = await session.get(PublishingPackage, package_id)
        assert package is not None
        result = await evaluate_package(session, package, platform="youtube")
        assert result.status == "blocked"
        codes = {i.code for i in result.issues}
        assert "video_not_approved" in codes
        assert "final_render_missing" in codes
        assert "disclosure_unresolved" in codes


async def test_compliance_passes_fully_prepared_package(app: Any) -> None:
    seeded = await seed_longform(app)
    now = _utcnow()
    package_id = uuid.uuid4()
    async with app.state.database.session_factory() as session:
        session.add(
            PublishingPackage(
                id=package_id,
                source_type="longform",
                source_project_id=seeded["project_id"],
                content_type="documentary",
                title="Ready package",
                media_storage_key=seeded["media_key"],
                status="draft",
                disclosures={
                    "ai_content_decision": "disclosure_reviewed",
                    "paid_partnership": False,
                    "commercial_confirmed": False,
                    "made_for_kids": False,
                },
                rights={"status": "owned"},
                created_at=now,
            )
        )
        await session.commit()
        package = await session.get(PublishingPackage, package_id)
        assert package is not None
        result = await evaluate_package(session, package, platform="youtube")
        assert result.status in {"approved", "approved_with_qualifications"}, result.as_dict()


# ---------------------------------------------------------------- e2e flow
async def test_full_publish_flow_mocked(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    """15-step e2e with mocked platform responses (never a real post)."""
    fake = FakeYouTubeProvider()
    worker = await make_worker(app, fake)

    # 1. Source content (approved Phase 7 deliverable)
    seeded = await seed_longform(app)
    account_id = await seed_account(app)

    # 2. Prepare package
    prep = await client.post(
        "/api/v1/publishing/content/prepare",
        json={
            "source_type": "longform",
            "source_project_id": str(seeded["project_id"]),
        },
        headers=admin_headers,
    )
    assert prep.status_code == 201, prep.text
    package_id = prep.json()["data"]["id"]

    # 3. Record disclosure decisions (AI + audience)
    disc = await client.patch(
        f"/api/v1/publishing/packages/{package_id}/disclosures",
        json={
            "ai_content_decision": "disclosure_required",
            "made_for_kids": False,
        },
        headers=admin_headers,
    )
    assert disc.status_code == 200

    # 4. Approve package
    approve_pkg = await client.post(
        f"/api/v1/publishing/packages/{package_id}/approve", headers=admin_headers
    )
    assert approve_pkg.status_code == 200
    assert approve_pkg.json()["data"]["status"] == "approved"

    # 5. Plan distribution to one YouTube target
    plan = await client.post(
        f"/api/v1/publishing/packages/{package_id}/plan",
        json={
            "targets": [{"platform": "youtube", "account_id": str(account_id)}],
            "strategy": "single_publication",
        },
        headers=admin_headers,
    )
    assert plan.status_code == 201, plan.text
    publication_id = plan.json()["data"]["items"][0]["id"]
    assert plan.json()["data"]["items"][0]["state"] == "DRAFT"

    # 6. Human approval of the publication
    approve = await client.post(
        f"/api/v1/publishing/publications/{publication_id}/approve",
        headers=admin_headers,
    )
    assert approve.status_code == 200
    assert approve.json()["data"]["state"] == "APPROVED"

    # 7. Run the LangGraph pipeline (compliance → packaging → gate → queue)
    publish = await client.post(
        f"/api/v1/publishing/publications/{publication_id}/publish",
        headers=admin_headers,
    )
    assert publish.status_code == 200, publish.text
    pipeline = publish.json()["data"]["pipeline"]
    assert pipeline["compliance"]["status"] in {
        "approved",
        "approved_with_qualifications",
    }, pipeline
    assert pipeline["gate"]["passed"] is True
    assert pipeline["queued"] is True
    assert publish.json()["data"]["publication"]["state"] == "UPLOAD_QUEUED"

    # 8. Worker executes the upload against the mocked provider
    claimed = await worker.run_once()
    assert claimed is True
    assert fake.publish_calls == 1
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, uuid.UUID(publication_id))
        assert publication is not None
        assert publication.state == "UPLOADED_TO_PLATFORM"
        assert publication.remote_id == "yt-mock-001"
        assert publication.remote_url == "https://www.youtube.com/watch?v=yt-mock-001"
        assert publication.attempts == 1

    # 9. Processing status polling → PLATFORM_PROCESSING → PUBLISHED
    await _set_available_past(app, uuid.UUID(publication_id))
    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, uuid.UUID(publication_id))
        assert publication is not None
        assert publication.state == "PLATFORM_PROCESSING"

    await _set_available_past(app, uuid.UUID(publication_id))
    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, uuid.UUID(publication_id))
        assert publication is not None
        assert publication.state == "PUBLISHED"

    # 10. Remote ID and URL are recorded only after platform confirmation
    assert publication.remote_id == "yt-mock-001"
    assert publication.remote_url is not None

    # 11. History + attempts audit trail
    detail = await client.get(
        f"/api/v1/publishing/publications/{publication_id}", headers=admin_headers
    )
    assert detail.status_code == 200
    history_states = [h["to_state"] for h in detail.json()["data"]["history"]]
    assert "APPROVED" in history_states
    assert "UPLOAD_QUEUED" in history_states
    assert "UPLOADED_TO_PLATFORM" in history_states
    assert "PUBLISHED" in history_states
    attempts = detail.json()["data"]["attempts"]
    assert len(attempts) == 1
    # The attempt records the upload execution outcome; remote progress is
    # tracked on the publication state machine.
    assert attempts[0]["state"] == "UPLOADED_TO_PLATFORM"
    assert attempts[0]["remote_id"] == "yt-mock-001"

    # 12. Duplicate prevention: retrying a finished publication is refused
    retry = await client.post(
        f"/api/v1/publishing/publications/{publication_id}/retry",
        headers=admin_headers,
    )
    assert retry.status_code == 409
    assert fake.publish_calls == 1

    # 13. Dashboard reflects the real published count (no fake counters)
    dashboard = await client.get("/api/v1/publishing/dashboard", headers=admin_headers)
    assert dashboard.status_code == 200
    assert dashboard.json()["data"]["states"].get("PUBLISHED") == 1

    # 14. Platform profile carries verified source metadata
    await seed_platform_profiles(app)
    platforms = await client.get("/api/v1/publishing/platforms", headers=admin_headers)
    assert platforms.status_code == 200
    items = {p["platform"]: p for p in platforms.json()["data"]["items"]}
    assert "youtube" in items
    assert items["youtube"]["last_verified"] is not None
    assert "developers.google.com" in items["youtube"]["source_url"]

    # 15. Studio queue/history endpoints show the publication
    history = await client.get("/api/v1/publishing/history", headers=admin_headers)
    assert any(item["id"] == publication_id for item in history.json()["data"]["items"])


async def test_failed_upload_retries_then_maybe_manual_action(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    fake = FakeYouTubeProvider()
    worker = await make_worker(app, fake)
    publication_id = await seed_draft_publication(app)

    # Queue it directly (already approved).
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, uuid.UUID(str(publication_id)))
        assert publication is not None
        from app.services.publishing.monitoring import UPLOAD_QUEUED

        await transition(session, publication, UPLOAD_QUEUED, reason="test queue")
        publication.available_at = _utcnow()
        await session.commit()

    # First attempt fails retryably → back to queue with attempt recorded.
    fake.fail_next = True
    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        assert publication.state == "UPLOAD_QUEUED"
        assert publication.attempts == 1
        assert publication.last_error_code == "quota_exceeded"

    # Immediate retry succeeds.
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        publication.available_at = _utcnow()
        publication.lease_until = None
        await session.commit()
    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        assert publication.state == "UPLOADED_TO_PLATFORM"
        # Attempt 1 failed (quota), attempt 2 succeeded — both are real calls.
        assert fake.publish_calls == 2
        assert publication.attempts == 2


async def test_remote_id_reconciles_instead_of_reupload(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    """A publication that already has a remote id must never re-upload."""
    fake = FakeYouTubeProvider()
    worker = await make_worker(app, fake)
    publication_id = await seed_draft_publication(app)
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        from app.services.publishing.monitoring import UPLOAD_QUEUED

        await transition(session, publication, UPLOAD_QUEUED, reason="test")
        # Crash-after-upload scenario: remote id recorded, state still queued.
        publication.remote_id = "yt-existing-777"
        publication.available_at = _utcnow()
        publication.lease_until = None
        await session.commit()

    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        # Reconciled to processing with the existing remote id — no new upload.
        assert publication.state == "PLATFORM_PROCESSING"
        assert publication.remote_id == "yt-existing-777"
    assert fake.publish_calls == 0


async def test_global_pause_blocks_execution(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    fake = FakeYouTubeProvider()
    worker = await make_worker(app, fake)
    publication_id = await seed_draft_publication(app)
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        from app.services.publishing.monitoring import UPLOAD_QUEUED

        await transition(session, publication, UPLOAD_QUEUED, reason="test")
        publication.available_at = _utcnow()
        await session.commit()

    patch = await client.patch(
        "/api/v1/publishing/settings",
        json={"global_pause": True},
        headers=admin_headers,
    )
    assert patch.status_code == 200
    assert patch.json()["data"]["global_pause"] is True

    await worker.run_once()
    async with app.state.database.session_factory() as session:
        publication = await session.get(Publication, publication_id)
        assert publication is not None
        assert publication.state == "UPLOAD_QUEUED"
    assert fake.publish_calls == 0

    # Automation settings are off by default (honest defaults).
    settings_resp = await client.get("/api/v1/publishing/settings", headers=admin_headers)
    assert settings_resp.json()["data"]["automation_enabled"] is False

    await client.patch(
        "/api/v1/publishing/settings",
        json={"global_pause": False},
        headers=admin_headers,
    )


async def test_duplicate_plan_rejected(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    seeded = await seed_longform(app)
    account_id = await seed_account(app)
    prep = await client.post(
        "/api/v1/publishing/content/prepare",
        json={"source_type": "longform", "source_project_id": str(seeded["project_id"])},
        headers=admin_headers,
    )
    package_id = prep.json()["data"]["id"]
    await client.post(f"/api/v1/publishing/packages/{package_id}/approve", headers=admin_headers)
    target = [{"platform": "youtube", "account_id": str(account_id)}]
    first = await client.post(
        f"/api/v1/publishing/packages/{package_id}/plan",
        json={"targets": target},
        headers=admin_headers,
    )
    assert first.status_code == 201
    second = await client.post(
        f"/api/v1/publishing/packages/{package_id}/plan",
        json={"targets": target},
        headers=admin_headers,
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "duplicate_publication"


async def test_rejected_package_blocks_new_plans(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    seeded = await seed_longform(app)
    account_id = await seed_account(app)
    prep = await client.post(
        "/api/v1/publishing/content/prepare",
        json={"source_type": "longform", "source_project_id": str(seeded["project_id"])},
        headers=admin_headers,
    )
    package_id = prep.json()["data"]["id"]
    await client.post(f"/api/v1/publishing/packages/{package_id}/reject", headers=admin_headers)
    plan = await client.post(
        f"/api/v1/publishing/packages/{package_id}/plan",
        json={"targets": [{"platform": "youtube", "account_id": str(account_id)}]},
        headers=admin_headers,
    )
    assert plan.status_code == 409
    assert plan.json()["error"]["code"] == "content_rejected"


async def test_calendar_converts_to_local_timezone(
    client: Any, app: Any, admin_headers: dict[str, str]
) -> None:
    publication_id = await seed_draft_publication(app)
    future_local = (_utcnow() + timedelta(days=1)).replace(microsecond=0, hour=9, minute=0)
    scheduled = await client.put(
        f"/api/v1/publishing/publications/{publication_id}/schedule",
        json={"scheduled_local": future_local.isoformat(), "timezone": "Africa/Nairobi"},
        headers=admin_headers,
    )
    assert scheduled.status_code == 200
    start = (future_local - timedelta(days=1)).date().isoformat()
    end = (future_local + timedelta(days=1)).date().isoformat()
    cal = await client.get(
        "/api/v1/publishing/calendar",
        params={"start": start, "end": end, "tz": "Africa/Nairobi"},
        headers=admin_headers,
    )
    assert cal.status_code == 200
    items = cal.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["scheduled_local"].startswith(future_local.date().isoformat())
    assert items[0]["id"] == str(publication_id)


# ------------------------------------------------- provider unit tests (mock)
async def test_youtube_caption_upload_multipart() -> None:
    """captions.insert builds a multipart body against the official endpoint."""
    import httpx
    from app.services.publishing.providers.youtube import YouTubeProvider

    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"id": "caption-1"})

    provider = YouTubeProvider()
    subtitle = Path("/tmp/neuro-caption-test.srt")
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello documentary.\n")  # noqa: ASYNC240
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await provider.upload_caption(
            "yt-video-1",
            subtitle,
            {"access_token": "token-abc"},
            http,
        )
    assert str(seen["url"]).startswith("https://www.googleapis.com/upload/youtube/v3/captions")
    assert "uploadType=multipart" in str(seen["url"])
    assert "multipart/related" in str(seen["content_type"])
    body = seen["body"]
    assert isinstance(body, bytes)
    assert b"yt-video-1" in body
    assert b"Hello documentary." in body


async def test_instagram_publishing_limits_readonly() -> None:
    import httpx
    from app.services.publishing.providers.instagram import InstagramProvider

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/content_publishing_limit" in str(request.url)
        return httpx.Response(200, json={"data": [{"quota_total": 100, "quota_usage": 3}]})

    provider = InstagramProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        limits = await provider.fetch_publishing_limits("ig-user-1", {"access_token": "tok"}, http)
    assert limits["quota_total"] == 100
    assert limits["quota_usage"] == 3
    assert limits["window_hours"] == 24


async def test_tiktok_privacy_validated_against_creator_info() -> None:
    import httpx
    from app.services.publishing.providers.base import PublishRequest
    from app.services.publishing.providers.tiktok import TikTokProvider

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if "creator_info/query" in url:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "privacy_level_options": ["SELF_ONLY"],
                        "max_video_post_duration_sec": 600,
                    }
                },
            )
        return httpx.Response(200, json={"data": {}})

    provider = TikTokProvider()
    request = PublishRequest(
        publication_id="pub-1",
        platform="tiktok",
        title="t",
        description="d",
        privacy="PUBLIC_TO_EVERYONE",
        media_path=Path("/tmp/does-not-need-to-exist.mp4"),
        metadata={"post_mode": "DIRECT_POST"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(PublishingError) as exc:
            await provider.publish(request, {"access_token": "tok"}, http)
    assert exc.value.code == "privacy_level_option_mismatch"
    assert any("creator_info/query" in url for url in calls)
