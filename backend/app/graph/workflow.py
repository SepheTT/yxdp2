"""Review workflow using LangGraph StateGraph.

Replaces the linear ReviewWorkflow class with a true graph-based
execution model using LangGraph's StateGraph. This enables:
- Conditional branching (early exit on blocked/insufficient_info)
- Explicit node dependency visualization
- Future: parallel execution, checkpointing, streaming
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Literal

from langgraph.graph import END, StateGraph

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.audit_persist import audit_persist
from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.chunk_and_index import chunk_and_index
from app.graph.nodes.derive_skill_views import derive_skill_views
from app.graph.nodes.extract_clinical_facts_v1 import extract_clinical_facts_v1
from app.graph.nodes.extract_patient_facts import extract_patient_facts
from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow
from app.graph.nodes.extract_table_facts import extract_table_facts
from app.graph.nodes.finalize_run import finalize_run
from app.graph.nodes.aggregate_findings import aggregate_findings
from app.graph.nodes.build_document_sections import build_document_sections
from app.graph.nodes.chart_qc_0603 import ensure_current_medical_record_map, run_chart_qc_0603
from app.graph.nodes.build_extension_facts import build_extension_facts
from app.graph.nodes.build_report_inputs import build_report_inputs
from app.graph.nodes.compile_chart_qc_report import compile_chart_qc_report
from app.graph.nodes.finding_postprocess import (
    apply_chart_qc_rule_gate_v2_to_findings,
    enforce_table_batch_table_cell_evidence,
    postprocess_findings,
)
from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
from app.graph.nodes.generate_report import generate_report
from app.graph.nodes.generate_artifact_from_blueprint import generate_artifact_from_blueprint
from app.graph.nodes.ingest_case import ingest_case
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.parse_pdf import parse_pdf
from app.graph.nodes.parse_prescription_json import parse_prescription_json
from app.graph.nodes.parse_table import parse_table
from app.graph.nodes.populate_chart_assets import populate_chart_assets
from app.graph.nodes.preload_skill_config import preload_skill_config
from app.graph.nodes.project_compiler_shadow import project_compiler_shadow
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_rule_engine import run_rule_engine  # noqa: F401 — kept for fallback
from app.graph.nodes.run_prescription_review_engine import run_prescription_review_engine
from app.graph.nodes.run_skill_reasoning import run_skill_reasoning
from app.graph.nodes.run_reasoning_units import run_reasoning_units
from app.graph.nodes.synth_clinical_facts_for_table import synth_clinical_facts_for_table
from app.graph.progress import ProgressCallback, make_node_wrapper, noop_callback
from app.graph.state import GraphState
from app.services.case_structured_facts_service import persist_case_structured_facts_snapshot
from app.services.chart_qc_0603_medical_record_map_service import CHART_QC_0603_CONTRACT_ID
from app.services.llm_registry_service import register_run_resolver_context

logger = logging.getLogger(__name__)

CHART_QC_RULE_GATE_SCHEMA_VERSION = "chart_qc_v2_p1_a3"
CHART_QC_V2_CONTRACT_ID = "chart_qc_inpatient_v2"
CHART_QC_COMPILER_RUNTIME_MODES = {"new_shadow", "new_primary"}
CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"
CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER = "clinical_prescription_json"
PPI_PRESCRIPTION_REVIEW_RUNTIME_ADAPTERS = {
    CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
    CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER,
}
_LEGACY_CASE_INPUT_RUNTIME_ADAPTERS = {
    "clinical_case",
    "prompt",
    "tool_runtime",
    "workflow",
    "deep_agent",
    "clinical_event",
    "consult",
    "research",
    "compliance",
}


# ─── Node wrappers ───────────────────────────────────────────────────
# LangGraph nodes receive and return the state dict.
# Nodes that need the DB connection get it injected via closure.

def _make_blocked_report(message: str) -> dict:
    return {
        "final_outcome": "blocked",
        "overall_summary": message,
        "overall_risk_level": "high",
        "findings": [],
    }


def _check_ingest_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _check_preload_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _check_table_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _is_table_batch_runtime(state: GraphState) -> bool:
    return str(state.get("runtime_adapter") or "").strip() in PPI_PRESCRIPTION_REVIEW_RUNTIME_ADAPTERS


def _contract_id_from_bundle(bundle: Any) -> str:
    if not isinstance(bundle, dict):
        return ""
    facts_contract = bundle.get("facts_contract")
    if isinstance(facts_contract, dict):
        contract_id = str(facts_contract.get("contract_id") or facts_contract.get("facts_contract_id") or "").strip()
        if contract_id:
            return contract_id
    return str(bundle.get("facts_contract_id") or "").strip()


def _is_chart_qc_0603_runtime(state: GraphState) -> bool:
    if str(state.get("facts_contract_id") or "").strip() == CHART_QC_0603_CONTRACT_ID:
        return True

    if _contract_id_from_bundle(state.get("preloaded_skill_config")) == CHART_QC_0603_CONTRACT_ID:
        return True

    for snapshot in state.get("selected_skills") or []:
        if not isinstance(snapshot, dict):
            continue
        if str(snapshot.get("facts_contract_id") or "").strip() == CHART_QC_0603_CONTRACT_ID:
            return True
        if _contract_id_from_bundle(snapshot.get("authoring_bundle_snapshot")) == CHART_QC_0603_CONTRACT_ID:
            return True
    return False


def _select_input_kind(state: GraphState) -> str:
    runtime_adapter = str(state.get("runtime_adapter") or "").strip()
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return "table_batch"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "prescription_json"
    if not runtime_adapter or runtime_adapter in _LEGACY_CASE_INPUT_RUNTIME_ADAPTERS:
        return "pdf_case"
    state.setdefault("flags", {})["blocked"] = True
    state.setdefault("errors", []).append(
        {
            "node": "route_input_kind",
            "message": f"unknown_runtime_adapter: {runtime_adapter}",
            "error_type": "unknown_runtime_adapter",
            "runtime_adapter": runtime_adapter,
        }
    )
    return "blocked"


def _select_after_chunk_path(state: GraphState) -> str:
    if _is_chart_qc_0603_runtime(state):
        return "chart_qc_0603"
    return "default"


def _select_loaded_skill_path(state: GraphState) -> str:
    if _is_table_batch_runtime(state):
        return "table_batch"
    return "case_review"


def _select_after_bind(state: GraphState) -> str:
    if _is_table_batch_runtime(state):
        return "table_batch"
    return "case_review"


def _select_report_path(state: GraphState) -> str:
    if _is_table_batch_runtime(state):
        return "table_batch"
    return "case_review"


def _compiler_facts_contract_mismatch(state: GraphState) -> bool:
    facts_contract_id = str(state.get("facts_contract_id") or "").strip()
    if facts_contract_id != CHART_QC_V2_CONTRACT_ID:
        return False
    return get_settings().chart_qc_compiler not in CHART_QC_COMPILER_RUNTIME_MODES


def _check_skills_blocked(state: GraphState) -> Literal["blocked", "compiler_mismatch", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    if _compiler_facts_contract_mismatch(state):
        return "compiler_mismatch"
    return "continue"


def _check_structured_facts_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _select_skill_path(state: GraphState) -> str:
    """Route skill execution based on output contract and reasoning mode.

    Both engines are safe to run sequentially:
    - run_reasoning_units skips non-platform review_types
    - run_skill_reasoning skips platform_prompt review_types and review_types with no rules
    - run_skill_reasoning appends to (not replaces) existing findings
    """
    if _is_table_batch_runtime(state):
        return "table_batch"
    if _is_chart_qc_0603_runtime(state):
        return "chart_qc_0603"

    meta_bundle = state.get("skill_meta_bundle") or {}
    review_types = state.get("review_types") or []
    selected_skill_ids = (state.get("runtime_options") or {}).get("selected_skill_ids") or []
    if len(review_types) == 1:
        review_type = str(review_types[0] or "")
        meta = meta_bundle.get(review_type) or {}
        output_types = meta.get("output_object_types") or []
        if output_types == ["review_artifact"] and (
            selected_skill_ids or meta.get("reasoning_mode") == "artifact_only"
        ):
            return "artifact"
    for rt in state.get("review_types") or []:
        mode = (meta_bundle.get(rt) or {}).get("reasoning_mode", "rule_based")
        if mode == "platform_prompt":
            return "platform_then_rules"
    return "rules_only"


def _node_set_blocked_ingest(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("输入校验失败，任务阻断。")
    return state


def _node_set_blocked_snapshot(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("Skill snapshot 缺少表格批量运行所需字段，任务阻断。")
    return state


def _node_set_blocked_route(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("运行适配器无法路由，任务阻断。")
    return state


def _node_set_blocked_table(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("表格批量点评拓扑 stub 校验失败，任务阻断。")
    return state


def _node_set_blocked_skills(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("缺少已发布 skill，任务阻断。")
    return state


def _node_set_blocked_compiler_mismatch(state: GraphState) -> GraphState:
    settings = get_settings()
    state.setdefault("flags", {})["blocked"] = True
    state["status"] = "blocked"
    state["final_outcome"] = "blocked"
    state.setdefault("warnings", []).append(
        {
            "kind": "compiler_facts_contract_mismatch",
            "facts_contract_id": str(state.get("facts_contract_id") or ""),
            "chart_qc_compiler": settings.chart_qc_compiler,
            "chart_qc_catalog_shadow_eval": settings.chart_qc_catalog_shadow_eval,
        }
    )
    state.setdefault("errors", []).append(
        {
            "node": "load_skill_version",
            "code": "compiler_facts_contract_mismatch",
            "message": (
                "chart_qc_inpatient_v2 requires CHART_QC_COMPILER=new_shadow or new_primary; "
                f"current={settings.chart_qc_compiler}"
            ),
        }
    )
    state["report"] = _make_blocked_report("病历质控 v2 contract 与当前 compiler 配置不匹配，任务阻断。")
    return state


def _node_set_blocked_structured_facts(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("病例结构化事实构建失败，任务阻断。")
    return state


def _check_kb_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _node_set_blocked_kb(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report(
        "知识库文献未绑定或未就绪，无法产出证据约束的分析结果。"
    )
    state["report"]["status"] = "blocked"
    return state


def _node_set_error_report(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("流程执行失败。")
    return state


def _node_postprocess_findings(state: GraphState) -> GraphState:
    """Apply structural validation and normalization to findings."""
    findings = state.get("findings") or []
    if findings:
        processed = postprocess_findings(findings)
        state["findings"] = apply_chart_qc_rule_gate_v2_to_findings(
            processed,
            enabled=get_settings().chart_qc_rule_gate_v2,
            qc_verifier_context=state.get("qc_verifier_context"),
            warnings=state.setdefault("warnings", []),
        )
        if state.get("runtime_adapter") == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
            state["findings"] = enforce_table_batch_table_cell_evidence(state["findings"])
    _record_rule_gate_v2_metrics(state)
    return state


def _record_rule_gate_v2_metrics(state: GraphState) -> None:
    if not get_settings().chart_qc_rule_gate_v2 or not state.get("qc_verifier_context"):
        return

    findings = state.get("findings") or []
    suppressed_count = sum(
        1
        for finding in findings
        if finding.get("_suppressed_by_rule_gate") is True
        or finding.get("suppressed_by_rule_gate") is True
    )
    metrics = state.setdefault("metrics", {})
    metrics["rule_gate_v2_suppressed_count"] = suppressed_count
    logger.info(
        "chart_qc_rule_gate_v2 metric run_id=%s rule_gate_v2_suppressed_count=%d",
        state.get("run_id"),
        suppressed_count,
    )


# ─── Workflow Builder ────────────────────────────────────────────────

class ReviewWorkflow:
    """LangGraph-based review workflow.

    Usage:
        wf = ReviewWorkflow(conn)
        final_state = wf.run(state)
    """

    def __init__(self, conn, progress_callback: ProgressCallback | None = None):
        self.conn = conn
        self._progress_callback = progress_callback or noop_callback
        self._graph = self._build_graph()

    def _build_graph(self) -> StateGraph:
        conn = self.conn

        def _raise_if_cancel_requested(state: GraphState) -> None:
            run_id = str(state.get("run_id") or "").strip()
            if not run_id:
                return
            row = fetch_one(
                conn,
                "SELECT cancel_requested_at FROM review_runs WHERE run_id = %s",
                (run_id,),
            )
            if row and str(row.get("cancel_requested_at") or "").strip():
                raise ReviewRunCancelled(run_id)

        # Create node functions with conn closure
        def node_preload_skill_config(state: GraphState) -> GraphState:
            if _is_table_batch_runtime(state):
                return preload_skill_config(state)
            return state

        def node_load_skill_version(state: GraphState) -> GraphState:
            return load_skill_version(state, conn)

        def node_retrieve_evidence(state: GraphState) -> GraphState:
            return retrieve_evidence(state, conn)

        def node_extract_clinical_facts(state: GraphState) -> GraphState:
            next_state = extract_clinical_facts_v1(state)
            persist_case_structured_facts_snapshot(
                conn,
                case_id=next_state.get("case_id") or "",
                case_version=int(next_state.get("case_version") or 1),
                run_id=next_state.get("run_id"),
                patient_facts=next_state.get("patient_facts") or {},
                clinical_facts=next_state.get("clinical_decision_facts") or {},
                structured_status=next_state.get("structured_facts_status") or "pending",
                error_text=next_state.get("structured_facts_error_text"),
            )
            return next_state

        def node_build_document_sections(state: GraphState) -> GraphState:
            return build_document_sections(state, conn)

        def node_populate_chart_assets(state: GraphState) -> GraphState:
            return populate_chart_assets(state, conn)

        def node_build_extension_facts(state: GraphState) -> GraphState:
            return build_extension_facts(state)

        def node_ensure_current_medical_record_map(state: GraphState) -> GraphState:
            return ensure_current_medical_record_map(state, conn)

        def node_run_chart_qc_0603(state: GraphState) -> GraphState:
            return run_chart_qc_0603(state, conn)

        def node_project_compiler_shadow(state: GraphState) -> GraphState:
            return project_compiler_shadow(state, conn)

        def node_generate_artifact_from_blueprint(state: GraphState) -> GraphState:
            case_skill_run = dict(self._get_or_create_default_case_skill_run(state) or {})
            case_skill_run_id = str(
                case_skill_run.get("case_skill_run_id") or case_skill_run.get("qc_run_id") or ""
            ).strip()
            if case_skill_run_id:
                state["current_case_skill_run_id"] = case_skill_run_id
            if case_skill_run:
                state["current_case_skill_run"] = case_skill_run
            skill_id = str(case_skill_run.get("skill_id") or "").strip()
            if skill_id:
                state["current_skill_id"] = skill_id
            capability_type = str(case_skill_run.get("capability_type") or "").strip()
            if capability_type:
                state["current_capability_type"] = capability_type
            return generate_artifact_from_blueprint(state)

        def node_finalize(state: GraphState) -> GraphState:
            self._persist_findings(state)
            audit_persist(state, conn)
            return finalize_run(state, conn, self._started_at)

        # Build the graph
        graph = StateGraph(GraphState)

        cb = self._progress_callback
        timer: dict = {}

        def _wrap(name: str, fn):
            wrapped = make_node_wrapper(fn, name, cb, timer)

            def _wrapped_with_cancel(state: GraphState) -> GraphState:
                _raise_if_cancel_requested(state)
                return wrapped(state)

            return _wrapped_with_cancel

        # Add nodes (wrapped with progress callback)
        graph.add_node("ingest_case", _wrap("ingest_case", ingest_case))
        graph.add_node("blocked_ingest", _node_set_blocked_ingest)
        graph.add_node("preload_skill_config", _wrap("preload_skill_config", node_preload_skill_config))
        graph.add_node("route_input_kind", _wrap("route_input_kind", lambda state: state))
        graph.add_node("blocked_snapshot", _node_set_blocked_snapshot)
        graph.add_node("blocked_route", _node_set_blocked_route)
        graph.add_node("blocked_table", _node_set_blocked_table)
        graph.add_node("parse_table", _wrap("parse_table", parse_table))
        graph.add_node("parse_prescription_json", _wrap("parse_prescription_json", parse_prescription_json))
        graph.add_node("extract_table_facts", _wrap("extract_table_facts", lambda state: extract_table_facts(state, conn=conn)))
        graph.add_node(
            "synth_clinical_facts_for_table",
            _wrap("synth_clinical_facts_for_table", synth_clinical_facts_for_table),
        )
        graph.add_node("parse_pdf", _wrap("parse_pdf", parse_pdf))
        graph.add_node("chunk_and_index", _wrap("chunk_and_index", chunk_and_index))
        graph.add_node("extract_patient_facts", _wrap("extract_patient_facts", extract_patient_facts))
        graph.add_node("extract_clinical_facts_v1", _wrap("extract_clinical_facts_v1", node_extract_clinical_facts))
        graph.add_node("load_skill_version", _wrap("load_skill_version", node_load_skill_version))
        graph.add_node("build_document_sections", _wrap("build_document_sections", node_build_document_sections))
        graph.add_node("populate_chart_assets", _wrap("populate_chart_assets", node_populate_chart_assets))
        graph.add_node("build_extension_facts", _wrap("build_extension_facts", node_build_extension_facts))
        graph.add_node("derive_skill_views", _wrap("derive_skill_views", derive_skill_views))
        graph.add_node(
            "ensure_current_medical_record_map",
            _wrap("ensure_current_medical_record_map", node_ensure_current_medical_record_map),
        )
        graph.add_node("run_chart_qc_0603", _wrap("run_chart_qc_0603", node_run_chart_qc_0603))
        graph.add_node("blocked_skills", _node_set_blocked_skills)
        graph.add_node("blocked_compiler_mismatch", _node_set_blocked_compiler_mismatch)
        graph.add_node("blocked_structured_facts", _node_set_blocked_structured_facts)
        graph.add_node("blocked_kb", _node_set_blocked_kb)
        graph.add_node("route_loaded_skill_path", _wrap("route_loaded_skill_path", lambda state: state))
        graph.add_node("run_skill_reasoning", _wrap("run_skill_reasoning", run_skill_reasoning))
        graph.add_node("run_reasoning_units", _wrap("run_reasoning_units", run_reasoning_units))
        graph.add_node(
            "run_prescription_review_engine",
            _wrap("run_prescription_review_engine", lambda state: run_prescription_review_engine(state, conn=conn)),
        )
        graph.add_node("retrieve_evidence", _wrap("retrieve_evidence", node_retrieve_evidence))
        graph.add_node("bind_evidence", _wrap("bind_evidence", bind_evidence_node))
        graph.add_node("assess_findings", _wrap("assess_findings", assess_findings_with_llm))
        graph.add_node("postprocess_findings", _wrap("postprocess_findings", _node_postprocess_findings))
        graph.add_node("evaluate_catalog_shadow", _wrap("evaluate_catalog_shadow", evaluate_catalog_shadow))
        graph.add_node("aggregate_findings", _wrap("aggregate_findings", aggregate_findings))
        graph.add_node("generate_table_batch_report", _wrap("generate_table_batch_report", generate_table_batch_report))
        graph.add_node("generate_report", _wrap("generate_report", generate_report))
        graph.add_node(
            "generate_artifact_from_blueprint",
            _wrap("generate_artifact_from_blueprint", node_generate_artifact_from_blueprint),
        )
        graph.add_node("build_report_inputs", _wrap("build_report_inputs", build_report_inputs))
        graph.add_node("compile_chart_qc_report", _wrap("compile_chart_qc_report", compile_chart_qc_report))
        graph.add_node("project_compiler_shadow", _wrap("project_compiler_shadow", node_project_compiler_shadow))
        graph.add_node("finalize", _wrap("finalize", node_finalize))

        # Set entry point
        graph.set_entry_point("ingest_case")

        # Add edges with conditional branching
        graph.add_conditional_edges(
            "ingest_case",
            _check_ingest_blocked,
            {"blocked": "blocked_ingest", "continue": "preload_skill_config"},
        )
        graph.add_edge("blocked_ingest", "finalize")

        graph.add_conditional_edges(
            "preload_skill_config",
            _check_preload_blocked,
            {"blocked": "blocked_snapshot", "continue": "route_input_kind"},
        )
        graph.add_edge("blocked_snapshot", "finalize")
        graph.add_conditional_edges(
            "route_input_kind",
            _select_input_kind,
            {
                "blocked": "blocked_route",
                "pdf_case": "parse_pdf",
                "table_batch": "parse_table",
                "prescription_json": "parse_prescription_json",
            },
        )
        graph.add_edge("blocked_route", "finalize")

        graph.add_edge("parse_pdf", "chunk_and_index")
        graph.add_conditional_edges(
            "chunk_and_index",
            _select_after_chunk_path,
            {"chart_qc_0603": "load_skill_version", "default": "extract_patient_facts"},
        )
        graph.add_edge("extract_patient_facts", "extract_clinical_facts_v1")
        graph.add_conditional_edges(
            "extract_clinical_facts_v1",
            _check_structured_facts_blocked,
            {"blocked": "blocked_structured_facts", "continue": "load_skill_version"},
        )
        graph.add_edge("blocked_structured_facts", "finalize")

        graph.add_conditional_edges(
            "parse_table",
            _check_table_blocked,
            {"blocked": "blocked_table", "continue": "extract_table_facts"},
        )
        graph.add_conditional_edges(
            "parse_prescription_json",
            _check_table_blocked,
            {"blocked": "blocked_table", "continue": "extract_table_facts"},
        )
        graph.add_conditional_edges(
            "extract_table_facts",
            _check_table_blocked,
            {"blocked": "blocked_table", "continue": "synth_clinical_facts_for_table"},
        )
        graph.add_edge("synth_clinical_facts_for_table", "load_skill_version")

        graph.add_conditional_edges(
            "load_skill_version",
            _check_skills_blocked,
            {
                "blocked": "blocked_skills",
                "compiler_mismatch": "blocked_compiler_mismatch",
                "continue": "route_loaded_skill_path",
            },
        )
        graph.add_edge("blocked_skills", "finalize")
        graph.add_edge("blocked_compiler_mismatch", "finalize")
        graph.add_conditional_edges(
            "route_loaded_skill_path",
            _select_loaded_skill_path,
            {"case_review": "build_document_sections", "table_batch": "run_prescription_review_engine"},
        )
        graph.add_edge("build_document_sections", "populate_chart_assets")
        graph.add_edge("populate_chart_assets", "build_extension_facts")
        graph.add_edge("build_extension_facts", "derive_skill_views")
        graph.add_conditional_edges(
            "derive_skill_views",
            _select_skill_path,
            {
                "artifact": "generate_artifact_from_blueprint",
                "rules_only": "run_skill_reasoning",
                "platform_then_rules": "run_reasoning_units",
                "table_batch": "run_prescription_review_engine",
                "chart_qc_0603": "ensure_current_medical_record_map",
            },
        )
        graph.add_edge("ensure_current_medical_record_map", "run_chart_qc_0603")
        graph.add_edge("run_chart_qc_0603", "finalize")
        graph.add_edge("generate_artifact_from_blueprint", "finalize")

        # Platform path: units first, then rules (rules appends, skips platform_prompt review_types)
        graph.add_edge("run_reasoning_units", "run_skill_reasoning")
        graph.add_edge("run_skill_reasoning", "retrieve_evidence")
        graph.add_conditional_edges(
            "run_prescription_review_engine",
            _check_table_blocked,
            {"blocked": "blocked_table", "continue": "retrieve_evidence"},
        )
        graph.add_edge("blocked_table", "finalize")
        graph.add_conditional_edges(
            "retrieve_evidence",
            _check_kb_blocked,
            {"blocked": "blocked_kb", "continue": "bind_evidence"},
        )
        graph.add_edge("blocked_kb", "finalize")
        graph.add_conditional_edges(
            "bind_evidence",
            _select_after_bind,
            {"case_review": "assess_findings", "table_batch": "postprocess_findings"},
        )
        graph.add_edge("assess_findings", "postprocess_findings")
        graph.add_edge("postprocess_findings", "evaluate_catalog_shadow")
        graph.add_edge("evaluate_catalog_shadow", "aggregate_findings")
        graph.add_conditional_edges(
            "aggregate_findings",
            _select_report_path,
            {"case_review": "generate_report", "table_batch": "generate_table_batch_report"},
        )
        graph.add_edge("generate_table_batch_report", "finalize")
        graph.add_edge("generate_report", "build_report_inputs")
        graph.add_edge("build_report_inputs", "compile_chart_qc_report")
        graph.add_edge("compile_chart_qc_report", "project_compiler_shadow")
        graph.add_edge("project_compiler_shadow", "finalize")
        graph.add_edge("finalize", END)

        return graph

    def run(self, state: GraphState) -> GraphState:
        self._started_at = datetime.now(timezone.utc)
        run_id = str(state.get("run_id") or "").strip()

        try:
            if run_id:
                context = register_run_resolver_context(self.conn, source_kind="review_run", source_id=run_id)
                state["llm_config_version"] = context.config_version
            compiled = self._graph.compile()
            final_state = compiled.invoke(state)
            return final_state
        except Exception as exc:  # noqa: BLE001
            state.setdefault("errors", []).append({"node": "workflow", "message": str(exc)})
            state.setdefault("flags", {})
            state["report"] = _make_blocked_report("流程执行失败。")
            self._persist_findings(state)
            audit_persist(state, self.conn)
            return finalize_run(state, self.conn, self._started_at)

    def _get_or_create_default_case_skill_run(self, state: GraphState) -> dict[str, Any]:
        """PR1 compatibility bridge: legacy workflow findings need a case_skill_run owner.

        The physical table is still qc_run in PR1; case_skill_run is an updatable view.
        Old workflow paths are single-attempt, so this helper creates/reuses one default
        row per review_run while PR2 introduces first-class multi-skill orchestration.
        """
        run_id = str(state["run_id"])
        current_case_skill_run_id = str(
            state.get("current_case_skill_run_id") or state.get("case_skill_run_id") or ""
        ).strip()
        if current_case_skill_run_id:
            existing_current = fetch_one(
                self.conn,
                """
                SELECT qc_run_id AS case_skill_run_id, qc_run_id, skill_id, capability_type
                FROM qc_run
                WHERE review_run_id = %s
                  AND qc_run_id = %s
                """,
                (run_id, current_case_skill_run_id),
            )
            if existing_current:
                return existing_current

        existing = fetch_one(
            self.conn,
            """
            SELECT qc_run_id AS case_skill_run_id, qc_run_id, skill_id, capability_type
            FROM qc_run
            WHERE review_run_id = %s
            ORDER BY is_active DESC, sequence_no ASC, attempt_no DESC, qc_run_id ASC
            LIMIT 1
            """,
            (run_id,),
        )
        if existing:
            return existing

        skill_id, capability_type = self._default_skill_identity(state)
        qc_run_id = f"{run_id}::legacy-csr"
        execute(
            self.conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, source_file_id, run_type,
              schema_version, parser_version, rulebase_version,
              prompt_version, model_name, git_sha, branch, dirty_tree,
              skill_id, capability_type, status, sequence_no, attempt_no, is_active
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (qc_run_id) DO UPDATE SET
              source_file_id = COALESCE(EXCLUDED.source_file_id, qc_run.source_file_id),
              capability_type = COALESCE(qc_run.capability_type, EXCLUDED.capability_type),
              status = COALESCE(qc_run.status, EXCLUDED.status),
              sequence_no = COALESCE(qc_run.sequence_no, EXCLUDED.sequence_no),
              attempt_no = COALESCE(qc_run.attempt_no, EXCLUDED.attempt_no),
              is_active = COALESCE(qc_run.is_active, EXCLUDED.is_active)
            """,
            (
                qc_run_id,
                run_id,
                self._first_state_source_file_id(state),
                "full",
                "v1_pr1",
                state.get("parser_version"),
                state.get("rulebase_version"),
                state.get("prompt_version"),
                state.get("model_name"),
                state.get("git_sha"),
                state.get("branch"),
                bool(state.get("dirty_tree", False)),
                skill_id,
                capability_type,
                "succeeded",
                0,
                1,
                True,
            ),
        )
        return fetch_one(
            self.conn,
            """
            SELECT qc_run_id AS case_skill_run_id, qc_run_id, skill_id, capability_type
            FROM qc_run WHERE review_run_id = %s
            """,
            (run_id,),
        ) or {"case_skill_run_id": qc_run_id, "qc_run_id": qc_run_id, "skill_id": skill_id, "capability_type": capability_type}

    def _default_skill_identity(self, state: GraphState) -> tuple[str | None, str]:
        skill_ids = state.get("skill_ids_used") or []
        skill_id = str(skill_ids[0]).strip() if skill_ids else ""
        meta_bundle = state.get("skill_meta_bundle") or {}
        capability_type = ""
        if skill_id:
            for meta in meta_bundle.values():
                if isinstance(meta, dict) and str(meta.get("skill_id") or "").strip() == skill_id:
                    capability_type = str(meta.get("capability_type") or "").strip()
                    break
        if not capability_type:
            for meta in meta_bundle.values():
                if isinstance(meta, dict):
                    capability_type = str(meta.get("capability_type") or "").strip()
                    if capability_type:
                        if not skill_id:
                            skill_id = str(meta.get("skill_id") or "").strip()
                        break
        if not capability_type:
            capability_type = "legacy_case_review"
        return (skill_id or None), capability_type

    def _first_state_source_file_id(self, state: GraphState) -> str | None:
        for item in state.get("files") or []:
            source_file_id = str((item or {}).get("source_file_id") or "").strip()
            if source_file_id:
                return source_file_id
        return None

    @staticmethod
    def _evidence_status_for_finding(item: dict[str, Any]) -> str:
        if item.get("blocked", False):
            return "blocked"
        if item.get("evidence"):
            return "anchored"
        if item.get("finding_type") in {"insufficient_info", "insufficient"}:
            return "needs_evidence"
        if item.get("source") == "ai_observation" or item.get("observation_unanchored"):
            return "observation_unanchored"
        return "needs_evidence"

    @staticmethod
    def _finding_payload(item: dict[str, Any]) -> dict[str, Any]:
        payload = dict(item)
        payload.pop("evidence", None)
        return payload

    def _persist_findings(self, state: GraphState) -> None:
        import json
        import uuid

        findings = state.get("findings", [])
        agg = state.get("aggregated_findings") or []
        if not findings and agg:
            findings = agg
        blocked_without_finding_payload = (
            not findings
            and bool((state.get("flags") or {}).get("blocked") or state.get("errors"))
        )
        artifact_only_without_finding_payload = (
            not findings
            and not agg
            and bool(state.get("platform_document_outputs"))
        )
        case_skill_run = self._get_or_create_default_case_skill_run(state)
        case_skill_run_id = str(case_skill_run.get("case_skill_run_id") or case_skill_run.get("qc_run_id"))
        capability_type = str(case_skill_run.get("capability_type") or "legacy_case_review")
        has_source_scope = True

        def _insert_finding_rows(items: list[dict[str, Any]]) -> list[tuple[dict[str, Any], str]]:
            persisted: list[tuple[dict[str, Any], str]] = []
            finding_namespace = str(state.get("current_case_skill_run_id") or state["run_id"])
            for item in items:
                raw_finding_id = item.get("finding_id") or str(uuid.uuid4())
                finding_id = f"{finding_namespace}::{raw_finding_id}"
                persisted.append((item, finding_id))
                execute(
                    self.conn,
                    """
                    INSERT INTO findings(
                      finding_id, run_id, finding_type, risk_level,
                      trigger_conditions_json, reasoning_path, recommendation,
                      confidence_score, blocked, case_skill_run_id, capability_type,
                      source, evidence_status, severity, title, payload_json, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        finding_id,
                        state["run_id"],
                        item.get("finding_type", "to_verify"),
                        item.get("risk_level"),
                        __import__("json").dumps(item.get("trigger_conditions", []), ensure_ascii=False),
                        item.get("reasoning_path"),
                        item.get("recommendation"),
                        item.get("confidence_score"),
                        1 if item.get("blocked", False) else 0,
                        case_skill_run_id,
                        str(item.get("capability_type") or capability_type),
                        str(item.get("source") or item.get("finding_source") or "llm"),
                        self._evidence_status_for_finding(item),
                        item.get("severity") or item.get("risk_level"),
                        item.get("title") or item.get("finding_title") or item.get("summary"),
                        json.dumps(self._finding_payload(item), ensure_ascii=False),
                        utc_now_iso(),
                    ),
                )

                for evidence_idx, evidence in enumerate(item.get("evidence", []), start=1):
                    provenance = evidence.get("provenance")
                    if str(evidence.get("source_kind") or "").strip().lower() == "table_cell":
                        if str(evidence.get("source_scope") or "").strip().lower() != "case":
                            logger.warning(
                                "drop_table_cell_evidence_with_invalid_scope",
                                extra={"run_id": state.get("run_id"), "finding_id": finding_id},
                            )
                            continue
                        if not isinstance(provenance, dict):
                            logger.warning(
                                "drop_table_cell_evidence_without_provenance",
                                extra={"run_id": state.get("run_id"), "finding_id": finding_id},
                            )
                            continue
                    # D11: pin the parse version this chunk came from and fail
                    # closed if the writer produced two different chunk ids.
                    from app.services.evidence_version_anchor import anchored_values

                    source_parse_run_id, version_anchor = anchored_values(evidence)
                    if version_anchor:
                        provenance = {**(provenance if isinstance(provenance, dict) else {}), **version_anchor}
                    provenance_json = json.dumps(provenance, ensure_ascii=False) if isinstance(provenance, dict) else None
                    # Always namespace evidence IDs with persisted finding_id.
                    # Upstream evidence_id may already contain "::" and can collide across runs.
                    evidence_id = f"{finding_id}::{evidence_idx}"
                    execute(
                        self.conn,
                        """
                        INSERT INTO evidence_links(
                          evidence_id, finding_id, doc_title, doc_version,
                          page_no, paragraph_id, quote_text, source_scope,
                          source_kind, source_id, source_chunk_id, retrieval_score,
                          is_cross_domain, source_subkind, chart_document_id, chart_section_id,
                          kb_chunk_id, source_parse_run_id, provenance_json,
                          anchor_owner_kind, anchor_owner_id, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            evidence_id,
                            finding_id,
                            evidence.get("doc_title"),
                            evidence.get("doc_version"),
                            evidence.get("page_no"),
                            evidence.get("paragraph_id"),
                            evidence.get("quote_text"),
                            evidence.get("source_scope"),
                            evidence.get("source_kind"),
                            evidence.get("source_id"),
                            evidence.get("source_chunk_id"),
                            evidence.get("retrieval_score"),
                            bool(evidence.get("_cross_domain")),
                            evidence.get("source_subkind"),
                            evidence.get("chart_document_id"),
                            evidence.get("chart_section_id"),
                            evidence.get("kb_chunk_id") or evidence.get("source_chunk_id"),
                            source_parse_run_id,
                            provenance_json,
                            "finding",
                            finding_id,
                            utc_now_iso(),
                        ),
                    )
            return persisted

        persisted_findings: list[tuple[dict[str, Any], str]] = []
        if not blocked_without_finding_payload and not artifact_only_without_finding_payload:
            # Keep persistence idempotent for the current skill attempt. Do not
            # delete sibling skills or superseded attempts; retry/audit views rely
            # on those historical rows staying available.
            execute(
                self.conn,
                "DELETE FROM evidence_links WHERE finding_id IN (SELECT finding_id FROM findings WHERE case_skill_run_id = %s)",
                (case_skill_run_id,),
            )
            execute(self.conn, "DELETE FROM findings WHERE case_skill_run_id = %s", (case_skill_run_id,))

            persisted_findings = _insert_finding_rows(findings)

        from app.skill_runtime.artifacts import persist_platform_document_outputs

        persist_platform_document_outputs(self.conn, state)

        self._persist_rule_gate_qc_rows(state, persisted_findings)

        # Persist aggregated findings + missing_facts_raw (dual-track)
        mfr = state.get("missing_facts_raw") or {}
        if agg or mfr:
            execute(
                self.conn,
                "UPDATE review_runs SET aggregated_findings_json = %s, missing_facts_raw_json = %s WHERE run_id = %s",
                (
                    json.dumps(agg, ensure_ascii=False, default=str),
                    json.dumps(mfr, ensure_ascii=False),
                    state["run_id"],
                ),
            )

    def _persist_rule_gate_qc_rows(
        self,
        state: GraphState,
        persisted_findings: list[tuple[dict[str, Any], str]],
    ) -> None:
        import json

        if not get_settings().chart_qc_rule_gate_v2:
            return
        if get_settings().chart_qc_compiler in {"new_shadow", "new_primary"}:
            return

        run_id = str(state.get("run_id") or "").strip()
        if not run_id:
            return

        suppressed = [
            (item, persisted_finding_id)
            for item, persisted_finding_id in persisted_findings
            if self._is_rule_gate_suppressed(item)
        ]

        execute(
            self.conn,
            """
            DELETE FROM qc_evidence
            WHERE qc_finding_id IN (
              SELECT qc_finding_id FROM qc_finding
              WHERE review_run_id = %s AND suppressed_by_rule_gate = TRUE
            )
            """,
            (run_id,),
        )
        execute(
            self.conn,
            """
            DELETE FROM qc_finding_targets
            WHERE qc_finding_id IN (
              SELECT qc_finding_id FROM qc_finding
              WHERE review_run_id = %s AND suppressed_by_rule_gate = TRUE
            )
            """,
            (run_id,),
        )
        execute(
            self.conn,
            "DELETE FROM qc_finding WHERE review_run_id = %s AND suppressed_by_rule_gate = TRUE",
            (run_id,),
        )
        if not suppressed:
            return

        existing_qc_run = fetch_one(
            self.conn,
            "SELECT qc_run_id FROM qc_run WHERE review_run_id = %s",
            (run_id,),
        )
        qc_run_id = str((existing_qc_run or {}).get("qc_run_id") or "").strip() or f"{run_id}::qc"
        now = utc_now_iso()
        execute(
            self.conn,
            """
            INSERT INTO qc_run(
              qc_run_id, review_run_id, source_file_id, run_type,
              schema_version, parser_version, rulebase_version,
              prompt_version, model_name, git_sha, branch, dirty_tree
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (qc_run_id) DO UPDATE SET
              source_file_id = COALESCE(EXCLUDED.source_file_id, qc_run.source_file_id),
              schema_version = COALESCE(qc_run.schema_version, EXCLUDED.schema_version)
            """,
            (
                qc_run_id,
                run_id,
                self._first_source_file_id(suppressed),
                "full",
                CHART_QC_RULE_GATE_SCHEMA_VERSION,
                state.get("parser_version"),
                state.get("rulebase_version"),
                state.get("prompt_version"),
                state.get("model_name"),
                state.get("git_sha"),
                state.get("branch"),
                bool(state.get("dirty_tree", False)),
            ),
        )

        for item, qc_finding_id in suppressed:
            chart_document_id = self._first_text(
                item.get("chart_document_id"),
                item.get("_chart_document_id"),
            )
            chart_section_id = self._first_text(
                item.get("chart_section_id"),
                item.get("_chart_section_id"),
                item.get("section_id"),
                item.get("_section_id"),
            )
            source_file_id = self._first_text(item.get("source_file_id"), item.get("_source_file_id"))
            subject_ref = self._first_text(
                item.get("subject_ref"),
                chart_document_id,
                chart_section_id,
                source_file_id,
                item.get("finding_id"),
            )
            execute(
                self.conn,
                """
                INSERT INTO qc_finding(
                  qc_finding_id, qc_run_id, review_run_id, qc_type,
                  rule_id, rule_code, rule_name, rule_summary,
                  subject_type, subject_ref, chart_document_id, chart_section_id,
                  source_file_id, bundle_fingerprint, severity, status,
                  verifier_status, suppressed_reason, finding_title, finding_detail,
                  recommended_action, confidence, pre_suppress_finding_type,
                  suppressed_original_reasoning_path, suppressed_original_conclusion,
                  suppressed_original_recommendation, suppressed_by_rule_gate,
                  finding_payload, created_at, updated_at
                ) VALUES (
                  %s, %s, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s, %s, %s,
                  %s, %s, %s,
                  %s, %s,
                  %s, %s,
                  %s::jsonb, %s, %s
                )
                """,
                (
                    qc_finding_id,
                    qc_run_id,
                    run_id,
                    self._first_text(item.get("qc_type"), "form_qc"),
                    item.get("qc_rule_id"),
                    self._rule_code_for_finding(item),
                    self._rule_name_for_finding(item),
                    item.get("rule_summary"),
                    self._first_text(item.get("subject_type"), "document"),
                    subject_ref,
                    chart_document_id,
                    chart_section_id,
                    source_file_id,
                    item.get("bundle_fingerprint"),
                    self._first_text(item.get("severity"), item.get("risk_level")),
                    "na",
                    "suppressed",
                    item.get("suppressed_reason"),
                    self._first_text(item.get("title"), item.get("finding_title"), item.get("conclusion")),
                    item.get("reasoning_path"),
                    item.get("recommendation"),
                    item.get("confidence_score"),
                    item.get("pre_suppress_finding_type"),
                    item.get("suppressed_original_reasoning_path"),
                    item.get("suppressed_original_conclusion"),
                    item.get("suppressed_original_recommendation"),
                    True,
                    json.dumps(item, ensure_ascii=False, default=str),
                    now,
                    now,
                ),
            )
            self._persist_qc_evidence_for_finding(
                item,
                qc_finding_id=qc_finding_id,
                fallback_source_file_id=source_file_id,
                fallback_chart_document_id=chart_document_id,
                fallback_chart_section_id=chart_section_id,
            )
            self._persist_qc_targets_for_finding(
                item,
                qc_finding_id=qc_finding_id,
                fallback_source_file_id=source_file_id,
            )

    def _persist_qc_evidence_for_finding(
        self,
        item: dict[str, Any],
        *,
        qc_finding_id: str,
        fallback_source_file_id: str | None,
        fallback_chart_document_id: str | None,
        fallback_chart_section_id: str | None,
    ) -> None:
        import json

        for idx, evidence in enumerate(item.get("evidence") or [], start=1):
            if not isinstance(evidence, dict):
                continue
            execute(
                self.conn,
                """
                INSERT INTO qc_evidence(
                  qc_evidence_id, qc_finding_id, source_file_id,
                  chart_document_id, chart_section_id, source_kind,
                  source_id, source_chunk_id, source_parse_run_id, page_number, quote_text,
                  evidence_payload, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    f"{qc_finding_id}::qcev::{idx}",
                    qc_finding_id,
                    self._first_text(evidence.get("source_file_id"), fallback_source_file_id),
                    self._first_text(evidence.get("chart_document_id"), fallback_chart_document_id),
                    self._first_text(evidence.get("chart_section_id"), evidence.get("_chart_section_id"), fallback_chart_section_id),
                    evidence.get("source_kind"),
                    evidence.get("source_id"),
                    evidence.get("source_chunk_id"),
                    _qc_evidence_parse_run(evidence),
                    evidence.get("page_number") or evidence.get("page_no"),
                    evidence.get("quote_text") or evidence.get("quote"),
                    json.dumps(_qc_evidence_payload(evidence), ensure_ascii=False, default=str),
                    utc_now_iso(),
                ),
            )

    def _persist_qc_targets_for_finding(
        self,
        item: dict[str, Any],
        *,
        qc_finding_id: str,
        fallback_source_file_id: str | None,
    ) -> None:
        import json

        targets = item.get("qc_finding_targets") or item.get("targets") or []
        if not isinstance(targets, list):
            return
        for idx, target in enumerate(targets, start=1):
            if not isinstance(target, dict):
                continue
            execute(
                self.conn,
                """
                INSERT INTO qc_finding_targets(
                  qc_finding_target_id, qc_finding_id, chart_document_id,
                  chart_section_id, source_file_id, target_role,
                  target_payload, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                """,
                (
                    f"{qc_finding_id}::target::{idx}",
                    qc_finding_id,
                    self._first_text(target.get("chart_document_id"), target.get("_chart_document_id")),
                    self._first_text(target.get("chart_section_id"), target.get("_chart_section_id"), target.get("section_id"), target.get("_section_id")),
                    self._first_text(target.get("source_file_id"), target.get("_source_file_id"), fallback_source_file_id),
                    self._first_text(target.get("target_role"), target.get("role"), "primary"),
                    json.dumps(target, ensure_ascii=False, default=str),
                    utc_now_iso(),
                ),
            )

    @staticmethod
    def _is_rule_gate_suppressed(item: dict[str, Any]) -> bool:
        return item.get("_suppressed_by_rule_gate") is True or item.get("suppressed_by_rule_gate") is True

    @staticmethod
    def _first_text(*values: Any) -> str | None:
        for value in values:
            text = str(value or "").strip()
            if text:
                return text
        return None

    def _first_source_file_id(self, suppressed: list[tuple[dict[str, Any], str]]) -> str | None:
        for item, _persisted_finding_id in suppressed:
            source_file_id = self._first_text(item.get("source_file_id"), item.get("_source_file_id"))
            if source_file_id:
                return source_file_id
        return None

    def _rule_code_for_finding(self, item: dict[str, Any]) -> str:
        for key in ("_checkpoint_id", "rule_code", "checkpoint_id", "rule_id"):
            value = self._first_text(item.get(key))
            if value:
                return value
        for trigger in self._iter_trigger_dicts(item):
            for key in ("checkpoint_id", "rule_code", "rule_id"):
                value = self._first_text(trigger.get(key))
                if value:
                    return value
        return "unknown"

    def _rule_name_for_finding(self, item: dict[str, Any]) -> str | None:
        value = self._first_text(item.get("rule_name"))
        if value:
            return value
        for trigger in self._iter_trigger_dicts(item):
            value = self._first_text(trigger.get("title"), trigger.get("rule_name"))
            if value:
                return value
        return None

    @staticmethod
    def _iter_trigger_dicts(item: dict[str, Any]):
        trigger_conditions = item.get("trigger_conditions")
        if isinstance(trigger_conditions, dict):
            yield trigger_conditions
        elif isinstance(trigger_conditions, list):
            for trigger in trigger_conditions:
                if isinstance(trigger, dict):
                    yield trigger


def _qc_evidence_parse_run(evidence: dict) -> str | None:
    """D11: pin the parse version behind a qc_evidence row (None for non-KB)."""
    from app.services.evidence_version_anchor import anchored_values

    if not isinstance(evidence, dict):
        return None
    parse_run_id, _ = anchored_values(evidence)
    return parse_run_id


def _qc_evidence_payload(evidence: dict, source: dict | None = None) -> dict:
    """Mirror the version anchor into evidence_payload so previews stay exact."""
    from app.services.evidence_version_anchor import version_provenance

    if not isinstance(evidence, dict):
        return evidence
    anchor = version_provenance(source if isinstance(source, dict) else evidence)
    return {**evidence, **anchor} if anchor else evidence
