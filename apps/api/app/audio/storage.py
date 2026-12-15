from __future__ import annotations

from typing import Protocol

from app.core.config import Settings
from app.visual.storage import LocalAssetStorage, S3CompatibleAssetStorage, StorageError


class AudioAssetStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> str: ...

    async def read(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...

    async def close(self) -> None: ...


def build_audio_asset_storage(settings: Settings) -> AudioAssetStorage:
    endpoint = settings.audio_s3_endpoint_url.strip()
    bucket = settings.audio_s3_bucket.strip()
    access_key = settings.audio_s3_access_key_id.get_secret_value()
    secret_key = settings.audio_s3_secret_access_key.get_secret_value()
    configured = any((endpoint, bucket, access_key, secret_key))
    if not configured:
        return LocalAssetStorage(settings.audio_storage_root)
    try:
        return S3CompatibleAssetStorage(
            endpoint_url=endpoint,
            bucket=bucket,
            region=settings.audio_s3_region,
            access_key_id=access_key,
            secret_access_key=secret_key,
        )
    except ValueError as exc:
        raise StorageError("Audio S3 storage configuration is incomplete or invalid.") from exc
