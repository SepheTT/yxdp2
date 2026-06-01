#!/usr/bin/env python3
from __future__ import annotations
from assemble_external_result import (
    _alleged_item_text,
    _best_check,
    _checks_by_point,
    _dedupe_records,
    _derive_next_action,
    _derive_required_materials,
    _policy_limit_text,
    _raw_argument_text,
    _reasoning_text,
    _reconciliation_evidence,
    _support_status,
    write_external_result,
)
import simulate_appeal
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json

REPORT = "医保综合审核报告.md"


def esc(v) -> str:
    return str(v or "").replace("\n", " ").strip()


def _policy_basis_text(value) -> str:
    if not value:
        return ""
    if isinstance(value, dict):
        rule_id = esc(value.get("rule_id"))
        basis = esc(value.get("basis"))
        if rule_id or basis:
            return f"{rule_id} ｜ {basis}".strip(" ｜")
        return "；".join(esc(v) for v in value.values() if esc(v))
    if isinstance(value, list):
        parts = [_policy_basis_text(item) for item in value]
        return "；".join(part for part in parts if part)
    return esc(value)


def _same_discount_check(recon: dict, point_id: str | None) -> dict | None:
    for auth in recon.values():
        if (
            auth.get("point_id") == point_id
            and auth.get("check_type") == "same_incision_discount"
            and auth.get("discount_status") == "already_discounted"
            and auth.get("discrepancy")
            and auth.get("status") != "invalid"
        ):
            return auth
    return None


def _same_discount_argument(auth: dict) -> str:
    detail = esc(auth.get("detail"))
    items = "、".join(esc(i) for i in (auth.get("involved_items") or []) if esc(i))
    if detail:
        return f"经核对收费明细，{detail}。医保初审认定未体现折价收费与实际收费记录不符，申请予以复核。"
    return f"经核对收费明细，{items}同切口同台手术已按折价口径计费，医保初审认定不成立，申请予以复核。"


