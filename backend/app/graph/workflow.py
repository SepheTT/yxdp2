from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from app.core.database import execute, utc_now_iso
from app.graph.nodes.audit_persist import audit_persist
from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.chunk_and_index import chunk_and_index
from app.graph.nodes.extract_patient_facts import extract_patient_facts
from app.graph.nodes.finalize_run import finalize_run
from app.graph.nodes.generate_report import generate_report
from app.graph.nodes.ingest_case import ingest_case
from app.graph.nodes.load_skill_version import load_skill_version
from app.graph.nodes.parse_pdf import parse_pdf
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_rule_engine import run_rule_engine
from app.graph.state import GraphState


class ReviewWorkflow:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def run(self, state: GraphState) -> GraphState:
        started_at = datetime.now(timezone.utc)
        execute(
            self.conn,
            "UPDATE review_runs SET status = ?, started_at = ? WHERE run_id = ?",
            ("running", utc_now_iso(), state["run_id"]),
        )

        try:
            state = ingest_case(state)
            if state.get("flags", {}).get("blocked"):
                state["report"] = {
                    "final_outcome": "normal",
                    "overall_summary": "输入校验失败，任务阻断。",
                    "overall_risk_level": "high",
                    "findings": [],
                }
                return self._finalize(state, started_at)

            state = parse_pdf(state)
            state = chunk_and_index(state)
            state = extract_patient_facts(state)
            state = load_skill_version(state, self.conn)

            if state.get("flags", {}).get("blocked"):
                state["report"] = {
                    "final_outcome": "normal",
                    "overall_summary": "缺少已发布 skill，任务阻断。",
                    "overall_risk_level": "high",
                    "findings": [],
                }
                return self._finalize(state, started_at)

            state = run_rule_engine(state)
            state = retrieve_evidence(state, self.conn)
            state = bind_evidence_node(state)
            state = assess_findings_with_llm(state)
            state = generate_report(state)

            return self._finalize(state, started_at)
        except Exception as exc:  # noqa: BLE001
            state.setdefault("errors", []).append({"node": "workflow", "message": str(exc)})
            state.setdefault("flags", {})
            state["report"] = {
                "final_outcome": "normal",
                "overall_summary": "流程执行失败。",
                "overall_risk_level": "high",
                "findings": [],
            }
            return self._finalize(state, started_at)

    def _finalize(self, state: GraphState, started_at: datetime) -> GraphState:
        self._persist_findings(state)
        audit_persist(state, self.conn)
        return finalize_run(state, self.conn, started_at)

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
