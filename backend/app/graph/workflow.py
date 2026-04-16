"""Review workflow using LangGraph StateGraph.

Replaces the linear ReviewWorkflow class with a true graph-based
execution model using LangGraph's StateGraph. This enables:
- Conditional branching (early exit on blocked/insufficient_info)
- Explicit node dependency visualization
- Future: parallel execution, checkpointing, streaming
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from langgraph.graph import END, StateGraph

from app.core.database import execute, fetch_one, utc_now_iso
from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.audit_persist import audit_persist
from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.chunk_and_index import chunk_and_index
from app.graph.nodes.derive_skill_views import derive_skill_views
from app.graph.nodes.extract_clinical_facts_v1 import extract_clinical_facts_v1
from app.graph.nodes.extract_patient_facts import extract_patient_facts
from app.graph.nodes.finalize_run import finalize_run
from app.graph.nodes.aggregate_findings import aggregate_findings
from app.graph.nodes.build_document_sections import build_document_sections
from app.graph.nodes.build_extension_facts import build_extension_facts
from app.graph.nodes.finding_postprocess import postprocess_findings
from app.graph.nodes.generate_report import generate_report
from app.graph.nodes.ingest_case import ingest_case
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.parse_pdf import parse_pdf
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_rule_engine import run_rule_engine  # noqa: F401 — kept for fallback
from app.graph.nodes.run_skill_reasoning import run_skill_reasoning
from app.graph.nodes.run_reasoning_units import run_reasoning_units
from app.graph.progress import ProgressCallback, make_node_wrapper, noop_callback
from app.graph.state import GraphState
from app.services.case_structured_facts_service import persist_case_structured_facts_snapshot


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


def _check_skills_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _check_structured_facts_blocked(state: GraphState) -> Literal["blocked", "continue"]:
    if state.get("flags", {}).get("blocked"):
        return "blocked"
    return "continue"


def _node_set_blocked_ingest(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("输入校验失败，任务阻断。")
    return state


def _node_set_blocked_skills(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("缺少已发布 skill，任务阻断。")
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
        state["findings"] = postprocess_findings(findings)
    return state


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

        def node_build_extension_facts(state: GraphState) -> GraphState:
            return build_extension_facts(state)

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
        graph.add_node("parse_pdf", _wrap("parse_pdf", parse_pdf))
        graph.add_node("chunk_and_index", _wrap("chunk_and_index", chunk_and_index))
        graph.add_node("extract_patient_facts", _wrap("extract_patient_facts", extract_patient_facts))
        graph.add_node("extract_clinical_facts_v1", _wrap("extract_clinical_facts_v1", node_extract_clinical_facts))
        graph.add_node("load_skill_version", _wrap("load_skill_version", node_load_skill_version))
        graph.add_node("build_document_sections", _wrap("build_document_sections", node_build_document_sections))
        graph.add_node("build_extension_facts", _wrap("build_extension_facts", node_build_extension_facts))
        graph.add_node("derive_skill_views", _wrap("derive_skill_views", derive_skill_views))
        graph.add_node("blocked_skills", _node_set_blocked_skills)
        graph.add_node("blocked_structured_facts", _node_set_blocked_structured_facts)
        graph.add_node("blocked_kb", _node_set_blocked_kb)
        graph.add_node("run_skill_reasoning", _wrap("run_skill_reasoning", run_skill_reasoning))
        graph.add_node("run_reasoning_units", _wrap("run_reasoning_units", run_reasoning_units))
        graph.add_node("retrieve_evidence", _wrap("retrieve_evidence", node_retrieve_evidence))
        graph.add_node("bind_evidence", _wrap("bind_evidence", bind_evidence_node))
        graph.add_node("assess_findings", _wrap("assess_findings", assess_findings_with_llm))
        graph.add_node("postprocess_findings", _wrap("postprocess_findings", _node_postprocess_findings))
        graph.add_node("aggregate_findings", _wrap("aggregate_findings", aggregate_findings))
        graph.add_node("generate_report", _wrap("generate_report", generate_report))
        graph.add_node("finalize", _wrap("finalize", node_finalize))

        # Set entry point
        graph.set_entry_point("ingest_case")

        # Add edges with conditional branching
        graph.add_conditional_edges(
            "ingest_case",
            _check_ingest_blocked,
            {"blocked": "blocked_ingest", "continue": "parse_pdf"},
        )
        graph.add_edge("blocked_ingest", "finalize")

        graph.add_edge("parse_pdf", "chunk_and_index")
        graph.add_edge("chunk_and_index", "extract_patient_facts")
        graph.add_edge("extract_patient_facts", "extract_clinical_facts_v1")
        graph.add_conditional_edges(
            "extract_clinical_facts_v1",
            _check_structured_facts_blocked,
            {"blocked": "blocked_structured_facts", "continue": "load_skill_version"},
        )
        graph.add_edge("blocked_structured_facts", "finalize")

        graph.add_conditional_edges(
            "load_skill_version",
            _check_skills_blocked,
            {"blocked": "blocked_skills", "continue": "build_document_sections"},
        )
        graph.add_edge("blocked_skills", "finalize")
        graph.add_edge("build_document_sections", "build_extension_facts")
        graph.add_edge("build_extension_facts", "derive_skill_views")
        def _select_reasoning_engine(state: GraphState) -> str:
            """Route reasoning based on whether any review_type uses platform mode.

            Both engines are safe to run sequentially:
            - run_reasoning_units skips non-platform review_types
            - run_skill_reasoning skips platform_prompt review_types and review_types with no rules
            - run_skill_reasoning appends to (not replaces) existing findings
            """
            meta_bundle = state.get("skill_meta_bundle") or {}
            for rt in state.get("review_types") or []:
                mode = (meta_bundle.get(rt) or {}).get("reasoning_mode", "rule_based")
                if mode == "platform_prompt":
                    return "platform_then_rules"
            return "rules_only"

        graph.add_conditional_edges(
            "derive_skill_views",
            _select_reasoning_engine,
            {"rules_only": "run_skill_reasoning", "platform_then_rules": "run_reasoning_units"},
        )

        # Platform path: units first, then rules (rules appends, skips platform_prompt review_types)
        graph.add_edge("run_reasoning_units", "run_skill_reasoning")
        graph.add_edge("run_skill_reasoning", "retrieve_evidence")
        graph.add_conditional_edges(
            "retrieve_evidence",
            _check_kb_blocked,
            {"blocked": "blocked_kb", "continue": "bind_evidence"},
        )
        graph.add_edge("blocked_kb", "finalize")
        graph.add_edge("bind_evidence", "assess_findings")
        graph.add_edge("assess_findings", "postprocess_findings")
        graph.add_edge("postprocess_findings", "aggregate_findings")
        graph.add_edge("aggregate_findings", "generate_report")
        graph.add_edge("generate_report", "finalize")
        graph.add_edge("finalize", END)

        return graph

    def run(self, state: GraphState) -> GraphState:
        self._started_at = datetime.now(timezone.utc)

        try:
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

    def _persist_findings(self, state: GraphState) -> None:
        import json
        import uuid

        findings = state.get("findings", [])
        has_source_scope = True
        # Keep persistence idempotent for the same run in case finalize is re-entered.
        execute(
            self.conn,
            "DELETE FROM evidence_links WHERE finding_id IN (SELECT finding_id FROM findings WHERE run_id = %s)",
            (state["run_id"],),
        )
        execute(self.conn, "DELETE FROM findings WHERE run_id = %s", (state["run_id"],))

        for item in findings:
            raw_finding_id = item.get("finding_id") or str(uuid.uuid4())
            finding_id = f"{state['run_id']}::{raw_finding_id}"
            execute(
                self.conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, finding_type, risk_level,
                  trigger_conditions_json, reasoning_path, recommendation,
                  confidence_score, blocked, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    utc_now_iso(),
                ),
            )

            for evidence_idx, evidence in enumerate(item.get("evidence", []), start=1):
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
                      is_cross_domain, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                        utc_now_iso(),
                    ),
                )

        # Persist aggregated findings + missing_facts_raw (dual-track)
        agg = state.get("aggregated_findings") or []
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
