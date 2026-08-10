from __future__ import annotations
import uuid

from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
from app.graph.nodes.bind_evidence import bind_evidence_node
from app.graph.nodes.chunk_and_index import chunk_and_index
from app.graph.nodes.extract_patient_facts import extract_patient_facts
from app.graph.nodes.generate_report import generate_report
from app.graph.nodes.parse_pdf import parse_pdf
from app.graph.nodes.retrieve_evidence import retrieve_evidence
from app.graph.nodes.run_rule_engine import run_rule_engine
from app.graph.state import GraphState
from app.skills_runtime.validator import validate_compiled_skill


def _build_sandbox_state(*, test_file: dict, review_type: str, skill_meta: dict, compiled_dsl: dict, run_mode: str, parse_strategy: str = "force_vlm_ocr") -> GraphState:
    from app.core.config import get_settings

    settings = get_settings()
    return GraphState(
        run_id=f"sandbox::{uuid.uuid4()}",
        case_id=f"sandbox_case::{uuid.uuid4()}",
        review_types=[review_type],
        runtime_options={
            "strict_mode": True,
            "allow_case_only": bool(getattr(settings, "llm_mock_mode", False)),
            "evidence_detail_level": "brief" if run_mode == "quick" else "full",
            "allow_insufficient_judgement": True,
            "_parse_strategy": parse_strategy,
            # Reuse the existing mock case retrieval fast path during local/mock sandbox
            # validation so editor publish-gate E2E stays deterministic.
            "skill_run_context": {"source": "sandbox"},
        },
        patient_context={},
        files=[test_file],
        llm_events=[],
        errors=[],
        flags={"insufficient_info": False, "blocked": False},
        skill_ids_used=[str(skill_meta.get("skill_id"))],
        skill_versions_used=[str(skill_meta.get("version_label") or "")],
        skill_dsl_bundle={review_type: compiled_dsl},
        skill_meta_bundle={review_type: skill_meta},
    )


def _build_sandbox_result(state: GraphState) -> dict:
    findings = state.get("findings", []) or []
    errors = state.get("errors", []) or []
    flags = state.get("flags", {}) or {}

    matched_rules: list[dict] = []
    generated_findings: list[dict] = []
    evidence_hits: list[dict] = []
    evidence_seen: set[tuple] = set()

    for finding in findings:
        matched_rules.append(
            {
                "finding_id": finding.get("finding_id"),
                "rule_id": finding.get("rule_id"),
                "finding_type": finding.get("finding_type"),
                "risk_level": finding.get("risk_level"),
                "trigger_conditions": (finding.get("trigger_conditions") or [])[:4],
            }
        )
        generated_findings.append(
            {
                "finding_id": finding.get("finding_id"),
                "finding_type": finding.get("finding_type"),
                "risk_level": finding.get("risk_level"),
                "target_medication": finding.get("target_medication"),
                "reasoning_path": finding.get("reasoning_path"),
                "recommendation": finding.get("recommendation"),
                "confidence_score": finding.get("confidence_score"),
            }
        )

        for ev in finding.get("evidence", []) or []:
            key = (
                ev.get("doc_title"),
                ev.get("page_no"),
                ev.get("paragraph_id"),
                " ".join(str(ev.get("quote_text") or "").split())[:80],
            )
            if key in evidence_seen:
                continue
            evidence_seen.add(key)
            evidence_hits.append(
                {
                    "finding_id": finding.get("finding_id"),
                    "source_scope": ev.get("source_scope"),
                    "doc_title": ev.get("doc_title"),
                    "doc_version": ev.get("doc_version"),
                    "page_no": ev.get("page_no"),
                    "paragraph_id": ev.get("paragraph_id"),
                    "quote_text": ev.get("quote_text"),
                    "retrieval_score": ev.get("retrieval_score"),
                }
            )

    warnings: list[str] = []
    for err in errors:
        node = str(err.get("node") or "unknown")
        msg = str(err.get("message") or "")
        warnings.append(f"{node}: {msg}")
    if flags.get("insufficient_info"):
        warnings.append("insufficient_info: 病历信息不足，部分结论仅能输出待补充。")

    hard_blockers: list[str] = []
    if flags.get("blocked"):
        hard_blockers.append("hard_gate: 存在无证据或缺少知识库证据的结论。")
    for err in errors:
        if str(err.get("node") or "") == "bind_evidence":
            hard_blockers.append(str(err.get("message") or "bind_evidence blocked"))

    return {
        # Persist a non-empty, non-blocklisted provenance marker so the normal
        # publish-readiness gate can distinguish this real sandbox execution
        # from historical synthetic auto-pass rows.
        "source": "sandbox_service",
        "matched_rules": matched_rules,
        "generated_findings": generated_findings,
        "evidence_hits": evidence_hits[:60],
        "warnings": warnings[:24],
        "hard_blockers": list(dict.fromkeys(hard_blockers))[:12],
    }


