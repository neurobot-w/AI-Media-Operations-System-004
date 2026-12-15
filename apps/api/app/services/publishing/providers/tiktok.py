"""TikTok Publishing Agent — official Content Posting API.

Docs verified 2026-12-10:
- https://developers.tiktok.com/docs/en/content-posting-api-reference-direct-post
- https://developers.tiktok.com/docs/en/content-posting-api-reference-upload
Direct Post: /v2/post/publish/video/init/ (scope video.publish) with post_info
(including privacy_level MUST match creator_info options, is_aigc, brand toggles)
and source_info (PULL_FROM_URL or FILE_UPLOAD). Upload-to-inbox uses
/v2/post/publish/inbox/video/init/ (scope video.upload) → AWAITING_CREATOR_COMPLETION.
Status: /v2/post/publish/status/fetch/ with publish_id.
"""

from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlparse

import httpx

from app.services.publishing.errors import PlatformApiError, PublishingError
from app.services.publishing.providers.base import PublishRequest, PublishResult, StatusResult

CHUNK_SIZE = 10 * 1024 * 1024  # 10 MiB chunks (multiple of256 KB)
PRIVACY_VALUES = {
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
}


class TikTokProvider:
    platform = "tiktok"

    def __init__(self, *, api_host: str = "https://open.tiktokapis.com") -> None:
        self.api_host = api_host.rstrip("/")

    # ----------------------------------------------------------- creator info
    async def creator_info(self, tokens: dict[str, Any], http: httpx.AsyncClient) -> dict[str, Any]:
        """Query posting options — the UI must honour exactly what TikTok returns."""
        access_token = str(tokens.get("access_token") or "")
        response = await http.post(
            f"{self.api_host}/v2/post/publish/creator_info/query/",
            headers={"Authorization": f"Bearer {access_token}"},
            json={},
            timeout=30.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "creator_info/query")
        payload = response.json()
        if str(payload.get("error", {}).get("code") or "ok") != "ok":
            raise self._map_error_payload(payload, "creator_info/query")
        data = payload.get("data") or {}
        return {
            "nickname": str(data.get("nickname") or ""),
            "privacy_level_options": list(data.get("privacy_level_options") or []),
            "max_video_post_duration_sec": int(data.get("max_video_post_duration_sec") or 600),
            "comment_enabled": bool(data.get("comment_enabled", True)),
            "duet_enabled": bool(data.get("duet_enabled", True)),
            "stitch_enabled": bool(data.get("stitch_enabled", True)),
            "raw": data,
        }

    # --------------------------------------------------------------- publish
    async def publish(
        self, request: PublishRequest, tokens: dict[str, Any], http: httpx.AsyncClient
    ) -> PublishResult:
        access_token = str(tokens.get("access_token") or "")
        if not access_token:
            raise PlatformApiError(
                "TikTok account has no access token.",
                code="invalid_credentials",
                retryable=False,
            )
        mode = str(request.metadata.get("post_mode") or "DIRECT_POST").upper()
        if mode not in {"DIRECT_POST", "MEDIA_UPLOAD"}:
            mode = "DIRECT_POST"

        post_info: dict[str, Any] = {"title": request.description[:2200]}
        if mode == "DIRECT_POST":
            privacy = str(request.privacy or "")
            # Creator info (20/min) supplies this account's real privacy options
            # and interaction flags; fall back to the documented set on failure.
            try:
                info = await self.creator_info(tokens, http)
            except PublishingError:
                info = {}
            options = list(info.get("privacy_level_options") or [])
            if options and privacy not in options:
                raise PlatformApiError(
                    f"Privacy level {privacy!r} is not offered for this account "
                    f"(options: {', '.join(options)}).",
                    code="privacy_level_option_mismatch",
                    retryable=False,
                    provider_code="privacy_level_option_mismatch",
                )
            if privacy not in PRIVACY_VALUES:
                raise PlatformApiError(
                    f"Privacy level {privacy!r} is not a documented TikTok value.",
                    code="invalid_metadata",
                    retryable=False,
                )
            post_info["privacy_level"] = privacy
            meta = request.metadata
            post_info["disable_comment"] = bool(meta.get("disable_comment", False))
            post_info["disable_duet"] = bool(meta.get("disable_duet", False))
            post_info["disable_stitch"] = bool(meta.get("disable_stitch", False))
            if meta.get("video_cover_timestamp_ms") is not None:
                post_info["video_cover_timestamp_ms"] = int(meta["video_cover_timestamp_ms"])
            # Commercial + AI disclosures only when explicitly confirmed by the user.
            post_info["brand_content_toggle"] = bool(
                request.disclosures.get("paid_partnership") and request.consent_confirmed
            )
            post_info["brand_organic_toggle"] = bool(
                request.disclosures.get("own_business_promotion") and request.consent_confirmed
            )
            post_info["is_aigc"] = bool(request.disclosures.get("is_aigc", False))

        if request.media_url:
            source_info: dict[str, Any] = {
                "source": "PULL_FROM_URL",
                "video_url": request.media_url,
            }
        else:
            size = request.media_path.stat().st_size  # noqa: ASYNC240
            total_chunks = max(1, math.ceil(size / CHUNK_SIZE))
            source_info = {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": CHUNK_SIZE,
                "total_chunk_count": total_chunks,
            }

        body: dict[str, Any] = {
            "post_info": post_info,
            "source_info": source_info,
            "post_mode": mode,
        }
        endpoint = (
            "/v2/post/publish/video/init/"
            if mode == "DIRECT_POST"
            else "/v2/post/publish/inbox/video/init/"
        )
        response = await http.post(
            f"{self.api_host}{endpoint}",
            json=body,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=60.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "video/init")
        payload = response.json()
        if str(payload.get("error", {}).get("code") or "ok") != "ok":
            raise self._map_error_payload(payload, "video/init")
        data = payload.get("data") or {}
        publish_id = str(data.get("publish_id") or "")
        if not publish_id:
            raise PlatformApiError(
                "TikTok init returned no publish_id.",
                code="server_error",
                retryable=True,
            )
        upload_url = str(data.get("upload_url") or "")
        session_kind = "publish" if mode == "DIRECT_POST" else "inbox"

        if source_info["source"] == "FILE_UPLOAD":
            if not upload_url:
                raise PlatformApiError(
                    "TikTok FILE_UPLOAD init returned no upload_url.",
                    code="server_error",
                    retryable=True,
                )
            await self._chunked_upload(
                upload_url, request.media_path, size=source_info["video_size"], http=http
            )
            provider_status = "upload_completed"
        else:
            provider_status = "pull_scheduled"

        if mode == "MEDIA_UPLOAD":
            return PublishResult(
                state="AWAITING_CREATOR_COMPLETION",
                remote_id=publish_id,
                session_ref=publish_id,
                session_kind=session_kind,
                provider_status=provider_status,
                message=(
                    "Uploaded to the creator's TikTok inbox; the creator must finish "
                    "and post it inside TikTok."
                ),
                raw={"post_mode": mode},
            )
        return PublishResult(
            state="UPLOADING",
            session_ref=publish_id,
            session_kind=session_kind,
            provider_status=provider_status,
            message="Direct-post upload accepted; awaiting TikTok processing status.",
            raw={"post_mode": mode},
        )

    async def _chunked_upload(
        self, upload_url: str, path: Any, *, size: int, http: httpx.AsyncClient
    ) -> None:
        """Upload exactly as returned by TikTok; the URL expires (~1h) — never reuse."""
        parsed = urlparse(upload_url)
        if not parsed.scheme.startswith("http"):
            raise PlatformApiError(
                "TikTok upload URL is not an http(s) URL.",
                code="invalid_metadata",
                retryable=False,
            )
        start = 0
        with open(path, "rb") as handle:  # noqa: ASYNC230 - chunked upload inside worker thread
            while start < size:
                end = min(start + CHUNK_SIZE, size) - 1
                handle.seek(start)
                chunk = handle.read(end - start + 1)
                response = await http.put(
                    upload_url,
                    content=chunk,
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{size}",
                        "Content-Length": str(len(chunk)),
                    },
                    timeout=600.0,
                )
                if response.status_code in (200, 201):
                    return
                if response.status_code in (206, 308):
                    start = end + 1
                    continue
                if response.status_code in (401, 403, 404, 410):
                    raise PlatformApiError(
                        "TikTok upload URL rejected or expired; restart the upload.",
                        code="upload_interrupted",
                        retryable=True,
                    )
                if response.status_code >= 500:
                    raise PlatformApiError(
                        f"TikTok chunk upload hit HTTP {response.status_code}.",
                        code="server_error",
                        retryable=True,
                    )
                raise PlatformApiError(
                    f"TikTok chunk upload failed with HTTP {response.status_code}.",
                    code="upload_interrupted",
                    retryable=True,
                )
        raise PlatformApiError(
            "TikTok chunked upload ended without completion.",
            code="upload_interrupted",
            retryable=True,
        )

    # ----------------------------------------------------------------- status
    async def poll(
        self, session_ref: str, tokens: dict[str, Any], http: httpx.AsyncClient, *, kind: str = ""
    ) -> StatusResult:
        access_token = str(tokens.get("access_token") or "")
        response = await http.post(
            f"{self.api_host}/v2/post/publish/status/fetch/",
            json={"publish_id": session_ref},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "status/fetch")
        payload = response.json()
        if str(payload.get("error", {}).get("code") or "ok") != "ok":
            raise self._map_error_payload(payload, "status/fetch")
        data = payload.get("data") or {}
        status = str(data.get("status") or "")
        fail_reason = str(data.get("fail_reason") or "")
        video_id = str(data.get("video_id") or "") or None
        share_url = str(data.get("share_url") or "") or None

        if status in {"PUBLISH_COMPLETE"}:
            return StatusResult(
                state="PUBLISHED",
                provider_status=status,
                remote_id=video_id or session_ref,
                remote_url=share_url,
                message="TikTok confirmed publication.",
                raw=data,
            )
        if status == "SEND_TO_USER_INBOX":
            return StatusResult(
                state="AWAITING_CREATOR_COMPLETION",
                provider_status=status,
                remote_id=session_ref,
                message="Draft is in the creator inbox awaiting completion in TikTok.",
                raw=data,
            )
        if status == "FAILED":
            return StatusResult(
                state="FAILED",
                provider_status=status,
                message=fail_reason or "TikTok processing failed.",
                raw=data,
            )
        if status in {"PROCESSING_UPLOAD", "PROCESSING_DOWNLOAD", "PENDING", ""}:
            return StatusResult(
                state="PLATFORM_PROCESSING",
                provider_status=status or "processing",
                remote_id=session_ref,
                message="TikTok is processing the submission.",
                raw=data,
            )
        return StatusResult(
            state="PLATFORM_PROCESSING",
            provider_status=status,
            remote_id=session_ref,
            message=f"TikTok reports status {status}.",
            raw=data,
        )

    # ----------------------------------------------------------------- errors
    def _map_error(self, response: httpx.Response, operation: str) -> PlatformApiError:
        try:
            payload = response.json()
        except ValueError:
            return PlatformApiError(
                f"TikTok {operation} failed with HTTP {response.status_code}.",
                code="server_error",
                retryable=response.status_code >= 500,
            )
        return self._map_error_payload(payload, operation, http_status=response.status_code)

    def _map_error_payload(
        self, payload: dict[str, Any], operation: str, *, http_status: int = 400
    ) -> PlatformApiError:
        err = payload.get("error") or {}
        provider_code = str(err.get("code") or "")
        message = str(err.get("description") or err.get("message") or "TikTok API error")
        if provider_code in {"invalid_client", "invalid_token", "access_token_invalid"}:
            code, retryable = "invalid_credentials", False
        elif provider_code in {"no_permission", "scope_not_granted"}:
            code, retryable = "missing_scope", False
        elif provider_code == "unaudited_client_can_only_post_to_private_accounts":
            code, retryable = "application_review_required", False
        elif provider_code in {"privacy_level_option_mismatch", "url_ownership_unverified"}:
            code, retryable = "invalid_metadata", False
        elif provider_code in {
            "spam_risk_too_many_posts",
            "reached_active_user_cap",
            "rate_limit",
        }:
            code, retryable = "rate_limited", True
        elif provider_code == "spam_risk_user_banned_from_posting":
            code, retryable = "policy_block", False
        elif http_status >= 500:
            code, retryable = "server_error", True
        else:
            code, retryable = "server_error", False
        return PlatformApiError(
            f"TikTok {operation} failed: {message} [{provider_code}]",
            code=code,
            retryable=retryable,
            provider_code=provider_code or None,
            status_code=502 if retryable else 400,
        )
