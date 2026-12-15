"""Phase 10 analytics error taxonomy.

Every provider failure is classified into a stable ``error_class`` that is
persisted on ``AnalyticsApiError`` and surfaced through the API so the UI can
distinguish "not connected / revoked" (auth), "quota exhausted" (quota),
"rate limited" (rate_limit), "platform cannot supply this metric"
(unsupported) and transport problems (network).
"""

from __future__ import annotations

from typing import Any


class AnalyticsError(Exception):
    """Base analytics error with a stable class + HTTP mapping."""

    error_class = "other"
    http_status = 502

    def __init__(
        self,
        message: str,
        *,
        endpoint: str = "",
        status_code: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.endpoint = endpoint
        self.status_code = status_code
        self.detail = detail or {}


class AnalyticsAuthError(AnalyticsError):
    error_class = "auth"
    http_status = 401


class AnalyticsQuotaError(AnalyticsError):
    error_class = "quota"
    http_status = 429


class AnalyticsRateLimitError(AnalyticsError):
    error_class = "rate_limit"
    http_status = 429


class AnalyticsUnsupportedError(AnalyticsError):
    """The platform cannot supply the requested metric/dimension."""

    error_class = "unsupported"
    http_status = 501


class AnalyticsNetworkError(AnalyticsError):
    error_class = "network"
    http_status = 502


def classify_http_status(status_code: int, *, endpoint: str = "", body: str = "") -> AnalyticsError:
    """Map an HTTP status from a platform API onto our taxonomy."""
    lowered = body.lower()
    # Quota messages can arrive on 400/403/429 — check before status mapping.
    if "quota" in lowered and ("exceeded" in lowered or "limit" in lowered):
        return AnalyticsQuotaError("quota exceeded", endpoint=endpoint, status_code=status_code)
    if status_code in (401, 403):
        if "rate" in lowered and "limit" in lowered:
            return AnalyticsRateLimitError(
                f"rate limited ({status_code})", endpoint=endpoint, status_code=status_code
            )
        return AnalyticsAuthError(
            f"authorization failed ({status_code})", endpoint=endpoint, status_code=status_code
        )
    if status_code == 429:
        return AnalyticsRateLimitError("rate limited", endpoint=endpoint, status_code=status_code)
    if status_code == 400 and ("quota" in lowered or "exceeded" in lowered):
        return AnalyticsQuotaError("quota exceeded", endpoint=endpoint, status_code=status_code)
    if status_code in (404, 410, 501):
        return AnalyticsUnsupportedError(
            f"unsupported or missing resource ({status_code})",
            endpoint=endpoint,
            status_code=status_code,
        )
    if status_code >= 500:
        return AnalyticsNetworkError(
            f"upstream error ({status_code})", endpoint=endpoint, status_code=status_code
        )
    return AnalyticsError(
        f"unexpected response ({status_code})", endpoint=endpoint, status_code=status_code
    )


def classify_exception(exc: Exception, *, endpoint: str = "") -> AnalyticsError:
    """Wrap transport-level exceptions into the taxonomy."""
    if isinstance(exc, AnalyticsError):
        return exc
    return AnalyticsNetworkError(str(exc) or exc.__class__.__name__, endpoint=endpoint)
