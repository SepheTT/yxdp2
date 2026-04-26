from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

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


VALID_PIPELINE = [
    "parse_pdf",
    "chunk_documents",
    "pre_retrieve_kb",
    "llm_reason",
    "catalog_evaluate",
    "persist_finding",
    "persist_artifact",
]


class FlagDefaultOffTests(unittest.TestCase):
    def test_default_flag_off_returns_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(pipeline=VALID_PIPELINE),
            settings=_settings(),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.execution_path, "v1")
        self.assertEqual(decision.reason, "flag_off")


class AllowlistTests(unittest.TestCase):
    def test_skill_allowlist_match_promotes_to_v2(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(pipeline=VALID_PIPELINE),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertTrue(decision.use_v2)
        self.assertEqual(decision.execution_path, "v2_declarative")
        self.assertIsNotNone(decision.plan)
        self.assertTrue(decision.plan.is_valid)

    def test_capability_allowlist_match_promotes_to_v2(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(pipeline=VALID_PIPELINE),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_capability_allowlist=("pharma_analysis",),
            ),
        )
        self.assertTrue(decision.use_v2)

    def test_allowlist_miss_stays_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-other",
            capability_type="other_cap",
            skill_version=_skill_version(pipeline=VALID_PIPELINE),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
                v2_runner_capability_allowlist=("pharma_analysis",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "not_in_allowlist")


class PipelinePlanGuardTests(unittest.TestCase):
    def test_no_pipeline_plan_stays_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(pipeline=None),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "no_pipeline_plan")

    def test_invalid_pipeline_plan_stays_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(pipeline=["unknown_step_xyz"]),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "invalid_pipeline_plan")
        self.assertIsNotNone(decision.plan)
        self.assertFalse(decision.plan.is_valid)

    def test_missing_skill_version_stays_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=None,
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "no_pipeline_plan")


if __name__ == "__main__":
    unittest.main()
