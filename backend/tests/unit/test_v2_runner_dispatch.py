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


class FrozenSkillVersionTests(unittest.TestCase):
    """V1 load_skill_version honors selected_skills' frozen skill_version_id;
    V2 dispatch must read from the same frozen row, not the latest published."""

    def test_frozen_version_is_preferred_over_latest(self) -> None:
        from app.worker import _frozen_skill_version_id

        selected = [
            {"skill_id": "sk-1", "skill_version_id": "sv-FROZEN", "capability_type": "x"},
            {"skill_id": "sk-other", "skill_version_id": "sv-other", "capability_type": "y"},
        ]
        self.assertEqual(_frozen_skill_version_id(selected, "sk-1"), "sv-FROZEN")

    def test_no_frozen_version_returns_none(self) -> None:
        from app.worker import _frozen_skill_version_id

        self.assertIsNone(_frozen_skill_version_id([], "sk-1"))
        self.assertIsNone(_frozen_skill_version_id(None, "sk-1"))
        self.assertIsNone(_frozen_skill_version_id([{"skill_id": "sk-1"}], "sk-1"))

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


class HandlerCoverageGuardTests(unittest.TestCase):
    """Plan steps that compile clean but have no runtime handler must fall back to V1.

    classify_subtype is the canonical example: it has a contract entry but
    build_legacy_graph_step_registry never registers a handler, so a sample
    skill that includes it would otherwise route to V2 and crash at runtime.
    """

    def test_classify_subtype_without_handler_falls_back_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "classify_subtype",
                    "llm_reason",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_step_handler")

    def test_pipeline_with_only_handled_steps_promotes_to_v2(self) -> None:
        """Smoke test that an end-to-end shape with run_reasoning_units +
        persist_artifact passes all guards (handler coverage, hydration,
        terminal ordering, no-trailing-business-step)."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",  # required by run_reasoning_units
                    "pre_retrieve_kb",
                    "llm_reason",
                    "run_reasoning_units",  # producer for platform_document_outputs
                    "retrieve_evidence",
                    "bind_evidence",
                    "catalog_evaluate",
                    "generate_report",
                    "persist_finding",
                    "persist_artifact",
                    "audit_persist",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertTrue(decision.use_v2)


class TerminalStepGuardTests(unittest.TestCase):
    """V2 pipelines that persist findings/artifacts must also include
    finalize_run, and persist_* must come AFTER generate_report (so V1's
    fallback-finding synthesis path is preserved)."""

    def test_persist_finding_without_finalize_falls_back_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_finalize_before_persist_falls_back_v1(self) -> None:
        """A pipeline with finalize_run earlier than persist_* would write
        review_runs before findings exist — guard must catch it."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "finalize_run",
                    "generate_report",
                    "persist_finding",
                    "audit_persist",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_no_persist_pipeline_still_requires_audit_and_finalize(self) -> None:
        """A diagnostic V2 pipeline that doesn't persist findings still has
        to write audit + finalize_run; audit invariant is non-negotiable."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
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
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_pipeline_without_finalize_never_eligible(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "audit_persist",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_audit_persist_required_when_persisting(self) -> None:
        """AGENTS.md mandates audit landing in DB; V2 must include
        audit_persist whenever it persists findings/artifacts."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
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
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_no_persist_audit_without_generate_report_falls_back_v1(self) -> None:
        """A no-persist diagnostic pipeline that runs audit_persist without
        generate_report would commit an audit hash over stale state.report.
        Reject regardless of whether persist_finding is present."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "audit_persist",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_no_persist_audit_before_generate_report_falls_back_v1(self) -> None:
        """audit_persist running before generate_report would hash empty
        state.report even when generate_report follows later — reject."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "audit_persist",
                    "generate_report",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_business_step_after_generate_report_falls_back_v1(self) -> None:
        """generate_report freezes state.report. A business step like
        postprocess_findings appearing AFTER generate_report would mutate
        state.findings while review_runs.report still reflects pre-mutation
        state — DB findings and persisted report diverge. Reject."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "postprocess_findings",  # business step AFTER generate_report
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_chart_qc_compiler_tail_after_generate_report_allowed(self) -> None:
        """The chart_qc compiler tail (build_report_inputs ->
        compile_chart_qc_report -> project_compiler_shadow) consumes the
        already-frozen report and is allowed to follow generate_report."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="chart_qc",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "build_report_inputs",
                    "compile_chart_qc_report",
                    "project_compiler_shadow",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="chart_qc",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_capability_allowlist=("chart_qc",),
            ),
        )
        self.assertTrue(decision.use_v2)

    def test_chart_qc_without_compiler_tail_falls_back_v1(self) -> None:
        """chart_qc V2 must include the entire compiler tail (build_report_inputs
        -> compile_chart_qc_report -> project_compiler_shadow). V1 always runs
        them; CHART_QC_COMPILER=new_shadow needs the qc_projection_manifest /
        shadow qc_finding rows they write. A chart_qc pipeline lacking any
        of the three must fall back to V1."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="chart_qc",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                    # build_report_inputs / compile_chart_qc_report /
                    # project_compiler_shadow intentionally omitted.
                ],
                capability_type="chart_qc",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_capability_allowlist=("chart_qc",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_chart_qc_without_project_compiler_shadow_falls_back_v1(self) -> None:
        """Even with build_report_inputs + compile_chart_qc_report present,
        chart_qc must include project_compiler_shadow — that's where the
        shadow qc_projection_manifest / qc_finding rows get written."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="chart_qc",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "build_report_inputs",
                    "compile_chart_qc_report",
                    # project_compiler_shadow intentionally omitted
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="chart_qc",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_capability_allowlist=("chart_qc",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_pharma_analysis_without_compiler_tail_still_eligible(self) -> None:
        """Control: non-chart_qc capability has no compiler-tail requirement.
        pharma_analysis without build_report_inputs/compile/project should
        still pass dispatch — V1 runs the chart_qc tail nodes for non-chart_qc
        runs but they early-return without side effects."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertTrue(decision.use_v2)

    def test_chart_qc_compiler_tail_out_of_order_falls_back_v1(self) -> None:
        """project_compiler_shadow before compile_chart_qc_report would
        no-op on the pre-compile state.report and the shadow projection
        rows (qc_projection_manifest / qc_finding) would never land. Reject."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="chart_qc",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "project_compiler_shadow",  # before compile — must reject
                    "build_report_inputs",
                    "compile_chart_qc_report",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="chart_qc",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_capability_allowlist=("chart_qc",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_trailing_step_after_finalize_run_falls_back_v1(self) -> None:
        """finalize_run must be the absolute last step — trailing steps would
        mutate state after audit_runs / review_runs / findings have already
        been committed by the finalize tail."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                    "postprocess_findings",  # trailing — must reject
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")

    def test_persist_finding_before_generate_report_falls_back_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "persist_finding",
                    "generate_report",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "missing_terminal_steps")


class HydrationGuardTests(unittest.TestCase):
    """Plan §2 acceptance: a V2 pipeline must include the V1 hydration prereqs
    (extract_patient_facts, load_skill_version, pre_retrieve_kb) before
    llm_reason; bind_evidence requires retrieve_evidence first; etc. Otherwise
    fall back to V1 to avoid silent "success with no findings"."""

    def test_llm_reason_without_patient_facts_falls_back_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_bind_evidence_without_retrieve_evidence_falls_back_v1(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "bind_evidence",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_persist_finding_without_bind_evidence_falls_back_v1(self) -> None:
        """A pipeline that retrieves but never binds evidence would persist
        unanchored findings. dispatch must catch this."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_build_document_sections_before_load_skill_version_falls_back_v1(self) -> None:
        """build_document_sections reads skill_authoring_bundle from
        load_skill_version; ordering matters."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "build_document_sections",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_clinical_facts_required_before_llm_reason(self) -> None:
        """V1 always runs extract_clinical_facts_v1; load_skill_version + the
        reasoning nodes consume clinical_decision_facts."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "persist_finding",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_run_reasoning_units_satisfies_dependents(self) -> None:
        """run_reasoning_units is an alternative to llm_reason; catalog_evaluate
        must accept either."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_education",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "build_document_sections",  # required by run_reasoning_units
                    "pre_retrieve_kb",
                    "run_reasoning_units",
                    "catalog_evaluate",
                    "generate_report",
                    "persist_artifact",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="pharma_education",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertTrue(decision.use_v2)


    def test_pre_retrieve_kb_before_load_skill_version_falls_back_v1(self) -> None:
        """pre_retrieve_kb reads skill_ids_used / skill_kb_binding which
        load_skill_version writes; running it first leaves
        kb_evidence_context empty and reasoning loses V1's KB pretetch."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_analysis",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "pre_retrieve_kb",  # before load_skill_version — must reject
                    "load_skill_version",
                    "llm_reason",
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_finding",
                    "audit_persist",
                    "finalize_run",
                ]
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_run_reasoning_units_without_build_document_sections_falls_back_v1(
        self,
    ) -> None:
        """run_reasoning_units reads document_sections_bundle (section_files /
        section_schema) populated by build_document_sections. Without that
        upstream step, run_reasoning_units silently selects no section files
        and produces empty platform_document_outputs — persist_artifact then
        no-ops and the worker still marks success."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_education",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    # build_document_sections intentionally omitted.
                    "pre_retrieve_kb",
                    "run_reasoning_units",
                    "generate_report",
                    "persist_artifact",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="pharma_education",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")

    def test_persist_artifact_without_run_reasoning_units_falls_back_v1(self) -> None:
        """persist_artifact reads platform_document_outputs which only
        run_reasoning_units populates. Without it, persist_platform_document_outputs
        no-ops on empty list and the worker still marks success — education-card
        artifacts vanish silently."""
        from app.skills_runtime.dispatch import should_use_v2_runner

        decision = should_use_v2_runner(
            skill_id="sk-1",
            capability_type="pharma_education",
            skill_version=_skill_version(
                pipeline=[
                    "parse_pdf",
                    "chunk_documents",
                    "extract_patient_facts",
                    "extract_clinical_facts_v1",
                    "load_skill_version",
                    "pre_retrieve_kb",
                    "llm_reason",  # findings-only, no platform_document_outputs
                    "retrieve_evidence",
                    "bind_evidence",
                    "generate_report",
                    "persist_artifact",
                    "audit_persist",
                    "finalize_run",
                ],
                capability_type="pharma_education",
            ),
            settings=_settings(
                v2_runner_enabled=True,
                v2_runner_skill_allowlist=("sk-1",),
            ),
        )
        self.assertFalse(decision.use_v2)
        self.assertEqual(decision.reason, "incomplete_pipeline")


if __name__ == "__main__":
    unittest.main()
