#!/usr/bin/env python3
from __future__ import annotations
import patient_db
import rule_db
from appeal_utils import RULE_DB_PATH, WORK_DIR, load_json, open_ro, runtime_path_to_local, write_json

SAME_INCISION_VT = "same_incision_discount"
AGE_LIMIT_TOKENS = ("年龄", "儿童", "未成年人", "age")


def _evidence_records_for(enc, mi_code):
    if not mi_code:
        return []
    return patient_db.evidence_records_for_item(enc, mi_code, [], limit=3)


def _rule_evidence_records(rules: list[dict]) -> list[dict]:
    records: list[dict] = []
    for rule in rules[:3]:
        rule_id = str(rule.get("id") or "").strip()
        content = str(rule.get("rule_content") or "").strip()
        basis = str(rule.get("basis") or "").strip()
        if not rule_id or not content:
            continue
        excerpt = content if not basis else f"{content}；依据：{basis}"
        is_drug_rule = "药品" in str(rule.get("violation_type") or "") or bool(rule.get("drug_code"))
        records.append({
            "evidence_id": f"RULE-{rule_id}",
            "evidence_type": "drug_rule" if is_drug_rule else "policy_rule",
            "excerpt": excerpt,
            "location": f"rule_db[{rule_id}]",
            "source_table": "drug_rule" if is_drug_rule else "medical_item_rule",
            "source": "reconciliation",
            "metadata": {
                "rule_id": rule_id,
                "violation_type": rule.get("violation_type"),
                "basis": basis or None,
            },
        })
    return records


def _evidence_ids(records: list[dict]) -> list[str]:
    return [str(r.get("evidence_id") or "") for r in records if str(r.get("evidence_id") or "")]


def _is_age_violation_type(value) -> bool:
    text = str(value or "").lower()
    return any(token.lower() in text for token in AGE_LIMIT_TOKENS)


def _load_eval_status() -> dict:
    """(mi_code, violation_type) -> evaluation status，来自上游 evaluate_deterministic 的 /work/evaluations.json。"""
    out: dict = {}
    for it in load_json(WORK_DIR / "evaluations.json", {}).get("items", []):
        for e in it.get("evaluations", []):
            out[(it.get("mi_code"), e.get("violation_type"))] = e.get("status")
    return out


