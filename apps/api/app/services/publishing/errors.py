"""Publishing domain errors (per-domain, mirroring app.shorts.errors)."""

from __future__ import annotations


class PublishingError(Exception):
    """Structured publishing failure with an API-safe code and status."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "publishing_error",
        details: list[dict[str, str]] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.details = details or []
        self.retryable = retryable


class OAuthError(PublishingError):
    def __init__(self, message: str, *, code: str = "oauth_error", status_code: int = 400) -> None:
        super().__init__(message, status_code=status_code, code=code)


class ComplianceBlocked(PublishingError):
    def __init__(self, message: str, details: list[dict[str, str]]) -> None:
        super().__init__(message, status_code=409, code="compliance_blocked", details=details)


class DuplicatePublication(PublishingError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409, code="duplicate_publication")


class PlatformApiError(PublishingError):
    """Error returned by (or while calling) a platform API."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "platform_api_error",
        status_code: int = 502,
        retryable: bool = True,
        provider_code: str | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code, code=code, retryable=retryable)
        self.provider_code = provider_code


# Codes that always require human corrective action — never retried automatically.
PERMANENT_ERROR_CODES = frozenset(
    {
        "invalid_credentials",
        "missing_scope",
        "permission_denied",
        "token_expired",
        "token_revoked",
        "invalid_metadata",
        "media_rejected",
        "policy_block",
        "account_unauthorized",
        "application_review_required",
        "unsupported_account",
    }
)

# Transient conditions safe to retry with backoff.
RETRYABLE_ERROR_CODES = frozenset(
    {
        "network_error",
        "rate_limited",
        "server_error",
        "upload_interrupted",
        "container_processing",
        "service_unavailable",
        "timeout",
    }
)


def classify_error_code(code: str) -> bool:
    """Return True when the error code is safe to retry automatically."""
    if code in PERMANENT_ERROR_CODES:
        return False
    return code in RETRYABLE_ERROR_CODES
