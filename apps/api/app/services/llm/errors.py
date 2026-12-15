from __future__ import annotations

from enum import StrEnum


class ErrorCategory(StrEnum):
    NOT_CONFIGURED = "not_configured"
    AUTHENTICATION = "authentication"
    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    NETWORK = "network"
    SERVICE_UNAVAILABLE = "service_unavailable"
    MALFORMED_RESPONSE = "malformed_response"
    STRUCTURED_OUTPUT_INVALID = "structured_output_invalid"
    UNKNOWN = "unknown"


_SAFE_MESSAGES: dict[ErrorCategory, str] = {
    ErrorCategory.NOT_CONFIGURED: (
        "Provider is not configured. Set its endpoint, model, and required credentials."
    ),
    ErrorCategory.AUTHENTICATION: (
        "Provider authentication failed. Verify credentials and account access."
    ),
    ErrorCategory.INVALID_REQUEST: (
        "Provider rejected the request. Verify the model and request configuration."
    ),
    ErrorCategory.UNSUPPORTED_CAPABILITY: (
        "The configured endpoint or model does not support this request capability."
    ),
    ErrorCategory.RATE_LIMIT: (
        "Provider rate limit is active. The bounded retry policy was applied."
    ),
    ErrorCategory.TIMEOUT: "Provider request timed out.",
    ErrorCategory.NETWORK: "Provider network connection failed.",
    ErrorCategory.SERVICE_UNAVAILABLE: "Provider service is temporarily unavailable.",
    ErrorCategory.MALFORMED_RESPONSE: "Provider returned an empty or malformed response.",
    ErrorCategory.STRUCTURED_OUTPUT_INVALID: (
        "Provider response did not match the required structured-output schema."
    ),
    ErrorCategory.UNKNOWN: "Provider request failed for an unexpected reason.",
}


RETRYABLE_CATEGORIES = frozenset(
    {
        ErrorCategory.RATE_LIMIT,
        ErrorCategory.TIMEOUT,
        ErrorCategory.NETWORK,
        ErrorCategory.SERVICE_UNAVAILABLE,
    }
)


class ProviderError(Exception):
    """A provider failure with a safe category; raw upstream messages are not exposed."""

    def __init__(
        self,
        provider: str,
        category: ErrorCategory,
        *,
        retryable: bool | None = None,
    ) -> None:
        self.provider = provider
        self.category = category
        self.retryable = category in RETRYABLE_CATEGORIES if retryable is None else retryable
        self.safe_message = _SAFE_MESSAGES[category]
        super().__init__(self.safe_message)


class LLMRouterError(Exception):
    def __init__(
        self,
        primary_error: ProviderError,
        fallback_error: ProviderError | None = None,
        *,
        fallback_attempted: bool = False,
    ) -> None:
        self.primary_error = primary_error
        self.fallback_error = fallback_error
        self.fallback_attempted = fallback_attempted
        super().__init__(self.safe_message)

    @property
    def category(self) -> ErrorCategory:
        if self.fallback_error is not None:
            return self.fallback_error.category
        return self.primary_error.category

    @property
    def safe_message(self) -> str:
        if self.fallback_error is not None:
            return "Primary and fallback providers both failed; no response was accepted."
        return self.primary_error.safe_message
