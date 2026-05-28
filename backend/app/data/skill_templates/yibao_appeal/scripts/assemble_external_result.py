#!/usr/bin/env python3
from __future__ import annotations

from typing import Any

import simulate_appeal
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json, write_json


SCHEMA_VERSION = "yibao_appeal_result/v1"
RESULT_FILE = "yibao_appeal_result.json"
SIMULATION_WARNING = "simulated_argument 仅供医生训练/参考，不代表已核实事实，不得作为真实证据或正式申诉依据。"


def _text(value: Any) -> str:
    return str(value or "").replace("\n", " ").strip()


def _strip_internal(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _strip_internal(item)
            for key, item in value.items()
            if not str(key).startswith("_") and str(key) not in {"stored_path", "storage_key"}
        }
    if isinstance(value, list):
        return [_strip_internal(item) for item in value]
    return value


def _same_discount_checks(reconciliation_checks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for check in reconciliation_checks:
        if (
            check.get("check_type") == "same_incision_discount"
            and check.get("discount_status") == "already_discounted"
            and check.get("discrepancy")
            and check.get("status") != "invalid"
        ):
            point_id = _text(check.get("point_id"))
            if point_id:
                out[point_id] = check
    return out


def _same_discount_argument(check: dict[str, Any]) -> str:
    detail = _text(check.get("detail"))
    items = "、".join(_text(item) for item in (check.get("involved_items") or []) if _text(item))
    if detail:
        return f"经核对收费明细，{detail}。医保初审认定未体现折价收费与实际收费记录不符，申请予以复核。"
    return f"经核对收费明细，{items}同切口同台手术已按折价口径计费，医保初审认定不成立，申请予以复核。"


def _evidence_record(raw: dict[str, Any]) -> dict[str, Any] | None:
    evidence_id = _text(raw.get("evidence_id") or raw.get("id") or raw.get("chunk_id") or raw.get("item_id"))
    excerpt = _text(raw.get("excerpt") or raw.get("chunk_text") or raw.get("text") or raw.get("detail"))
    if not evidence_id and not excerpt:
        return None
    record = {
        "evidence_id": evidence_id,
        "excerpt": excerpt,
        "location": _text(raw.get("location") or raw.get("source") or raw.get("table_name")),
    }
    if raw.get("metadata") is not None:
        record["metadata"] = _strip_internal(raw.get("metadata"))
    return {key: value for key, value in record.items() if value not in ("", None, [])}


def _collect_evidence(audit_result: dict[str, Any], evidence_candidates: dict[str, Any]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}

    def add(raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        record = _evidence_record(raw)
        if not record:
            return
        evidence_id = _text(record.get("evidence_id"))
        if evidence_id:
            by_id.setdefault(evidence_id, record)

    for key in ("items", "appeal_items"):
        for item in evidence_candidates.get(key) or []:
            add(item)
            if isinstance(item, dict):
                for ev in item.get("evidence") or []:
                    add(ev)
    for finding in audit_result.get("findings") or []:
        for ev in finding.get("evidence") or []:
            add(ev)
    for item in audit_result.get("appeal_items") or []:
        for ev in item.get("evidence") or []:
            add(ev)
    return sorted(by_id.values(), key=lambda item: _text(item.get("evidence_id")))


def _appeal_items(
    audit_result: dict[str, Any],
    notice_points: dict[str, dict[str, Any]],
    same_discount_by_point: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for raw in audit_result.get("appeal_items") or []:
        if not isinstance(raw, dict):
            continue
        point_id = _text(raw.get("point_id"))
        evidence_ids = [
            _text(ev.get("evidence_id"))
            for ev in (raw.get("evidence") or [])
            if isinstance(ev, dict) and _text(ev.get("evidence_id"))
        ]
        same_discount = same_discount_by_point.get(point_id)
        simulated = None if same_discount else simulate_appeal.simulated_argument_for_item(raw, notice_points.get(point_id))
        if same_discount:
            suggested_argument = _same_discount_argument(same_discount)
        elif simulated:
            suggested_argument = None
        else:
            suggested_argument = _text(raw.get("suggested_argument"))
        item = {
            "point_id": point_id,
            "alleged_item": _text(raw.get("alleged_item") or raw.get("target_item")),
            "support_status": "strong_support" if same_discount else _text(raw.get("support_status")),
            "reasoning": _text(same_discount.get("detail")) if same_discount else _text(raw.get("reasoning")),
            "suggested_argument": suggested_argument,
            "simulated": bool(simulated),
            "simulated_argument": (simulated or {}).get("text") if simulated else None,
            "simulation_notice": SIMULATION_WARNING if simulated else None,
            "evidence_ids": evidence_ids,
            "policy_basis": _strip_internal(raw.get("policy_basis")) if isinstance(raw.get("policy_basis"), dict) else None,
        }
        if simulated:
            item["simulated_materials"] = (simulated or {}).get("materials") or []
            warnings.append({"code": "SIMULATED_ARGUMENT_PRESENT", "point_id": point_id, "message": SIMULATION_WARNING})
        items.append({key: value for key, value in item.items() if value not in ("", None, [])})
    return items, warnings


def _notice_points(raw: dict[str, Any]) -> list[dict[str, Any]]:
    points = raw.get("points") if isinstance(raw, dict) else []
    if not isinstance(points, list):
        points = []
    return [_strip_internal(point) for point in points if isinstance(point, dict)]


def build_external_result(report_markdown: str) -> dict[str, Any]:
    validation = load_json(WORK_DIR / "validation.json", {})
    if validation.get("valid") is not True:
        raise RuntimeError("validation.json not valid; refusing to assemble external result")

    audit_result = load_json(OUTPUT_DIR / "audit_result.json", {})
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    raw_notice_points = load_json(WORK_DIR / "notice_points.json", {})
    raw_reconciliation = load_json(WORK_DIR / "reconciliation.json", {})
    evidence_candidates = load_json(WORK_DIR / "evidence_candidates.json", {})

    notice_points = _notice_points(raw_notice_points)
    notice_by_point = {_text(point.get("point_id")): point for point in notice_points if _text(point.get("point_id"))}
    reconciliation = [
        _strip_internal(check)
        for check in (raw_reconciliation.get("checks") if isinstance(raw_reconciliation, dict) else []) or []
        if isinstance(check, dict)
    ]
    appeal_items, warnings = _appeal_items(audit_result, notice_by_point, _same_discount_checks(reconciliation))
    evidence = _collect_evidence(audit_result, evidence_candidates)
    findings = [_strip_internal(item) for item in audit_result.get("findings") or [] if isinstance(item, dict)]

    if not _text(report_markdown) and not appeal_items and not reconciliation and not notice_points:
        raise RuntimeError("empty yibao external result; refusing to write success artifact")

    demographics = ctx.get("demographics") if isinstance(ctx.get("demographics"), dict) else {}
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "succeeded",
        "mode": _text(ctx.get("mode") or audit_result.get("mode")),
        "source_kind": _text(ctx.get("source_kind")),
        "case_summary": {
            "encounter_id": _text(ctx.get("encounter_id")),
            "encounter_type": _text(ctx.get("encounter_type")),
            "patient_name": _text(demographics.get("name")),
            "gender": _text(demographics.get("gender")),
            "age": demographics.get("age"),
            "region": _text(ctx.get("region")),
        },
        "notice_points": notice_points,
        "findings": findings,
        "appeal_items": appeal_items,
        "reconciliation": reconciliation,
        "evidence": evidence,
        "report_markdown": report_markdown,
        "warnings": warnings,
    }
    return _strip_internal(result)


def write_external_result(report_markdown: str) -> str:
    result = build_external_result(report_markdown)
    write_json(OUTPUT_DIR / RESULT_FILE, result)
    return str(OUTPUT_DIR / RESULT_FILE)
