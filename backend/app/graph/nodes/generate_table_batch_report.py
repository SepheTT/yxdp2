from __future__ import annotations

from app.graph.state import GraphState


def generate_table_batch_report(state: GraphState) -> GraphState:
    """PR5 topology-only report stub.

    Full TableBatchReport v2 schema, persistence, PDF export, and UI rendering
    are Step 2.7 / PR6. This stub keeps the PR5 graph branch terminal and
    explicitly marks the result as non-pilot.
    """
    table_patient_facts = state.get("table_patient_facts") or []
    findings = state.get("findings") or []
    product_id = str(state.get("product_id") or "clinical_table_batch_review")
    runtime_adapter = str(state.get("runtime_adapter") or "clinical_table_batch")

    table_batch_report = {
        "schema_version": "table_batch_report_stub_v1",
        "stub": True,
        "pilot_status": "not_ready_topology_only",
        "product_id": product_id,
        "runtime_adapter": runtime_adapter,
        "patient_count": len(table_patient_facts),
        "finding_count": len(findings),
        "message": "表格批量点评 graph 拓扑已到达；解析、规则引擎和正式报告 schema 在 PR5 阶段尚未实现。",
    }
    state["table_batch_report"] = table_batch_report
    state["report"] = {
        "final_outcome": "insufficient_info",
        "overall_summary": "表格批量点评拓扑已到达；解析、规则引擎和正式报告仍为 stub，暂不可作为 Pilot 报告。",
        "overall_risk_level": "low",
        "findings": findings,
        "table_batch_report": table_batch_report,
    }
    return state
