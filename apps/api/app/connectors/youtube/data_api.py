from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError

from app.connectors.base import ChannelMetadata, ConnectorError, UsageRecorder, VideoMetadata
from app.connectors.cache import ConnectorCache

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VideoPage:
    items: list[VideoMetadata]
    next_page_token: str | None
    pages_fetched: int


class YouTubeDataAPI:
    """Official YouTube Data API v3 adapter for public channel/video metadata only."""

    name = "youtube_data_api_v3"
    endpoint = "https://www.googleapis.com/youtube/v3"

    def __init__(
        self,
        *,
        api_key: SecretStr,
        timeout_seconds: float = 15,
        max_retries: int = 2,
        cache: ConnectorCache | None = None,
        cache_ttl_seconds: int = 1800,
        max_pages_per_refresh: int = 3,
        quota_unit_costs: dict[str, int] | None = None,
        daily_quota_limit: int | None = None,
        usage_recorder: UsageRecorder | None = None,
        quota_guard: Callable[[str, int], Awaitable[bool]] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds
        self.max_pages_per_refresh = max(1, min(max_pages_per_refresh, 20))
        self.quota_unit_costs = quota_unit_costs or {}
        self.daily_quota_limit = daily_quota_limit
        self.usage_recorder = usage_recorder
        self.quota_guard = quota_guard
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._owns_client = client is None
        self._semaphore = asyncio.Semaphore(3)
        self._request_count = 0
        self._request_day = datetime.now(UTC).date()
        self._observed_quota_units = 0

    @property
    def configured(self) -> bool:
        return bool(self._api_key.get_secret_value().strip())

    async def resolve_channel(self, identifier: str) -> ChannelMetadata:
        if not self.configured:
            raise self._not_configured()
        mode, value = self._channel_identifier(identifier)
        params: dict[str, str | int] = {
            "part": "snippet,statistics,contentDetails",
            "maxResults": 1,
        }
        params[mode] = value
        payload = await self._request("channels.list", params)
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ConnectorError(
                self.name,
                "channel_not_found",
                safe_message=(
                    "The supplied channel identifier did not resolve through the YouTube Data API."
                ),
            )
        return self._parse_channel(items[0])

    @staticmethod
    def _channel_identifier(identifier: str) -> tuple[str, str]:
        candidate = identifier.strip()
        if candidate.startswith("@") and re.fullmatch(r"@[A-Za-z0-9._-]{3,60}", candidate):
            return "forHandle", candidate.lstrip("@")
        if re.fullmatch(r"UC[A-Za-z0-9_-]{20,30}", candidate):
            return "id", candidate
        url_candidate = candidate if "://" in candidate else f"https://{candidate}"
        parsed = urlsplit(url_candidate)
        host = (parsed.hostname or "").lower()
        if host not in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            raise ConnectorError(
                "youtube_data_api_v3",
                "invalid_channel_url",
                safe_message="Use a YouTube channel URL, handle, or channel ID.",
            )
        segments = [segment for segment in parsed.path.split("/") if segment]
        if segments and segments[0].startswith("@"):
            return "forHandle", segments[0].lstrip("@")
        if len(segments) >= 2 and segments[0] == "channel":
            return "id", segments[1]
        if len(segments) >= 2 and segments[0] == "user":
            return "forUsername", segments[1]
        if segments and segments[0].startswith("UC"):
            return "id", segments[0]
        raise ConnectorError(
            "youtube_data_api_v3",
            "unsupported_channel_url",
            safe_message="The YouTube URL must contain a public channel ID or handle.",
        )

    @staticmethod
    def _parse_channel(item: Any) -> ChannelMetadata:
        try:
            snippet = item.get("snippet") if isinstance(item, dict) else None
            statistics = item.get("statistics") if isinstance(item, dict) else None
            details = item.get("contentDetails") if isinstance(item, dict) else None
            if not isinstance(snippet, dict):
                raise ValueError("missing channel snippet")
            thumbnails = snippet.get("thumbnails", {})
            thumbnail = None
            if isinstance(thumbnails, dict):
                selected = (
                    thumbnails.get("medium") or thumbnails.get("default") or thumbnails.get("high")
                )
                if isinstance(selected, dict) and isinstance(selected.get("url"), str):
                    thumbnail = selected["url"]
            stats = statistics if isinstance(statistics, dict) else {}
            related = details.get("relatedPlaylists", {}) if isinstance(details, dict) else {}
            return ChannelMetadata(
                channel_id=str(item.get("id", "")),
                channel_url=f"https://www.youtube.com/channel/{item.get('id', '')}",
                title=str(snippet.get("title", "Unknown channel"))[:300],
                description=str(snippet.get("description", ""))[:2000] or None,
                handle=snippet.get("customUrl")
                if isinstance(snippet.get("customUrl"), str)
                else None,
                thumbnail_url=thumbnail,
                uploads_playlist_id=related.get("uploads") if isinstance(related, dict) else None,
                subscriber_count=_optional_int(stats.get("subscriberCount")),
                view_count=_optional_int(stats.get("viewCount")),
                video_count=_optional_int(stats.get("videoCount")),
                hidden_subscriber_count=bool(stats.get("hiddenSubscriberCount", False)),
                metadata={
                    "country": snippet.get("country")
                    if isinstance(snippet.get("country"), str)
                    else None,
                    "custom_url": snippet.get("customUrl")
                    if isinstance(snippet.get("customUrl"), str)
                    else None,
                    "subscriber_count_hidden": bool(stats.get("hiddenSubscriberCount", False)),
                },
            )
        except (AttributeError, TypeError, ValueError, ValidationError):
            raise ConnectorError(
                "youtube_data_api_v3",
                "malformed_response",
                safe_message=(
                    "YouTube returned channel metadata that did not match "
                    "the expected public schema."
                ),
            ) from None

    async def list_upload_videos(
        self,
        uploads_playlist_id: str,
        *,
        max_pages: int | None = None,
        page_token: str | None = None,
    ) -> VideoPage:
        page_limit = max(
            1, min(max_pages or self.max_pages_per_refresh, self.max_pages_per_refresh)
        )
        next_token = page_token
        videos: list[VideoMetadata] = []
        pages_fetched = 0
        for _ in range(page_limit):
            params: dict[str, str | int] = {
                "part": "snippet,contentDetails",
                "playlistId": uploads_playlist_id,
                "maxResults": 50,
                "fields": (
                    "nextPageToken,items(contentDetails/videoId,snippet/title,snippet/description,"
                    "snippet/publishedAt,snippet/thumbnails/medium/url)"
                ),
            }
            if next_token:
                params["pageToken"] = next_token
            payload = await self._request("playlistItems.list", params)
            pages_fetched += 1
            item_ids = self._playlist_video_ids(payload)
            if item_ids:
                videos.extend(await self.get_videos(item_ids))
            next_token = (
                payload.get("nextPageToken")
                if isinstance(payload.get("nextPageToken"), str)
                else None
            )
            if not next_token:
                break
        return VideoPage(items=videos, next_page_token=next_token, pages_fetched=pages_fetched)

    @staticmethod
    def _playlist_video_ids(payload: dict[str, Any]) -> list[str]:
        items = payload.get("items")
        if not isinstance(items, list):
            return []
        ids: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            details = item.get("contentDetails")
            video_id = details.get("videoId") if isinstance(details, dict) else None
            if isinstance(video_id, str) and video_id:
                ids.append(video_id)
        return list(dict.fromkeys(ids))

    async def get_videos(self, video_ids: list[str]) -> list[VideoMetadata]:
        validated_ids = list(
            dict.fromkeys(
                value for value in video_ids if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", value)
            )
        )
        result: list[VideoMetadata] = []
        for offset in range(0, len(validated_ids), 50):
            batch = validated_ids[offset : offset + 50]
            if not batch:
                continue
            payload = await self._request(
                "videos.list",
                {
                    "part": "snippet,contentDetails,statistics",
                    "id": ",".join(batch),
                    "maxResults": 50,
                    "fields": (
                        "items(id,snippet(channelId,title,description,publishedAt,categoryId,"
                        "thumbnails/medium/url),contentDetails/duration,"
                        "statistics(viewCount,likeCount,commentCount))"
                    ),
                },
            )
            items = payload.get("items")
            if isinstance(items, list):
                for item in items:
                    try:
                        result.append(self._parse_video(item))
                    except ConnectorError as error:
                        logger.warning(
                            "youtube_video_item_skipped", extra={"error_category": error.category}
                        )
        return result

    async def search_videos(
        self,
        query: str,
        *,
        max_results: int = 5,
        published_after: datetime | None = None,
        order: str = "date",
    ) -> list[VideoMetadata]:
        params: dict[str, str | int] = {
            "part": "snippet",
            "type": "video",
            "order": order if order in {"date", "relevance", "viewCount"} else "date",
            "maxResults": max(1, min(max_results, 50)),
            "q": query[:500],
            "fields": (
                "nextPageToken,items(id/videoId,snippet(channelId,title,description,publishedAt,"
                "categoryId,thumbnails/medium/url))"
            ),
        }
        if published_after:
            date = published_after
            if date.tzinfo is None:
                date = date.replace(tzinfo=UTC)
            params["publishedAfter"] = (
                date.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
            )
        response = await self._request("search.list", params)
        ids: list[str] = []
        items = response.get("items")
        if isinstance(items, list):
            ids = [
                str(item.get("id", {}).get("videoId"))
                for item in items
                if isinstance(item, dict)
                and isinstance(item.get("id"), dict)
                and item["id"].get("videoId")
            ]
        return await self.get_videos(ids)

    @staticmethod
    def _parse_video(item: Any) -> VideoMetadata:
        try:
            if not isinstance(item, dict):
                raise ValueError("video item is not an object")
            snippet = item.get("snippet", {})
            details = item.get("contentDetails", {})
            stats = item.get("statistics", {})
            if (
                not isinstance(snippet, dict)
                or not isinstance(details, dict)
                or not isinstance(stats, dict)
            ):
                raise ValueError("video subfields are invalid")
            thumbnails = snippet.get("thumbnails", {})
            thumbnail = None
            if isinstance(thumbnails, dict):
                selected = (
                    thumbnails.get("medium") or thumbnails.get("default") or thumbnails.get("high")
                )
                if isinstance(selected, dict) and isinstance(selected.get("url"), str):
                    thumbnail = selected["url"]
            published_at = _parse_datetime(snippet.get("publishedAt"))
            metrics = [name for name in ("viewCount", "likeCount", "commentCount") if name in stats]
            video_id = str(item.get("id", ""))
            return VideoMetadata(
                video_id=video_id,
                channel_id=str(snippet.get("channelId", "")),
                title=str(snippet.get("title", "Untitled video"))[:1000],
                description=str(snippet.get("description", ""))[:2000],
                published_at=published_at,
                duration_seconds=_duration_seconds(details.get("duration")),
                view_count=_optional_int(stats.get("viewCount")),
                like_count=_optional_int(stats.get("likeCount")),
                comment_count=_optional_int(stats.get("commentCount")),
                thumbnail_url=thumbnail,
                category_id=str(snippet.get("categoryId"))
                if snippet.get("categoryId") is not None
                else None,
                video_url=f"https://www.youtube.com/watch?v={video_id}",
                metrics_available=metrics,
                metadata={
                    "channel_id": snippet.get("channelId"),
                    "provider": "youtube_data_api_v3",
                },
            )
        except (AttributeError, TypeError, ValueError, ValidationError):
            raise ConnectorError(
                "youtube_data_api_v3",
                "malformed_response",
                safe_message=(
                    "YouTube returned video metadata that did not match the expected public schema."
                ),
            ) from None

    async def _request(self, operation: str, params: dict[str, str | int]) -> dict[str, Any]:
        if not self.configured:
            raise self._not_configured()
        today = datetime.now(UTC).date()
        if today != self._request_day:
            self._request_day = today
            self._request_count = 0
            self._observed_quota_units = 0
        request_params = {**params, "key": self._api_key.get_secret_value()}
        cache_identity = {"operation": operation, "params": params}
        if self.cache:
            cached = await self.cache.get(self.name, cache_identity)
            if isinstance(cached, dict):
                return cached

        quota_units = self.quota_unit_costs.get(operation)
        if self.daily_quota_limit is not None and quota_units is not None:
            try:
                allowed = (
                    await self.quota_guard(operation, quota_units)
                    if self.quota_guard is not None
                    else self._observed_quota_units + quota_units <= self.daily_quota_limit
                )
            except Exception as exc:
                logger.warning(
                    "youtube_quota_guard_failed", extra={"exception_type": type(exc).__name__}
                )
                raise ConnectorError(
                    self.name,
                    "quota_guard_unavailable",
                    safe_message=(
                        "The configured YouTube quota guard could not verify usage; "
                        "the request was not sent."
                    ),
                ) from None
            if not allowed:
                raise ConnectorError(
                    self.name,
                    "configured_quota_limit",
                    safe_message="The locally configured YouTube quota guard is active.",
                )

        async with self._semaphore:
            for attempt in range(self.max_retries + 1):
                self._request_count += 1
                try:
                    response = await self._client.get(
                        f"{self.endpoint}/{operation}",
                        params=request_params,
                    )
                    try:
                        payload: Any = response.json()
                    except ValueError:
                        payload = None
                    reason = _api_error_reason(payload)
                    if response.status_code == 429 or reason in {
                        "rateLimitExceeded",
                        "userRateLimitExceeded",
                    }:
                        if attempt < self.max_retries:
                            await self._record_usage(operation, "rate_limited")
                            await asyncio.sleep(min(_retry_after_seconds(response), 5.0))
                            continue
                        await self._record_usage(operation, "rate_limited")
                        raise ConnectorError(self.name, "rate_limited", retryable=True)
                    if reason == "quotaExceeded" or self._quota_exceeded(
                        response.status_code, payload
                    ):
                        await self._record_usage(operation, "quota_exceeded")
                        raise ConnectorError(
                            self.name,
                            "quota_exceeded",
                            safe_message=(
                                "YouTube API quota was exhausted; wait for the "
                                "provider quota window or configure an approved quota allocation."
                            ),
                        )
                    if response.status_code >= 500:
                        if attempt < self.max_retries:
                            await self._record_usage(operation, "service_unavailable")
                            await asyncio.sleep(min(0.4 * (2**attempt), 3.0))
                            continue
                        await self._record_usage(operation, "service_unavailable")
                        raise ConnectorError(self.name, "service_unavailable", retryable=True)
                    if response.status_code in {401, 403} or _key_rejected(payload):
                        await self._record_usage(operation, "authentication_error")
                        raise ConnectorError(
                            self.name,
                            "authentication",
                            safe_message=(
                                "YouTube Data API access was denied; verify the "
                                "key, API enablement and project restrictions."
                            ),
                        )
                    if response.status_code >= 400:
                        await self._record_usage(operation, "request_error")
                        raise ConnectorError(
                            self.name,
                            "invalid_request",
                            safe_message="YouTube Data API rejected the request.",
                        )
                    if not isinstance(payload, dict):
                        await self._record_usage(operation, "malformed_response")
                        raise ConnectorError(self.name, "malformed_response")
                    await self._record_usage(operation, "success")
                    if self.cache:
                        await self.cache.set(
                            self.name,
                            cache_identity,
                            payload,
                            ttl_seconds=self.cache_ttl_seconds,
                        )
                    return payload
                except ConnectorError:
                    raise
                except httpx.TimeoutException:
                    await self._record_usage(operation, "timeout")
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(0.4 * (2**attempt), 3.0))
                        continue
                    raise ConnectorError(self.name, "timeout", retryable=True) from None
                except httpx.NetworkError:
                    await self._record_usage(operation, "network_error")
                    if attempt < self.max_retries:
                        await asyncio.sleep(min(0.4 * (2**attempt), 3.0))
                        continue
                    raise ConnectorError(self.name, "network", retryable=True) from None
                except (ValueError, TypeError):
                    await self._record_usage(operation, "malformed_response")
                    raise ConnectorError(self.name, "malformed_response") from None
        raise ConnectorError(self.name, "unknown")

    def _quota_exceeded(self, status_code: int, payload: Any) -> bool:
        if status_code != 403:
            return False
        reason = _api_error_reason(payload)
        return reason in {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"}

    async def _record_usage(self, operation: str, outcome: str) -> None:
        units = self.quota_unit_costs.get(operation)
        self._observed_quota_units += units or 0
        if self.usage_recorder is None:
            return
        try:
            await self.usage_recorder(
                provider=self.name,
                operation=operation,
                outcome=outcome,
                quota_units=units,
                usage_metadata={"quota_units_configured": units is not None},
            )
        except Exception as exc:
            logger.warning(
                "connector_usage_record_failed",
                extra={"provider": self.name, "exception_type": type(exc).__name__},
            )

    def quota_snapshot(self) -> dict[str, object]:
        return {
            "request_count_since_process_start": self._request_count,
            "quota_units_estimated": self._observed_quota_units if self.quota_unit_costs else None,
            "quota_unit_costs_configured": bool(self.quota_unit_costs),
            "configured_daily_quota_limit": self.daily_quota_limit,
            "limit_source": "operator_configuration"
            if self.daily_quota_limit is not None
            else "unknown",
            "quota_limit_enforceable": self.daily_quota_limit is not None
            and bool(self.quota_unit_costs),
            "quota_guard_active": (
                self.daily_quota_limit is not None
                and bool(self.quota_unit_costs)
                and self._observed_quota_units >= self.daily_quota_limit
            ),
        }

    async def test_connection(self) -> ChannelMetadata:
        return await self.resolve_channel("UC_x5XG1OV2P6uZZ5FSM9Ttw")

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @staticmethod
    def _not_configured() -> ConnectorError:
        return ConnectorError(
            "youtube_data_api_v3",
            "not_configured",
            safe_message="YouTube Data API credentials are not configured.",
        )


def _key_rejected(payload: Any) -> bool:
    """Google answers 400, not 401, to a key it does not recognise."""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return False
    details = error.get("details")
    reasons = (
        [item.get("reason") for item in details if isinstance(item, dict)]
        if isinstance(details, list)
        else []
    )
    message = str(error.get("message") or "").lower()
    return "API_KEY_INVALID" in reasons or "api key not valid" in message


def _api_error_reason(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    errors = error.get("errors")
    if isinstance(errors, list):
        for item in errors:
            if isinstance(item, dict):
                reason = item.get("reason")
                if isinstance(reason, str):
                    return reason
    status = error.get("status")
    return status if isinstance(status, str) else None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _duration_seconds(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value)
    if not match:
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def _retry_after_seconds(response: httpx.Response) -> float:
    retry_after = response.headers.get("Retry-After", "")
    try:
        return max(0.2, min(float(retry_after), 5.0))
    except ValueError:
        return 0.5
