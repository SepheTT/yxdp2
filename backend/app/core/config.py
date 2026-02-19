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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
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
    )
