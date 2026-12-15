from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any


class JsonLogFormatter(logging.Formatter):
    """Emit a small allow-listed set of structured fields; arbitrary extras stay private."""

    _allowed_fields = (
        "request_id",
        "method",
        "path",
        "status_code",
        "duration_ms",
        "provider",
        "model",
        "category",
        "operation",
        "component",
        "state",
        "exception_type",
    )

    def format(self, record: logging.LogRecord) -> str:
        event: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in self._allowed_fields:
            value = getattr(record, field, None)
            if value is not None:
                event[field] = value
        return json.dumps(event, default=str, separators=(",", ":"))


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        handlers=[handler],
        force=True,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
