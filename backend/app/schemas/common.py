from __future__ import annotations

from typing import Any


def ok(data: Any) -> dict[str, Any]:
    return {"success": True, "data": data, "error": None}


def fail(message: str, code: str = "bad_request", data: Any = None) -> dict[str, Any]:
    return {"success": False, "data": data, "error": {"code": code, "message": message}}