def _qty(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_surcharge_line(row: dict) -> bool:
    return "上浮" in str(row.get("item_name") or "")


def _line_summary(lines: list[dict]) -> str:
    parts = []
    for row in lines:
        qty = row.get("quantity")
        amount = row.get("amount")
        parts.append(f"{row.get('item_name')} quantity={qty} amount={amount}")
    return "；".join(parts)


def _is_count_policy_rule(rule: dict) -> bool:
    text = " ".join(
        str(rule.get(key) or "")
        for key in ("rule_name", "violation_type", "rule_content", "basis", "violation_message", "ref_rule_id")
    )
    return any(token in text for token in ("频次", "次数", "重复", "多次", "上限", "不超过", "最多", "每日", "每天", "每次", "每疗程"))


def _count_policy_basis_status(rule_conn, mi_code: str | None, region: str, candidate_rule_ids: list[str] | None) -> str:
    ids = {str(item or "") for item in (candidate_rule_ids or []) if str(item or "")}
    if not ids or not mi_code:
        return "basis_missing"
    rules = [
        rule
        for rule in rule_db.applicable_rules(rule_conn, mi_code, region)
        if str(rule.get("id") or "") in ids
    ]
    return "basis_found" if any(_is_count_policy_rule(rule) for rule in rules) else "basis_missing"


def _fmt_amount(value) -> str:
    try:
        num = float(value or 0)
    except (TypeError, ValueError):
        return str(value)
    if abs(num - round(num)) <= 1e-6:
        return str(int(round(num)))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def _charge_summary_text(summary: dict) -> str:
    return (
        f"正向金额{_fmt_amount(summary.get('positive_amount'))}，"
        f"负向金额{_fmt_amount(summary.get('negative_amount'))}，"
        f"最终净额{_fmt_amount(summary.get('net_amount'))}"
    )


def _item_name_criteria(name: str) -> str:
    variants = patient_db.item_name_variants(name)
    return " OR ".join(f"item_name LIKE '%{variant}%'" for variant in variants) or f"item_name LIKE '%{name}%'"


def _charge_summary_check(enc, point: dict, mi_code: str | None) -> dict | None:
    if mi_code:
        target = mi_code
        match_by = "mi_code"
        label = point.get("alleged_item") or mi_code
    else:
        target = point.get("alleged_item")
        match_by = "name"
        label = target
    if not target:
        return None
    summary = patient_db.fee_amount_summary(enc, target, by=match_by)
    if not summary.get("line_count") or not summary.get("negative_count"):
        return None
    reversal = summary.get("reversal_status")
    detail = f"{label}收费汇总：{_charge_summary_text(summary)}"
    if reversal == "fully_reversed":
        detail += "，正向收费已被负向记录全额冲销；若扣款依据为最终结算支付，可主张未形成实际支付。"
    elif reversal == "partially_reversed":
        detail += "，存在负向冲销记录但未全额冲销，需按最终结算金额复核。"
    else:
        detail += "，存在负向记录，需人工复核冲销关系。"
    return _finalize({
        "point_id": point["point_id"],
        "check_id": f"{point['point_id']}-charge-summary",
        "check_type": "charge_summary",
        "discrepancy": reversal == "fully_reversed",
        "matched_fee_item_ids": summary.get("fee_item_ids") or [],
        "source_evidence_ids": [],
        "source_evidence": [],
        "charge_summary": summary,
        "db_proof": f"fee_item signed amount summary for {match_by}={target}: {_charge_summary_text(summary)}",
        "detail": detail,
    })


def _same_type_overlap_check(enc, point: dict) -> dict:
    pid = point["point_id"]
    names = [n for n in (point.get("involved_items") or []) if n]
    summary = patient_db.overlap_summary_for_items(enc, names, day=point.get("alleged_date"))
    ev = patient_db.evidence_records_for_item_names(enc, names, limit=5)
    eids = _evidence_ids(ev)
    item_bits = []
    fully_reversed = []
    for item in summary.get("items") or []:
        item_bits.append(f"{item.get('target')}({_charge_summary_text(item)})")
        if item.get("reversal_status") == "fully_reversed":
            fully_reversed.append(str(item.get("target") or ""))
    overlap_dates = summary.get("overlap_dates") or []
    if overlap_dates:
        detail = f"{'、'.join(names)}存在同日正向收费重叠，重叠日期：{', '.join(overlap_dates)}"
    else:
        detail = f"未见{'、'.join(names)}同日正向收费重叠"
    if item_bits:
        detail += f"；费用净额：{'；'.join(item_bits)}"
    if fully_reversed:
        detail += f"；其中{', '.join([n for n in fully_reversed if n])}已全额冲销，若扣款依据为最终结算支付，需按净额复核。"
    return _finalize({
        "point_id": pid,
        "check_id": f"{pid}-same-type-overlap",
        "check_type": "same_type_overlap",
        "discrepancy": bool(fully_reversed),
        "status": "valid",
        "date_range": point.get("alleged_date"),
        "involved_items": names,
        "matched_fee_item_ids": [
            fid
            for item in summary.get("items") or []
            for fid in (item.get("fee_item_ids") or [])
        ],
        "source_evidence_ids": eids,
        "source_evidence": ev,
        "charge_summary": summary,
        "db_proof": f"fee_item same-type overlap summary: {detail}",
        "detail": detail,
    })


def _same_incision_discount_check(enc, point: dict) -> dict:
    pid = point["point_id"]
    names = [n for n in (point.get("involved_items") or []) if n]
    day = point.get("alleged_date")
    if len(names) < 2:
        return {
            "point_id": pid, "check_id": f"{pid}-same-incision-discount",
            "check_type": "same_incision_discount", "discrepancy": False,
            "discount_status": "needs_review", "status": "needs_review",
            "detail": "同切口折价通知未解析出至少两个组合手术项目",
            "matched_fee_item_ids": [], "source_evidence_ids": [],
        }

    lines = patient_db.fee_lines_for_item_names(enc, names, day)
    ev = patient_db.evidence_records_for_item_names(enc, names, limit=5)
    eids = _evidence_ids(ev)
    fee_ids = [r["fee_item_id"] for r in lines]
    base_lines = [r for r in lines if not _is_surcharge_line(r)]
    quantities = [_qty(r.get("quantity")) for r in base_lines]
    quantities = [q for q in quantities if q is not None]
    discounted = any(0 < q < 1 - 1e-6 for q in quantities)
    has_full_primary = any(abs(q - 1) <= 1e-6 for q in quantities)
    summary = _line_summary(lines)

    if not lines or not base_lines:
        return {
            "point_id": pid, "check_id": f"{pid}-same-incision-discount",
            "check_type": "same_incision_discount", "discrepancy": False,
            "discount_status": "needs_review", "status": "needs_review",
            "claimed_discount_required": True, "actual_discount_applied": None,
            "date_range": day, "involved_items": names,
            "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
            "source_evidence": ev,
            "detail": "未召回足够的手术收费明细，需人工核对是否已折价",
        }

    if discounted:
        actual_summary = "已按折价收费"
        if has_full_primary:
            actual_summary += "（主手术全额、至少一个同台手术数量小于1）"
        return _finalize({
            "point_id": pid, "check_id": f"{pid}-same-incision-discount",
            "check_type": "same_incision_discount", "discrepancy": True,
            "discount_status": "already_discounted",
            "claimed_discount_required": True, "actual_discount_applied": True,
            "date_range": day, "involved_items": names,
            "actual_discount_summary": actual_summary,
            "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
            "source_evidence": ev,
            "db_proof": f"fee_item 同切口手术收费明细：{summary}",
            "detail": f"通知称同切口同台手术应折价；收费明细显示{summary}，已体现折价收费",
        })

    return _finalize({
        "point_id": pid, "check_id": f"{pid}-same-incision-discount",
        "check_type": "same_incision_discount", "discrepancy": False,
        "discount_status": "not_discounted",
        "claimed_discount_required": True, "actual_discount_applied": False,
        "date_range": day, "involved_items": names,
        "actual_discount_summary": "未见数量小于1的同台手术折价收费行",
        "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
        "source_evidence": ev,
        "db_proof": f"fee_item 同切口手术收费明细：{summary}",
        "detail": f"通知称同切口同台手术应折价；收费明细显示{summary}，未见折价收费",
    })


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
        matched = ms in {"matched", "matched_order"}
        mi = p.get("matched_mi_code") if matched else None
        ev = _evidence_records_for(enc, mi)
        if not ev and p.get("alleged_item"):
            ev = patient_db.evidence_records_for_item_names(enc, [p.get("alleged_item")], limit=3)
        if _is_age_violation_type(p.get("alleged_violation_type")):
            ev = ev + [
                row
                for row in patient_db.demographic_evidence_records(enc)
                if row.get("evidence_id") not in set(_evidence_ids(ev))
            ]
        eids = _evidence_ids(ev)

        if p.get("alleged_violation_type") == SAME_INCISION_VT:
            checks.append(_same_incision_discount_check(enc, p))
            continue

        if p.get("involved_items") and p.get("alleged_violation_type") == "一天内重复收费" and ms != "not_found":
            checks.append(_same_type_overlap_check(enc, p))
            continue

        # ambiguous（多候选项目）/ rule_match_status=multiple（多规则）→ 不作硬反驳，转人工复核
        if ms == "ambiguous" or p.get("rule_match_status") == "multiple":
            checks.append({
                "point_id": pid, "check_id": f"{pid}-review", "check_type": "existence",
                "discrepancy": False, "status": "needs_review",
                "detail": "多候选项目/多规则，需人工核对，不作硬反驳",
                "matched_fee_item_ids": [], "source_evidence_ids": [],
                "source_evidence": [],
            })
            continue

        # existence —— 项目不存在的反驳无实物证据，用 absence-proof 证明
        # db_proof / match_criteria 必须反映**实际**查询条件：有编码按 mi_code 查，仅名称按 item_name LIKE 查（不要写成 mi_code='' → 0 行）
        if ms == "not_found":
            code = p.get("alleged_code")
            name = p.get("alleged_item") or ""
            involved = [item for item in (p.get("involved_items") or []) if item]
            if involved:
                criteria = [_item_name_criteria(item) for item in involved]
                match_criteria = criteria
                proof_criteria = " AND ".join(f"({criterion}) → 0 行" for criterion in criteria)
                detail_name = "、".join(involved)
            elif code:
                match_criteria = f"mi_code='{code}'"
                proof_criteria = match_criteria
                detail_name = name
            else:
                match_criteria = _item_name_criteria(name)
                proof_criteria = match_criteria
                detail_name = name
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-existence", "check_type": "existence",
                "discrepancy": True, "claimed_mi_code": code, "actual_mi_code": None,
                "matched_fee_item_ids": [], "source_evidence_ids": [], "absence_checked": True,
                "source_evidence": [],
                "match_criteria": match_criteria,
                "db_proof": f"fee_item WHERE {proof_criteria} AND refund_flag=0 → 0 行",
                "detail": f"认定项目在病历中不存在（{detail_name}）",
            }))
            continue
        fee_ids = patient_db.fee_item_ids(enc, mi, None) if mi else []
        if ms == "matched_order" and not fee_ids:
            order_rows = patient_db.order_lines_for_item_name(enc, p.get("alleged_item") or "")
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-existence", "check_type": "existence",
                "discrepancy": False, "claimed_mi_code": p.get("alleged_code"), "actual_mi_code": mi,
                "matched_fee_item_ids": [],
                "matched_order_item_ids": [str(row.get("order_item_id") or "") for row in order_rows if row.get("order_item_id")],
                "source_evidence_ids": eids,
                "source_evidence": ev,
                "detail": f"项目存在于医嘱（{p.get('alleged_item') or ''}），但未召回对应收费明细",
            }))
        else:
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-existence", "check_type": "existence",
                "discrepancy": False, "claimed_mi_code": p.get("alleged_code"), "actual_mi_code": mi,
                "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
                "source_evidence": ev,
                "detail": f"项目存在（{p.get('alleged_item') or ''}）",
            }))
        charge_check = _charge_summary_check(enc, p, mi)
        if charge_check:
            checks.append(charge_check)
        if matched and not mi and p.get("alleged_violation_type"):
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-rule", "check_type": "rule_applicability",
                "discrepancy": False, "rule_id": None, "rule_applicability_status": "needs_review",
                "evaluation_status": None, "db_proof": "医嘱命中但缺少医保/药品编码，无法匹配本地规则库",
                "claimed_mi_code": None, "actual_mi_code": None,
                "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
                "source_evidence": ev,
                "detail": "需补充药品医保编码、说明书或医保限制规则依据后再判断",
            }))
            continue

        # code
        if p.get("alleged_code"):
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-code", "check_type": "code",
                "discrepancy": p["alleged_code"] != mi, "claimed_mi_code": p["alleged_code"],
                "actual_mi_code": mi, "matched_fee_item_ids": fee_ids, "source_evidence_ids": eids,
                "source_evidence": ev,
                "detail": f"通知编码 {p['alleged_code']} vs 病历 {mi}",
            }))
        # count
        if p.get("alleged_count") is not None:
            day = p.get("alleged_date")
            scope = "per_day" if day else "per_visit"
            actual = patient_db.count_lines(enc, mi, day)
            policy_limit = p.get("policy_limit_count")
            claimed_count = int(p["alleged_count"])
            policy_limit_int = int(policy_limit) if policy_limit is not None else None
            claimed_mismatch = claimed_count != actual
            limit_exceeded = policy_limit_int is not None and actual > policy_limit_int
            basis_status = None
            basis_text = ""
            if policy_limit_int is not None:
                basis_status = _count_policy_basis_status(rule, mi, region, p.get("candidate_rule_ids"))
                basis_text = (
                    f"；通知同时声称政策上限为{policy_limit_int}次，"
                    f"{'本地规则库已命中依据' if basis_status == 'basis_found' else '但本地规则库未命中该上限依据'}"
                )
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-count", "check_type": "count",
                "discrepancy": claimed_mismatch or limit_exceeded,
                "claimed_count": claimed_count, "actual_count": actual,
                "count_scope": scope, "date_range": day, "claimed_mi_code": mi, "actual_mi_code": mi,
                "policy_limit_count": policy_limit_int,
                "policy_basis_status": basis_status,
                "matched_fee_item_ids": patient_db.fee_item_ids(enc, mi, day), "source_evidence_ids": eids,
                "source_evidence": ev,
                "detail": f"通知称{scope} {claimed_count}次，病历 {actual}次{basis_text}",
            }))
        # rule_applicability —— 以 evaluations.json 实际判定为准（非仅看规则存在）
        vt = p.get("alleged_violation_type")
        if vt:
            rules = [r for r in rule_db.applicable_rules(rule, mi, region) if r["violation_type"] == vt]
            rid = rules[0]["id"] if rules else None
            ev_st = eval_status.get((mi, vt))
            if not rules:
                ra_status, discrepancy = "needs_review", False
            elif ev_st == "compliant":
                ra_status, discrepancy = "not_applicable", True          # 实际合规 → 认定不成立（强反驳）
            elif ev_st in ("needs_review", "needs_clinical_review") or ev_st is None:
                ra_status, discrepancy = "needs_review", False
            else:  # confirmed 等 → 认定成立
                ra_status, discrepancy = "applicable", False
            # 合规反驳的"证明"是确定性 DB 重算本身（evaluate(mi,vt) → status），非患者原文证据
            rule_ev = _rule_evidence_records(rules)
            merged_ev = ev + [
                row
                for row in rule_ev
                if row.get("evidence_id") not in set(_evidence_ids(ev))
            ]
            merged_eids = _evidence_ids(merged_ev)
            db_proof = f"evaluate({mi},{vt}) → {ev_st}" if ev_st else f"applicable_rules({mi},{vt}) → {len(rules)} 条规则"
            if not rules:
                detail = f"通知援引 {vt}，但本地规则库未命中该药品/项目的限制依据；需补充医保政策或药品说明书"
                policy_basis_status = "basis_missing"
            else:
                detail = f"通知援引 {vt}：规则{'有' if rules else '无'}、判定={ev_st or 'n/a'} → {ra_status}"
                policy_basis_status = "basis_found"
            checks.append(_finalize({
                "point_id": pid, "check_id": f"{pid}-rule", "check_type": "rule_applicability",
                "discrepancy": discrepancy, "rule_id": rid, "rule_applicability_status": ra_status,
                "evaluation_status": ev_st, "db_proof": db_proof, "claimed_mi_code": mi, "actual_mi_code": mi,
                "policy_basis_status": policy_basis_status,
                "matched_fee_item_ids": fee_ids, "source_evidence_ids": merged_eids,
                "source_evidence": merged_ev,
                "detail": detail,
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
