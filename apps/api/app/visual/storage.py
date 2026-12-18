from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import os
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import Settings


class StorageError(RuntimeError):
    pass


def _safe_key(key: str) -> str:
    path = PurePosixPath(key)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise StorageError("The asset storage key is invalid.")
    if any("\\" in part or "\x00" in part for part in path.parts):
        raise StorageError("The asset storage key is invalid.")
    return "/".join(path.parts)


class LocalAssetStorage:
    """Development/persistent-volume storage with path traversal protection."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        target = (self.root / _safe_key(key)).resolve()
        if self.root not in target.parents:
            raise StorageError("The requested asset path is outside the storage root.")
        return target

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            await asyncio.to_thread(target.write_bytes, data)
        except OSError:
            # A full disk leaves a cut-off file behind; never keep half an asset.
            with contextlib.suppress(OSError):
                target.unlink(missing_ok=True)
            raise
        await asyncio.to_thread(os.chmod, target, 0o640)
        return _safe_key(key)

    async def read(self, key: str) -> bytes:
        target = self._path(key)
        if not target.is_file():
            raise FileNotFoundError("The stored visual asset was not found.")
        return await asyncio.to_thread(target.read_bytes)

    async def delete(self, key: str) -> None:
        target = self._path(key)
        if target.is_file():
            await asyncio.to_thread(target.unlink)

    async def close(self) -> None:
        return None


class S3CompatibleAssetStorage:
    """Small path-style S3 client using SigV4 and the existing HTTPX dependency."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        timeout_seconds: float = 30,
    ) -> None:
        if not all((endpoint_url, bucket, region, access_key_id, secret_access_key)):
            raise ValueError("S3 storage requires endpoint, bucket, region, and credentials.")
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket
        self.region = region
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key
        self.timeout_seconds = timeout_seconds
        parsed = urlsplit(self.endpoint_url)
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1"}:
            raise ValueError("S3 endpoints must use HTTPS outside local development.")
        if not parsed.netloc:
            raise ValueError("The S3 endpoint URL is invalid.")

    def _url(self, key: str) -> tuple[str, str]:
        safe_key = _safe_key(key)
        encoded_key = quote(safe_key, safe="/")
        url = f"{self.endpoint_url}/{quote(self.bucket, safe='')}/{encoded_key}"
        return url, safe_key

    def _signed_headers(
        self, method: str, url: str, payload: bytes, content_type: str = ""
    ) -> dict[str, str]:
        parsed = urlsplit(url)
        now = datetime.now(UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()
        headers = {
            "host": parsed.netloc,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if content_type:
            headers["content-type"] = content_type
        signed_names = ";".join(sorted(headers))
        canonical_headers = "".join(f"{name}:{headers[name].strip()}\n" for name in sorted(headers))
        canonical_request = "\n".join(
            (
                method,
                parsed.path or "/",
                parsed.query,
                canonical_headers,
                signed_names,
                payload_hash,
            )
        )
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join(
            (
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            )
        )
        key = hmac.new(
            ("AWS4" + self.secret_access_key).encode("utf-8"),
            date_stamp.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        key = hmac.new(key, self.region.encode("utf-8"), hashlib.sha256).digest()
        key = hmac.new(key, b"s3", hashlib.sha256).digest()
        key = hmac.new(key, b"aws4_request", hashlib.sha256).digest()
        signature = hmac.new(key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.access_key_id}/{scope}, "
            f"SignedHeaders={signed_names}, Signature={signature}"
        )
        return headers

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        url, safe_key = self._url(key)
        headers = self._signed_headers("PUT", url, data, content_type)
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False
        ) as client:
            response = await client.put(url, content=data, headers=headers)
        if response.status_code not in {200, 201, 204}:
            raise StorageError(f"S3 upload failed with HTTP {response.status_code}.")
        return safe_key

    async def read(self, key: str) -> bytes:
        url, _ = self._url(key)
        headers = self._signed_headers("GET", url, b"")
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False
        ) as client:
            response = await client.get(url, headers=headers)
        if response.status_code == 404:
            raise FileNotFoundError("The stored visual asset was not found.")
        if response.status_code != 200:
            raise StorageError(f"S3 download failed with HTTP {response.status_code}.")
        return response.content

    async def delete(self, key: str) -> None:
        url, _ = self._url(key)
        headers = self._signed_headers("DELETE", url, b"")
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, follow_redirects=False
        ) as client:
            response = await client.delete(url, headers=headers)
        if response.status_code not in {200, 204, 404}:
            raise StorageError(f"S3 delete failed with HTTP {response.status_code}.")

    async def close(self) -> None:
        return None


def build_asset_storage(settings: Settings) -> LocalAssetStorage | S3CompatibleAssetStorage:
    endpoint = settings.visual_s3_endpoint_url.strip()
    bucket = settings.visual_s3_bucket.strip()
    access_key = settings.visual_s3_access_key_id.get_secret_value()
    secret_key = settings.visual_s3_secret_access_key.get_secret_value()
    configured = any((endpoint, bucket, access_key, secret_key))
    if not configured:
        return LocalAssetStorage(settings.visual_storage_root)
    return S3CompatibleAssetStorage(
        endpoint_url=endpoint,
        bucket=bucket,
        region=settings.visual_s3_region,
        access_key_id=access_key,
        secret_access_key=secret_key,
    )
