from __future__ import annotations

import pytest
from app.services.idempotency import IdempotencyGuard


def test_duplicate_at_capacity_is_rejected_before_oldest_entry_eviction() -> None:
    guard = IdempotencyGuard(max_entries=1)

    assert guard.reserve("provider_test", "first-key")
    assert not guard.reserve("provider_test", "first-key")
    assert guard.reserve("provider_test", "second-key")
    assert not guard.reserve("provider_test", "second-key")


def test_idempotency_guard_requires_positive_limits() -> None:
    with pytest.raises(ValueError, match="ttl_seconds"):
        IdempotencyGuard(ttl_seconds=0)
    with pytest.raises(ValueError, match="max_entries"):
        IdempotencyGuard(max_entries=0)
