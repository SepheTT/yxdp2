#!/usr/bin/env python3
from __future__ import annotations

import simulate_appeal
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json


def esc(value) -> str:
    return str(value or "").replace("\n", " ").strip()


def bullet_lines(items) -> list[str]:
    return [f"- {esc(item)}" for item in (items or []) if esc(item)]


def main() -> int:
    validation = load_json(WORK_DIR / "appeal_validation.json", {})
    if validation.get("valid") is not True:
        print("appeal_validation.json is not valid; refusing to assemble report")
        return 1

    data = load_json(OUTPUT_DIR / "appeal_basis.json", {})
    lines: list[str] = [
        "# 医保申诉依据报告",
        "",
        "> 结构与证据摘录校验：通过",
        "",
        "## 一、违规通知摘要",
        "",
        esc(data.get("notice_summary") or "未填写"),
        "",
        f"政策依据状态：{esc(data.get('policy_basis_status') or 'not_provided')}",
        "",
        "## 二、争议点拆解",
        "",
    ]

    for item in data.get("appeal_items") or []:
        item_id = esc(item.get("item_id") or "")
        target = esc(item.get("target_item") or "未命名争议点")
        lines.extend([
            f"### {item_id} {target}".strip(),
            "",
            f"- 违规点：{esc(item.get('violation_point'))}",
            f"- 时间范围：{esc(item.get('time_window'))}",
            f"- 认定理由：{esc(item.get('alleged_reason'))}",
            "- 需证明事实：",
            *bullet_lines(item.get("facts_to_prove")),
            "",
        ])

    lines.extend(["## 三、病历证据清单", ""])
    for item in data.get("appeal_items") or []:
        lines.extend([
            f"### {esc(item.get('item_id') or '')}",
            "",
            "| 来源 | 位置 | 类型 | 置信度 | 原文摘录 | 支持事实 |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        evidence = item.get("evidence") or []
        if evidence:
            for ev in evidence:
                lines.append(
                    "| "
                    + " | ".join(
                        esc(ev.get(key)).replace("|", " ")
                        for key in ("source_file", "location", "evidence_type", "confidence", "excerpt", "supports_fact")
                    )
                    + " |"
                )
        else:
            lines.append("| - | - | - | - | 未找到可引用证据 | - |")
        lines.append("")

    lines.extend(["## 四、申诉依据分析", ""])
    for item in data.get("appeal_items") or []:
        no_real_basis = simulate_appeal.should_generate_for(item)
        suggested_argument = (
            "真实证据不足，未生成正式申诉依据"
            if no_real_basis
            else esc(item.get("suggested_argument") or "未填写")
        )
        lines.extend([
            f"### {esc(item.get('item_id'))}：{esc(item.get('support_status'))}",
            "",
            esc(item.get("reasoning") or "未填写"),
            "",
            "建议表述：",
            "",
            suggested_argument,
            "",
        ])
        sim = simulate_appeal.simulated_argument_for_item(item)
        if sim:
            lines.extend([
                f"{esc(sim.get('label'))}：",
                "",
                esc(sim.get("text")),
                "",
            ])
            materials = [esc(m) for m in (sim.get("materials") or []) if esc(m)]
            if materials:
                lines.extend(["模拟证明材料：", "", "；".join(materials), ""])

    lines.extend(["## 五、证据不足与补充材料建议", ""])
    for item in data.get("appeal_items") or []:
        lines.extend([f"### {esc(item.get('item_id'))}", "", *bullet_lines(item.get("missing_materials"))])
        risk_notes = bullet_lines(item.get("risk_notes"))
        if risk_notes:
            lines.extend(["", "风险提示:", *risk_notes])
        lines.append("")

    lines.extend(["## 六、申诉文本草稿", ""])
    for item in data.get("appeal_items") or []:
        if simulate_appeal.should_generate_for(item):
            lines.append(f"{esc(item.get('item_id'))}：真实证据不足，未生成正式申诉文本；可参考上方模拟申诉理由")
        else:
            lines.append(f"{esc(item.get('item_id'))}：{esc(item.get('suggested_argument') or '')}")
        lines.append("")

    lines.extend(["## 七、人工复核提示", "", *bullet_lines(data.get("manual_review_required")), ""])
    lines.extend(["## 总体评估", "", esc(data.get("overall_assessment") or "未填写"), ""])

    output_path = OUTPUT_DIR / "医保申诉依据报告.md"
    output_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
