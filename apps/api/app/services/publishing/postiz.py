"""Postiz client: one place to post and schedule the final video and shorts everywhere.

Postiz (https://github.com/gitroomhq/postiz-app) holds the social channel connections
(YouTube, TikTok, Instagram, X, LinkedIn, Facebook, Threads, Pinterest, Reddit, Bluesky
and more) and publishes on its own schedule. We only call its public API:
https://docs.postiz.com/public-api/introduction
"""

from __future__ import annotations

import mimetypes
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

CLOUD_URL = "https://api.postiz.com/public/v1"

# Settings each platform requires on a video post. Anything not listed only needs __type.
_VIDEO_SETTINGS: dict[str, dict[str, Any]] = {
    "youtube": {"type": "public", "selfDeclaredMadeForKids": "no"},
    "tiktok": {
        "privacy_level": "PUBLIC_TO_EVERYONE",
        "duet": False,
        "stitch": False,
        "comment": True,
        "autoAddMusic": "no",
        "brand_content_toggle": False,
        "brand_organic_toggle": False,
        "content_posting_method": "DIRECT_POST",
    },
    "instagram": {"post_type": "post", "collaborators": []},
    "instagram-standalone": {"post_type": "post", "collaborators": []},
    "x": {"who_can_reply_post": "everyone"},
    "linkedin": {"post_as_images_carousel": False},
    "linkedin-page": {"post_as_images_carousel": False},
}
# Platforms whose post needs a title of its own.
_TITLED = {"youtube", "tiktok", "pinterest", "dribbble", "medium", "devto", "hashnode", "wordpress"}
# Platforms that need a choice only the user can make (board, subreddit, channel).
NEEDS_TARGET = {"reddit", "lemmy", "discord", "slack", "pinterest", "skool", "whop", "listmonk"}


class PostizError(Exception):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


_AI_FLAG = {
    "youtube": "made_with_ai",
    "instagram": "made_with_ai",
    "instagram-standalone": "made_with_ai",
    "tiktok": "video_made_with_ai",
}


def post_settings(identifier: str, title: str, *, made_with_ai: bool = True) -> dict[str, Any]:
    settings: dict[str, Any] = {"__type": identifier, **_VIDEO_SETTINGS.get(identifier, {})}
    if identifier in _TITLED:
        settings["title"] = title[: 90 if identifier == "tiktok" else 100]
    if identifier in _AI_FLAG:
        settings[_AI_FLAG[identifier]] = made_with_ai
    return settings


def _base_url(url: str) -> str:
    base = (url or CLOUD_URL).strip().rstrip("/")
    if not base.endswith("/public/v1"):
        # A self-hosted Postiz address (https://postiz.example.com) serves the API here.
        base = f"{base}/api/public/v1" if not base.endswith("/api") else f"{base}/public/v1"
    return base


class PostizClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: SecretStr,
        timeout_seconds: float = 30,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = _base_url(base_url)
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip())

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout or self.timeout_seconds,
            transport=self._transport,
            headers={"Authorization": self._api_key.get_secret_value().strip()},
        )

    async def _call(
        self, method: str, path: str, *, read_seconds: float | None = None, **kwargs: Any
    ) -> Any:
        if not self.configured:
            raise PostizError("POSTIZ_API_KEY is not set, so Postiz cannot be reached.", 503)
        try:
            async with self._client(read_seconds) as client:
                response = await client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise PostizError(f"Postiz could not be reached at {self.base_url}.") from exc
        if response.status_code == 401:
            raise PostizError("Postiz rejected the API key (401). Check POSTIZ_API_KEY.", 502)
        if response.status_code == 402:
            raise PostizError("Your Postiz plan has no channels left.", 402)
        if response.status_code == 429:
            raise PostizError("Postiz post limit reached for this hour; try again later.", 429)
        if response.status_code >= 400:
            detail = ""
            try:
                body = response.json()
                detail = str(body.get("message") or body.get("error") or "")[:300]
            except (ValueError, AttributeError):
                detail = response.text[:300]
            raise PostizError(
                f"Postiz answered {response.status_code}{': ' + detail if detail else ''}",
                502 if response.status_code >= 500 else 400,
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    async def is_connected(self) -> bool:
        payload = await self._call("GET", "/is-connected")
        return bool(payload.get("connected", True)) if isinstance(payload, dict) else True

    async def channels(self) -> list[dict[str, Any]]:
        payload = await self._call("GET", "/integrations")
        items = payload if isinstance(payload, list) else []
        return [
            {
                "id": str(item.get("id")),
                "name": str(item.get("name") or ""),
                "platform": str(item.get("identifier") or ""),
                "picture": item.get("picture"),
                "profile": item.get("profile"),
                "disabled": bool(item.get("disabled")),
                "reconnect": bool(item.get("reconnectSuggested")),
                "needs_target": str(item.get("identifier") or "") in NEEDS_TARGET,
            }
            for item in items
            if isinstance(item, dict) and item.get("id")
        ]

    async def connect_link(self, platform: str, redirect_url: str | None = None) -> str:
        body: dict[str, Any] = {"integration": platform}
        if redirect_url:
            body["redirectUrl"] = redirect_url
        payload = await self._call("POST", "/integrations/connect", json=body)
        url = payload.get("url") if isinstance(payload, dict) else None
        if not url:
            raise PostizError("Postiz did not return a connect link for that platform.")
        return str(url)

    async def upload(self, path: Path) -> dict[str, str]:
        mime = mimetypes.guess_type(path.name)[0] or "video/mp4"
        with path.open("rb") as handle:
            payload = await self._call(
                "POST", "/upload", read_seconds=900, files={"file": (path.name, handle, mime)}
            )
        if not isinstance(payload, dict) or not payload.get("path"):
            raise PostizError("Postiz accepted the upload but returned no media path.")
        return {"id": str(payload.get("id") or ""), "path": str(payload["path"])}

    async def create_post(
        self,
        *,
        channels: list[dict[str, Any]],
        caption: str,
        title: str,
        media: dict[str, str],
        when: str,
        date: datetime,
        made_with_ai: bool = True,
    ) -> list[dict[str, Any]]:
        body = {
            "type": when,
            "date": date.isoformat().replace("+00:00", "Z"),
            "shortLink": False,
            "tags": [],
            "posts": [
                {
                    "integration": {"id": channel["id"]},
                    "value": [{"content": caption, "image": [media]}],
                    "settings": post_settings(
                        channel["platform"], title, made_with_ai=made_with_ai
                    ),
                }
                for channel in channels
            ],
        }
        payload = await self._call("POST", "/posts", json=body)
        return payload if isinstance(payload, list) else []

    async def posts(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        payload = await self._call(
            "GET",
            "/posts",
            params={
                "startDate": start.isoformat().replace("+00:00", "Z"),
                "endDate": end.isoformat().replace("+00:00", "Z"),
            },
        )
        raw = payload.get("posts") if isinstance(payload, dict) else payload
        out: list[dict[str, Any]] = []
        for post in raw or []:
            if not isinstance(post, dict):
                continue
            integration = post.get("integration") or {}
            out.append(
                {
                    "id": str(post.get("id")),
                    "content": str(post.get("content") or "")[:500],
                    "publish_date": post.get("publishDate"),
                    "state": str(post.get("state") or ""),
                    "url": post.get("releaseURL"),
                    "error": post.get("error"),
                    "channel": {
                        "id": integration.get("id"),
                        "name": integration.get("name"),
                        "platform": integration.get("providerIdentifier"),
                        "picture": integration.get("picture"),
                    },
                }
            )
        out.sort(key=lambda item: str(item["publish_date"] or ""))
        return out

    async def delete_post(self, post_id: str) -> None:
        try:
            await self._call("DELETE", f"/posts/{post_id}")
        except PostizError as exc:
            if "404" not in exc.message:
                raise
