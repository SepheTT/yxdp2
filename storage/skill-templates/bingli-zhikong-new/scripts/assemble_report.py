#!/usr/bin/env python3
"""
质控报告拼装脚本

流程：
1. 读取 /work/scan_summary.json → 未识别文书、section 索引
2. 读取 /work/section_*.json → checklist 模板（field/group/rule_ref 等元数据）
3. 读取 /work/result_*.json → LLM 精简结果（id + result + evidence + detail）
4. 合并模板 + 结果 → 完整数据
5. 完整性验证 → 检查 LLM 遗漏
6. 拼装 Markdown 报告 → /output/report.md

用法：python assemble_report.py [--patient-name NAME]
"""

import json
import os
import sys
import glob
from datetime import datetime

SEVERITY_ORDER = {"严重缺陷": 0, "一般缺陷": 1, "提示": 2}


def load_scan_summary() -> dict:
    path = "/work/scan_summary.json"
    if not os.path.exists(path):
        print(f"ERROR: {path} not found", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_section_templates() -> dict:
    """读取模板。返回 {key: template}。

    支持两种来源：
    - section_*.json（旧格式，key=index）
    - batch_*.json（新格式，key=checklist_category）
    """
    templates = {}

    # 从 section_*.json 读取（旧格式兼容）
    for fpath in sorted(glob.glob("/work/section_*.json")):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            idx = data.get("index")
            checklist = data.get("checklist")
            if idx is None or not checklist:
                continue
            items_map = {}
            for item in checklist.get("items", []):
                items_map[item["id"]] = item
            templates[idx] = {
                "section_type": data.get("section_type", ""),
                "instance_name": checklist.get("section_instance", data.get("instance_name", "")),
                "items_map": items_map,
                "items_order": [item["id"] for item in checklist.get("items", [])],
            }
        except Exception as e:
            print(f"WARNING: failed to load {fpath}: {e}", file=sys.stderr)

    # 从 batch_*.json 读取（新格式，key=checklist_category）
    for fpath in sorted(glob.glob("/work/batch_*.json")):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            cat = data.get("checklist_category", "")
            checklist = data.get("checklist")
            if not cat or not checklist:
                continue
            items_map = {}
            for item in checklist.get("items", []):
                items_map[item["id"]] = item
            templates[cat] = {
                "section_type": cat,
                "instance_name": cat,
                "items_map": items_map,
                "items_order": [item["id"] for item in checklist.get("items", [])],
            }
        except Exception as e:
            print(f"WARNING: failed to load batch {fpath}: {e}", file=sys.stderr)

    return templates


def load_llm_results() -> list[dict]:
    """读取 result_*.json，展开批量格式为独立 section 结果。

    兼容两种格式：
    - 批量格式（新）：{"checklist_category": "...", "section_results": [...]}
      → 展开为多个独立结果，每个带 section_type/section_instance
    - 单 section 格式（旧）：{"section_type": "...", "pass_ids": [...], ...}
      → 直接使用
    """
    results = []

    # 加载 batch 文件中的 checklist 模板（用于补充 section_type）
    batch_category_map = {}  # batch filename → checklist_category
    for bpath in glob.glob("/work/batch_*.json"):
        try:
            with open(bpath, "r", encoding="utf-8") as f:
                bd = json.load(f)
                cat = bd.get("checklist_category", "")
                fname = os.path.basename(bpath).replace("batch_", "").replace(".json", "")
                batch_category_map[fname] = cat
        except Exception:
            pass

    for fpath in sorted(glob.glob("/work/result_*.json")):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)

            if "section_results" in data:
                # 批量格式：展开为独立结果
                cat = data.get("checklist_category", "")
                for sr in data["section_results"]:
                    sr["section_type"] = cat
                    sr["section_instance"] = sr.get("instance_name", cat)
                    sr["_source_file"] = os.path.basename(fpath)
                    sr["_batch_category"] = cat
                    results.append(sr)
            else:
                # 单 section 格式
                data["_source_file"] = os.path.basename(fpath)
                results.append(data)
        except Exception as e:
            print(f"WARNING: failed to load {fpath}: {e}", file=sys.stderr)
    return results


