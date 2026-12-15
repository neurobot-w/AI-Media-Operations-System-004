from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select

from app.core.config import ProviderName
from app.database.engine import Database
from app.models import AIRequestLog, SystemAuditEvent, WorkflowRun
from app.schemas.system import ActivityItem, WorkflowSummary

logger = logging.getLogger(__name__)


def ensure_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class ActivityService:
    """Persists operational metadata only; prompt and response bodies are omitted."""

    def __init__(self, database: Database) -> None:
        self.database = database

    async def record_ai_attempt(
        self,
        *,
        request_id: uuid.UUID,
        operation: str,
        provider: ProviderName,
        model: str | None,
        status: str,
        fallback_used: bool,
        duration_ms: float | None,
        error_category: str | None,
        created_at: datetime,
        completed_at: datetime | None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> bool:
        try:
            async with self.database.session_factory() as session:
                session.add(
                    AIRequestLog(
                        request_id=request_id,
                        operation=operation,
                        provider_name=provider,
                        model_name=model,
                        status=status,
                        fallback_used=fallback_used,
                        duration_ms=duration_ms,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        error_category=error_category,
                        created_at=created_at,
                        completed_at=completed_at,
                    )
                )
                await session.commit()
            return True
        except Exception as exc:
            logger.warning(
                "ai_request_log_persistence_failed",
                extra={"provider": provider, "exception_type": type(exc).__name__},
            )
            return False

    async def record_audit_event(
        self,
        *,
        event_type: str,
        outcome: str,
        details: dict[str, Any],
    ) -> bool:
        try:
            async with self.database.session_factory() as session:
                session.add(
                    SystemAuditEvent(
                        event_type=event_type,
                        outcome=outcome,
                        details=details,
                    )
                )
                await session.commit()
            return True
        except Exception as exc:
            logger.warning(
                "audit_event_persistence_failed",
                extra={"component": "database", "exception_type": type(exc).__name__},
            )
            return False

    async def record_workflow(self, run: WorkflowRun) -> bool:
        try:
            async with self.database.session_factory() as session:
                session.add(run)
                await session.commit()
            return True
        except Exception as exc:
            logger.warning(
                "workflow_run_persistence_failed",
                extra={"component": "database", "exception_type": type(exc).__name__},
            )
            return False

    async def latest_workflow(self) -> WorkflowSummary | None:
        async with self.database.session_factory() as session:
            row = await session.scalar(
                select(WorkflowRun).order_by(desc(WorkflowRun.created_at)).limit(1)
            )
        if row is None:
            return None
        return WorkflowSummary(
            id=str(row.id),
            workflow_name=row.workflow_name,
            status=row.status,
            provider=row.provider_name,
            model=row.model_name,
            fallback_used=row.fallback_used,
            duration_ms=row.duration_ms,
            error_category=row.error_category,
            created_at=ensure_aware(row.created_at),
            completed_at=ensure_aware(row.completed_at),
        )

    async def recent_activity(self, limit: int) -> list[ActivityItem]:
        async with self.database.session_factory() as session:
            ai_rows = list(
                (
                    await session.scalars(
                        select(AIRequestLog).order_by(desc(AIRequestLog.created_at)).limit(limit)
                    )
                ).all()
            )
            audit_rows = list(
                (
                    await session.scalars(
                        select(SystemAuditEvent)
                        .order_by(desc(SystemAuditEvent.created_at))
                        .limit(limit)
                    )
                ).all()
            )
        items = [
            ActivityItem(
                id=str(row.id),
                kind="ai_request",
                type=row.operation,
                status=row.status,
                provider=row.provider_name,
                model=row.model_name,
                fallback_used=row.fallback_used,
                duration_ms=row.duration_ms,
                error_category=row.error_category,
                created_at=ensure_aware(row.created_at),
            )
            for row in ai_rows
        ]
        items.extend(
            ActivityItem(
                id=str(row.id),
                kind="audit_event",
                type=row.event_type,
                status=row.outcome,
                created_at=ensure_aware(row.created_at),
            )
            for row in audit_rows
        )
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[:limit]
