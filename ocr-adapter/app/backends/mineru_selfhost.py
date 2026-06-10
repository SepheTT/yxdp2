from __future__ import annotations

import logging
from typing import Any

from app.backends.base import OcrBackendError
from app.config import Settings
from app.models.schemas import LayoutParsingRequest

logger = logging.getLogger(__name__)


class MineruSelfhostBackend:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def call(self, req: LayoutParsingRequest, *, trace_headers: dict[str, str]) -> dict[str, Any]:
        raise OcrBackendError(502, "not_implemented", "mineru_selfhost not implemented yet")
