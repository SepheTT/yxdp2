from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _decision(use_v2=True, plan=None):
    from app.skills_runtime.dispatch import V2RouteDecision
    from app.skills_runtime.pipeline_plan import CompiledPipelinePlan, compile_pipeline_plan

    plan_obj = plan or compile_pipeline_plan(
        ["parse_pdf", "chunk_documents", "llm_reason", "persist_finding"],
        capability_type="pharma_analysis",
    )
    return V2RouteDecision(
        use_v2=use_v2,
        execution_path="v2_declarative" if use_v2 else "v1",
        plan=plan_obj,
        reason="v2_eligible" if use_v2 else "flag_off",
    )


def _state():
    return {
        "run_id": "rr-1",
        "current_case_skill_run": {
            "case_skill_run_id": "csr-1",
            "skill_id": "sk-1",
            "capability_type": "pharma_analysis",
        },
        "current_case_skill_run_id": "csr-1",
        "current_skill_id": "sk-1",
        "current_capability_type": "pharma_analysis",
    }


def _chart_qc_state():
    return {
        "run_id": "rr-chart-qc",
        "current_case_skill_run": {
            "case_skill_run_id": "csr-chart-qc",
            "skill_id": "sk-chart-qc",
            "capability_type": "chart_qc",
        },
        "current_case_skill_run_id": "csr-chart-qc",
        "current_skill_id": "sk-chart-qc",
        "current_capability_type": "chart_qc",
    }