def merge_results(templates: dict, llm_results: list[dict]) -> list[dict]:
    """
    合并 checklist 模板 + LLM 结果。

    兼容三种 LLM 输出格式：
    - 极简格式（新）：{"total": N, "pass_ids": [...], "na_ids": [...], "fails": [...]}
    - 精简格式：{"results": [{"id": "CF-01", "result": "pass", ...}]}
    - 完整格式：{"items": [{"id": "CF-01", "result": "pass", "field": "...", ...}]}
    """
    merged = []

    for r in llm_results:
        section_type = r.get("section_type", "")
        section_instance = r.get("section_instance", section_type)

        # 查找模板：优先用 batch_category，其次用 section index
        tmpl = {}
        batch_cat = r.get("_batch_category")
        if batch_cat and batch_cat in templates:
            tmpl = templates[batch_cat]
        else:
            section_idx = None
            fname = r.get("_source_file", "").replace("result_", "").replace(".json", "")
            parts = fname.split("_")
            if parts and parts[0].isdigit():
                section_idx = int(parts[0])
            if section_idx is not None:
                tmpl = templates.get(section_idx, {})

        items_map = tmpl.get("items_map", {})

        # 判断格式
        is_ultra_compact = "fails" in r and "pass_ids" in r
        merged_items = []

        if is_ultra_compact:
            # 极简格式：pass_ids + na_ids + fails
            pass_ids = set(r.get("pass_ids", []))
            na_ids = set(r.get("na_ids", []))
            fail_map = {f["id"]: f for f in r.get("fails", []) if f.get("id")}

            if items_map:
                for item_id in tmpl.get("items_order", []):
                    base = dict(items_map.get(item_id, {"id": item_id}))
                    if item_id in fail_map:
                        base["result"] = "fail"
                        base["evidence"] = fail_map[item_id].get("evidence", "")
                        base["detail"] = fail_map[item_id].get("detail", "")
                    elif item_id in pass_ids:
                        base["result"] = "pass"
                        base["evidence"] = ""
                        base["detail"] = ""
                    elif item_id in na_ids:
                        base["result"] = "na"
                        base["evidence"] = ""
                        base["detail"] = ""
                    else:
                        base["result"] = None  # 未覆盖的 item
                        base["evidence"] = ""
                        base["detail"] = ""
                    merged_items.append(base)
            else:
                # 无模板：用 fail 列表
                for f in r.get("fails", []):
                    merged_items.append({
                        "id": f.get("id", ""),
                        "result": "fail",
                        "evidence": f.get("evidence", ""),
                        "detail": f.get("detail", ""),
                        "field": f.get("id", ""),
                        "group": "",
                        "rule_ref": "",
                    })
        else:
            # 精简/完整格式
            llm_items = r.get("results", r.get("items", []))
            llm_map = {item.get("id", ""): item for item in llm_items if item.get("id")}

            if items_map:
                for item_id in tmpl.get("items_order", []):
                    base = dict(items_map.get(item_id, {"id": item_id}))
                    if item_id in llm_map:
                        base["result"] = llm_map[item_id].get("result")
                        base["evidence"] = llm_map[item_id].get("evidence", "")
                        base["detail"] = llm_map[item_id].get("detail", "")
                    else:
                        base["result"] = None
                        base["evidence"] = ""
                        base["detail"] = ""
                    merged_items.append(base)
            else:
                merged_items = [dict(item) for item in llm_items]

        merged.append({
            "section_type": section_type,
            "section_instance": section_instance or tmpl.get("instance_name", section_type),
            "items": merged_items,
        })

    return merged