def run_sandbox(conn, payload: dict) -> dict:
    version = fetch_one(
        conn,
        """
        SELECT sv.*, s.skill_id, s.skill_name, s.skill_code, s.applicable_review_type
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s
        """,
        (payload["skill_version_id"],),
    )
    if not version:
        raise ValueError("skill_version_id not found")

    file_row = fetch_one(
        conn,
        "SELECT file_id, original_name, stored_path, storage_backend, storage_key FROM files WHERE file_id = %s",
        (payload["test_file_id"],),
    )
    if not file_row:
        raise ValueError("test_file_id not found")
    file_row = dict(file_row)
    file_row["stored_path"] = str(require_local_path(file_row))

    compiled_dsl = loads_json(version.get("compiled_dsl_json"), {})
    result, messages = validate_compiled_skill(
        compiled_dsl,
        review_type=str(version.get("applicable_review_type") or ""),
    )

    hard_blockers: list[str] = []
    if result == "error":
        hard_blockers.append("compiled dsl invalid")

    # Inject PDF parse strategy so sandbox uses the same engine as review runs.
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
    sandbox_parse_strategy = get_kb_default_pdf_parse_strategy(conn)

    state = _build_sandbox_state(
        test_file=file_row,
        review_type=str(version["applicable_review_type"]),
        parse_strategy=sandbox_parse_strategy,
        skill_meta={
            "skill_id": str(version["skill_id"]),
            "skill_name": str(version.get("skill_name") or ""),
            "skill_code": str(version.get("skill_code") or ""),
            "skill_version_id": str(version.get("skill_version_id") or ""),
            "version_label": str(version.get("version_label") or ""),
            "validation_result": str(version.get("validation_result") or ""),
        },
        compiled_dsl=compiled_dsl,
        run_mode=str(payload.get("run_mode") or "quick"),
    )

    # Execute a non-persistent subset of the production workflow for sandbox gatekeeping.
    state = parse_pdf(state)
    state = chunk_and_index(state)
    state = extract_patient_facts(state)
    state = run_rule_engine(state)
    if str(payload.get("run_mode") or "quick") == "quick":
        state["findings"] = (state.get("findings") or [])[:8]
    state = retrieve_evidence(state, conn)
    state = bind_evidence_node(state)
    if str(payload.get("run_mode") or "quick") == "full":
        state = assess_findings_with_llm(state)
        state = generate_report(state)

    response = _build_sandbox_result(state)
    response["warnings"] = list(dict.fromkeys(messages + response.get("warnings", [])))
    if hard_blockers:
        response["hard_blockers"] = list(dict.fromkeys(response.get("hard_blockers", []) + hard_blockers))

    execute(
        conn,
        """
        INSERT INTO sandbox_runs(
          sandbox_run_id, skill_version_id, test_file_id, kb_snapshot_id,
          run_mode, passed, response_json, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            payload["skill_version_id"],
            payload["test_file_id"],
            payload.get("kb_snapshot_id"),
            payload.get("run_mode", "quick"),
            0 if response.get("hard_blockers") else 1,
            dumps_json(response),
            utc_now_iso(),
        ),
    )

    return response
