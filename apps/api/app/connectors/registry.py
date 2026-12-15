from __future__ import annotations

from typing import Any

from app.connectors.base import SearchProvider, UsageRecorder
from app.connectors.cache import ConnectorCache
from app.connectors.embeddings import OpenAIEmbeddingProvider
from app.connectors.manual import ManualResearchConnector
from app.connectors.optional_platforms import MetaInstagramConnector, TikTokResearchConnector
from app.connectors.search.tavily import TavilySearchProvider
from app.connectors.youtube.data_api import YouTubeDataAPI
from app.core.config import Settings


class ConnectorRegistry:
    """Owns external connector lifetimes and reports configured vs actually tested state."""

    def __init__(
        self,
        settings: Settings,
        *,
        redis_client: Any | None,
        usage_recorder: UsageRecorder,
        quota_guard: Any | None = None,
    ) -> None:
        self.settings = settings
        self.cache = ConnectorCache(redis_client)
        self.manual = ManualResearchConnector()
        self.search: SearchProvider | None = None
        if settings.web_search_provider == "tavily":
            self.search = TavilySearchProvider(
                api_key=settings.tavily_api_key,
                timeout_seconds=settings.tavily_request_timeout_seconds,
                max_retries=2,
                cache=self.cache,
                cache_ttl_seconds=settings.tavily_cache_ttl_seconds,
                usage_recorder=usage_recorder,
            )
        self.youtube = YouTubeDataAPI(
            api_key=settings.youtube_data_api_key,
            timeout_seconds=settings.youtube_request_timeout_seconds,
            max_retries=2,
            cache=self.cache,
            cache_ttl_seconds=settings.youtube_cache_ttl_seconds,
            max_pages_per_refresh=settings.youtube_max_pages_per_refresh,
            quota_unit_costs=settings.youtube_quota_unit_costs,
            daily_quota_limit=settings.youtube_daily_quota_limit,
            usage_recorder=usage_recorder,
            quota_guard=quota_guard,
        )
        self.meta = MetaInstagramConnector(
            enabled=settings.meta_api_enabled,
            access_token=settings.meta_access_token,
        )
        self.tiktok = TikTokResearchConnector(
            enabled=settings.tiktok_research_enabled,
            approved=settings.tiktok_research_approved,
            client_key=settings.tiktok_client_key,
            client_secret=settings.tiktok_client_secret,
        )
        self.embeddings = OpenAIEmbeddingProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_embedding_model,
            base_url=settings.openai_base_url,
            timeout_seconds=settings.llm_request_timeout,
            usage_recorder=usage_recorder,
        )

    def status(self) -> list[dict[str, Any]]:
        search_configured = self.search.configured if self.search else False
        return [
            {
                "name": "youtube_data_api_v3",
                "platform": "youtube",
                "status": "configured_not_live_tested"
                if self.youtube.configured
                else "not_configured",
                "configured": self.youtube.configured,
                "available_data": [
                    "channel_metadata",
                    "uploads_playlist",
                    "video_metadata",
                    "public_view_like_comment_counts_when_returned",
                    "publication_date",
                    "duration",
                    "thumbnails",
                ]
                if self.youtube.configured
                else [],
                "details": self.youtube.quota_snapshot(),
            },
            {
                "name": self.settings.web_search_provider,
                "platform": "web_search",
                "status": (
                    "disabled_by_configuration"
                    if self.settings.web_search_provider == "none"
                    else "configured_not_live_tested"
                    if search_configured
                    else "not_configured"
                ),
                "configured": search_configured,
                "available_data": [
                    "search_result_title",
                    "source_url",
                    "publisher_domain",
                    "provider_excerpt",
                    "publication_date_when_provided",
                ]
                if search_configured
                else [],
                "details": {
                    "provider": self.settings.web_search_provider,
                    "max_results_per_query": self.settings.tavily_max_results,
                },
            },
            {
                "name": "manual_research",
                "platform": "manual",
                "status": "available",
                "configured": True,
                "available_data": [
                    "user_supplied_topic",
                    "optional_source_url",
                    "optional_excerpt",
                    "event_date",
                ],
                "details": {},
            },
            {
                **self.meta.status,
                "details": {
                    "permissions_required": (
                        "approved Meta Graph API access for own professional account"
                    )
                },
            },
            {**self.tiktok.status, "details": {"approval_required": True}},
            {
                "name": "openai_embeddings",
                "platform": "semantic_deduplication",
                "status": "configured_not_live_tested"
                if self.embeddings.configured
                else "disabled_optional",
                "configured": self.embeddings.configured,
                "available_data": ["optional_topic_vectors"] if self.embeddings.configured else [],
                "details": {"model": self.settings.openai_embedding_model or None},
            },
        ]

    async def close(self) -> None:
        if self.search is not None:
            await self.search.close()
        await self.youtube.close()
        await self.embeddings.close()
