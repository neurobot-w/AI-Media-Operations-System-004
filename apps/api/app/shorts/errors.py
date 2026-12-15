"""Phase 8 short-form department errors."""

from __future__ import annotations


class ShortsWorkflowError(RuntimeError):
    """Application error carrying an HTTP status and machine-readable code."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "shorts_workflow_error",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