class V2RunnerErrorIsolationTests(unittest.TestCase):
    """V2 runner failures must be isolated to the current case_skill_run."""

    def test_invalid_decision_raises(self) -> None:
        from app.skills_runtime.dispatch import V2RouteDecision
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        decision = V2RouteDecision(use_v2=False, execution_path="v1", plan=None, reason="flag_off")
        with self.assertRaises(V2RunnerError):
            execute_v2_declarative(object(), {"run_id": "r"}, decision=decision)

    def test_missing_case_skill_run_id_raises(self) -> None:
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        decision = _decision()
        state = {"run_id": "r-1"}
        with self.assertRaises(V2RunnerError):
            execute_v2_declarative(object(), state, decision=decision)

    def test_pipeline_step_failure_wraps_in_v2_runner_error(self) -> None:
        """A handler exception must surface as V2RunnerError, not bubble raw."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        def boom(*args, **kwargs):
            raise RuntimeError("step boom")

        # Replace registry build with one whose first step raises.
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda *a, **k: boom())
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            decision = _decision()
            state = {
                "run_id": "r-1",
                "current_case_skill_run": {
                    "case_skill_run_id": "csr-1",
                    "skill_id": "sk-1",
                    "capability_type": "pharma_analysis",
                },
                "current_case_skill_run_id": "csr-1",
                "current_skill_id": "sk-1",
                "current_capability_type": "pharma_analysis",
            }
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), state, decision=decision)


class V2SavepointTests(unittest.TestCase):
    """V2 must wrap its work in a SAVEPOINT so a failure mid-pipeline does not
    poison the worker's outer transaction (InFailedSqlTransaction would block
    the subsequent mark_case_skill_run_terminal call)."""

    class _RecordingConn:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def execute(self, sql, *args, **kwargs):
            self.calls.append(sql)
            return self

        def commit(self):
            self.calls.append("COMMIT")

    def test_success_path_releases_savepoint(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            execute_v2_declarative(conn, _state(), decision=_decision())

        sp_open = [c for c in conn.calls if c.startswith("SAVEPOINT ")]
        sp_release = [c for c in conn.calls if c.startswith("RELEASE SAVEPOINT ")]
        sp_rollback = [c for c in conn.calls if c.startswith("ROLLBACK TO SAVEPOINT ")]
        self.assertEqual(len(sp_open), 1)
        self.assertEqual(len(sp_release), 1)
        self.assertEqual(len(sp_rollback), 0)

    def test_failure_path_rolls_back_savepoint_then_releases(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()

        def _boom(s, *_a, **_kw):
            raise RuntimeError("step boom")

        registry.register("parse_pdf", _boom)
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(conn, _state(), decision=_decision())

        sp_open = [c for c in conn.calls if c.startswith("SAVEPOINT ")]
        sp_rollback = [c for c in conn.calls if c.startswith("ROLLBACK TO SAVEPOINT ")]
        sp_release = [c for c in conn.calls if c.startswith("RELEASE SAVEPOINT ")]
        self.assertEqual(len(sp_open), 1)
        self.assertEqual(len(sp_rollback), 1)
        # release happens after rollback to clean up the savepoint name
        self.assertEqual(len(sp_release), 1)

    def test_cancel_path_rolls_back_savepoint_without_wrapping(self) -> None:
        from app.graph.cancellation import ReviewRunCancelled
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        registry = PipelineStepRegistry()

        def _cancel(s, *_a, **_kw):
            raise ReviewRunCancelled("rr-1")

        registry.register("parse_pdf", _cancel)
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(ReviewRunCancelled):
                execute_v2_declarative(conn, _state(), decision=_decision())

        sp_open = [c for c in conn.calls if c.startswith("SAVEPOINT ")]
        sp_rollback = [c for c in conn.calls if c.startswith("ROLLBACK TO SAVEPOINT ")]
        sp_release = [c for c in conn.calls if c.startswith("RELEASE SAVEPOINT ")]
        self.assertEqual(len(sp_open), 1)
        self.assertEqual(len(sp_rollback), 1)
        self.assertEqual(len(sp_release), 1)

    def test_cancel_check_uses_fresh_connection_not_primary_conn(self) -> None:
        from contextlib import contextmanager

        from app.graph.cancellation import ReviewRunCancelled
        from app.skills_runtime import v2_driver

        class _PrimaryConn:
            pgconn = object()

            def execute(self, *_a, **_kw):
                raise AssertionError("primary V2 connection must not be used for cancel polling")

        class _Cursor:
            def fetchone(self):
                return {"cancel_requested_at": "2026-05-15T00:00:00Z"}

        class _FreshConn:
            def __init__(self) -> None:
                self.calls: list[tuple[str, tuple]] = []

            def execute(self, sql, params=()):
                self.calls.append((sql, params))
                return _Cursor()

        fresh_conn = _FreshConn()

        @contextmanager
        def _fresh_conn_factory():
            yield fresh_conn

        with patch.object(v2_driver, "get_conn", _fresh_conn_factory):
            check = v2_driver._make_cancel_check(_PrimaryConn(), "rr-1")
            with self.assertRaises(ReviewRunCancelled):
                check()

        self.assertEqual(len(fresh_conn.calls), 1)
        self.assertEqual(fresh_conn.calls[0][1], ("rr-1",))

    def test_chart_qc_path_does_not_open_whole_pipeline_savepoint(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        plan = compile_pipeline_plan(
            ["parse_pdf", "run_reasoning_units"],
            capability_type="chart_qc",
        )
        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("run_reasoning_units", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            execute_v2_declarative(conn, _chart_qc_state(), decision=_decision(plan=plan))

        self.assertNotIn("SAVEPOINT v2_run_savepoint", conn.calls)
        self.assertNotIn("RELEASE SAVEPOINT v2_run_savepoint", conn.calls)
        self.assertGreaterEqual(conn.calls.count("COMMIT"), 2)

    def test_registry_mode_stamps_llm_config_version_for_v2_run(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        seen_versions: list[int | None] = []
        registry = PipelineStepRegistry()
        registry.register(
            "extract_patient_facts",
            lambda s, *a, **k: seen_versions.append(s.get("llm_config_version")) or s,
        )
        plan = compile_pipeline_plan(["extract_patient_facts"], capability_type="pharma_analysis")

        with patch.object(
            v2_driver,
            "_registry_mode_needs_run_config_version",
            return_value=True,
        ), patch.object(
            v2_driver,
            "register_run_resolver_context",
            return_value=SimpleNamespace(config_version=42),
        ) as register_context, patch.object(
            v2_driver,
            "build_legacy_graph_step_registry",
            return_value=registry,
        ):
            result = execute_v2_declarative(object(), _state(), decision=_decision(plan=plan))

        register_context.assert_called_once()
        self.assertEqual(register_context.call_args.kwargs["source_kind"], "review_run")
        self.assertEqual(register_context.call_args.kwargs["source_id"], "rr-1")
        self.assertEqual(result["llm_config_version"], 42)
        self.assertEqual(seen_versions, [42])

    def test_chart_qc_closes_transaction_before_reasoning_units(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        plan = compile_pipeline_plan(
            ["load_skill_version", "run_reasoning_units"],
            capability_type="chart_qc",
        )
        registry = PipelineStepRegistry()

        def _db_step(state, *_a, **_kw):
            conn.execute("SELECT marker_before_reasoning")
            return state

        registry.register("load_skill_version", _db_step)
        registry.register("run_reasoning_units", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            execute_v2_declarative(conn, _chart_qc_state(), decision=_decision(plan=plan))

        self.assertEqual(
            conn.calls,
            [
                "SELECT marker_before_reasoning",
                "COMMIT",
            ],
        )

    def test_chart_qc_closes_transaction_before_retrieve_evidence(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        plan = compile_pipeline_plan(
            ["pre_retrieve_kb", "retrieve_evidence"],
            capability_type="chart_qc",
        )
        registry = PipelineStepRegistry()

        def _db_step(state, *_a, **_kw):
            conn.execute("SELECT marker_before_retrieve")
            return state

        registry.register("pre_retrieve_kb", _db_step)
        registry.register("retrieve_evidence", lambda s, *a, **k: s)

        conn = self._RecordingConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            execute_v2_declarative(conn, _chart_qc_state(), decision=_decision(plan=plan))

        self.assertEqual(
            conn.calls,
            [
                "SELECT marker_before_retrieve",
                "COMMIT",
            ],
        )


class V2HaltSemanticsTests(unittest.TestCase):
    """V1 has conditional edges that short-circuit on flags.blocked / state.errors.
    V2 must not silently mark such runs as success."""

    def test_state_errors_force_failed_status(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: {**s, "errors": ["pdf_busted"]})
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError) as cm:
                execute_v2_declarative(object(), _state(), decision=_decision())
        self.assertIn("status=failed", str(cm.exception))

    def test_flags_blocked_force_blocked_status(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: {**s, "flags": {"blocked": True}})
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError) as cm:
                execute_v2_declarative(object(), _state(), decision=_decision())
        self.assertIn("status=blocked", str(cm.exception))

    def test_blocked_at_gate_step_skips_subsequent_business_steps(self) -> None:
        """When a V1-conditional-gate step (extract_clinical_facts_v1) raises
        flags.blocked, V1 routes to finalize at the next conditional edge.
        V2 must mirror: skip business steps after the gate runs, but keep
        persist + audit + finalize tail so blocked findings + audit land."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        called: list[str] = []

        def _record(name):
            def _h(state, *_a, **_kw):
                called.append(name)
                return state
            return _h

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", _record("parse_pdf"))
        registry.register("chunk_documents", _record("chunk_documents"))
        registry.register("extract_patient_facts", _record("extract_patient_facts"))
        # extract_clinical_facts_v1 is the V1 gate after check_structured_facts.
        registry.register(
            "extract_clinical_facts_v1",
            lambda s, *a, **k: {**s, "flags": {"blocked": True}},
        )
        registry.register("load_skill_version", _record("load_skill_version"))
        registry.register("llm_reason", _record("llm_reason"))
        registry.register("bind_evidence", _record("bind_evidence"))
        registry.register("persist_finding", _record("persist_finding"))
        registry.register("generate_report", _record("generate_report"))
        registry.register("audit_persist", _record("audit_persist"))
        registry.register("finalize_run", _record("finalize_run"))

        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.dispatch import V2RouteDecision

        plan = compile_pipeline_plan(
            [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "llm_reason",
                "bind_evidence",
                "generate_report",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            capability_type="pharma_analysis",
        )
        decision = V2RouteDecision(
            use_v2=True,
            execution_path="v2_declarative",
            plan=plan,
            reason="v2_eligible",
        )

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), _state(), decision=decision)

        # Pre-gate steps ran (V1 also runs them).
        self.assertIn("parse_pdf", called)
        self.assertIn("chunk_documents", called)
        self.assertIn("extract_patient_facts", called)
        # Business steps AFTER the gate must NOT have been called.
        self.assertNotIn("load_skill_version", called)
        self.assertNotIn("llm_reason", called)
        self.assertNotIn("bind_evidence", called)
        # Persist + audit + finalize tail DID run so blocked findings,
        # review_runs and audit_runs all land properly.
        self.assertIn("persist_finding", called)
        self.assertIn("generate_report", called)
        self.assertIn("audit_persist", called)
        self.assertIn("finalize_run", called)

    def test_errors_halt_pipeline_skips_subsequent_steps(self) -> None:
        """A hard error halts the pipeline; finalize must not run because
        the savepoint will be rolled back to drop partial writes."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        finalize_calls: list[dict] = []

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: {**s, "errors": ["pdf_busted"]})
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)
        registry.register("finalize_run", lambda s, *a, **k: finalize_calls.append(dict(s)) or s)

        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.dispatch import V2RouteDecision

        plan = compile_pipeline_plan(
            ["parse_pdf", "chunk_documents", "llm_reason", "persist_finding", "finalize_run"],
            capability_type="pharma_analysis",
        )
        decision = V2RouteDecision(
            use_v2=True, execution_path="v2_declarative", plan=plan, reason="v2_eligible"
        )

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), _state(), decision=decision)

        # finalize must NOT have been invoked — the halt fired on the first step
        self.assertEqual(finalize_calls, [])


class V2SavepointFailClosedTests(unittest.TestCase):
    """If SAVEPOINT cannot be opened or released, V2 must not pretend success."""

    class _OpenFailsConn:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def execute(self, sql, *a, **kw):
            self.calls.append(sql)
            if sql.startswith("SAVEPOINT "):
                raise RuntimeError("SAVEPOINT denied")
            return self

    class _ReleaseFailsConn:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def execute(self, sql, *a, **kw):
            self.calls.append(sql)
            if sql.startswith("RELEASE SAVEPOINT "):
                raise RuntimeError("RELEASE denied")
            return self

    def test_savepoint_open_failure_raises_runner_error(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        conn = self._OpenFailsConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(conn, _state(), decision=_decision())

    def test_savepoint_release_failure_raises_runner_error(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        conn = self._ReleaseFailsConn()
        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(conn, _state(), decision=_decision())


class V2BlockedSourceDistinguishingTests(unittest.TestCase):
    """V1 only short-circuits downstream nodes when an *upstream* gate node
    (ingest/parse/extract/load/retrieve) sets ``flags.blocked``. Nodes after
    the kb gate (bind_evidence, assess_findings, postprocess_findings) also
    set the flag when evidence is missing — but V1 has no conditional edge
    after them, so the pipeline continues. V2 must mirror that: only
    short-circuit when the originating step is a V1 gate step."""

    def test_bind_evidence_blocked_does_not_skip_downstream(self) -> None:
        """bind_evidence sets flags.blocked when no anchorable evidence remains.
        V1 has NO conditional check after bind_evidence, so reasoning /
        aggregate / report still run. V2 must keep them running too."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.dispatch import V2RouteDecision
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        called: list[str] = []

        def _record(name):
            def _h(state, *_a, **_kw):
                called.append(name)
                return state
            return _h

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", _record("parse_pdf"))
        registry.register("chunk_documents", _record("chunk_documents"))
        registry.register("extract_patient_facts", _record("extract_patient_facts"))
        registry.register("extract_clinical_facts_v1", _record("extract_clinical_facts_v1"))
        registry.register("load_skill_version", _record("load_skill_version"))
        registry.register("pre_retrieve_kb", _record("pre_retrieve_kb"))
        registry.register("retrieve_evidence", _record("retrieve_evidence"))
        registry.register("llm_reason", _record("llm_reason"))
        # bind_evidence flips flags.blocked when no usable anchor — V1 keeps going.
        registry.register(
            "bind_evidence",
            lambda s, *a, **k: {**s, "flags": {"blocked": True}},
        )
        registry.register("assess_findings_with_llm", _record("assess_findings_with_llm"))
        registry.register("postprocess_findings", _record("postprocess_findings"))
        registry.register("aggregate_findings", _record("aggregate_findings"))
        registry.register("generate_report", _record("generate_report"))
        registry.register("persist_finding", _record("persist_finding"))
        registry.register("audit_persist", _record("audit_persist"))
        registry.register("finalize_run", _record("finalize_run"))

        plan = compile_pipeline_plan(
            [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "pre_retrieve_kb",
                "retrieve_evidence",
                "llm_reason",
                "bind_evidence",
                "assess_findings_with_llm",
                "postprocess_findings",
                "aggregate_findings",
                "generate_report",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            capability_type="pharma_analysis",
        )
        decision = V2RouteDecision(
            use_v2=True, execution_path="v2_declarative", plan=plan, reason="v2_eligible"
        )

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), _state(), decision=decision)

        # All steps before bind_evidence ran.
        for name in (
            "parse_pdf",
            "chunk_documents",
            "extract_patient_facts",
            "extract_clinical_facts_v1",
            "load_skill_version",
            "pre_retrieve_kb",
            "retrieve_evidence",
            "llm_reason",
        ):
            self.assertIn(name, called, f"upstream step {name} should have run")
        # And — crucially — every step *after* bind_evidence still runs,
        # because V1 has no blocked edge after bind_evidence.
        for name in (
            "assess_findings_with_llm",
            "postprocess_findings",
            "aggregate_findings",
            "generate_report",
            "persist_finding",
            "audit_persist",
            "finalize_run",
        ):
            self.assertIn(
                name,
                called,
                f"step {name} must still run when bind_evidence raised flags.blocked",
            )

    def test_blocked_at_non_gate_propagates_to_next_v1_gate(self) -> None:
        """A non-gate step (parse_pdf) raising flags.blocked must NOT
        short-circuit immediately. V1 keeps running until extract_clinical_facts_v1's
        check_structured_facts gate; everything between (chunk_documents,
        extract_patient_facts, extract_clinical_facts_v1) must still execute,
        then routing kicks in for downstream business steps."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.dispatch import V2RouteDecision
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        called: list[str] = []

        def _record(name):
            def _h(state, *_a, **_kw):
                called.append(name)
                return state
            return _h

        registry = PipelineStepRegistry()
        # parse_pdf raises blocked but is NOT a V1 conditional gate.
        registry.register("parse_pdf", lambda s, *a, **k: {**s, "flags": {"blocked": True}})
        registry.register("chunk_documents", _record("chunk_documents"))
        registry.register("extract_patient_facts", _record("extract_patient_facts"))
        # extract_clinical_facts_v1 is the V1 gate. After it runs with blocked
        # already set, V2 should start skipping subsequent business steps.
        registry.register("extract_clinical_facts_v1", _record("extract_clinical_facts_v1"))
        registry.register("load_skill_version", _record("load_skill_version"))
        registry.register("llm_reason", _record("llm_reason"))
        registry.register("bind_evidence", _record("bind_evidence"))
        registry.register("generate_report", _record("generate_report"))
        registry.register("persist_finding", _record("persist_finding"))
        registry.register("audit_persist", _record("audit_persist"))
        registry.register("finalize_run", _record("finalize_run"))

        plan = compile_pipeline_plan(
            [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "llm_reason",
                "bind_evidence",
                "generate_report",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            capability_type="pharma_analysis",
        )
        decision = V2RouteDecision(
            use_v2=True, execution_path="v2_declarative", plan=plan, reason="v2_eligible"
        )

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), _state(), decision=decision)

        # All steps up to and including the V1 gate ran (V1 also runs them).
        for name in ("chunk_documents", "extract_patient_facts", "extract_clinical_facts_v1"):
            self.assertIn(name, called, f"{name} must run before next V1 gate")
        # Steps after the gate are skipped.
        self.assertNotIn("load_skill_version", called)
        self.assertNotIn("llm_reason", called)
        self.assertNotIn("bind_evidence", called)
        # Terminal tail still runs.
        for name in ("generate_report", "persist_finding", "audit_persist", "finalize_run"):
            self.assertIn(name, called)

    def test_run_reasoning_units_blocked_does_not_skip_until_retrieve_evidence(
        self,
    ) -> None:
        """run_reasoning_units raising flags.blocked must NOT cause V2 to
        skip retrieve_evidence/bind/aggregate — V1 has no edge after
        run_reasoning_units; the next gate is after retrieve_evidence."""
        from app.skills_runtime import v2_driver
        from app.skills_runtime.dispatch import V2RouteDecision
        from app.skills_runtime.pipeline_plan import compile_pipeline_plan
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        called: list[str] = []

        def _record(name):
            def _h(state, *_a, **_kw):
                called.append(name)
                return state
            return _h

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", _record("parse_pdf"))
        registry.register("chunk_documents", _record("chunk_documents"))
        registry.register("extract_patient_facts", _record("extract_patient_facts"))
        registry.register("extract_clinical_facts_v1", _record("extract_clinical_facts_v1"))
        registry.register("load_skill_version", _record("load_skill_version"))
        registry.register("pre_retrieve_kb", _record("pre_retrieve_kb"))
        # run_reasoning_units raises blocked but is not a V1 gate.
        registry.register(
            "run_reasoning_units",
            lambda s, *a, **k: {**s, "flags": {"blocked": True}},
        )
        registry.register("llm_reason", _record("llm_reason"))
        registry.register("retrieve_evidence", _record("retrieve_evidence"))
        registry.register("bind_evidence", _record("bind_evidence"))
        registry.register("assess_findings_with_llm", _record("assess_findings_with_llm"))
        registry.register("generate_report", _record("generate_report"))
        registry.register("persist_finding", _record("persist_finding"))
        registry.register("audit_persist", _record("audit_persist"))
        registry.register("finalize_run", _record("finalize_run"))

        plan = compile_pipeline_plan(
            [
                "parse_pdf",
                "chunk_documents",
                "extract_patient_facts",
                "extract_clinical_facts_v1",
                "load_skill_version",
                "pre_retrieve_kb",
                "run_reasoning_units",
                "llm_reason",
                "retrieve_evidence",
                "bind_evidence",
                "assess_findings_with_llm",
                "generate_report",
                "persist_finding",
                "audit_persist",
                "finalize_run",
            ],
            capability_type="pharma_analysis",
        )
        decision = V2RouteDecision(
            use_v2=True, execution_path="v2_declarative", plan=plan, reason="v2_eligible"
        )

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError):
                execute_v2_declarative(object(), _state(), decision=decision)

        # llm_reason and retrieve_evidence MUST run after run_reasoning_units
        # raised blocked — V1 has no edge between them. bind_evidence onward
        # is the part V1 skips (check_kb gate).
        self.assertIn("llm_reason", called)
        self.assertIn("retrieve_evidence", called)
        self.assertNotIn("bind_evidence", called)
        self.assertNotIn("assess_findings_with_llm", called)
        # Terminal tail runs.
        for name in ("generate_report", "persist_finding", "audit_persist", "finalize_run"):
            self.assertIn(name, called)


class V2RunnerErrorDerivedStatusTests(unittest.TestCase):
    """V2RunnerError must carry derived_status so the worker can distinguish
    blocked (preserve writes via commit) from failed (rollback / fresh conn)."""

    def test_blocked_status_tags_v2_runner_error(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register(
            "parse_pdf",
            lambda s, *a, **k: {**s, "flags": {"blocked": True}},
        )
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError) as cm:
                execute_v2_declarative(object(), _state(), decision=_decision())
        self.assertEqual(cm.exception.derived_status, "blocked")

    def test_errors_status_tags_v2_runner_error_failed(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: {**s, "errors": ["pdf_busted"]})
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError) as cm:
                execute_v2_declarative(object(), _state(), decision=_decision())
        self.assertEqual(cm.exception.derived_status, "failed")

    def test_step_handler_exception_tags_v2_runner_error_failed(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

        def _boom(*args, **kwargs):
            raise RuntimeError("step boom")

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda *a, **k: _boom())
        registry.register("chunk_documents", lambda s, *a, **k: s)
        registry.register("llm_reason", lambda s, *a, **k: s)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            with self.assertRaises(V2RunnerError) as cm:
                execute_v2_declarative(object(), _state(), decision=_decision())
        self.assertEqual(cm.exception.derived_status, "failed")


class V2SuccessPathTests(unittest.TestCase):
    def test_success_state_marked_with_execution_path(self) -> None:
        from app.skills_runtime import v2_driver
        from app.skills_runtime.pipeline_runner import PipelineStepRegistry
        from app.skills_runtime.v2_driver import execute_v2_declarative

        registry = PipelineStepRegistry()
        registry.register("parse_pdf", lambda s, *a, **k: s)
        registry.register("chunk_documents", lambda s, *a, **k: s)

        # Stub llm_reason and persist_finding to add findings without writing DB.
        def llm(state, *a, **k):
            return {**state, "findings": [{"finding_type": "issue", "evidence": [{}]}]}

        registry.register("llm_reason", llm)
        registry.register("persist_finding", lambda s, *a, **k: s)

        with patch.object(v2_driver, "build_legacy_graph_step_registry", return_value=registry):
            decision = _decision()
            state = {
                "run_id": "r-1",
                "current_case_skill_run": {
                    "case_skill_run_id": "csr-1",
                    "skill_id": "sk-1",
                    "capability_type": "pharma_analysis",
                },
                "current_case_skill_run_id": "csr-1",
                "current_skill_id": "sk-1",
                "current_capability_type": "pharma_analysis",
            }
            result = execute_v2_declarative(object(), state, decision=decision)

        self.assertEqual(result["execution_path"], "v2_declarative")
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["findings"]), 1)


if __name__ == "__main__":
    unittest.main()
