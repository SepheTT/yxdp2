from __future__ import annotations

from typing import Any


SCHEMA_VERSION = "v1"


def ensure_schema_version(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload or {})
    normalized["schema_version"] = SCHEMA_VERSION
    return normalized
