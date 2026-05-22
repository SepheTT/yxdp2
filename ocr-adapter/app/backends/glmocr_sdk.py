from __future__ import annotations

from app.backends.base import OcrBackendError


class GlmocrSdkBackend:
    async def call(self, *args, **kwargs):
        raise OcrBackendError(501, "backend_not_implemented", "glmocr_sdk backend is not implemented in v1")
