from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str
    api_prefix: str
    repo_root: Path
    storage_root: Path
    uploads_dir: Path
    parsed_dir: Path
    reports_dir: Path
    sqlite_path: Path
    default_model_name: str
    default_model_version: str
    llm_enabled: bool
    llm_mock_mode: bool
    llm_api_base: str
    llm_api_key: str
    llm_model_name: str
    llm_temperature: float
    llm_top_p: float
    llm_max_tokens: int
    llm_timeout_seconds: int
    llm_reasoning_split: bool
    cors_allow_origins: tuple[str, ...]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    llm_enabled = os.getenv("LLM_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    llm_mock_mode = os.getenv("LLM_MOCK_MODE", "true").lower() in {"1", "true", "yes", "on"}
    llm_api_base = os.getenv("LLM_API_BASE") or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com"
    llm_api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    llm_reasoning_split = os.getenv("LLM_REASONING_SPLIT", "true").lower() in {"1", "true", "yes", "on"}

    repo_root = Path(__file__).resolve().parents[3]
    storage_root = Path(os.getenv("STORAGE_ROOT", repo_root / "storage"))
    uploads_dir = storage_root / "uploads"
    parsed_dir = storage_root / "parsed"
    reports_dir = storage_root / "reports"

    sqlite_path = Path(os.getenv("SQLITE_PATH", storage_root / "pharmacy_review.db"))

    return Settings(
        app_name="Pharmacy Review MVP API",
        api_prefix="/api/v1",
        repo_root=repo_root,
        storage_root=storage_root,
        uploads_dir=uploads_dir,
        parsed_dir=parsed_dir,
        reports_dir=reports_dir,
        sqlite_path=sqlite_path,
        default_model_name="Qwen3 32B",
        default_model_version="phase1-mvp",
        llm_enabled=llm_enabled,
        llm_mock_mode=llm_mock_mode,
        llm_api_base=llm_api_base,
        llm_api_key=llm_api_key,
        llm_model_name=os.getenv("LLM_MODEL_NAME", "qwen3-32b"),
        llm_temperature=float(os.getenv("LLM_TEMPERATURE", "0.1")),
        llm_top_p=float(os.getenv("LLM_TOP_P", "0.9")),
        llm_max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2000")),
        llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "45")),
        llm_reasoning_split=llm_reasoning_split,
        cors_allow_origins=tuple(
            origin.strip()
            for origin in os.getenv(
                "CORS_ALLOW_ORIGINS",
                "http://127.0.0.1:3000,http://localhost:3000",
            ).split(",")
            if origin.strip()
        ),
    )
