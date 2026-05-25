#!/usr/bin/env python3
from __future__ import annotations
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json

REPORT = "医保综合审核报告.md"


def esc(v) -> str:
    return str(v or "").replace("\n", " ").strip()


def main() -> int:
    if load_json(WORK_DIR / "validation.json", {}).get("valid") is not True:
        print("validation.json not valid; refusing to assemble report")
        return 1
    data = load_json(OUTPUT_DIR / "audit_result.json", {})
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    recon = {(c.get("point_id"), c.get("check_id")): c
             for c in load_json(WORK_DIR / "reconciliation.json", {}).get("checks", [])}

    mode = esc(data.get("mode") or ctx.get("mode"))
    source_kind = esc(ctx.get("source_kind"))
    lines = ["# 医保综合审核报告", "", "> 结构与证据校验：通过", "",
             "## 一、就诊与数据源概要", "",
             f"- 运行模式（mode）：{mode} ｜ 数据源类型（source_kind）：{source_kind}", "",
             "## 二、自查结果", "",
             "| 项目 | 违规类型 | 结论 | 说明 |", "| --- | --- | --- | --- |"]
    if ctx.get("source_kind") == "text":
        lines.insert(3, "> ⚠️ 基于文本源（已解析病历文本），**未做编码级核验**：无结构化自查与对账，申诉证据来自关键词检索。")
    for f in data.get("findings") or []:
        lines.append("| " + " | ".join(esc(f.get(k)) for k in ("item_name", "violation_type", "support_status", "reasoning")) + " |")

    lines += ["", "## 三、违规通知逐条申诉", ""]
    for a in data.get("appeal_items") or []:
        lines += [f"### {esc(a.get('point_id'))} {esc(a.get('alleged_item'))}", "",
                  f"- 结论：{esc(a.get('support_status'))}",
                  f"- 论证：{esc(a.get('reasoning'))}",
                  f"- 建议申诉表述：{esc(a.get('suggested_argument'))}",
                  "- 患者证据："]
        for ev in a.get("evidence") or []:
            lines.append(f"  - [{esc(ev.get('evidence_id'))}] {esc(ev.get('excerpt'))}")
        pb = a.get("policy_basis") or {}
        if pb:
            lines.append(f"- 政策依据：{esc(pb.get('rule_id'))} ｜ {esc(pb.get('basis'))}")
        lines.append("")

    lines += ["## 四、对账差异（通知 vs 病历事实）", "",
              "| 通知点 | 类型 | 通知主张 | 病历事实 | 证据/证明 | 说明 |", "| --- | --- | --- | --- | --- | --- |"]
    for r in data.get("reconciliation") or []:
        auth = recon.get((r.get("point_id"), r.get("check_id")), {})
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
        lines.append(f"| {esc(r.get('point_id'))} | {esc(auth.get('check_type'))} | {esc(claimed)} | {esc(actual)} | {proof} | {esc(r.get('reasoning'))} |")

    lines += ["", "## 五、人工复核提示", "", "政策口径、编码归属、地方医保与最终申诉策略请人工复核。", ""]
    (OUTPUT_DIR / REPORT).write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUTPUT_DIR / REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