def main() -> int:
    if load_json(WORK_DIR / "validation.json", {}).get("valid") is not True:
        print("validation.json not valid; refusing to assemble report")
        return 1
    data = load_json(OUTPUT_DIR / "audit_result.json", {})
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    notice_points = {p.get("point_id"): p
                     for p in load_json(WORK_DIR / "notice_points.json", {}).get("points", [])}
    recon_checks = load_json(WORK_DIR / "reconciliation.json", {}).get("checks", [])
    recon = {(c.get("point_id"), c.get("check_id")): c for c in recon_checks}
    recon_by_point = _checks_by_point(recon_checks)

    # mode/source_kind 以 ctx 为权威（data.mode 由模型控制，不可信）
    is_text = ctx.get("source_kind") == "text"
    mode = esc(ctx.get("mode"))
    source_kind = esc(ctx.get("source_kind"))
    lines = ["# 医保综合审核报告", "", "> 结构与证据校验：通过", "",
             "## 一、就诊与数据源概要", "",
             f"- 运行模式（mode）：{mode} ｜ 数据源类型（source_kind）：{source_kind}", ""]
    if is_text:
        lines.insert(3, "> ⚠️ 基于文本源（已解析病历文本），**未做编码级核验**：无结构化自查与对账，申诉证据来自关键词检索。")
    else:
        # 自查仅在结构化源渲染；文本源无结构化自查，防御性跳过模型可能塞入的 findings
        lines += ["## 二、自查结果", "",
                  "| 项目 | 违规类型 | 结论 | 说明 |", "| --- | --- | --- | --- |"]
        for f in data.get("findings") or []:
            lines.append("| " + " | ".join(esc(f.get(k)) for k in ("item_name", "violation_type", "support_status", "reasoning")) + " |")

    lines += ["", "## 三、违规通知逐条申诉", ""]
    for a in data.get("appeal_items") or []:
        point_checks = recon_by_point.get(a.get("point_id"), [])
        best_check = _best_check(point_checks)
        evidence = _dedupe_records(
            [ev for ev in (a.get("evidence") if isinstance(a.get("evidence"), list) else []) if isinstance(ev, dict)]
            + _reconciliation_evidence(point_checks)
        )
        enriched = dict(a)
        enriched["evidence"] = evidence
        no_real_basis = simulate_appeal.should_generate_for(enriched)
        same_discount = _same_discount_check(recon, a.get("point_id"))
        display_support = "strong_support" if same_discount else esc(_support_status(a))
        display_reasoning = esc(same_discount.get("detail")) if same_discount else esc(_reasoning_text(a, best_check))
        policy_limit = _policy_limit_text(a)
        next_action = _derive_next_action(_support_status(a))
        materials = _derive_required_materials(
            support_status=_support_status(a),
            policy_limit=policy_limit,
            evidence=evidence,
            check=best_check,
        )
        suggested_argument = (
            _same_discount_argument(same_discount)
            if same_discount else
            "真实证据不足，未生成正式申诉依据"
            if no_real_basis
            else esc(_raw_argument_text(a))
            or next_action
            or "需人工复核后形成正式申诉表述"
        )
        lines += [f"### {esc(a.get('point_id'))} {esc(_alleged_item_text(a, notice_points.get(a.get('point_id'))))}", "",
                  f"- 结论：{display_support}",
                  f"- 论证：{display_reasoning}",
                  f"- 建议申诉表述：{suggested_argument}",
                  "- 患者证据："]
        for ev in evidence:
            lines.append(f"  - [{esc(ev.get('evidence_id'))}] {esc(ev.get('excerpt'))}")
        if not evidence:
            lines.append("  - 未找到可直接引用证据")
        if policy_limit:
            lines.append(f"- 限制条件：{esc(policy_limit)}")
        if next_action:
            lines.append(f"- 下一步动作：{esc(next_action)}")
        if materials:
            lines.append(f"- 待补/核验材料：{'；'.join(esc(m) for m in materials)}")
        policy_basis = _policy_basis_text(a.get("policy_basis"))
        if policy_basis:
            lines.append(f"- 政策依据：{policy_basis}")
        sim = None if same_discount else simulate_appeal.simulated_argument_for_item(
            a, notice_points.get(a.get("point_id"))
        )
        if sim:
            lines += [
                f"- {esc(sim.get('label'))}：",
                f"  {esc(sim.get('text'))}",
            ]
            materials = [esc(m) for m in (sim.get("materials") or []) if esc(m)]
            if materials:
                lines.append(f"- 模拟证明材料：{'；'.join(materials)}")
        lines.append("")

    if not is_text:
        # 对账以权威 /work/reconciliation.json 为准：渲染所有 status!=invalid 且 discrepancy=True 的硬反驳，
        # 不依赖模型是否引用（防模型漏引用导致权威反驳被丢）。模型 reasoning 按 (point_id, check_id) 合并。
        model_reasoning = {(r.get("point_id"), r.get("check_id")): r.get("reasoning")
                           for r in data.get("reconciliation") or []}
        lines += ["## 四、对账差异（通知 vs 病历事实）", "",
                  "| 通知点 | 类型 | 通知主张 | 病历事实 | 证据/证明 | 说明 |", "| --- | --- | --- | --- | --- | --- |"]
        for auth in recon.values():
            if auth.get("status") == "invalid" or not auth.get("discrepancy"):
                continue
            if auth.get("check_type") == "same_incision_discount":
                claimed = "同切口同台手术应折价"
                actual = auth.get("actual_discount_summary") or "已按折价收费"
            else:
                claimed = auth.get("claimed_count", auth.get("claimed_mi_code", ""))
                actual = auth.get("actual_count", auth.get("actual_mi_code", ""))
            # 证据/证明：实物证据 ID（前 2）/ DB 重算证明 / 缺失证明，三者取其一展示
            eids = auth.get("source_evidence_ids") or []
            if eids:
                proof = "、".join(eids[:2])
            elif auth.get("db_proof"):
                proof = esc(auth.get("db_proof"))
            elif auth.get("absence_checked"):
                proof = "缺项证明：DB 0 行"
            else:
                proof = ""
            if auth.get("check_type") == "same_incision_discount":
                reasoning = auth.get("detail") or auth.get("actual_discount_summary") or ""
            else:
                reasoning = model_reasoning.get((auth.get("point_id"), auth.get("check_id")), "") or auth.get("detail", "")
            lines.append(f"| {esc(auth.get('point_id'))} | {esc(auth.get('check_type'))} | {esc(claimed)} | {esc(actual)} | {proof} | {esc(reasoning)} |")

    lines += ["", "## 五、人工复核提示", "", "政策口径、编码归属、地方医保与最终申诉策略请人工复核。", ""]
    report_text = "\n".join(lines)
    report_path = OUTPUT_DIR / REPORT
    report_path.write_text(report_text, encoding="utf-8")
    try:
        write_external_result(report_text)
    except Exception as exc:
        print(f"failed to write external result artifact: {exc}")
        report_path.unlink(missing_ok=True)
        (OUTPUT_DIR / "yibao_appeal_result.json").unlink(missing_ok=True)
        return 1
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
