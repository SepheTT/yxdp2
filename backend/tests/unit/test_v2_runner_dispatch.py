from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _settings(**overrides):
    base = {
        "v2_runner_enabled": False,
        "v2_runner_skill_allowlist": (),
        "v2_runner_capability_allowlist": (),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _skill_version(pipeline=None, capability_type="pharma_analysis", **overrides):
    skill_config = {"capability_type": capability_type}
    if pipeline is not None:
        skill_config["pipeline"] = pipeline
    base = {
        "skill_id": overrides.get("skill_id", "sk-1"),
        "skill_version_id": overrides.get("skill_version_id", "sv-1"),
        "capability_type": capability_type,
        "skill_config_json": json.dumps(skill_config, ensure_ascii=False),
    }
    base.update(overrides)
    return base


# Generic "valid" pipeline used by FlagDefaultOff / Allowlist / HandlerCoverage
# tests as a smoke shape. persist_artifact is intentionally omitted: it
# requires run_reasoning_units (see _HYDRATION_PREREQS), which most
# llm_reason-only pharma_analysis pipelines don't include. Dispatch tests
# that specifically exercise persist_artifact provide their own pipeline.
VALID_PIPELINE = [
    "parse_pdf",
    "chunk_documents",
    "extract_patient_facts",
    "extract_clinical_facts_v1",
    "load_skill_version",
    "pre_retrieve_kb",
    "llm_reason",
    "retrieve_evidence",
    "bind_evidence",
    "catalog_evaluate",
    "generate_report",
    "persist_finding",
    "audit_persist",
    "finalize_run",
]








class FrozenSkillVersionTests(unittest.TestCase):
    """V1 load_skill_version honors selected_skills' frozen skill_version_id;
    V2 dispatch must read from the same frozen row, not the latest published."""



    def test_load_dispatch_skill_version_prefers_frozen(self) -> None:
        from app import worker

        with patch("app.worker.fetch_one") as mock_fetch:
            mock_fetch.return_value = {
                "skill_version_id": "sv-FROZEN",
                "skill_id": "sk-1",
                "skill_config_json": "{}",
                "runtime_mode": "default",
                "runtime_adapter": "clinical_case",
            }
            worker._load_skill_version_for_dispatch(
                object(),
                "sk-1",
                selected_skills=[{"skill_id": "sk-1", "skill_version_id": "sv-FROZEN"}],
            )
        # First call's params must include the frozen sv-FROZEN id
        first_call = mock_fetch.call_args_list[0]
        self.assertIn("sv-FROZEN", first_call.args[2])








if __name__ == "__main__":
    unittest.main()
