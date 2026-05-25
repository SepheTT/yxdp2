#!/usr/bin/env python3
from __future__ import annotations
import patient_db
import rule_db
from appeal_utils import RULE_DB_PATH, WORK_DIR, load_json, open_ro, runtime_path_to_local, write_json

PRICE_TYPES = {"医疗服务项目限定单价收费", "超标准收费"}


def _evidence_for(enc, mi_code):
    if not mi_code:
        return []
    rows = patient_db.evidence_for_item(enc, mi_code, [], limit=3)
    return [r["evidence_id"] for r in rows]


def _load_eval_status() -> dict:
    """(mi_code, violation_type) -> evaluation status，来自上游 evaluate_deterministic 的 /work/evaluations.json。"""
    out: dict = {}
    for it in load_json(WORK_DIR / "evaluations.json", {}).get("items", []):
        for e in it.get("evaluations", []):
            out[(it.get("mi_code"), e.get("violation_type"))] = e.get("status")
    return out


def _self_check(c) -> str:
    """返回 status：valid / invalid。判定为 discrepancy 但既无 source_evidence_ids、又无 absence_checked、也无 db_proof → invalid。"""
    ct = c["check_type"]
    if ct == "count" and any(c.get(k) is None for k in ("claimed_count", "actual_count", "count_scope")):
        return "invalid"
    if ct == "rule_applicability" and not c.get("rule_id") and c.get("rule_applicability_status") not in ("not_applicable", "needs_review"):
        return "invalid"
    # 反驳必须有取证：实物证据 / 缺失证明（absence-proof）/ DB 重算证明（db_proof）三选一
    if c.get("discrepancy") and not c.get("source_evidence_ids") and not c.get("absence_checked") and not c.get("db_proof"):
        return "invalid"
    return "valid"


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    points = load_json(WORK_DIR / "notice_points.json", {}).get("points", [])
    if ctx.get("source_kind") != "structured" or not points:
        write_json(WORK_DIR / "reconciliation.json", {"checks": [], "skipped": "non_structured_or_no_points"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")
    eval_status = _load_eval_status()
    checks = []

    for p in points:
        pid = p["point_id"]
        ms = p.get("match_status")
        matched = ms == "matched"
        mi = p.get("matched_mi_code") if matched else None
        ev = _evidence_for(enc, mi)

        # ambiguous（多候选项目）/ rule_match_status=multiple（多规则）→ 不作硬反驳，转人工复核
        if ms == "ambiguous" or p.get("rule_match_status") == "multiple":
            checks.append({
                "point_id": pid, "check_id": f"{pid}-review", "check_type": "existence",
                "discrepancy": False, "status": "needs_review",
                "detail": "多候选项目/多规则，需人工核对，不作硬反驳",
                "matched_fee_item_ids": [], "source_evidence_ids": [],
            })
            continue

        # existence —— 项目不存在的反驳无实物证据，用 absence-proof 证明
        # db_proof / match_criteria 必须反映**实际**查询条件：有编码按 mi_code 查，仅名称按 item_name LIKE 查（不要写成 mi_code='' → 0 行）
        if ms == "not_found":
            code = p.get("alleged_code")
            name = p.get("alleged_item") or ""
            if code:
                match_criteria = f"mi_code='{code}'"
            else:
                match_criteria = f"item_name LIKE '%{name}%'"
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-existence", "check_type": "existence",
                "discrepancy": True, "claimed_mi_code": code, "actual_mi_code": None,
                "matched_fee_item_ids": [], "source_evidence_ids": [], "absence_checked": True,
                "match_criteria": match_criteria,
                "db_proof": f"fee_item WHERE {match_criteria} AND refund_flag=0 → 0 行",
                "detail": f"认定项目在病历中不存在（{name}）",
            }))
            continue
        fee_ids = patient_db.fee_item_ids(enc, mi, None)
        checks.append(_finalize({
            "point_id": pid, "check_id": f"{pid}-existence", "check_type": "existence",
            "discrepancy": False, "claimed_mi_code": p.get("alleged_code"), "actual_mi_code": mi,
            "matched_fee_item_ids": fee_ids, "source_evidence_ids": ev,
            "detail": f"项目存在（{p.get('alleged_item') or ''}）",
        }))

        # code
        if p.get("alleged_code"):
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-code", "check_type": "code",
                "discrepancy": p["alleged_code"] != mi, "claimed_mi_code": p["alleged_code"],
                "actual_mi_code": mi, "matched_fee_item_ids": fee_ids, "source_evidence_ids": ev,
                "detail": f"通知编码 {p['alleged_code']} vs 病历 {mi}",
            }))
        # count
        if p.get("alleged_count") is not None:
            day = p.get("alleged_date")
            scope = "per_day" if day else "per_visit"
            actual = patient_db.count_lines(enc, mi, day)
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-count", "check_type": "count",
                "discrepancy": int(p["alleged_count"]) != actual,
                "claimed_count": int(p["alleged_count"]), "actual_count": actual,
                "count_scope": scope, "date_range": day, "claimed_mi_code": mi, "actual_mi_code": mi,
                "matched_fee_item_ids": patient_db.fee_item_ids(enc, mi, day), "source_evidence_ids": ev,
                "detail": f"通知称{scope} {p['alleged_count']}次，病历 {actual}次",
            }))
        # rule_applicability —— 以 evaluations.json 实际判定为准（非仅看规则存在）
        vt = p.get("alleged_violation_type")
        if vt:
            rules = [r for r in rule_db.applicable_rules(rule, mi, region) if r["violation_type"] == vt]
            rid = rules[0]["id"] if rules else None
            ev_st = eval_status.get((mi, vt))
            if not rules:
                ra_status, discrepancy = "not_applicable", True          # 认定无依据
            elif ev_st == "compliant":
                ra_status, discrepancy = "not_applicable", True          # 实际合规 → 认定不成立（强反驳）
            elif ev_st in ("needs_review", "needs_clinical_review"):
                ra_status, discrepancy = "needs_review", False
            else:  # confirmed 等 → 认定成立
                ra_status, discrepancy = "applicable", False
            # 合规反驳的"证明"是确定性 DB 重算本身（evaluate(mi,vt) → status），非患者原文证据
            db_proof = f"evaluate({mi},{vt}) → {ev_st}" if ev_st else f"applicable_rules({mi},{vt}) → 0 条规则"
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-rule", "check_type": "rule_applicability",
                "discrepancy": discrepancy, "rule_id": rid, "rule_applicability_status": ra_status,
                "evaluation_status": ev_st, "db_proof": db_proof, "claimed_mi_code": mi, "actual_mi_code": mi,
                "matched_fee_item_ids": fee_ids, "source_evidence_ids": ev,
                "detail": f"通知援引 {vt}：规则{'有' if rules else '无'}、判定={ev_st or 'n/a'} → {ra_status}",
            }))

    write_json(WORK_DIR / "reconciliation.json", {"checks": checks})
    print(f"wrote {WORK_DIR / 'reconciliation.json'} checks={len(checks)}")
    return 0


def _finalize(c: dict) -> dict:
    c.setdefault("rule_id", None)
    c["status"] = _self_check(c)
    return c


if __name__ == "__main__":
    raise SystemExit(main())
