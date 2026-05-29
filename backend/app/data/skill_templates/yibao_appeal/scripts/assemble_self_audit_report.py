#!/usr/bin/env python3
from __future__ import annotations
from assemble_external_result import write_external_result
from appeal_utils import OUTPUT_DIR, WORK_DIR, load_json

REPORT = "医保自查报告.md"


def esc(v) -> str:
    return str(v or "").replace("\n", " ").strip()


def main() -> int:
    if load_json(WORK_DIR / "validation.json", {}).get("valid") is not True:
        print("validation.json not valid; refusing to assemble report")
        return 1
    data = load_json(OUTPUT_DIR / "audit_result.json", {})
    findings = data.get("findings") or []
    groups: dict[str, list] = {}
    for f in findings:
        groups.setdefault(esc(f.get("support_status")), []).append(f)

    lines = ["# 医保自查报告", "", "> 结构与证据校验：通过", "", "## 一、核验结果汇总", ""]
    for status, items in groups.items():
        lines += [f"### {status}（{len(items)} 项）", "",
                  "| 项目 | mi_code | 违规类型 | 规则ID | 实测 | 阈值 | 说明 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for f in items:
            lines.append("| " + " | ".join(esc(f.get(k)) for k in
                         ("item_name", "mi_code", "violation_type", "rule_id", "observed", "threshold", "reasoning")) + " |")
        lines.append("")
    lines += ["## 二、规则依据与患者事实证据", ""]
    for f in findings:
        lines += [f"### {esc(f.get('item_id'))} {esc(f.get('item_name'))}", "",
                  f"- 规则依据：{esc(f.get('rule_id'))} ｜ {esc(f.get('basis'))}", "",
                  "| 患者证据ID | 位置 | 原文摘录 |", "| --- | --- | --- |"]
        for ev in f.get("evidence") or []:
            lines.append(f"| {esc(ev.get('evidence_id'))} | {esc(ev.get('location'))} | {esc(ev.get('excerpt')).replace('|',' ')} |")
        lines.append("")
    lines += ["## 三、建议与人工复核", ""]
    for f in findings:
        lines.append(f"- {esc(f.get('item_name'))}：{esc(f.get('suggested_argument'))}")
    lines.append("")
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