def validate_completeness(merged: list[dict], templates: dict, llm_results: list[dict] = None) -> list[dict]:
    warnings = []

    # 检查 merged 中 result=None 的 item
    for r in merged:
        section = r.get("section_instance", r.get("section_type", "未知"))
        for item in r.get("items", []):
            if item.get("result") is None:
                warnings.append({
                    "section": section,
                    "item_id": item.get("id", "?"),
                    "field": item.get("field", "?"),
                    "warning": "LLM 未填写此项",
                })

    # 对极简格式做 total 校验
    if llm_results:
        for r in llm_results:
            if "total" in r and "pass_ids" in r and "fails" in r:
                declared_total = r.get("total", 0)
                actual_count = (
                    len(r.get("pass_ids", []))
                    + len(r.get("na_ids", []))
                    + len(r.get("fails", []))
                )
                if actual_count != declared_total:
                    section = r.get("section_instance", r.get("section_type", "未知"))
                    warnings.append({
                        "section": section,
                        "item_id": "—",
                        "field": "—",
                        "warning": f"total={declared_total} 但实际 pass+na+fail={actual_count}，可能有遗漏",
                    })

    return warnings


def classify_severity(item: dict) -> str:
    field = str(item.get("field", ""))
    detail = str(item.get("detail", ""))
    if "签名" in field and any(k in detail for k in ["缺失", "为空", "空白", "空", "缺", "未签"]):
        return "严重缺陷"
    if any(k in field for k in ["主要诊断", "入院时间", "出院时间", "患者姓名"]):
        return "严重缺陷"
    if "不一致" in detail:
        return "严重缺陷"
    return "一般缺陷"


def esc(s):
    """Escape for markdown table"""
    return (str(s) if s else "—").replace("|", "\\|").replace("\n", " ")


