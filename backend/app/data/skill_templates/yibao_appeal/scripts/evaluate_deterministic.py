#!/usr/bin/env python3
from __future__ import annotations
from collections import defaultdict

import patient_db
from appeal_utils import WORK_DIR, load_json, open_ro, parse_price_limit, runtime_path_to_local, write_json
# 限价从 match_rules 已带的 rule_content 解析，无需再开规则库连接

# 超标准收费 不在确定性内：rule_content 多为"每日最高收费不超过N元"等日累计/科室/加收语义（design §10.3）
PRICE_TYPES = {"医疗服务项目限定单价收费"}
GENDER_TYPES = {"医疗服务项目限性别使用"}
# 限儿童/限年龄 阈值不统一（"7周岁以下"等），Phase 1 仅降级 needs_review，不实判（design §10.4）
AGE_TYPES = {"医疗服务项目限儿童使用", "医疗服务项目限儿童专用", "医疗服务项目限年龄"}
DRUG_AGE_TYPES = {"药品儿童禁用", "药品年龄禁忌"}
REPEAT_FREQ_TYPES = {"一天内重复收费", "医疗服务项目限定频次-单日"}


def _eval_price_group(enc, rules, mi_code):
    """仅采纳显式"限价N元"的规则；无显式限价或多阈值歧义 → needs_review（design §10.1/§10.5）。"""
    limits = {parse_price_limit(r.get("rule_content")) for r in rules}
    if None in limits or len(limits) != 1:
        return rules[0]["id"], "needs_review", None, None, "限价非显式或多价格变体歧义，需人工核对具体收费项"
    limit = limits.pop()
    over = patient_db.over_limit_lines(enc, mi_code, limit)
    if over:
        return rules[0]["id"], "confirmed", over[0]["unit_price"], limit, f"单价 {over[0]['unit_price']} > 限价 {limit}"
    return rules[0]["id"], "compliant", limit, limit, f"未超限价 {limit}"


def _eval_gender(rule, gender):
    ref = (rule.get("ref_rule_id") or "").upper()
    content = rule.get("rule_content") or ""
    female_only = ref.endswith("GENDER-F") or "限女" in content
    male_only = ref.endswith("GENDER-M") or "限男" in content
    if female_only:
        return ("confirmed" if gender == "男" else "compliant"), gender, "限女性", "限女性使用"
    if male_only:
        return ("confirmed" if gender == "女" else "compliant"), gender, "限男性", "限男性使用"
    return "needs_review", gender, None, "性别限定方向未知"


def _eval_repeat(enc, mi_code, surcharge_types):
    if 2 in (surcharge_types or []):
        return "needs_review", None, None, "项目含加收变体(surcharge_type=2)，加收项不计入重复/频次且无法从费用行区分基础/加收，需人工核对"
    counts = patient_db.daily_count(enc, mi_code)
    over = {d: c for d, c in counts.items() if c > 1}
    if over:
        d, c = max(over.items(), key=lambda kv: kv[1])
        return "confirmed", c, 1, f"{d} 当日收费 {c} 行"
    return "compliant", max(counts.values() or [0]), 1, "无单日重复"


def _eval_drug_age(rule, age):
    content = str(rule.get("rule_content") or "")
    if age is None:
        return "needs_review", None, None, "缺少患者年龄，无法核对药品年龄禁忌"
    age_value = int(age)
    child_forbidden = (
        "儿童禁用" in content
        or "儿童禁忌" in content
        or "未成年人禁用" in content
        or "18岁以下禁用" in content
        or "18周岁以下禁用" in content
        or "未满18" in content
    )
    if child_forbidden:
        status = "confirmed" if age_value < 18 else "compliant"
        return status, age_value, "18岁以下/儿童禁用", f"患者年龄{age_value}岁；规则载明儿童/18岁以下禁用"
    return "needs_review", age_value, None, "药品年龄禁忌规则未解析出明确年龄阈值"


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    matches = load_json(WORK_DIR / "rule_matches.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "evaluations.json", {"items": [], "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    gender = (ctx.get("demographics") or {}).get("gender")
    age = (ctx.get("demographics") or {}).get("age")

    out_items = []
    for it in matches.get("items", []):
        mi_code = it["mi_code"]
        groups: dict[str, list] = defaultdict(list)
        for rule in it["rules"]:
            groups[rule["violation_type"]].append(rule)
        evals = []
        for vt, rules in groups.items():  # 按违规类型分组，避免同项目同类型多规则产生矛盾结论
            rep = rules[0]
            if vt in PRICE_TYPES:
                rule_id, status, obs, thr, detail = _eval_price_group(enc, rules, mi_code)
                layer = "deterministic"
            elif vt in GENDER_TYPES:
                status, obs, thr, detail = _eval_gender(rep, gender); rule_id = rep["id"]; layer = "deterministic"
            elif vt in AGE_TYPES:
                status, obs, thr, detail = "needs_review", age, None, "年龄阈值（如7周岁以下）需按规则解析，Phase 1 暂不实判"
                rule_id = rep["id"]; layer = "deferred"
            elif vt in DRUG_AGE_TYPES:
                status, obs, thr, detail = _eval_drug_age(rep, age)
                rule_id = rep["id"]; layer = "deterministic" if status in {"confirmed", "compliant"} else "deferred"
            elif vt in REPEAT_FREQ_TYPES:
                status, obs, thr, detail = _eval_repeat(enc, mi_code, it.get("surcharge_types", [])); rule_id = rep["id"]; layer = "deterministic"
            else:
                status, obs, thr, detail = "needs_clinical_review", None, None, "需临床判断"; rule_id = rep["id"]; layer = "clinical"
            evals.append({"rule_id": rule_id, "violation_type": vt, "layer": layer, "status": status,
                          "observed": obs, "threshold": thr, "detail": detail,
                          "basis": rep.get("basis"), "rule_content": rep.get("rule_content")})
        out_items.append({"mi_code": mi_code, "item_name": it["item_name"], "evaluations": evals})

    write_json(WORK_DIR / "evaluations.json", {"items": out_items})
    print(f"wrote {WORK_DIR / 'evaluations.json'} items={len(out_items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
