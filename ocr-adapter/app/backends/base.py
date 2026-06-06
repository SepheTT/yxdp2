from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from app.models.schemas import LayoutParsingRequest


@dataclass
class OcrBackendError(Exception):
    status_code: int
    error_type: str
    message: str
    retryable: bool | None = None


class OcrBackend(Protocol):
    async def call(
        self,
        req: LayoutParsingRequest,
        *,
        trace_headers: dict[str, str],
    ) -> dict[str, Any]:
        ...
