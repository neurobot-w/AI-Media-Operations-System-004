"""Storage wiring for Phase 7 video assets (renders, proxies, packages).

Mirrors the Phase 6 audio storage pattern: a local filesystem store by
default, an S3-compatible store when video S3 settings are configured.
Responses only ever expose object keys — never absolute paths.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.visual.storage import LocalAssetStorage, S3CompatibleAssetStorage, StorageError

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class VideoAssetStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> str: ...

    async def read(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...

    async def close(self) -> None: ...


def build_video_asset_storage(settings: Settings) -> VideoAssetStorage:
    endpoint = settings.video_s3_endpoint_url.strip()
    bucket = settings.video_s3_bucket.strip()
    access_key = settings.video_s3_access_key_id.get_secret_value()
    secret_key = settings.video_s3_secret_access_key.get_secret_value()
    configured = any((endpoint, bucket, access_key, secret_key))
    if not configured:
        return LocalAssetStorage(settings.video_storage_root)
    try:
        return S3CompatibleAssetStorage(
            endpoint_url=endpoint,
            bucket=bucket,
            region=settings.video_s3_region,
            access_key_id=access_key,
            secret_access_key=secret_key,
        )
    except ValueError as exc:
        raise StorageError("Video S3 storage configuration is incomplete or invalid.") from exc


def safe_filename(name: str, *, fallback: str = "file") -> str:
    """Strip path separators and unsafe characters (path-traversal guard)."""
    base = Path(name.replace("\\", "/")).name
    cleaned = _SAFE_NAME.sub("_", base).strip("._")
    return cleaned[:120] or fallback


def video_object_key(
    project_id: str,
    kind: str,
    filename: str,
    *,
    job_id: str | None = None,
) -> str:
    """Build a deterministic, flat object key for a video asset."""
    safe_kind = _SAFE_NAME.sub("-", kind).strip("-") or "asset"
    safe_name = safe_filename(filename)
    parts = ["video", str(project_id), safe_kind]
    if job_id:
        parts.append(str(job_id))
    parts.append(safe_name)
    return "/".join(parts)


def local_work_dir(settings: Settings, job_id: str) -> Path:
    """Scratch directory for a render job (kept outside served routes)."""
    root = Path(settings.video_storage_root)
    path = root / "work" / str(job_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def redact_storage_paths(payload: object) -> object:
    """Recursively strip absolute filesystem paths from API-facing payloads."""
    if isinstance(payload, dict):
        redacted: dict[object, object] = {}
        for key, value in payload.items():
            if key in {"path", "filepath", "file_path", "output_path", "work_dir"}:
                continue
            redacted[key] = redact_storage_paths(value)
        return redacted
    if isinstance(payload, list):
        return [redact_storage_paths(item) for item in payload]
    return payload