def build_report(summary: dict, merged: list[dict], warnings: list[dict], patient_name: str = "") -> str:
    lines = []
    lines.append("# 住院病历质控审核报告\n")
    if patient_name:
        lines.append(f"**患者**: {patient_name}")
    lines.append(f"**源文件**: {summary.get('source_file', '未知')}")
    lines.append(f"**审核时间**: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"**文书总数**: 识别到 {summary.get('sections_found', 0)} 份文书\n")

    # 统计
    total = 0; pass_n = 0; na_n = 0; fail_items = []
    for r in merged:
        for item in r.get("items", []):
            total += 1
            res = item.get("result", "")
            if res == "fail":
                c = dict(item)
                c["_section"] = r.get("section_instance", r.get("section_type", ""))
                c["_severity"] = classify_severity(item)
                fail_items.append(c)
            elif res == "pass": pass_n += 1
            elif res == "na": na_n += 1

    missing = summary.get("not_identified_in_file", []) or summary.get("missing_required", [])
    severe = len([f for f in fail_items if f["_severity"] == "严重缺陷"]) + len(missing)
    general = len([f for f in fail_items if f["_severity"] == "一般缺陷"])

    lines.append("## 一、审核概览\n")
    lines.append("| 指标 | 数值 |")
    lines.append("|------|------|")
    lines.append(f"| 检查项目总数 | {total} |")
    lines.append(f"| 合格项 | {pass_n} |")
    lines.append(f"| 不合格项 | {len(fail_items)} |")
    lines.append(f"| 不适用 | {na_n} |")
    lines.append(f"| 未识别到的必需文书 | {len(missing)} 项 |")
    lines.append(f"| **问题总数** | **{len(fail_items) + len(missing)}** (严重 {severe} / 一般 {general}) |\n")

    if missing:
        lines.append("## 二、当前文件中未识别到的必需文书\n")
        lines.append("| 序号 | 文书类型 | 说明 |")
        lines.append("|------|---------|------|")
        for i, m in enumerate(missing, 1):
            note = m.get("note") or m.get("detail", "")
            lines.append(f"| {i} | {m['section_type']} | 当前上传文件中未识别到「{m['section_type']}」。如本文件为完整归档病历，则构成文书缺失缺陷 |")
        lines.append("")

    if fail_items:
        lines.append("## 三、质控问题明细\n")
        groups = {}
        for item in fail_items:
            sec = item["_section"]
            groups.setdefault(sec, []).append(item)

        n = 1
        for sec_name, items in groups.items():
            lines.append(f"### {sec_name}\n")
            lines.append("| 序号 | 检查项 | 字段 | 严重程度 | 问题描述 | 原文证据 | 规则依据 |")
            lines.append("|------|--------|------|---------|---------|---------|---------|")
            items.sort(key=lambda x: SEVERITY_ORDER.get(x["_severity"], 9))
            for item in items:
                lines.append(
                    f"| {n} | {item.get('id','')} | {esc(item.get('field'))} "
                    f"| {item['_severity']} | {esc(item.get('detail'))} "
                    f"| {esc(item.get('evidence'))} | {item.get('rule_ref','')} |"
                )
                n += 1
            lines.append("")

    if warnings:
        lines.append("## 四、审核完整性警告\n")
        lines.append("> 以下检查项未返回结果，可能存在遗漏：\n")
        for w in warnings:
            lines.append(f"- [{w['item_id']}] {w['section']} / {w['field']}")
        lines.append("")

    lines.append("## 五、已识别文书清单\n")
    lines.append("| 序号 | 文书类型 | 具体名称 | 字符数 | 已检查 |")
    lines.append("|------|---------|---------|--------|--------|")
    for i, sec in enumerate(summary.get("sections", []), 1):
        cl = "✅" if sec.get("has_checklist") else "—"
        lines.append(f"| {i} | {sec.get('section_type','')} | {sec.get('instance_name','')} | {sec.get('char_count','')} | {cl} |")
    lines.append("")
    lines.append("---\n")
    lines.append("**审核说明**：本报告由 AI 质控系统自动生成。结构识别由确定性脚本完成，字段检查由 AI 分析完成。建议结合临床实际复核。\n")
    return "\n".join(lines)


def main():
    patient_name = ""
    if "--patient-name" in sys.argv:
        idx = sys.argv.index("--patient-name")
        if idx + 1 < len(sys.argv):
            patient_name = sys.argv[idx + 1]

    summary = load_scan_summary()
    not_id = summary.get("not_identified_in_file", []) or summary.get("missing_required", [])
    print(f"[assemble] {summary['sections_found']} sections, {len(not_id)} not identified", file=sys.stderr)

    templates = load_section_templates()
    print(f"[assemble] {len(templates)} checklist templates loaded", file=sys.stderr)

    llm_results = load_llm_results()
    print(f"[assemble] {len(llm_results)} result files loaded", file=sys.stderr)

    merged = merge_results(templates, llm_results)
    total = sum(len(r.get("items", [])) for r in merged)
    print(f"[assemble] {total} items after merge", file=sys.stderr)

    warnings = validate_completeness(merged, templates, llm_results)
    if warnings:
        print(f"[assemble] WARNING: {len(warnings)} items incomplete", file=sys.stderr)

    report = build_report(summary, merged, warnings, patient_name)

    os.makedirs("/output", exist_ok=True)
    with open("/output/report.md", "w", encoding="utf-8") as f:
        f.write(report)
    print("[assemble] report written to /output/report.md", file=sys.stderr)

    print(json.dumps({
        "total": total,
        "fail": sum(1 for r in merged for i in r["items"] if i.get("result") == "fail"),
        "pass": sum(1 for r in merged for i in r["items"] if i.get("result") == "pass"),
        "na": sum(1 for r in merged for i in r["items"] if i.get("result") == "na"),
        "null": sum(1 for r in merged for i in r["items"] if i.get("result") is None),
        "not_identified": len(summary.get("not_identified_in_file", []) or summary.get("missing_required", [])),
        "warnings": len(warnings),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
