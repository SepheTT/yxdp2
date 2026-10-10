from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit


VALID_BACKENDS = {"zhipu_cloud", "glmocr_sdk", "vllm", "mineru_api", "mineru_selfhost"}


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
    mineru_api_base: str
    mineru_api_token: str
    mineru_model_version: str
    mineru_language: str
    mineru_is_ocr: bool
    mineru_enable_table: bool
    mineru_enable_formula: bool
    mineru_apply_timeout_seconds: float
    mineru_upload_timeout_seconds: float
    mineru_poll_timeout_seconds: float
    mineru_poll_interval_seconds: float
    mineru_download_timeout_seconds: float
    mineru_zip_max_compressed_mb: int
    mineru_zip_max_uncompressed_mb: int
    mineru_selfhost_api_base: str
    mineru_selfhost_token: str
    mineru_selfhost_backend: str
    mineru_selfhost_ab_enabled: bool
    adapter_backend_timeout: float
    adapter_log_level: str
    ocr_batch_concurrency: int = 3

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
        if self.ocr_backend == "mineru_api":
            if not self.mineru_api_token:
                raise AdapterConfigError("MINERU_API_TOKEN is required when OCR_BACKEND=mineru_api")
            parts = urlsplit(self.mineru_api_base)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise AdapterConfigError("MINERU_API_BASE must be an http(s) URL")
            if self.mineru_model_version not in {"pipeline", "vlm"}:
                raise AdapterConfigError("MINERU_MODEL_VERSION must be pipeline or vlm for the PDF adapter")
        if self.ocr_backend == "mineru_selfhost":
            if not self.mineru_selfhost_api_base:
                raise AdapterConfigError("MINERU_SELFHOST_API_BASE is required when OCR_BACKEND=mineru_selfhost")
            parts = urlsplit(self.mineru_selfhost_api_base)
            if parts.scheme not in {"http", "https"} or not parts.netloc:
                raise AdapterConfigError("MINERU_SELFHOST_API_BASE must be an http(s) URL")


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


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        ocr_backend=os.getenv("OCR_BACKEND", "mineru_api").strip().lower() or "mineru_api",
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
        mineru_api_base=os.getenv("MINERU_API_BASE", "https://mineru.net").strip().rstrip("/") or "https://mineru.net",
        mineru_api_token=os.getenv("MINERU_API_TOKEN", "").strip(),
        mineru_model_version=os.getenv("MINERU_MODEL_VERSION", "vlm").strip() or "vlm",
        mineru_language=os.getenv("MINERU_LANGUAGE", "ch").strip() or "ch",
        mineru_is_ocr=_bool_env("MINERU_IS_OCR", True),
        mineru_enable_table=_bool_env("MINERU_ENABLE_TABLE", True),
        mineru_enable_formula=_bool_env("MINERU_ENABLE_FORMULA", True),
        mineru_apply_timeout_seconds=max(0.001, _float_env("MINERU_APPLY_TIMEOUT_SECONDS", 15.0)),
        mineru_upload_timeout_seconds=max(0.001, _float_env("MINERU_UPLOAD_TIMEOUT_SECONDS", 25.0)),
        mineru_poll_timeout_seconds=max(0.001, _float_env("MINERU_POLL_TIMEOUT_SECONDS", 100.0)),
        mineru_poll_interval_seconds=max(0.2, _float_env("MINERU_POLL_INTERVAL_SECONDS", 2.0)),
        mineru_download_timeout_seconds=max(0.001, _float_env("MINERU_DOWNLOAD_TIMEOUT_SECONDS", 20.0)),
        mineru_zip_max_compressed_mb=max(1, _int_env("MINERU_ZIP_MAX_COMPRESSED_MB", 80)),
        mineru_zip_max_uncompressed_mb=max(1, _int_env("MINERU_ZIP_MAX_UNCOMPRESSED_MB", 80)),
        mineru_selfhost_api_base=os.getenv("MINERU_SELFHOST_API_BASE", "").strip().rstrip("/"),
        mineru_selfhost_token=os.getenv("MINERU_SELFHOST_TOKEN", "").strip(),
        mineru_selfhost_backend=os.getenv("MINERU_SELFHOST_BACKEND", "hybrid-auto-engine").strip() or "hybrid-auto-engine",
        mineru_selfhost_ab_enabled=_bool_env("MINERU_SELFHOST_AB_ENABLED", False),
        adapter_backend_timeout=_float_env("ADAPTER_BACKEND_TIMEOUT", 160.0),
        adapter_log_level=os.getenv("ADAPTER_LOG_LEVEL", "INFO").strip() or "INFO",
        ocr_batch_concurrency=_clamp(_int_env("VLM_OCR_BATCH_CONCURRENCY", 3), 1, 4),
    )
