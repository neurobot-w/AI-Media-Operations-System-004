from __future__ import annotations

import builtins
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.connectors.base import ConnectorError
from app.connectors.youtube.data_api import YouTubeDataAPI
from app.connectors.youtube.public_feed import PROVIDER as PUBLIC_PROVIDER
from app.connectors.youtube.public_feed import YouTubePublicResearch
from app.database.engine import Database
from app.intelligence.agents import CompetitorAnalysisAgent
from app.intelligence.niche_presets import preset_for_active
from app.intelligence.niche_scope import active_niche_slug
from app.intelligence.types import (
    CompetitorAnalysisInput,
    CompetitorChannelObservation,
    CompetitorVideoObservation,
)
from app.models import CompetitorChannel, CompetitorVideo, NicheConfiguration
from app.schemas.intelligence import (
    CompetitorAnalysisOut,
    CompetitorCreate,
    CompetitorList,
    CompetitorOut,
    CompetitorSuggestion,
    CompetitorSuggestionList,
    CompetitorUpdate,
    CompetitorVideoOut,
    CompetitorVideosPage,
)

logger = logging.getLogger(__name__)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _age_days(published_at: datetime | None, now: datetime) -> float | None:
    published = _aware(published_at)
    if published is None:
        return None
    return max(0.0, (now - published).total_seconds() / 86400)


_API_NOTES = {
    "authentication": "YouTube API key was rejected",
    "quota_exceeded": "YouTube API quota is used up for today",
    "configured_quota_limit": "YouTube API daily limit reached",
    "rate_limited": "YouTube API is rate limiting",
    "not_configured": "No YouTube API key",
}


def _api_note(error: ConnectorError) -> str:
    """Why the official API was skipped, in words; the numbers shown are still real."""
    reason = _API_NOTES.get(error.category, f"YouTube API failed ({error.category})")
    return f"{reason}. Showing the channel's public page and latest uploads instead."[:120]


def _aware_iso(value: datetime | None) -> str | None:
    aware = _aware(value)
    return aware.isoformat() if aware is not None else None


