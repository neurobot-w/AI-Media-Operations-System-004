"""Instagram Publishing Agent — official Instagram Platform (Graph) API.

Docs verified 2026-12-10:
- https://developers.facebook.com/docs/instagram-platform/content-publishing/
Container workflow: POST /{ig_id}/media (media_type=REELS, public video_url)
→ poll /{container}?fields=status_code until FINISHED (max ~5 min, 1/min)
→ POST /{ig_id}/media_publish (creation_id) → media id.
A created container is NOT a published Reel; only media_publish confirms it.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.services.publishing.errors import PlatformApiError
from app.services.publishing.providers.base import PublishRequest, PublishResult, StatusResult

CONTAINER_POLL_SECONDS = 60
CONTAINER_POLL_MAX_MINUTES = 5


class InstagramProvider:
    platform = "instagram"

    def __init__(self, *, api_host: str = "https://graph.instagram.com") -> None:
        self.api_host = api_host.rstrip("/")

    async def publish(
        self, request: PublishRequest, tokens: dict[str, Any], http: httpx.AsyncClient
    ) -> PublishResult:
        access_token = str(tokens.get("access_token") or "")
        ig_id = str(request.metadata.get("ig_user_id") or tokens.get("platform_user_id") or "")
        if not access_token or not ig_id:
            raise PlatformApiError(
                "Instagram account is missing access token or user id.",
                code="invalid_credentials",
                retryable=False,
            )
        if not request.media_url:
            raise PlatformApiError(
                "Instagram publishing requires a publicly reachable media URL.",
                code="invalid_metadata",
                retryable=False,
            )
        params: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": request.media_url,
            "caption": request.description[:2200],
            "access_token": access_token,
        }
        if request.cover_path is not None and request.metadata.get("cover_url"):
            params["cover_url"] = str(request.metadata["cover_url"])
        if request.metadata.get("share_to_feed") is not None:
            params["share_to_feed"] = str(bool(request.metadata["share_to_feed"])).lower()

        response = await http.post(f"{self.api_host}/{ig_id}/media", params=params, timeout=60.0)
        if response.status_code >= 400:
            raise self._map_error(response, "media container create")
        payload = response.json()
        container_id = str(payload.get("id") or "")
        if not container_id:
            raise PlatformApiError(
                "Instagram container creation returned no id.",
                code="server_error",
                retryable=True,
            )
        return PublishResult(
            state="UPLOADING",
            session_ref=container_id,
            session_kind="container",
            provider_status="container_created",
            message="Media container created; awaiting platform processing before publish.",
            raw={"container_id": container_id},
        )

    async def fetch_publishing_limits(
        self, ig_user_id: str, tokens: dict[str, Any], http: httpx.AsyncClient
    ) -> dict[str, Any]:
        """GET /{ig}/content_publishing_limit — real quota consumption (read-only)."""
        access_token = str(tokens.get("access_token") or "")
        response = await http.get(
            f"{self.api_host}/{ig_user_id}/content_publishing_limit",
            params={"access_token": access_token, "fields": "quota_usage,quota_total"},
            timeout=15.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "content_publishing_limit")
        payload = response.json()
        if payload.get("error"):
            err = payload["error"]
            raise PlatformApiError(
                str(err.get("message") or "content_publishing_limit failed."),
                code="permission_denied"
                if str(err.get("code") or "") in {"10", "200", "283"}
                else "platform_error",
                retryable=False,
                provider_code=str(err.get("code") or ""),
            )
        quota = (payload.get("data") or [{}])[0] if payload.get("data") else {}
        return {
            "quota_total": quota.get("quota_total"),
            "quota_usage": quota.get("quota_usage"),
            "window_hours": 24,
        }

    async def poll(
        self, session_ref: str, tokens: dict[str, Any], http: httpx.AsyncClient, *, kind: str = ""
    ) -> StatusResult:
        """Drive the container to completion and publish when FINISHED."""
        del kind
        access_token = str(tokens.get("access_token") or "")
        ig_id = str(tokens.get("platform_user_id") or "")
        status = await self._container_status(session_ref, access_token, http)
        if status == "FINISHED":
            return await self._publish_container(
                session_ref, ig_id=ig_id, access_token=access_token, http=http
            )
        if status == "PUBLISHED":
            return StatusResult(
                state="PUBLISHED",
                provider_status="PUBLISHED",
                remote_id=session_ref,
                message="Already published.",
            )
        if status == "EXPIRED":
            return StatusResult(
                state="FAILED",
                provider_status="EXPIRED",
                message="Instagram media container expired before publishing (24h limit).",
            )
        if status == "ERROR":
            return StatusResult(
                state="FAILED",
                provider_status="ERROR",
                message="Instagram media container failed processing.",
            )
        return StatusResult(
            state="PLATFORM_PROCESSING",
            provider_status=status,
            message="Instagram is still processing the media container.",
        )

    async def _container_status(
        self, container_id: str, access_token: str, http: httpx.AsyncClient
    ) -> str:
        response = await http.get(
            f"{self.api_host}/{container_id}",
            params={"fields": "status_code", "access_token": access_token},
            timeout=30.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "container status")
        return str(response.json().get("status_code") or "IN_PROGRESS")

    async def _publish_container(
        self, container_id: str, *, ig_id: str, access_token: str, http: httpx.AsyncClient
    ) -> StatusResult:
        if not ig_id:
            raise PlatformApiError(
                "Instagram user id unavailable for media_publish.",
                code="invalid_credentials",
                retryable=False,
            )
        response = await http.post(
            f"{self.api_host}/{ig_id}/media_publish",
            params={"creation_id": container_id, "access_token": access_token},
            timeout=60.0,
        )
        if response.status_code >= 400:
            raise self._map_error(response, "media_publish")
        media_id = str(response.json().get("id") or "")
        if not media_id:
            raise PlatformApiError(
                "Instagram media_publish returned no media id.",
                code="server_error",
                retryable=True,
            )
        return StatusResult(
            state="PUBLISHED",
            provider_status="PUBLISHED",
            remote_id=media_id,
            remote_url=f"https://www.instagram.com/reel/{media_id}/",
            message="Instagram confirmed the Reel is published.",
        )

    def _map_error(self, response: httpx.Response, operation: str) -> PlatformApiError:
        try:
            payload = response.json()
            err = payload.get("error", {})
            provider_code = str(err.get("code") or err.get("error_subcode") or "")
            message = str(err.get("message") or response.text[:300])
        except ValueError:
            provider_code, message = "", response.text[:300]
        status_code = response.status_code
        if status_code == 401 or provider_code in {"190", "102"}:
            code, retryable = "invalid_credentials", False
        elif provider_code in {"10", "200", "283", "100030"}:  # permission / missing field
            code, retryable = "missing_scope", False
        elif provider_code in {"9004", "2207003"}:  # media fetch failure / too slow
            code, retryable = "invalid_metadata", False
        elif provider_code == "4" or status_code == 429:  # rate limit / limit reached
            code, retryable = "rate_limited", True
        elif provider_code == "100074":  # page-based permission problem
            code, retryable = "permission_denied", False
        elif status_code >= 500:
            code, retryable = "server_error", True
        else:
            code, retryable = "server_error", status_code < 500
        if "page publishing authorization" in message.lower() or "ppa" in message.lower():
            code, retryable = "application_review_required", False
        return PlatformApiError(
            f"Instagram {operation} failed: {message} [{provider_code}]",
            code=code,
            retryable=retryable,
            provider_code=provider_code or None,
            status_code=502 if retryable else 400,
        )
