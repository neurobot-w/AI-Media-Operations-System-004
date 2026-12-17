"""Phase 9 — publishing and distribution schema.

Connected accounts hold *encrypted* credential blobs only; plaintext tokens
never appear in ordinary columns, logs, or API responses. Publication rows
carry the durable state machine consumed by the publishing worker.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.foundation import Base


def _client_updated_at() -> datetime:
    """Client-side UTC timestamp — keeps post-commit reads IO-free in async."""
    return datetime.now(UTC).replace(tzinfo=None)


class PublishingPlatformProfile(Base):
    """Versioned platform publishing specification (official docs snapshot)."""

    __tablename__ = "publishing_platform_profiles"

    platform: Mapped[str] = mapped_column(String(30), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    spec: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    documentation_url: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    last_verified: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    spec_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class PublishingAccount(Base):
    """An authorised social account. Tokens live in encrypted_token only."""

    __tablename__ = "publishing_accounts"
    __table_args__ = (
        Index("ix_publishing_accounts_platform", "platform"),
        UniqueConstraint(
            "platform", "platform_account_id", name="uq_publishing_accounts_platform_ref"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    platform_account_id: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    account_type: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    granted_scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    # connected | authenticated | missing_permissions | publishing_access_pending |
    # application_review_required | unauthorized | expired | revoked | error
    token_status: Mapped[str] = mapped_column(String(40), nullable=False, default="connected")
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    refresh_state: Mapped[str] = mapped_column(String(40), nullable=False, default="unknown")
    encrypted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    revocation_state: Mapped[str] = mapped_column(String(40), nullable=False, default="active")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    automation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    automation_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    account_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class OauthSession(Base):
    """Short-lived OAuth state record (CSRF/replay protection)."""

    __tablename__ = "oauth_sessions"
    __table_args__ = (Index("ix_oauth_sessions_expires", "expires_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    state: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    redirect_uri: Mapped[str] = mapped_column(String(500), nullable=False)
    code_verifier: Mapped[str | None] = mapped_column(String(256), nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_accounts.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class PublishingPackage(Base):
    """A content package prepared for distribution (Phase 7 film or Phase 8 clip)."""

    __tablename__ = "publishing_packages"
    __table_args__ = (
        Index("ix_publishing_packages_source", "source_type", "source_project_id"),
        Index("ix_publishing_packages_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)  # longform | short
    source_project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    source_clip_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    content_type: Mapped[str] = mapped_column(String(40), nullable=False, default="documentary")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    media_storage_key: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    cover_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    subtitle_storage_keys: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    platform_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    compliance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # draft | ready_for_review | approved | rejected | changes_requested | blocked
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="draft")
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rights: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    disclosures: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class Publication(Base):
    """One platform-bound publication of a package (the scheduling unit)."""

    __tablename__ = "publications"
    __table_args__ = (
        Index("ix_publications_state", "state"),
        Index("ix_publications_scheduled", "scheduled_at"),
        Index("ix_publications_account", "account_id"),
        Index("ix_publications_package", "package_id"),
        UniqueConstraint("idempotency_key", name="uq_publications_idempotency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    package_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_packages.id", ondelete="CASCADE"), nullable=False
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_accounts.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    content_type: Mapped[str] = mapped_column(String(40), nullable=False, default="documentary")
    state: Mapped[str] = mapped_column(String(40), nullable=False, default="DRAFT")
    privacy: Mapped[str] = mapped_column(String(30), nullable=False, default="private")
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    timezone: Mapped[str] = mapped_column(String(60), nullable=False, default="Africa/Nairobi")
    platform_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    disclosures: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    planning_notes: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    compliance_status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    remote_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    remote_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    available_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class PublicationAttempt(Base):
    """One execution attempt against a platform API (audit + duplicate guard)."""

    __tablename__ = "publication_attempts"
    __table_args__ = (Index("ix_publication_attempts_pub", "publication_id", "attempt_no"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    publication_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(40), nullable=False, default="UPLOADING")
    operation: Mapped[str] = mapped_column(String(60), nullable=False, default="upload")
    started_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    remote_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    remote_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    request_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    response_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class PublicationStateHistory(Base):
    __tablename__ = "publication_state_history"
    __table_args__ = (Index("ix_publication_state_history_pub", "publication_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    publication_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    from_state: Mapped[str] = mapped_column(String(40), nullable=False)
    to_state: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class UploadSession(Base):
    """Platform transfer handle: YT resumable URI, IG container, TikTok publish id."""

    __tablename__ = "upload_sessions"
    __table_args__ = (
        Index("ix_upload_sessions_publication", "publication_id"),
        UniqueConstraint("idempotency_key", name="uq_upload_sessions_idempotency"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    publication_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)  # resumable | container | publish
    # session URI / container id / publish id
    remote_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="open")
    bytes_sent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    remote_status: Mapped[str | None] = mapped_column(String(60), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class PublishingNotification(Base):
    __tablename__ = "publishing_notifications"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_publishing_notifications_dedupe"),
        Index("ix_publishing_notifications_created", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="info")
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    publication_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publications.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_accounts.id", ondelete="SET NULL"), nullable=True
    )
    dedupe_key: Mapped[str] = mapped_column(String(200), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class PublishingEvent(Base):
    """Append-only audit trail for publishing operations."""

    __tablename__ = "publishing_events"
    __table_args__ = (
        Index("ix_publishing_events_pub", "publication_id", "created_at"),
        Index("ix_publishing_events_account", "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    publication_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publications.id", ondelete="SET NULL"), nullable=True
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_accounts.id", ondelete="SET NULL"), nullable=True
    )
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="system")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_webhook_events_provider_ref"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    external_id: Mapped[str] = mapped_column(String(200), nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class ApiUsageRecord(Base):
    """Observed platform API usage for throttling/quota visibility."""

    __tablename__ = "api_usage_records"
    __table_args__ = (Index("ix_api_usage_platform_time", "platform", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("publishing_accounts.id", ondelete="SET NULL"), nullable=True
    )
    endpoint: Mapped[str] = mapped_column(String(200), nullable=False)
    outcome: Mapped[str] = mapped_column(String(40), nullable=False, default="ok")
    quota_cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    detail: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class PublishingSettings(Base):
    """Application-wide publishing controls (singleton row, id = 1)."""

    __tablename__ = "publishing_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    default_timezone: Mapped[str] = mapped_column(
        String(60), nullable=False, default="Africa/Nairobi"
    )
    global_pause: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    automation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    automation_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    posting_frequency_per_day: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=_client_updated_at
    )


class PublishQueueItem(Base):
    """One planned post in the built-in queue (no outside scheduling service).

    The queue holds what goes out, where and when. At the planned time the item becomes
    "ready": the video, its thumbnail and its caption are one click away, and the item
    is marked posted with the link once it is up.
    """

    __tablename__ = "publish_queue_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    platform: Mapped[str] = mapped_column(String(40), nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_project_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_clip_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    media_key: Mapped[str] = mapped_column(String(1000), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    caption: Mapped[str] = mapped_column(Text, nullable=False, default="")
    thumbnail_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    publish_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="scheduled")
    posted_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