class CompetitorService:
    def __init__(
        self,
        database: Database,
        youtube: YouTubeDataAPI,
        *,
        retention_days: int,
        public: YouTubePublicResearch | None = None,
    ) -> None:
        self.database = database
        self.youtube = youtube
        self.public = public or YouTubePublicResearch()
        self.retention_days = retention_days
        self.agent = CompetitorAnalysisAgent()

    async def create(self, payload: CompetitorCreate) -> CompetitorOut:
        channel_url = str(payload.channel_url).rstrip("/")
        mode, identifier = self.youtube._channel_identifier(channel_url)
        external_id = identifier if mode == "id" else None
        async with self.database.session_factory() as session:
            existing = await session.scalar(
                select(CompetitorChannel).where(
                    CompetitorChannel.platform == "youtube",
                    CompetitorChannel.channel_url == channel_url,
                )
            )
            active = await active_niche_slug(session)
            if existing is not None:
                if existing.niche_slug == active:
                    raise ValueError("This channel is already on the competitor watchlist.")
                # The channel is tracked for another niche: move it to the active one.
                existing.niche_slug = active
                existing.enabled = True
                existing.updated_at = datetime.now(UTC)
                await session.commit()
                await session.refresh(existing)
                return self._channel_out(existing, 0)
            row = CompetitorChannel(
                platform="youtube",
                niche_slug=active,
                external_id=external_id,
                channel_url=channel_url,
                handle=identifier if mode == "forHandle" else None,
                name=payload.name or f"Pending channel {identifier[:50]}",
                category=payload.category,
                category_slugs=payload.category_slugs,
                priority=payload.priority,
                connector_status="not_tested",
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("This channel is already on the competitor watchlist.") from None
            await session.refresh(row)
            return self._channel_out(row, 0)

    async def list(self, *, limit: int = 50, offset: int = 0) -> CompetitorList:
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
            total = int(
                await session.scalar(
                    select(func.count())
                    .select_from(CompetitorChannel)
                    .where(CompetitorChannel.niche_slug == active)
                )
                or 0
            )
            rows = list(
                (
                    await session.execute(
                        select(CompetitorChannel, func.count(CompetitorVideo.id))
                        .outerjoin(
                            CompetitorVideo, CompetitorVideo.competitor_id == CompetitorChannel.id
                        )
                        .where(CompetitorChannel.niche_slug == active)
                        .group_by(CompetitorChannel.id)
                        .order_by(CompetitorChannel.priority.desc(), CompetitorChannel.name.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
        return CompetitorList(
            items=[
                self._channel_out(channel, int(video_count or 0)) for channel, video_count in rows
            ],
            count=total,
            limit=limit,
            offset=offset,
        )

    async def get(self, competitor_id: uuid.UUID) -> CompetitorOut | None:
        async with self.database.session_factory() as session:
            row = await session.get(CompetitorChannel, competitor_id)
            if row is None:
                return None
            count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(CompetitorVideo)
                    .where(CompetitorVideo.competitor_id == competitor_id)
                )
                or 0
            )
            return self._channel_out(row, count)

    async def update(
        self, competitor_id: uuid.UUID, payload: CompetitorUpdate
    ) -> CompetitorOut | None:
        async with self.database.session_factory() as session:
            row = await session.get(CompetitorChannel, competitor_id)
            if row is None:
                return None
            for name in ("name", "category", "category_slugs", "priority", "enabled"):
                if name in payload.model_fields_set:
                    setattr(row, name, getattr(payload, name))
            row.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(row)
            count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(CompetitorVideo)
                    .where(CompetitorVideo.competitor_id == competitor_id)
                )
                or 0
            )
            return self._channel_out(row, count)

    async def suggest(self, *, limit: int = 8) -> CompetitorSuggestionList:
        """Channels publishing in the active niche that are not watched yet."""
        async with self.database.session_factory() as session:
            config = await session.get(NicheConfiguration, "default")
            active = await active_niche_slug(session)
            preset = preset_for_active(active, config.niche_label if config else None)
            watched = set(
                (
                    await session.scalars(
                        select(CompetitorChannel.external_id).where(
                            CompetitorChannel.niche_slug == active,
                            CompetitorChannel.external_id.is_not(None),
                        )
                    )
                ).all()
            )
        keywords = [preset.name, *preset.default_keywords[:2]]
        query = " ".join(dict.fromkeys(word for word in keywords if word))[:200]
        base = CompetitorSuggestionList(
            niche_slug=active, niche_label=preset.name, query=query, configured=False, items=[]
        )
        api_problem: str | None = None
        if self.youtube.configured:
            try:
                videos = await self.youtube.search_videos(
                    query, max_results=50, published_after=datetime.now(UTC) - timedelta(days=90)
                )
            except ConnectorError as exc:
                api_problem = exc.safe_message
        else:
            api_problem = "YOUTUBE_DATA_API_KEY is not set."
        if api_problem is not None:
            return await self._basic_suggestions(base, query, watched, limit, api_problem)
        base.configured = True
        grouped: dict[str, list[str]] = {}
        for video in videos:
            if video.channel_id and video.channel_id not in watched:
                grouped.setdefault(video.channel_id, []).append(video.title)
        ranked = sorted(grouped.items(), key=lambda item: len(item[1]), reverse=True)[:limit]
        for channel_id, titles in ranked:
            try:
                channel = await self.youtube.resolve_channel(channel_id)
            except ConnectorError:
                continue
            base.items.append(
                CompetitorSuggestion(
                    channel_id=channel.channel_id,
                    channel_url=channel.channel_url,
                    name=channel.title,
                    handle=channel.handle,
                    thumbnail_url=str(channel.thumbnail_url) if channel.thumbnail_url else None,
                    subscriber_count=channel.subscriber_count,
                    matched_videos=len(titles),
                    sample_titles=titles[:3],
                )
            )
        if not base.items:
            base.message = "No new channels found for this niche in the last 90 days."
        return base

    async def _basic_suggestions(
        self,
        base: CompetitorSuggestionList,
        query: str,
        watched: set[str],
        limit: int,
        reason: str,
    ) -> CompetitorSuggestionList:
        """Channels from YouTube's public search page when the API can't be used."""
        try:
            found = await self.public.search_channels(query)
        except ConnectorError as exc:
            base.message = f"{reason} Basic research also failed: {exc.safe_message}"
            return base
        grouped: dict[str, dict[str, Any]] = {}
        for item in found:
            channel_id = item["channel_id"]
            if channel_id in watched:
                continue
            entry = grouped.setdefault(
                channel_id, {"name": item["name"], "handle": item.get("handle"), "titles": []}
            )
            entry["titles"].append(item["title"])
        ranked = sorted(grouped.items(), key=lambda pair: len(pair[1]["titles"]), reverse=True)
        for channel_id, entry in ranked[:limit]:
            base.items.append(
                CompetitorSuggestion(
                    channel_id=channel_id,
                    channel_url=f"https://www.youtube.com/channel/{channel_id}",
                    name=entry["name"] or channel_id,
                    handle=entry["handle"],
                    thumbnail_url=None,
                    subscriber_count=None,
                    matched_videos=len(entry["titles"]),
                    sample_titles=entry["titles"][:3],
                )
            )
        base.message = (
            f"Basic research (YouTube public search): {reason} Subscriber counts are unknown here."
        )
        if not base.items:
            base.message = f"{reason} Basic research found no new channels for this niche."
        return base

    async def delete(self, competitor_id: uuid.UUID) -> bool:
        async with self.database.session_factory() as session:
            row = await session.get(CompetitorChannel, competitor_id)
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def refresh(self, competitor_id: uuid.UUID) -> CompetitorOut | None:
        async with self.database.session_factory() as session:
            channel = await session.get(CompetitorChannel, competitor_id)
            if channel is None:
                return None
            channel_url = channel.channel_url
            retention = await session.get(NicheConfiguration, "default")
            retention_days = retention.youtube_retention_days if retention else self.retention_days
        provider = "youtube_data_api_v3"
        api_error: ConnectorError | None = None
        metadata = None
        videos: list = []
        if self.youtube.configured:
            try:
                metadata = await self.youtube.resolve_channel(channel_url)
                page = (
                    await self.youtube.list_upload_videos(
                        metadata.uploads_playlist_id or "",
                        max_pages=self.youtube.max_pages_per_refresh,
                    )
                    if metadata.uploads_playlist_id
                    else None
                )
                videos = page.items if page else []
            except ConnectorError as error:
                api_error = error
                metadata = None
        if metadata is None:
            try:
                metadata = await self.public.resolve_channel(channel_url)
                feed_title, videos = await self.public.latest_videos(metadata.channel_id)
                if feed_title and metadata.title == metadata.channel_id:
                    metadata.title = feed_title
                provider = PUBLIC_PROVIDER
            except ConnectorError as fallback_error:
                error = api_error or fallback_error
                async with self.database.session_factory() as session:
                    row = await session.get(CompetitorChannel, competitor_id)
                    if row:
                        row.connector_status = (
                            "unavailable"
                            if error.category not in {"not_configured", "authentication"}
                            else error.category
                        )
                        row.last_refresh_error = (
                            f"{error.category}; basic research: {fallback_error.category}"
                        )[:120]
                        row.updated_at = datetime.now(UTC)
                        await session.commit()
                raise error from fallback_error
        basic = provider == PUBLIC_PROVIDER

        now = datetime.now(UTC)
        expires_at = now + timedelta(days=min(max(retention_days, 1), 30))
        async with self.database.session_factory() as session:
            channel = await session.get(CompetitorChannel, competitor_id)
            if channel is None:
                return None
            channel.external_id = metadata.channel_id
            channel.channel_url = metadata.channel_url
            channel.handle = metadata.handle or channel.handle
            channel.name = metadata.title
            channel.description = metadata.description[:2000] if metadata.description else None
            channel.thumbnail_url = str(metadata.thumbnail_url) if metadata.thumbnail_url else None
            channel.connector_status = "basic_research" if basic else "available"
            if not basic:
                channel.public_subscriber_count = (
                    None if metadata.hidden_subscriber_count else metadata.subscriber_count
                )
                channel.public_view_count = metadata.view_count
                channel.public_video_count = metadata.video_count
            else:
                # Read from the channel's public page; keep the last number when one is missing.
                if metadata.subscriber_count is not None:
                    channel.public_subscriber_count = metadata.subscriber_count
                if metadata.view_count is not None:
                    channel.public_view_count = metadata.view_count
                if metadata.video_count is not None:
                    channel.public_video_count = metadata.video_count
            channel.last_refreshed_at = now
            channel.last_refresh_error = _api_note(api_error) if api_error else None
            channel.api_metadata = {
                "subscriber_count_hidden": metadata.hidden_subscriber_count,
                "source": provider,
            }
            published_dates = [video.published_at for video in videos if video.published_at]
            channel.last_published_at = max(published_dates) if published_dates else None
            channel.updated_at = now
            for video in videos:
                current = await session.scalar(
                    select(CompetitorVideo).where(
                        CompetitorVideo.platform == "youtube",
                        CompetitorVideo.external_video_id == video.video_id,
                    )
                )
                values = {
                    "competitor_id": competitor_id,
                    "title": video.title[:1000],
                    "description_excerpt": video.description[:2000] if video.description else None,
                    "published_at": _aware(video.published_at),
                    "duration_seconds": video.duration_seconds,
                    "view_count": video.view_count,
                    "like_count": video.like_count,
                    "comment_count": video.comment_count,
                    "thumbnail_url": str(video.thumbnail_url) if video.thumbnail_url else None,
                    "category_id": video.category_id,
                    "video_url": str(video.video_url),
                    "public_metrics_available": list(video.metrics_available),
                    "retrieved_at": now,
                    "expires_at": expires_at,
                    "external_metadata": {"provider": provider},
                }
                if current is None:
                    session.add(
                        CompetitorVideo(
                            platform="youtube",
                            external_video_id=video.video_id,
                            **values,
                        )
                    )
                else:
                    for key, value in values.items():
                        setattr(current, key, value)
            await session.commit()
            await session.refresh(channel)
            count = int(
                await session.scalar(
                    select(func.count())
                    .select_from(CompetitorVideo)
                    .where(CompetitorVideo.competitor_id == competitor_id)
                )
                or 0
            )
            return self._channel_out(channel, count)

    async def videos(
        self,
        competitor_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> CompetitorVideosPage | None:
        now = datetime.now(UTC)
        async with self.database.session_factory() as session:
            channel = await session.get(CompetitorChannel, competitor_id)
            if channel is None:
                return None
            base = select(CompetitorVideo).where(CompetitorVideo.competitor_id == competitor_id)
            rows = list(
                (
                    await session.scalars(
                        base.order_by(CompetitorVideo.published_at.desc().nullslast())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            total = int(
                await session.scalar(
                    select(func.count())
                    .select_from(CompetitorVideo)
                    .where(CompetitorVideo.competitor_id == competitor_id)
                )
                or 0
            )
        items: list[CompetitorVideoOut] = []
        for row in rows:
            age = _age_days(row.published_at, now)
            views_per_day = (
                round(row.view_count / max(age, 1.0), 2)
                if row.view_count is not None and age is not None
                else None
            )
            items.append(
                CompetitorVideoOut(
                    id=row.id,
                    platform=row.platform,
                    external_video_id=row.external_video_id,
                    title=row.title,
                    description_excerpt=row.description_excerpt,
                    published_at=_aware(row.published_at),
                    duration_seconds=row.duration_seconds,
                    view_count=row.view_count,
                    like_count=row.like_count,
                    comment_count=row.comment_count,
                    thumbnail_url=row.thumbnail_url,
                    category_id=row.category_id,
                    video_url=row.video_url,
                    public_metrics_available=list(row.public_metrics_available or []),
                    retrieved_at=_aware(row.retrieved_at) or now,
                    expires_at=_aware(row.expires_at) or now,
                    age_days=round(age, 2) if age is not None else None,
                    views_per_day_estimate=views_per_day,
                )
            )
        return CompetitorVideosPage(
            items=items, count=len(items), limit=limit, offset=offset, tracked_total=total
        )

    async def analysis(
        self, competitor_id: uuid.UUID, *, discovered_topics: Sequence[str] | None = None
    ) -> CompetitorAnalysisOut | None:
        async with self.database.session_factory() as session:
            channel = await session.get(CompetitorChannel, competitor_id)
            if channel is None:
                return None
            videos = list(
                (
                    await session.scalars(
                        select(CompetitorVideo)
                        .where(CompetitorVideo.competitor_id == competitor_id)
                        .order_by(CompetitorVideo.published_at.desc().nullslast())
                        .limit(500)
                    )
                ).all()
            )
        observation = CompetitorChannelObservation(
            channel_id=str(channel.id),
            channel_name=channel.name,
            category=channel.category,
            category_slugs=list(channel.category_slugs or []),
            channel_url=channel.channel_url,
            public_subscriber_count=channel.public_subscriber_count,
            public_video_count=channel.public_video_count,
            public_view_count=channel.public_view_count,
            videos=[
                CompetitorVideoObservation(
                    video_id=video.external_video_id,
                    title=video.title,
                    description_excerpt=video.description_excerpt,
                    published_at=_aware_iso(video.published_at),
                    duration_seconds=video.duration_seconds,
                    view_count=video.view_count,
                    like_count=video.like_count,
                    comment_count=video.comment_count,
                    video_url=video.video_url,
                )
                for video in videos
            ],
        )
        result = self.agent.analyze(
            CompetitorAnalysisInput(
                channels=[observation],
                discovered_topics=list(discovered_topics or []),
            )
        ).channels[0]
        return CompetitorAnalysisOut(
            channel_id=competitor_id,
            sample_size=result.sample_size,
            average_views=result.average_views,
            median_views=result.median_views,
            median_likes=result.median_likes,
            median_comments=result.median_comments,
            median_duration_seconds=result.median_duration_seconds,
            public_metrics_available=result.public_metrics_available,
            most_viewed_videos=[item.model_dump(mode="json") for item in result.most_viewed_videos],
            recent_videos=[item.model_dump(mode="json") for item in result.recent_videos],
            repeated_subjects=result.repeated_subjects,
            title_patterns=result.title_patterns,
            coverage_gaps=result.coverage_gaps,
            differentiation_angles=result.differentiation_angles,
            limitations=result.limitations,
            last_refreshed_at=_aware(channel.last_refreshed_at),
        )

    async def observations(
        self, *, limit_videos_per_channel: int = 300
    ) -> builtins.list[CompetitorChannelObservation]:
        async with self.database.session_factory() as session:
            active = await active_niche_slug(session)
            channels = list(
                (
                    await session.scalars(
                        select(CompetitorChannel).where(
                            CompetitorChannel.enabled.is_(True),
                            CompetitorChannel.platform == "youtube",
                            CompetitorChannel.niche_slug == active,
                        )
                    )
                ).all()
            )
            observations: list[CompetitorChannelObservation] = []
            for channel in channels:
                videos = list(
                    (
                        await session.scalars(
                            select(CompetitorVideo)
                            .where(
                                CompetitorVideo.competitor_id == channel.id,
                                CompetitorVideo.expires_at > datetime.now(UTC),
                            )
                            .order_by(CompetitorVideo.published_at.desc().nullslast())
                            .limit(limit_videos_per_channel)
                        )
                    ).all()
                )
                observations.append(
                    CompetitorChannelObservation(
                        channel_id=str(channel.id),
                        channel_name=channel.name,
                        category=channel.category,
                        category_slugs=list(channel.category_slugs or []),
                        channel_url=channel.channel_url,
                        public_subscriber_count=channel.public_subscriber_count,
                        public_video_count=channel.public_video_count,
                        public_view_count=channel.public_view_count,
                        videos=[
                            CompetitorVideoObservation(
                                video_id=video.external_video_id,
                                title=video.title,
                                description_excerpt=video.description_excerpt,
                                published_at=_aware_iso(video.published_at),
                                duration_seconds=video.duration_seconds,
                                view_count=video.view_count,
                                like_count=video.like_count,
                                comment_count=video.comment_count,
                                video_url=video.video_url,
                            )
                            for video in videos
                        ],
                    )
                )
        return observations

    @staticmethod
    def _channel_out(row: CompetitorChannel, tracked_video_count: int) -> CompetitorOut:
        return CompetitorOut(
            id=row.id,
            platform=row.platform,
            external_id=row.external_id,
            channel_url=row.channel_url,
            handle=row.handle,
            name=row.name,
            description=row.description,
            thumbnail_url=row.thumbnail_url,
            category=row.category,
            category_slugs=list(row.category_slugs or []),
            priority=row.priority,
            enabled=row.enabled,
            connector_status=row.connector_status,
            public_subscriber_count=row.public_subscriber_count,
            public_view_count=row.public_view_count,
            public_video_count=row.public_video_count,
            tracked_video_count=tracked_video_count,
            last_published_at=_aware(row.last_published_at),
            last_refreshed_at=_aware(row.last_refreshed_at),
            last_refresh_error=row.last_refresh_error,
            created_at=_aware(row.created_at),
            updated_at=_aware(row.updated_at),
        )
