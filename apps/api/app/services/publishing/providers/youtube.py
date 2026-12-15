"""YouTube Publishing Agent — official Data API v3 (videos.insert, resumable).

Docs verified 2026-12-10:
- https://developers.google.com/youtube/v3/docs/videos/insert
- https://developers.google.com/youtube/v3/docs/videos/list
- https://developers.google.com/youtube/v3/docs/thumbnails/set
Resumable protocol: POST metadata → Location → PUT bytes (Content-Range) with
308 resume on interruption. privacyStatus is ALWAYS set explicitly (omitted
values default to public). Scheduling uses status.publishAt with private
visibility and a future UTC RFC 3339 timestamp only.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx

from app.services.publishing.errors import PlatformApiError, PublishingError, classify_error_code
from app.services.publishing.providers.base import PublishRequest, PublishResult, StatusResult

logger = logging.getLogger(__name__)

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
THUMBNAILS_URL = "https://www.googleapis.com/youtube/v3/thumbnails/set"
CAPTIONS_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/captions"
CHUNK_SIZE = 8 * 1024 * 1024  # multiples of 256 KB;8 MiB per PUT

PRIVACY_VALUES = {"private", "unlisted", "public"}
DEFAULT_CATEGORY_ID = "28"  # People & Blogs (documentary/education channels vary)


class YouTubeProvider:
    platform = "youtube"

    # ------------------------------------------------------------------ upload
    async def publish(
        self, request: PublishRequest, tokens: dict[str, Any], http: httpx.AsyncClient
    ) -> PublishResult:
        access_token = str(tokens.get("access_token") or "")
        if not access_token:
            raise PlatformApiError(
                "YouTube account has no access token.",
                code="invalid_credentials",
                retryable=False,
            )
        privacy = request.privacy if request.privacy in PRIVACY_VALUES else "private"
        # Safety: scheduling is only valid with private + future publishAt.
        publish_at: str | None = None
        if request.scheduled_at is not None:
            from datetime import UTC, datetime

            now_utc = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
            if request.scheduled_at <= now_utc:
                raise PlatformApiError(
                    "Scheduled publication time must be in the future.",
                    code="invalid_metadata",
                    retryable=False,
                )
            privacy = "private"
            publish_at = request.scheduled_at.strftime("%Y-%m-%dT%H:%M:%SZ")

        meta = request.metadata
        snippet: dict[str, Any] = {
            "title": request.title[:100],
            "description": request.description[:4900],
            "categoryId": str(meta.get("category_id") or DEFAULT_CATEGORY_ID),
        }
        tags = meta.get("tags") or []
        if isinstance(tags, list) and tags:
            snippet["tags"] = [str(t)[:30] for t in tags][:15]
        if meta.get("default_language"):
            snippet["defaultLanguage"] = str(meta["default_language"])

        status: dict[str, Any] = {"privacyStatus": privacy}
        if publish_at:
            status["publishAt"] = publish_at
        # Audience/paid-promotion declarations only when explicitly confirmed.
        if "self_declared_made_for_kids" in meta:
            status["selfDeclaredMadeForKids"] = bool(meta["self_declared_made_for_kids"])
        if "contains_synthetic_media" in request.disclosures:
            status["containsSyntheticMedia"] = bool(request.disclosures["contains_synthetic_media"])

        body = {"snippet": snippet, "status": status}
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(request.media_path.stat().st_size),
        }
        params = {"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "false"}
        session_response = await http.post(
            UPLOAD_URL, params=params, json=body, headers=headers, timeout=60.0
        )
        if session_response.status_code >= 400:
            raise self._map_error(session_response, "videos.insert")
        session_uri = session_response.headers.get("Location") or ""
        if not session_uri:
            raise PlatformApiError(
                "YouTube resumable session missing Location header.",
                code="server_error",
                retryable=True,
            )

        video_id = await self._upload_bytes(
            session_uri, request.media_path, access_token=access_token, http=http
        )

        # Thumbnail (best effort, only when supplied and permitted by quota).
        caption_status = "skipped"
        if request.subtitle_paths and video_id:
            uploaded_captions = 0
            for subtitle in request.subtitle_paths:
                try:
                    await self.upload_caption(video_id, subtitle, tokens, http)
                    uploaded_captions += 1
                except PublishingError as exc:
                    logger.warning("caption upload failed: %s", exc.message)
            caption_status = f"uploaded:{uploaded_captions}/{len(request.subtitle_paths)}"

        thumbnail_status = "skipped"
        if request.cover_path is not None and request.cover_path.is_file():
            try:
                await self._set_thumbnail(
                    video_id, request.cover_path, access_token=access_token, http=http
                )
                thumbnail_status = "uploaded"
            except PlatformApiError as exc:  # pragma: no cover - quota/permission edge
                logger.warning("thumbnail upload failed: %s", exc.message)
                thumbnail_status = "failed"

        scheduled = bool(publish_at)
        state = "SCHEDULED_BY_PLATFORM" if scheduled else "UPLOADED_TO_PLATFORM"
        url = f"https://www.youtube.com/watch?v={video_id}"
        return PublishResult(
            state=state,
            remote_id=video_id,
            remote_url=url,
            provider_status="uploaded" if not scheduled else "scheduled",
            session_ref=None,
            session_kind=None,
            raw={
                "privacyStatus": privacy,
                "publishAt": publish_at,
                "thumbnail": thumbnail_status,
                "captions": caption_status,
            },
            message=(
                "Video uploaded privately; platform will publish at the scheduled time."
                if scheduled
                else "Video uploaded; awaiting platform processing."
            ),
        )

    async def upload_caption(
        self,
        video_id: str,
        subtitle_path: Path,
        tokens: dict[str, Any],
        http: httpx.AsyncClient,
    ) -> None:
        """Upload one subtitle track via captions.insert (multipart, youtube.upload).

        Best-effort: called only after the video itself is confirmed; failures
        are logged and never fail the publication.
        """
        content = subtitle_path.read_bytes()  # noqa: ASYNC240 - small local file
        language = "en"
        name = subtitle_path.stem
        boundary = "neurocaptionboundary123"
        meta = json.dumps(
            {
                "snippet": {
                    "videoId": video_id,
                    "language": language,
                    "name": name,
                    "isDraft": False,
                }
            }
        ).encode()
        body = (
            (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                + meta.decode()
                + f"\r\n--{boundary}\r\n"
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode()
            + content
            + f"\r\n--{boundary}--\r\n".encode()
        )
        response = await http.post(
            f"{CAPTIONS_UPLOAD_URL}?uploadType=multipart&part=snippet",
            headers={
                "Authorization": f"Bearer {tokens.get('access_token')}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            content=body,
        )
        if response.status_code not in (200, 201):
            raise self._map_error(response, "captions.insert")

    async def _upload_bytes(
        self, session_uri: str, path: Path, *, access_token: str, http: httpx.AsyncClient
    ) -> str:
        total = path.stat().st_size  # noqa: ASYNC240
        start = 0
        with path.open("rb") as handle:
            while start < total:
                end = min(start + CHUNK_SIZE, total) - 1
                handle.seek(start)
                chunk = handle.read(end - start + 1)
                headers = {
                    "Authorization": f"Bearer {access_token}",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Type": "video/mp4",
                }
                response = await http.put(
                    session_uri, content=chunk, headers=headers, timeout=600.0
                )
                if response.status_code in (200, 201):
                    payload = response.json()
                    video_id = str(payload.get("id") or "")
                    if not video_id:
                        raise PlatformApiError(
                            "YouTube upload completed without a video id.",
                            code="server_error",
                            retryable=True,
                        )
                    return video_id
                if response.status_code == 308:
                    range_header = response.headers.get("Range") or ""
                    received = self._received_bytes(range_header, total)
                    start = received if received > start else end + 1
                    continue
                if response.status_code in (404, 410):
                    raise PlatformApiError(
                        "YouTube resumable session expired; a new upload must be started.",
                        code="upload_interrupted",
                        retryable=True,
                    )
                raise self._map_error(response, "videos.insert(chunk)")
        raise PlatformApiError(
            "YouTube resumable upload ended without a final response.",
            code="upload_interrupted",
            retryable=True,
        )

    async def _set_thumbnail(
        self, video_id: str, path: Path, *, access_token: str, http: httpx.AsyncClient
    ) -> None:
        content = path.read_bytes()  # noqa: ASYNC240
        response = await http.post(
            THUMBNAILS_URL,
            params={"videoId": video_id},
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "image/jpeg",
            },
            content=content,
            timeout=120.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "thumbnails.set")

    # ------------------------------------------------------------------- poll
    async def poll(
        self, session_ref: str, tokens: dict[str, Any], http: httpx.AsyncClient, *, kind: str = ""
    ) -> StatusResult:
        del kind
        access_token = str(tokens.get("access_token") or "")
        video_id = session_ref
        response = await http.get(
            VIDEOS_URL,
            params={"part": "status,snippet", "id": video_id},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "videos.list")
        items = response.json().get("items") or []
        if not items:
            return StatusResult(
                state="FAILED",
                provider_status="missing",
                message="YouTube no longer reports this video id.",
            )
        status = items[0].get("status") or {}
        upload_status = str(status.get("uploadStatus") or status.get("uploadStatus") or "")
        privacy = str(status.get("privacyStatus") or "")
        if upload_status == "failed":
            return StatusResult(
                state="FAILED",
                provider_status="failed",
                message=str(status.get("failureReason") or "YouTube processing failed."),
            )
        if upload_status in {"uploaded", "processed"} and privacy in {
            "private",
            "unlisted",
            "public",
        }:
            # Distinguish platform-scheduled releases from live ones.
            if status.get("publishAt") and privacy == "private":
                return StatusResult(
                    state="SCHEDULED_BY_PLATFORM",
                    provider_status=upload_status,
                    remote_id=video_id,
                    remote_url=f"https://www.youtube.com/watch?v={video_id}",
                    message="Stored privately; platform schedule pending.",
                )
            if privacy == "public":
                return StatusResult(
                    state="PUBLISHED",
                    provider_status=upload_status,
                    remote_id=video_id,
                    remote_url=f"https://www.youtube.com/watch?v={video_id}",
                    message="Publicly available on YouTube.",
                )
            return StatusResult(
                state="UPLOADED_TO_PLATFORM",
                provider_status=upload_status,
                remote_id=video_id,
                message=(
                    f"Video is {privacy}; public visibility requires an approved instruction."
                ),
            )
        return StatusResult(
            state="PLATFORM_PROCESSING",
            provider_status=upload_status or "processing",
            remote_id=video_id,
            message="YouTube is still processing the upload.",
        )

    # ----------------------------------------------------------------- errors
    def _map_error(self, response: httpx.Response, operation: str) -> PlatformApiError:
        provider_code = "server_error"
        retryable = True
        status_code = response.status_code
        try:
            payload = response.json()
            errors = payload.get("error", {}).get("errors") or []
            provider_code = (
                str(errors[0].get("reason") or payload.get("error", {}).get("status") or "")
                or provider_code
            )
            message = str(payload.get("error", {}).get("message") or response.text[:300])
        except ValueError:
            message = response.text[:300]
        lowered = provider_code.lower()
        if status_code in (401, 403) or "unauthorized" in lowered or "forbidden" in lowered:
            code = "missing_scope" if "scope" in lowered else "invalid_credentials"
            if "quota" in lowered or "ratelimit" in lowered:
                code, retryable = "rate_limited", True
            else:
                retryable = classify_error_code(code)
        elif status_code == 429 or "quota" in lowered:
            code, retryable = "rate_limited", True
        elif status_code in (400, 422) or "invalid" in lowered:
            code, retryable = "invalid_metadata", False
        elif status_code >= 500:
            code, retryable = "server_error", True
        else:
            code = "server_error"
        if provider_code == "invalidPublishAt":
            code, retryable = "invalid_metadata", False
        return PlatformApiError(
            f"YouTube {operation} failed: {message}",
            code=code,
            retryable=retryable,
            provider_code=provider_code,
            status_code=502 if retryable else 400,
        )

    @staticmethod
    def _received_bytes(range_header: str, total: int) -> int:
        # Range: bytes=0-1234  (bytes received so far = last byte + 1)
        if "-" not in range_header:
            return 0
        _, _, span = range_header.partition("=")
        last = span.split("-")[-1].strip()
        try:
            return int(last) + 1
        except ValueError:
            return total
