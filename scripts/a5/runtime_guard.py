#!/usr/bin/env python3
"""A5 shared hard-assert: real LLM, not mock, and the resolver still points at the
single authorized endpoint (chocwell qwen).

Used by run_acceptance.py (before every real run) and eval_offline.py (before the
real verifier). Mock returns fixed text without calling the model (general_task_
service.py:3099 `if not llm_enabled or llm_mock_mode`) → a silent mock run would
produce meaningless ECL numbers; a silent provider drift would send clinical data
somewhere the user never authorized. Both are fail-closed here.
"""
from __future__ import annotations

import sys
from pathlib import Path

# make `app.*` importable no matter the cwd (script dir, not cwd, is auto-added)
_BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

EXPECTED_API_BASE = "https://aiapi.chocwell.com/v1"  # user-authorized 2026-06-15
EXPECTED_MODEL_SUBSTR = "qwen"                         # general_task + evidence_verifier
_GUARD_TASKS = ("general_task", "evidence_verifier")


def assert_real_llm() -> dict:
    """Raise AssertionError unless real LLM is on, mock is off, and BOTH guarded
    tasks resolve to the authorized chocwell endpoint + a qwen model. Returns the
    resolved targets (for the manifest audit line)."""
    from app.core.config import get_settings
    from app.llm.registry_runtime import resolve_chat_completion_target

    s = get_settings()
    assert s.llm_enabled is True, "llm_enabled must be True (real LLM) — refusing to run"
    assert s.llm_mock_mode is False, "llm_mock_mode must be False — mock returns fixed text, not a real run"

    resolved: dict = {}
    for task in _GUARD_TASKS:
        tgt = resolve_chat_completion_target(task_name=task)
        resolved[task] = {"model": tgt.model_name, "api_base": tgt.api_base, "registry_mode": tgt.registry_mode}
        assert tgt.api_base == EXPECTED_API_BASE, (
            f"{task} api_base drifted to {tgt.api_base!r} (authorized: {EXPECTED_API_BASE!r}) — refusing to send clinical data"
        )
        assert EXPECTED_MODEL_SUBSTR in (tgt.model_name or "").lower(), (
            f"{task} model {tgt.model_name!r} is not a {EXPECTED_MODEL_SUBSTR} model — unexpected route"
        )
    return resolved


if __name__ == "__main__":  # manual check: python scripts/a5/runtime_guard.py
    import json
    print(json.dumps(assert_real_llm(), ensure_ascii=False, indent=2))
