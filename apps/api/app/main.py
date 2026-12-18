from __future__ import annotations

import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.api.routes import (
    analytics,
    audio,
    health,
    intelligence,
    orchestration,
    providers,
    publishing,
    reference,
    research,
    sections,
    shorts,
    storage,
    storytelling,
    system,
    video,
    visual,
)
from app.audio.worker import AudioBackgroundWorker
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import error_payload, is_admin_request_authorized, unauthorized_response
from app.database.engine import Database
from app.intelligence.service import IntelligenceService
from app.orchestration.foundation import FoundationWorkflow
from app.reference.service import ReferenceService
from app.reference.worker import ReferenceWorker
from app.sections.service import SectionService
from app.sections.worker import SectionWorker
from app.services.activity import ActivityService
from app.services.analytics.worker import AnalyticsWorkerLoop
from app.services.idempotency import IdempotencyGuard
from app.services.llm.registry import ProviderRegistry, build_provider_registry
from app.services.llm.retry import LLMRouter
from app.services.providers import ProviderMonitoringService
from app.services.publishing.worker import PublishingWorkerLoop
from app.shorts.worker import ShortsRenderWorkerLoop
from app.video.processing import FFmpegVideoProcessor
from app.video.worker import VideoRenderWorkerLoop
from app.visual.service import VisualProductionService
from app.visual.worker import VisualRenderWorker
from app.visual.workflow import VisualProductionPlanningWorkflow

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    database: Database | None = None,
    redis_client: Any | None = None,
    provider_registry: ProviderRegistry | None = None,
) -> FastAPI:
    runtime_settings = settings or get_settings()
    configure_logging(runtime_settings.log_level)

    owns_database = database is None
    db = database or Database(
        runtime_settings.database_url,
        pool_size=runtime_settings.database_pool_size,
        max_overflow=runtime_settings.database_max_overflow,
        pool_timeout=runtime_settings.database_pool_timeout_seconds,
    )
    owns_redis = redis_client is None
    redis = redis_client or Redis.from_url(
        runtime_settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=runtime_settings.redis_connect_timeout_seconds,
        socket_timeout=runtime_settings.redis_connect_timeout_seconds,
        health_check_interval=30,
    )
    owns_registry = provider_registry is None
    registry = provider_registry or build_provider_registry(runtime_settings)
    activity_service = ActivityService(db)
    llm_router = LLMRouter(
        registry=registry,
        max_retries=runtime_settings.llm_max_retries,
        retry_backoff_seconds=runtime_settings.llm_retry_backoff_seconds,
        attempt_recorder=activity_service.record_ai_attempt,
    )
    provider_monitor = ProviderMonitoringService(registry, activity_service)
    foundation_workflow = FoundationWorkflow(llm_router, activity_service)
    intelligence_service = IntelligenceService(
        db,
        runtime_settings,
        redis_client=redis,
        llm_router=llm_router,
    )
    visual_service = VisualProductionService(db, runtime_settings)
    reference_service = ReferenceService(db, runtime_settings)
    reference_worker = ReferenceWorker(reference_service)
    sections_service = SectionService(db, runtime_settings)
    sections_worker = SectionWorker(sections_service)
    sections_worker_embedded = (
        runtime_settings.sections_worker_enabled
        if runtime_settings.sections_worker_enabled is not None
        else runtime_settings.environment != "test"
    )
    visual_workflow = VisualProductionPlanningWorkflow(visual_service)
    visual_worker = VisualRenderWorker(visual_service)
    visual_worker_embedded = (
        runtime_settings.visual_worker_embedded
        if runtime_settings.visual_worker_embedded is not None
        else runtime_settings.environment == "production"
    )
    reference_worker_embedded = (
        runtime_settings.reference_worker_enabled
        if runtime_settings.reference_worker_enabled is not None
        else runtime_settings.environment != "test"
    )
    audio_worker = AudioBackgroundWorker(db, runtime_settings)
    video_worker = VideoRenderWorkerLoop(db, runtime_settings)
    shorts_processor = FFmpegVideoProcessor(runtime_settings)
    shorts_worker = ShortsRenderWorkerLoop(runtime_settings, db.session_factory, shorts_processor)
    publishing_worker = PublishingWorkerLoop(runtime_settings, db.session_factory)
    analytics_worker = AnalyticsWorkerLoop(runtime_settings, db.session_factory)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        audio_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.audio_worker_enabled:
            audio_worker_task = asyncio.create_task(
                audio_worker.run_forever(), name="phase6-audio-worker"
            )
        visual_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.visual_worker_enabled and visual_worker_embedded:
            visual_worker_task = asyncio.create_task(
                visual_worker.run_forever(), name="phase5-visual-worker"
            )
            logger.info("visual_worker_started_in_process")
        if runtime_settings.environment != "test":
            # Load the picture-check model in the background, so the first autopilot
            # run does not wait for the download.
            from app.visual import relevance

            # warm() also removes the copy an earlier release kept on the asset volume.
            asyncio.get_running_loop().run_in_executor(
                None, relevance.warm, runtime_settings.visual_storage_root
            )
        video_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.video_worker_enabled:
            video_worker_task = asyncio.create_task(
                video_worker.run_forever(), name="phase7-video-worker"
            )
        shorts_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.shorts_worker_enabled:
            shorts_worker_task = asyncio.create_task(
                shorts_worker.run_forever(), name="phase8-shorts-worker"
            )
        publishing_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.publishing_worker_enabled:
            publishing_worker_task = asyncio.create_task(
                publishing_worker.run_forever(), name="phase9-publishing-worker"
            )
        reference_worker_task: asyncio.Task[None] | None = None
        if reference_worker_embedded:
            # Without this nothing ever claims a reference analysis and uploads sit
            # at "queued 0%" for ever.
            reference_worker_task = asyncio.create_task(
                reference_worker.run_forever(), name="reference-analysis-worker"
            )
        sections_worker_task: asyncio.Task[None] | None = None
        if sections_worker_embedded:
            sections_worker_task = asyncio.create_task(
                sections_worker.run_forever(), name="section-production-worker"
            )
        analytics_worker_task: asyncio.Task[None] | None = None
        if runtime_settings.analytics_worker_enabled:
            analytics_worker_task = asyncio.create_task(
                analytics_worker.run_forever(), name="phase10-analytics-worker"
            )
        try:
            yield
        finally:
            audio_worker.stop()
            visual_worker.stop()
            video_worker.stop()
            shorts_worker.stop()
            publishing_worker.stop()
            analytics_worker.stop()
            reference_worker.stop()
            sections_worker.stop()
            if sections_worker_task is not None:
                # A render in a thread cannot be interrupted; its lease expires and the
                # section is claimed again after the restart.
                with suppress(asyncio.CancelledError, Exception, TimeoutError):
                    await asyncio.wait_for(sections_worker_task, timeout=5)
            if reference_worker_task is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await asyncio.wait_for(reference_worker_task, timeout=10)
            if audio_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await audio_worker_task
            if visual_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await visual_worker_task
            if video_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await video_worker_task
            if shorts_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await shorts_worker_task
            if publishing_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await publishing_worker_task
            if analytics_worker_task is not None:
                with suppress(asyncio.CancelledError):
                    await analytics_worker_task
            await intelligence_service.close()
            await visual_service.close()
            if owns_registry:
                await registry.close()
            if owns_redis:
                await redis.aclose()
            if owns_database:
                await db.dispose()

    app = FastAPI(
        title=runtime_settings.app_name,
        version=runtime_settings.app_version,
        description=(
            "AI documentary system foundation, research intelligence, Phase 4 documentary "
            "writing, Phase 5 visual production, Phase 6 audio production, and Phase 7 "
            "professional video editing operations API."
        ),
        docs_url=None if runtime_settings.is_production else "/docs",
        redoc_url=None if runtime_settings.is_production else "/redoc",
        openapi_url=None if runtime_settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = runtime_settings
    app.state.database = db
    app.state.redis_client = redis
    app.state.provider_registry = registry
    app.state.provider_monitor = provider_monitor
    app.state.llm_router = llm_router
    app.state.foundation_workflow = foundation_workflow
    app.state.intelligence_service = intelligence_service
    app.state.visual_service = visual_service
    app.state.reference_service = reference_service
    app.state.sections_service = sections_service
    app.state.visual_workflow = visual_workflow
    app.state.audio_worker = audio_worker
    app.state.video_worker = video_worker
    app.state.shorts_worker = shorts_worker
    app.state.publishing_worker = publishing_worker
    app.state.analytics_worker = analytics_worker
    app.state.shorts_processor = shorts_processor
    app.state.idempotency_guard = IdempotencyGuard()
    app.state.started_at = time.monotonic()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=runtime_settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Admin-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
        max_age=600,
    )

    @app.middleware("http")
    async def request_context_and_admin_guard(request: Request, call_next: Any) -> Any:
        supplied_id = request.headers.get("x-request-id", "")
        try:
            validated_id = str(uuid.UUID(supplied_id)) if supplied_id else str(uuid.uuid4())
        except (ValueError, AttributeError):
            validated_id = str(uuid.uuid4())
        request.state.request_id = validated_id
        path = request.url.path
        protected_path = path == runtime_settings.api_prefix or path.startswith(
            f"{runtime_settings.api_prefix}/"
        )
        # Phase 9: platform-facing endpoints authenticate with their own
        # credentials (single-use OAuth state, HMAC webhook signature, expiring
        # media signature) because external services cannot send admin headers.
        publishing_exempt = (
            path.startswith(f"{runtime_settings.api_prefix}/publishing/oauth/")
            or path.startswith(f"{runtime_settings.api_prefix}/publishing/webhooks/")
            or path == f"{runtime_settings.api_prefix}/publishing/media"
        )
        if (
            protected_path
            and not publishing_exempt
            and request.method != "OPTIONS"
            and not is_admin_request_authorized(request, runtime_settings)
        ):
            response = unauthorized_response(request)
            response.headers["X-Request-ID"] = validated_id
            return response

        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            logger.error(
                "request_unhandled_error",
                extra={
                    "request_id": validated_id,
                    "method": request.method,
                    "path": path,
                    "exception_type": type(exc).__name__,
                },
            )
            raise
        response.headers["X-Request-ID"] = validated_id
        logger.info(
            "http_request_completed",
            extra={
                "request_id": validated_id,
                "method": request.method,
                "path": path,
                "status_code": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )
        return response

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict):
            code = str(detail.get("code", "request_failed"))
            message = str(detail.get("message", "The request could not be completed."))
        else:
            code = {
                400: "bad_request",
                401: "unauthorized",
                403: "forbidden",
                404: "not_found",
                422: "validation_error",
                429: "rate_limited",
                503: "service_unavailable",
            }.get(exc.status_code, "request_failed")
            message = (
                str(detail) if isinstance(detail, str) else "The request could not be completed."
            )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(request, code=code, message=message),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        safe_details = [
            {
                "location": [str(part) for part in item.get("loc", ())],
                "message": str(item.get("msg", "Invalid value.")),
            }
            for item in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=error_payload(
                request,
                code="validation_error",
                message="Request validation failed.",
                details=safe_details,
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "request_internal_error",
            extra={
                "request_id": getattr(request.state, "request_id", "unknown"),
                "exception_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=500,
            content=error_payload(
                request,
                code="internal_error",
                message="An unexpected error occurred. Use the request ID when contacting support.",
            ),
        )

    api_router = APIRouter(prefix=runtime_settings.api_prefix)
    api_router.include_router(system.router)
    api_router.include_router(providers.router)
    api_router.include_router(orchestration.router)
    api_router.include_router(intelligence.router)
    api_router.include_router(research.router)
    api_router.include_router(storytelling.router)
    api_router.include_router(visual.router)
    api_router.include_router(reference.router)
    api_router.include_router(sections.router)
    api_router.include_router(audio.router)
    api_router.include_router(video.router)
    api_router.include_router(shorts.router)
    api_router.include_router(publishing.router)
    api_router.include_router(analytics.router)
    api_router.include_router(storage.router)
    app.include_router(health.router)
    app.include_router(api_router)
    return app


app = create_app()
