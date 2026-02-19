from __future__ import annotations

import hashlib
from typing import Any

from app.core.database import dumps_json


def build_audit_payload(run_id: str, report: dict[str, Any], trace: list[dict[str, Any]], skill_versions: list[str]) -> dict[str, Any]:
    report_text = dumps_json(report)
    return {
        "run_id": run_id,
        "skill_version_bundle": skill_versions,
        "kb_snapshot_id": "kb_snapshot_current",
        "model_name": "Qwen3 32B",
        "model_version": "phase1-mvp",
        "prompt_hash": hashlib.sha256(b"phase1-prompt").hexdigest(),
        "retrieval_trace": trace,
        "final_report_hash": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
    }
