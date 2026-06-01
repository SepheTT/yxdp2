#!/usr/bin/env python3
from __future__ import annotations

from typing import Any

import simulate_appeal
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json, write_json


SCHEMA_VERSION = "yibao_appeal_result/v1"
RESULT_FILE = "yibao_appeal_result.json"
SIMULATION_WARNING = "simulated_argument 仅供医生训练/参考，不代表已核实事实，不得作为真实证据或正式申诉依据。"
OFFICIAL_ARGUMENT_SUPPORT_STATUSES = {"strong_support", "partial_support"}


def _text(value: Any) -> str:
    return str(value or "").replace("\n", " ").strip()


def _text_or_none(value: Any) -> str | None:
    text = _text(value)
    return text or None


def _first_text(raw: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        text = _text_or_none(raw.get(key))
        if text is not None:
            return text
    return None


def _appeal_strategy_text(raw: dict[str, Any]) -> str | None:
    strategy = raw.get("appeal_strategy")
    if isinstance(strategy, dict):
        for key in ("suggested_argument", "argument", "possible_arguments", "next_action"):
            value = strategy.get(key)
            if isinstance(value, list):
                text = "；".join(_text(item) for item in value if _text(item))
            else:
                text = _text(value)
            if text:
                return text
    if isinstance(strategy, list):
        text = "；".join(_text(item) for item in strategy if _text(item))
        return text or None
    return None


def _reasoning_text(raw: dict[str, Any], check: dict[str, Any] | None = None) -> str | None:
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    return (
        _first_text(raw, "reasoning", "description", "verdict_rationale", "assessment", "appeal_argument", "appeal_reason")
        or _first_text(evaluation, "reasoning", "reason", "detail")
        or _appeal_strategy_text(raw)
        or (_text_or_none((check or {}).get("detail")) if check else None)
    )


def _raw_argument_text(raw: dict[str, Any]) -> str | None:
    return (
        _first_text(raw, "suggested_argument", "appeal_argument", "verdict_rationale", "appeal_reason")
        or _appeal_strategy_text(raw)
    )


def _support_status(raw: dict[str, Any]) -> str | None:
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    appeal_conclusion = _first_text(raw, "appeal_conclusion", "appeal_result", "conclusion")
    if appeal_conclusion:
        if any(token in appeal_conclusion for token in ("申诉成立", "支持申诉", "认定错误", "应予撤销")):
            return "strong_support"
        if "部分" in appeal_conclusion:
            return "partial_support"
        if any(token in appeal_conclusion for token in ("风险", "不建议", "不成立")):
            return "risk_for_appeal"
        if any(token in appeal_conclusion for token in ("信息不足", "无法判断", "待补充")):
            return "insufficient_info"
    return (
        _text_or_none(raw.get("support_status"))
        or _text_or_none(raw.get("verdict"))
        or _text_or_none(evaluation.get("support_status"))
        or _text_or_none(evaluation.get("status"))
    )


def _alleged_item_text(raw: dict[str, Any], notice_point: dict[str, Any] | None = None) -> str | None:
    disputed_item = raw.get("disputed_item") if isinstance(raw.get("disputed_item"), dict) else {}
    return (
        _first_text(raw, "alleged_item", "target_item", "item_name", "violation_point")
        or _first_text(disputed_item, "item_name", "name")
        or _first_text(notice_point or {}, "alleged_item", "target_item", "item_name")
    )


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text_list(value: Any) -> list[str]:
    return [_text(item) for item in _as_list(value) if _text(item)]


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


def _checks_by_point(reconciliation_checks: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for check in reconciliation_checks:
        if check.get("status") == "invalid":
            continue
        point_id = _text(check.get("point_id"))
        if point_id:
            out.setdefault(point_id, []).append(check)
    return out


def _best_check(checks: list[dict[str, Any]]) -> dict[str, Any] | None:
    fact_only_checks = {"charge_summary", "same_type_overlap"}
    for check in checks:
        if check.get("discrepancy") and _text(check.get("check_type")) not in fact_only_checks:
            return check
    preferred = {"same_type_overlap", "charge_summary", "count", "rule_applicability"}
    for check in checks:
        if _text(check.get("check_type")) in preferred and _text(check.get("detail")):
            return check
    return checks[0] if checks else None


def _same_discount_argument(check: dict[str, Any]) -> str:
    detail = _text(check.get("detail"))
    items = "、".join(_text(item) for item in (check.get("involved_items") or []) if _text(item))
    if detail:
        return f"经核对收费明细，{detail}。医保初审认定未体现折价收费与实际收费记录不符，申请予以复核。"
    return f"经核对收费明细，{items}同切口同台手术已按折价口径计费，医保初审认定不成立，申请予以复核。"


def _sentence(text: str) -> str:
    return text if text.endswith(("。", "！", "？", ".", "!", "?")) else f"{text}。"


def _real_evidence(raw: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        ev
        for ev in _as_list(raw.get("evidence"))
        if isinstance(ev, dict) and (_text(ev.get("evidence_id")) or _text(ev.get("excerpt")))
    ]


def _fallback_suggested_argument(raw: dict[str, Any], notice_point: dict[str, Any] | None) -> str | None:
    support_status = _text(_support_status(raw))
    if support_status not in OFFICIAL_ARGUMENT_SUPPORT_STATUSES:
        return None
    evidence = _real_evidence(raw)
    if not evidence:
        return None

    notice_point = notice_point or {}
    alleged_item = _alleged_item_text(raw, notice_point) or "相关项目"
    policy_reference = raw.get("policy_reference") if isinstance(raw.get("policy_reference"), dict) else {}
    policy_limit = (
        _first_text(raw, "policy_limit", "limit", "limited_payment_condition")
        or _first_text(policy_reference, "rule_content", "basis", "policy_limit")
    )
    excerpts = [_text(ev.get("excerpt")) for ev in evidence if _text(ev.get("excerpt"))]
    reasoning = _reasoning_text(raw)

    parts = [f"针对{alleged_item}的审核意见，经核查病历资料，发现可用于申诉复核的客观依据。"]
    if policy_limit:
        parts.append(f"相关医保限制条件为：{policy_limit}。")
    if excerpts:
        parts.append(f"相关病历证据显示：{'；'.join(excerpts[:2])}。")
    if reasoning:
        parts.append(f"系统分析意见：{_sentence(reasoning)}")
    if support_status == "strong_support":
        parts.append("现有证据支持申诉，请求医保部门结合病历证据予以复核。")
    else:
        parts.append("现有证据对申诉理由形成部分支持，但仍需结合医保口径、诊断编码和完整原始材料复核；建议将上述证据作为补充申诉依据，请求医保部门重新审核。")
    return "".join(parts)


def _evidence_record(raw: dict[str, Any]) -> dict[str, Any] | None:
    evidence_id = _first_text(raw, "evidence_id", "id", "chunk_id", "item_id")
    excerpt = _first_text(raw, "excerpt", "chunk_text", "text", "detail")
    if not evidence_id and not excerpt:
        return None
    return {
        "evidence_id": evidence_id,
        "evidence_type": _first_text(raw, "evidence_type", "type", "source_type", "table_name"),
        "excerpt": excerpt,
        "location": _first_text(raw, "location", "source", "table_name"),
        "source_table": _first_text(raw, "source_table", "table_name"),
        "source": _first_text(raw, "source"),
        "metadata": _strip_internal(raw.get("metadata")) if isinstance(raw.get("metadata"), dict) else {},
    }


def _dedupe_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in records:
        record = _evidence_record(raw)
        if not record:
            continue
        evidence_id = _text(record.get("evidence_id"))
        key = evidence_id or _text(record.get("excerpt"))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(record)
    return out


def _reconciliation_evidence(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for check in checks:
        for ev in _as_list(check.get("source_evidence")):
            if isinstance(ev, dict):
                copy = dict(ev)
                copy.setdefault("source", "reconciliation")
                records.append(copy)
        check_id = _text(check.get("check_id"))
        proof = _text_or_none(check.get("db_proof")) or _text_or_none(check.get("detail"))
        if check_id and proof:
            records.append({
                "evidence_id": check_id,
                "evidence_type": "reconciliation",
                "excerpt": proof,
                "location": f"reconciliation.json[{check_id}]",
                "source": "reconciliation",
                "metadata": {
                    "check_type": _text_or_none(check.get("check_type")),
                    "absence_checked": check.get("absence_checked") if "absence_checked" in check else None,
                },
            })
    return _dedupe_records(records)


def _collect_evidence(
    audit_result: dict[str, Any],
    evidence_candidates: dict[str, Any],
    reconciliation_checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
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
                for ev in item.get("candidates") or []:
                    add(ev)
    for finding in audit_result.get("findings") or []:
        for ev in finding.get("evidence") or []:
            add(ev)
    for item in audit_result.get("appeal_items") or []:
        for ev in item.get("evidence") or []:
            add(ev)
    for ev in _reconciliation_evidence(reconciliation_checks):
        add(ev)
    return sorted(by_id.values(), key=lambda item: _text(item.get("evidence_id")))


def _policy_limit_text(raw: dict[str, Any]) -> str | None:
    policy_reference = raw.get("policy_reference") if isinstance(raw.get("policy_reference"), dict) else {}
    return (
        _first_text(raw, "policy_limit", "limit", "limited_payment_condition", "specified_age_range")
        or _first_text(policy_reference, "rule_content", "basis", "policy_limit")
    )


def _derive_next_action(support_status: str | None) -> str | None:
    if support_status == "risk_for_appeal":
        return "不建议直接形成正式申诉；先补充或复核限制条件、患者事实与计费依据，确认不存在不利事实后再提交。"
    if support_status == "insufficient_info":
        return "补充原始病历、收费明细、医嘱执行记录或政策依据后再判断是否申诉。"
    if support_status == "partial_support":
        return "可作为补充申诉线索提交，但需同步补齐关键材料并请人工复核。"
    if support_status == "strong_support":
        return "可结合已绑定证据形成正式申诉依据并申请复核。"
    return None


def _derive_required_materials(
    *,
    support_status: str | None,
    policy_limit: str | None,
    evidence: list[dict[str, Any]],
    check: dict[str, Any] | None,
) -> list[str]:
    materials: list[str] = []
    text = " ".join([
        policy_limit or "",
        _text((check or {}).get("detail")),
        " ".join(_text(ev.get("excerpt")) for ev in evidence),
    ])
    if any(token in text for token in ("年龄", "儿童", "岁", "出生")):
        materials.append("患者年龄/出生日期证明材料")
    if any(token in text for token in ("0~", "0-", "限", "医保", "支付范围")):
        materials.append("医保限制支付条件或目录政策依据")
    if any(token in text for token in ("药品", "禁用", "禁忌", "说明书", "临床用药规范")):
        materials.append("药品说明书、医保药品目录或限制用药规则依据")
    if support_status in {"risk_for_appeal", "insufficient_info", "partial_support"}:
        materials.append("对应项目收费明细、医嘱执行记录和原始病历段落")
    return list(dict.fromkeys(materials))


def _derive_risk_note(support_status: str | None, reasoning: str | None) -> str | None:
    if support_status != "risk_for_appeal":
        return None
    if reasoning:
        return f"当前事实对申诉不利：{_sentence(reasoning)}"
    return "当前证据提示医保初审可能成立，直接申诉风险较高。"


def _fully_reversed_charge_check(checks: list[dict[str, Any]]) -> dict[str, Any] | None:
    for check in checks:
        if check.get("status") == "invalid" or _text(check.get("check_type")) != "charge_summary":
            continue
        summary = check.get("charge_summary") if isinstance(check.get("charge_summary"), dict) else {}
        if check.get("discrepancy") and _text(summary.get("reversal_status")) == "fully_reversed":
            return check
    return None


def _check_supports_appeal(check: dict[str, Any] | None) -> bool:
    if not check or check.get("status") == "invalid":
        return False
    if not check.get("discrepancy"):
        return False
    check_type = _text(check.get("check_type"))
    if check_type == "rule_applicability":
        return bool(check.get("rule_id")) and _text(check.get("evaluation_status")) == "compliant"
    if check_type == "count" and check.get("policy_limit_count") is not None:
        return _text(check.get("policy_basis_status")) == "basis_found"
    return check_type in {"existence", "code", "count", "same_incision_discount"}


def _appeal_items(
    audit_result: dict[str, Any],
    notice_points: dict[str, dict[str, Any]],
    same_discount_by_point: dict[str, dict[str, Any]],
    checks_by_point: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for raw in audit_result.get("appeal_items") or []:
        if not isinstance(raw, dict):
            continue
        point_id = _text(raw.get("point_id"))
        point_checks = checks_by_point.get(point_id, [])
        best_check = _best_check(point_checks)
        same_discount = same_discount_by_point.get(point_id)
        support_status = "strong_support" if same_discount else _support_status(raw)
        fully_reversed_charge = _fully_reversed_charge_check(point_checks)
        if support_status in {"risk_for_appeal", "insufficient_info", None, ""} and fully_reversed_charge:
            support_status = "partial_support"
            best_check = fully_reversed_charge
        if support_status in {None, "", "insufficient_info"} and _check_supports_appeal(best_check):
            support_status = "strong_support"
        raw_evidence = [
            ev
            for ev in _as_list(raw.get("evidence"))
            if isinstance(ev, dict)
        ]
        evidence = _dedupe_records(raw_evidence + _reconciliation_evidence(point_checks))
        evidence_ids = [_text(ev.get("evidence_id")) for ev in evidence if _text(ev.get("evidence_id"))]
        raw_for_argument = dict(raw)
        raw_for_argument["support_status"] = support_status
        raw_for_argument["evidence"] = evidence
        simulated = None if same_discount else simulate_appeal.simulated_argument_for_item(raw_for_argument, notice_points.get(point_id))
        if same_discount:
            suggested_argument = _same_discount_argument(same_discount)
        elif simulated:
            suggested_argument = None
        elif support_status == "risk_for_appeal":
            suggested_argument = None
        else:
            suggested_argument = _raw_argument_text(raw) or _fallback_suggested_argument(
                raw_for_argument,
                notice_points.get(point_id),
            )
        policy_basis = raw.get("policy_basis") if isinstance(raw.get("policy_basis"), dict) else {}
        if same_discount:
            reasoning = _text_or_none(same_discount.get("detail"))
        elif fully_reversed_charge and support_status == "partial_support":
            reasoning = _text_or_none(fully_reversed_charge.get("detail")) or _reasoning_text(raw, best_check)
        else:
            reasoning = _reasoning_text(raw, best_check)
        policy_limit = _policy_limit_text(raw)
        item = {
            "point_id": point_id,
            "alleged_item": _alleged_item_text(raw, notice_points.get(point_id)),
            "support_status": support_status,
            "reasoning": reasoning,
            "suggested_argument": suggested_argument,
            "simulated": bool(simulated),
            "simulated_argument": (simulated or {}).get("text") if simulated else None,
            "simulation_notice": SIMULATION_WARNING if simulated else None,
            "evidence_ids": evidence_ids,
            "evidence": evidence,
            "policy_basis": {
                "rule_id": _text_or_none(policy_basis.get("rule_id")),
                "basis": _text_or_none(policy_basis.get("basis")),
            },
            "policy_limit": policy_limit,
            "next_action": _derive_next_action(support_status),
            "required_materials": _derive_required_materials(
                support_status=support_status,
                policy_limit=policy_limit,
                evidence=evidence,
                check=best_check,
            ),
            "risk_note": _derive_risk_note(support_status, reasoning),
            "simulated_materials": (simulated or {}).get("materials") or [],
        }
        if simulated:
            warnings.append({"code": "SIMULATED_ARGUMENT_PRESENT", "point_id": point_id, "message": SIMULATION_WARNING})
        items.append(item)
    return items, warnings


def _notice_points(raw: dict[str, Any]) -> list[dict[str, Any]]:
    points = raw.get("points") if isinstance(raw, dict) else []
    if not isinstance(points, list):
        points = []
    return [_notice_point(point) for point in points if isinstance(point, dict)]


def _notice_point(raw: dict[str, Any]) -> dict[str, Any]:
    raw_text = _first_text(raw, "raw_text", "notice_text", "text")
    violation_type = _first_text(raw, "alleged_violation_type", "violation_type", "dispute_label")
    return {
        "point_id": _first_text(raw, "point_id", "id"),
        "raw_text": raw_text,
        "notice_text": raw_text,
        "alleged_item": _first_text(raw, "alleged_item", "item_name", "target_item"),
        "alleged_code": _first_text(raw, "alleged_code", "item_code", "mi_code", "medical_item_code"),
        "alleged_count": raw.get("alleged_count") if "alleged_count" in raw else None,
        "alleged_date": _text_or_none(raw.get("alleged_date")),
        "alleged_violation_type": violation_type,
        "dispute_label": violation_type,
        "parse_status": _text_or_none(raw.get("parse_status")),
        "involved_items": _text_list(raw.get("involved_items")),
        "matched_items": _text_list(raw.get("matched_items")),
        "keywords": _text_list(raw.get("keywords")),
        "note": _text_or_none(raw.get("note")),
    }


def _finding(raw: dict[str, Any]) -> dict[str, Any]:
    item_code = _first_text(raw, "item_code", "mi_code", "medical_item_code")
    evidence = [
        record
        for ev in _as_list(raw.get("evidence"))
        if isinstance(ev, dict) and (record := _evidence_record(ev)) is not None
    ]
    evidence_ids = [_text(ev.get("evidence_id")) for ev in evidence if _text(ev.get("evidence_id"))]
    return {
        "point_id": _first_text(raw, "point_id", "item_id", "finding_id"),
        "item_id": _first_text(raw, "item_id", "point_id", "finding_id"),
        "item_code": item_code,
        "mi_code": item_code,
        "item_name": _first_text(raw, "item_name", "alleged_item", "target_item"),
        "category": _text_or_none(raw.get("category")),
        "violation_type": _text_or_none(raw.get("violation_type")),
        "support_status": _text_or_none(raw.get("support_status")),
        "determination": _text_or_none(raw.get("determination")),
        "reasoning": _reasoning_text(raw),
        "note": _text_or_none(raw.get("note")),
        "rule_id": _text_or_none(raw.get("rule_id")),
        "basis": _text_or_none(raw.get("basis")),
        "observed": raw.get("observed") if "observed" in raw else None,
        "threshold": raw.get("threshold") if "threshold" in raw else None,
        "suggested_argument": _text_or_none(raw.get("suggested_argument")),
        "evidence_ids": evidence_ids,
        "evidence": evidence,
    }


def _candidate_evidence_for_item(evidence_candidates: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    mi_code = _text(item.get("mi_code"))
    item_name = _text(item.get("item_name"))
    evidence: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in _as_list(evidence_candidates.get("items")):
        if not isinstance(raw, dict):
            continue
        if mi_code and _text(raw.get("mi_code")) != mi_code:
            continue
        if not mi_code and item_name and _text(raw.get("item_name")) != item_name:
            continue
        for candidate in _as_list(raw.get("candidates")):
            if not isinstance(candidate, dict):
                continue
            record = _evidence_record(candidate)
            if not record:
                continue
            evidence_id = _text(record.get("evidence_id"))
            if evidence_id and evidence_id in seen:
                continue
            if evidence_id:
                seen.add(evidence_id)
            evidence.append(record)
    return evidence


def _support_status_from_evaluation(status: str | None) -> str | None:
    if status == "confirmed":
        return "confirmed_violation"
    if status == "compliant":
        return "compliant"
    if status == "needs_clinical_review":
        return "needs_clinical_review"
    if status in {"needs_review", "deferred"}:
        return "insufficient_info"
    return status


def _findings_from_evaluations(
    evaluations: dict[str, Any],
    evidence_candidates: dict[str, Any],
) -> list[dict[str, Any]]:
    items = evaluations.get("items") if isinstance(evaluations, dict) else []
    if not isinstance(items, list) or not items:
        return []
    findings: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_evidence = _candidate_evidence_for_item(evidence_candidates, item)
        item_code = _text_or_none(item.get("mi_code"))
        item_name = _text_or_none(item.get("item_name"))
        for evaluation in _as_list(item.get("evaluations")):
            if not isinstance(evaluation, dict):
                continue
            rule_id = _text_or_none(evaluation.get("rule_id"))
            violation_type = _text_or_none(evaluation.get("violation_type"))
            status = _text_or_none(evaluation.get("status"))
            evidence = item_evidence if status not in {"compliant"} else []
            evidence_ids = [_text(ev.get("evidence_id")) for ev in evidence if _text(ev.get("evidence_id"))]
            point_id = ":".join(part for part in ("eval", item_code, rule_id or violation_type) if part)
            findings.append({
                "point_id": point_id or None,
                "item_id": point_id or None,
                "item_code": item_code,
                "mi_code": item_code,
                "item_name": item_name,
                "category": _text_or_none(evaluation.get("layer")) or "deterministic",
                "violation_type": violation_type,
                "support_status": _support_status_from_evaluation(status),
                "determination": status,
                "reasoning": _text_or_none(evaluation.get("detail")),
                "note": _text_or_none(evaluation.get("detail")),
                "rule_id": rule_id,
                "basis": _text_or_none(evaluation.get("basis")),
                "observed": evaluation.get("observed") if "observed" in evaluation else None,
                "threshold": evaluation.get("threshold") if "threshold" in evaluation else None,
                "suggested_argument": None,
                "evidence_ids": evidence_ids,
                "evidence": evidence,
            })
    return findings


def _reconciliation_check(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "point_id": _text_or_none(raw.get("point_id")),
        "check_id": _text_or_none(raw.get("check_id")),
        "check_type": _text_or_none(raw.get("check_type")),
        "status": _text_or_none(raw.get("status")),
        "discrepancy": raw.get("discrepancy") if "discrepancy" in raw else None,
        "claimed_count": raw.get("claimed_count") if "claimed_count" in raw else None,
        "actual_count": raw.get("actual_count") if "actual_count" in raw else None,
        "policy_limit_count": raw.get("policy_limit_count") if "policy_limit_count" in raw else None,
        "policy_basis_status": _text_or_none(raw.get("policy_basis_status")),
        "count_scope": _text_or_none(raw.get("count_scope")),
        "date_range": _strip_internal(raw.get("date_range")) if "date_range" in raw else None,
        "claimed_mi_code": _text_or_none(raw.get("claimed_mi_code")),
        "actual_mi_code": _text_or_none(raw.get("actual_mi_code")),
        "rule_id": _text_or_none(raw.get("rule_id")),
        "rule_applicability_status": _text_or_none(raw.get("rule_applicability_status")),
        "matched_fee_item_ids": _text_list(raw.get("matched_fee_item_ids")),
        "source_evidence_ids": _text_list(raw.get("source_evidence_ids")),
        "source_evidence": _reconciliation_evidence([raw]),
        "db_proof": _text_or_none(raw.get("db_proof")),
        "absence_checked": raw.get("absence_checked") if "absence_checked" in raw else None,
        "match_criteria": _strip_internal(raw.get("match_criteria")) if "match_criteria" in raw else None,
        "charge_summary": _strip_internal(raw.get("charge_summary")) if "charge_summary" in raw else None,
        "detail": _text_or_none(raw.get("detail")),
        "discount_status": _text_or_none(raw.get("discount_status")),
        "actual_discount_applied": raw.get("actual_discount_applied") if "actual_discount_applied" in raw else None,
        "actual_discount_summary": _text_or_none(raw.get("actual_discount_summary")),
        "involved_items": _text_list(raw.get("involved_items")),
    }


def build_external_result(report_markdown: str) -> dict[str, Any]:
    validation = load_json(WORK_DIR / "validation.json", {})
    if validation.get("valid") is not True:
        raise RuntimeError("validation.json not valid; refusing to assemble external result")

    audit_result = load_json(OUTPUT_DIR / "audit_result.json", {})
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    raw_notice_points = load_json(WORK_DIR / "notice_points.json", {})
    raw_reconciliation = load_json(WORK_DIR / "reconciliation.json", {})
    evidence_candidates = load_json(WORK_DIR / "evidence_candidates.json", {})
    evaluations = load_json(WORK_DIR / "evaluations.json", {})

    notice_points = _notice_points(raw_notice_points)
    notice_by_point = {_text(point.get("point_id")): point for point in notice_points if _text(point.get("point_id"))}
    raw_reconciliation_checks = [
        check
        for check in (raw_reconciliation.get("checks") if isinstance(raw_reconciliation, dict) else []) or []
        if isinstance(check, dict)
    ]
    reconciliation = [_reconciliation_check(check) for check in raw_reconciliation_checks]
    appeal_items, warnings = _appeal_items(
        audit_result,
        notice_by_point,
        _same_discount_checks(raw_reconciliation_checks),
        _checks_by_point(raw_reconciliation_checks),
    )
    evidence = _collect_evidence(audit_result, evidence_candidates, raw_reconciliation_checks)
    findings = _findings_from_evaluations(evaluations, evidence_candidates)
    if not findings:
        findings = [_finding(item) for item in audit_result.get("findings") or [] if isinstance(item, dict)]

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
