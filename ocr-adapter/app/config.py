from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit


VALID_BACKENDS = {"zhipu_cloud", "glmocr_sdk", "vllm"}


class AdapterConfigError(RuntimeError):
    """Raised when adapter configuration is incomplete or invalid."""


@dataclass(frozen=True)
class Settings:
    ocr_backend: str
    adapter_internal_token: str
    zhipu_api_base: str
    zhipu_api_key: str
    glmocr_sdk_url: str
    glmocr_sdk_key: str
    vllm_url: str
    vllm_key: str
    vllm_model: str
    vllm_render_dpi: int
    vllm_max_pages: int
    vllm_concurrency: int
    vllm_page_timeout_seconds: float
    vllm_total_timeout_seconds: float
    vllm_prompt: str
    adapter_backend_timeout: float
    adapter_log_level: str

    def validate(self) -> None:
        if self.ocr_backend not in VALID_BACKENDS:
            raise AdapterConfigError(f"OCR_BACKEND must be one of {sorted(VALID_BACKENDS)}")
        if not self.adapter_internal_token:
            raise AdapterConfigError("ADAPTER_INTERNAL_TOKEN is required")
        if self.ocr_backend == "zhipu_cloud" and not self.zhipu_api_key:
            raise AdapterConfigError("ZHIPU_API_KEY is required when OCR_BACKEND=zhipu_cloud")
        if self.ocr_backend == "glmocr_sdk" and not self.glmocr_sdk_url:
            raise AdapterConfigError("GLMOCR_SDK_URL is required when OCR_BACKEND=glmocr_sdk")
        if self.ocr_backend == "vllm":
            if not self.vllm_url:
                raise AdapterConfigError("VLLM_URL is required when OCR_BACKEND=vllm")
            parts = urlsplit(self.vllm_url)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise AdapterConfigError("VLLM_URL must be an http(s) URL")
            if not parts.path.rstrip("/").endswith("/v1/chat/completions"):
                raise AdapterConfigError("VLLM_URL must point at /v1/chat/completions")


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        ocr_backend=os.getenv("OCR_BACKEND", "zhipu_cloud").strip().lower() or "zhipu_cloud",
        adapter_internal_token=os.getenv("ADAPTER_INTERNAL_TOKEN", "").strip(),
        zhipu_api_base=os.getenv("ZHIPU_API_BASE", "").strip() or "https://open.bigmodel.cn/api/paas/v4",
        zhipu_api_key=(
            os.getenv("ZHIPU_API_KEY", "").strip()
            or os.getenv("VLM_OCR_API_KEY", "").strip()
        ),
        glmocr_sdk_url=os.getenv("GLMOCR_SDK_URL", "").strip(),
        glmocr_sdk_key=os.getenv("GLMOCR_SDK_KEY", "").strip(),
        vllm_url=os.getenv("VLLM_URL", "").strip(),
        vllm_key=os.getenv("VLLM_KEY", "").strip(),
        vllm_model=os.getenv("VLLM_MODEL", "glm-ocr").strip() or "glm-ocr",
        vllm_render_dpi=_clamp(_int_env("VLLM_RENDER_DPI", 180), 96, 240),
        vllm_max_pages=max(1, _int_env("VLLM_MAX_PAGES", 4)),
        vllm_concurrency=max(1, _int_env("VLLM_CONCURRENCY", 2)),
        vllm_page_timeout_seconds=max(0.001, _float_env("VLLM_PAGE_TIMEOUT_SECONDS", 60.0)),
        vllm_total_timeout_seconds=max(0.001, _float_env("VLLM_TOTAL_TIMEOUT_SECONDS", 150.0)),
        vllm_prompt=(
            os.getenv(
                "VLLM_PROMPT",
                "请对这张病历/医学文档页面进行 OCR。只输出页面中的文字，保持阅读顺序。不要解释，不要总结，不要编造缺失内容。表格可用 Markdown 表格或按行输出。",
            ).strip()
            or "请对这张病历/医学文档页面进行 OCR。只输出页面中的文字，保持阅读顺序。不要解释，不要总结，不要编造缺失内容。表格可用 Markdown 表格或按行输出。"
        ),
        adapter_backend_timeout=_float_env("ADAPTER_BACKEND_TIMEOUT", 160.0),
        adapter_log_level=os.getenv("ADAPTER_LOG_LEVEL", "INFO").strip() or "INFO",
    )
