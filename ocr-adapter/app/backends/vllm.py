from __future__ import annotations

from app.backends.base import OcrBackendError


class VllmBackend:
    async def call(self, *args, **kwargs):
        raise OcrBackendError(501, "backend_not_implemented", "vllm backend is not implemented in v1")
