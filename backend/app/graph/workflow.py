"""Review workflow using LangGraph StateGraph.

Replaces the linear ReviewWorkflow class with a true graph-based
execution model using LangGraph's StateGraph. This enables:
- Conditional branching (early exit on blocked/insufficient_info)
- Explicit node dependency visualization
- Future: parallel execution, checkpointing, streaming
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Literal

from langgraph.graph import END, StateGraph

from app.core.database import execute, utc_now_iso
from app.graph.nodes.audit_persist import audit_persist
from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.chunk_and_index import chunk_and_index
from app.graph.nodes.extract_patient_facts import extract_patient_facts
from app.graph.nodes.finalize_run import finalize_run
from app.graph.nodes.finding_postprocess import postprocess_findings
from app.graph.nodes.generate_report import generate_report
from app.graph.nodes.ingest_case import ingest_case
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.parse_pdf import parse_pdf
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_rule_engine import run_rule_engine  # noqa: F401 — kept for fallback
from app.graph.nodes.run_skill_reasoning import run_skill_reasoning
from app.graph.state import GraphState


# ─── Node wrappers ───────────────────────────────────────────────────
# LangGraph nodes receive and return the state dict.
# Nodes that need the DB connection get it injected via closure.

def _make_blocked_report(message: str) -> dict:
    return {
        "final_outcome": "normal",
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


def _node_set_blocked_ingest(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("输入校验失败，任务阻断。")
    return state


def _node_set_blocked_skills(state: GraphState) -> GraphState:
    state["report"] = _make_blocked_report("缺少已发布 skill，任务阻断。")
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

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._graph = self._build_graph()

    def _build_graph(self) -> StateGraph:
        conn = self.conn

        # Create node functions with conn closure
        def node_load_skill_version(state: GraphState) -> GraphState:
            return load_skill_version(state, conn)

        def node_retrieve_evidence(state: GraphState) -> GraphState:
            return retrieve_evidence(state, conn)

        def node_finalize(state: GraphState) -> GraphState:
            self._persist_findings(state)
            audit_persist(state, conn)
            return finalize_run(state, conn, self._started_at)

        # Build the graph
        graph = StateGraph(GraphState)

        # Add nodes
        graph.add_node("ingest_case", ingest_case)
        graph.add_node("blocked_ingest", _node_set_blocked_ingest)
        graph.add_node("parse_pdf", parse_pdf)
        graph.add_node("chunk_and_index", chunk_and_index)
        graph.add_node("extract_patient_facts", extract_patient_facts)
        graph.add_node("load_skill_version", node_load_skill_version)
        graph.add_node("blocked_skills", _node_set_blocked_skills)
        graph.add_node("run_skill_reasoning", run_skill_reasoning)
        graph.add_node("retrieve_evidence", node_retrieve_evidence)
        graph.add_node("bind_evidence", bind_evidence_node)
        graph.add_node("assess_findings", assess_findings_with_llm)
        graph.add_node("postprocess_findings", _node_postprocess_findings)
        graph.add_node("generate_report", generate_report)
        graph.add_node("finalize", node_finalize)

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
        graph.add_edge("extract_patient_facts", "load_skill_version")

        graph.add_conditional_edges(
            "load_skill_version",
            _check_skills_blocked,
            {"blocked": "blocked_skills", "continue": "run_skill_reasoning"},
        )
        graph.add_edge("blocked_skills", "finalize")

        graph.add_edge("run_skill_reasoning", "retrieve_evidence")
        graph.add_edge("retrieve_evidence", "bind_evidence")
        graph.add_edge("bind_evidence", "assess_findings")
        graph.add_edge("assess_findings", "postprocess_findings")
        graph.add_edge("postprocess_findings", "generate_report")
        graph.add_edge("generate_report", "finalize")
        graph.add_edge("finalize", END)

        return graph

    def run(self, state: GraphState) -> GraphState:
        self._started_at = datetime.now(timezone.utc)
        execute(
            self.conn,
            "UPDATE review_runs SET status = ?, started_at = ? WHERE run_id = ?",
            ("running", utc_now_iso(), state["run_id"]),
        )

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
        import uuid

        findings = state.get("findings", [])
        evidence_columns = {str(row[1]) for row in self.conn.execute("PRAGMA table_info(evidence_links)").fetchall()}
        has_source_scope = "source_scope" in evidence_columns
        # Keep persistence idempotent for the same run in case finalize is re-entered.
        execute(
            self.conn,
            "DELETE FROM evidence_links WHERE finding_id IN (SELECT finding_id FROM findings WHERE run_id = ?)",
            (state["run_id"],),
        )
        execute(self.conn, "DELETE FROM findings WHERE run_id = ?", (state["run_id"],))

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
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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

            for evidence in item.get("evidence", []):
                evidence_id = evidence.get("evidence_id", str(uuid.uuid4()))
                if "::" not in evidence_id:
                    evidence_id = f"{finding_id}::{evidence_id}"
                if has_source_scope:
                    execute(
                        self.conn,
                        """
                        INSERT INTO evidence_links(
                          evidence_id, finding_id, doc_title, doc_version,
                          page_no, paragraph_id, quote_text, source_scope, retrieval_score, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                            evidence.get("retrieval_score"),
                            utc_now_iso(),
                        ),
                    )
                else:
                    execute(
                        self.conn,
                        """
                        INSERT INTO evidence_links(
                          evidence_id, finding_id, doc_title, doc_version,
                          page_no, paragraph_id, quote_text, retrieval_score, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            evidence_id,
                            finding_id,
                            evidence.get("doc_title"),
                            evidence.get("doc_version"),
                            evidence.get("page_no"),
                            evidence.get("paragraph_id"),
                            evidence.get("quote_text"),
                            evidence.get("retrieval_score"),
                            utc_now_iso(),
                        ),
                    )
