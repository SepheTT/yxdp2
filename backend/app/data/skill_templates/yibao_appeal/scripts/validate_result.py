#!/usr/bin/env python3
from __future__ import annotations
import evaluate_deterministic as ev  # 复用类型集与 _eval_gender，保持单一真源
import patient_db
import rule_db
from appeal_utils import (OUTPUT_DIR, RULE_DB_PATH, WORK_DIR, compact_space, load_json,
                          open_ro, parse_price_limit, runtime_path_to_local, to_float, write_json)

ALLOWED = {"strong_support", "partial_support", "insufficient_info", "risk_for_appeal",
           "needs_clinical_review", "confirmed_violation", "compliant"}
NO_EVIDENCE_OK = {"insufficient_info", "compliant"}
# 仅这些类型可独立复算，confirmed_violation 必须属于其中（design §10.2）；年龄类已降级，不在内
RECOMPUTABLE = ev.PRICE_TYPES | ev.REPEAT_FREQ_TYPES | ev.GENDER_TYPES


def _evidence_text_map(enc):
    """同一 evidence_id 可能对应多个 chunk（schema 只建索引非唯一），聚合拼接其文本。"""
    acc: dict[str, list[str]] = {}
    for r in enc.execute("SELECT evidence_id, chunk_text FROM evidence_chunk"):
        acc.setdefault(r["evidence_id"], []).append(r["chunk_text"] or "")
    return {eid: "".join(texts) for eid, texts in acc.items()}


def _rule_row(conn_rule, rule_id):
    row = conn_rule.execute(
        "SELECT id, medical_item_code, violation_type, rule_content, basis "
        "FROM medical_item_rule WHERE id = ? AND status = 1", (str(rule_id),)
    ).fetchone()
    return dict(row) if row else None


def _recompute(enc, conn_rule, region, f, rule_row, gender):
    """返回 (ok, msg)。必须用 finding 声明的精确 rule_row（非按 violation_type 取第一条）。"""
    vt, mi = f.get("violation_type"), f.get("mi_code")
    if rule_row.get("medical_item_code") != mi or rule_row.get("violation_type") != vt:
        return False, "rule_mismatch"  # 声明的 rule_id 与项目/违规类型不一致
    if vt in ev.PRICE_TYPES:
        # fail-closed：与 evaluate 同口径——仅显式"限价N元"，且同 (mi_code,vt) 阈值唯一才可 confirmed
        price_rules = [r for r in rule_db.applicable_rules(conn_rule, mi, region) if r["violation_type"] == vt]
        limits = {parse_price_limit(r.get("rule_content")) for r in price_rules}
        if None in limits or len(limits) != 1:
            return False, "ambiguous_or_implicit_limit"
        limit = limits.pop()
        over = patient_db.over_limit_lines(enc, mi, limit)
        if not over:
            return False, "no_over_limit_line"
        obs = to_float(f.get("observed"))
        return (obs == over[0]["unit_price"] and to_float(f.get("threshold")) == limit), "price"
    if vt in ev.REPEAT_FREQ_TYPES:
        if 2 in rule_db.surcharge_types(conn_rule, mi):
            return False, "surcharge_present_needs_review"
        counts = patient_db.daily_count(enc, mi)
        peak = max(counts.values() or [0])
        ok = peak > 1 and to_float(f.get("observed")) == peak and to_float(f.get("threshold")) == 1
        return ok, "repeat"
    if vt in ev.GENDER_TYPES:
        return ev._eval_gender(rule_row, gender)[0] == "confirmed", "gender"
    return False, "not_recomputable"


def main() -> int:
    payload = load_json(OUTPUT_DIR / "audit_result.json", None)
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    if not isinstance(payload, dict):
        write_json(WORK_DIR / "validation.json", {"valid": False, "errors": [{"code": "result_not_json"}]})
        return 1
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    conn_rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")
    gender = (ctx.get("demographics") or {}).get("gender")
    ev_text = _evidence_text_map(enc)

    errors = []
    findings = payload.get("findings") if isinstance(payload.get("findings"), list) else []
    if not findings:
        errors.append({"code": "findings_missing"})
    for idx, f in enumerate(findings):
        fid = str(f.get("item_id") or f"index_{idx}")
        support = str(f.get("support_status") or "")
        if support not in ALLOWED:
            errors.append({"code": "support_status_invalid", "item_id": fid, "value": support})
        evidence = f.get("evidence") if isinstance(f.get("evidence"), list) else []
        if support not in NO_EVIDENCE_OK and not evidence:
            errors.append({"code": "evidence_required", "item_id": fid})
        for j, ev_item in enumerate(evidence):
            eid = str((ev_item or {}).get("evidence_id") or "")
            excerpt = compact_space(str((ev_item or {}).get("excerpt") or ""))
            if eid not in ev_text:
                errors.append({"code": "evidence_id_not_found", "item_id": fid, "index": j, "evidence_id": eid})
            elif not excerpt:
                errors.append({"code": "excerpt_missing", "item_id": fid, "index": j})
            elif excerpt not in compact_space(ev_text[eid]):
                errors.append({"code": "excerpt_not_in_bound_evidence", "item_id": fid, "index": j,
                               "excerpt": str(ev_item.get("excerpt"))[:120]})
        if support == "confirmed_violation":
            vt = str(f.get("violation_type") or "")
            rule_id = str(f.get("rule_id") or "")
            rule_row = _rule_row(conn_rule, rule_id) if rule_id else None
            if vt not in RECOMPUTABLE:
                errors.append({"code": "confirmed_not_recomputable", "item_id": fid, "violation_type": vt})
            elif not rule_id:
                errors.append({"code": "rule_id_required", "item_id": fid})
            elif rule_row is None:
                errors.append({"code": "rule_id_not_found", "item_id": fid, "rule_id": rule_id})
            else:
                if f.get("basis") and compact_space(str(f.get("basis"))) not in compact_space(str(rule_row.get("basis") or "")):
                    errors.append({"code": "basis_mismatch", "item_id": fid, "rule_id": rule_id})
                ok, why = _recompute(enc, conn_rule, region, f, rule_row, gender)
                if not ok:
                    errors.append({"code": "numeric_claim_mismatch", "item_id": fid, "reason": why})

    result = {"valid": not errors, "errors": errors}
    write_json(WORK_DIR / "validation.json", result)
    print(f"wrote {WORK_DIR / 'validation.json'} valid={result['valid']}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
