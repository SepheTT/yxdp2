"""Shared PostgreSQL advisory lock IDs used across maintenance workflows."""
from __future__ import annotations

from typing import Tuple


class StorageMaintenanceLocked(ValueError):
    """Raised when a storage maintenance operation is already in progress."""


LOCK_BUSY_EXIT_CODE = 4


# Serializes storage maintenance operations such as cleanup/archive so they
# cannot race against each other from multiple admin actions.
STORAGE_MAINTENANCE_LOCK_ID = 2026041502


def advisory_bigint_lock_parts(lock_id: int) -> Tuple[int, int, int]:
    """Return pg_locks fields for bigint advisory locks.

    PostgreSQL stores bigint advisory locks as:
    - classid: upper 32 bits
    - objid: lower 32 bits
    - objsubid: 1
    """
    value = int(lock_id)
    upper = (value >> 32) & 0xFFFFFFFF
    lower = value & 0xFFFFFFFF
    return upper, lower, 1
