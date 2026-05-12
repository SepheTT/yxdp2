from __future__ import annotations

from typing import Any

from app.skills_runtime.prescription_review_engine.dimensions import (
    PPI_RULE_GROUP_LABELS_ZH,
    PPI_RULE_GROUPS,
)

_PDF_WATERMARK = "Pilot 阶段，未完成临床签核"
_RULE_GROUP_LABELS = tuple(
    (group, PPI_RULE_GROUP_LABELS_ZH[group])
    for group in PPI_RULE_GROUPS
)
_SEED_PPI_REFERENCE_DOC_ID = "seed-ppi-prescription-review-reference-kb"


def table_batch_report_from_detail(detail: dict[str, Any]) -> dict[str, Any] | None:
    top_level_report = detail.get("table_batch_report")
    if isinstance(top_level_report, dict) and top_level_report.get("schema_version") == "v2":
        return _refresh_table_batch_report(top_level_report)

    analysis_result = detail.get("analysis_result") if isinstance(detail.get("analysis_result"), dict) else {}
    report = analysis_result.get("table_batch_report") if isinstance(analysis_result, dict) else None
    if not isinstance(report, dict):
        nested = analysis_result.get("report") if isinstance(analysis_result, dict) else {}
        report = nested.get("table_batch_report") if isinstance(nested, dict) else None
    if isinstance(report, dict) and report.get("schema_version") == "v2":
        return _refresh_table_batch_report(report)
    return None


def _refresh_table_batch_report(report: dict[str, Any]) -> dict[str, Any]:
    from app.graph.nodes.generate_table_batch_report import refresh_table_batch_human_facing_views

    return refresh_table_batch_human_facing_views(report)


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _compact(value: Any, default: str = "-") -> str:
    text = str(value or "").strip()
    return text if text else default


def _md_cell(value: Any) -> str:
    return _compact(value).replace("|", "\\|").replace("\n", " ")


def _is_seed_ppi_ref(ref: dict[str, Any]) -> bool:
    return any(
        _SEED_PPI_REFERENCE_DOC_ID in str(ref.get(key) or "")
        for key in ("source_id", "source_chunk_id", "paragraph_id", "evidence_id")
    )


def _markdown_table(headers: list[str], keys: list[str], rows: list[dict[str, Any]], *, limit: int = 200) -> list[str]:
    if not rows:
        return ["_无记录_", ""]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows[:limit]:
        lines.append("| " + " | ".join(_md_cell(row.get(key)) for key in keys) + " |")
    if len(rows) > limit:
        lines.append("| " + " | ".join("..." for _ in headers) + " |")
    lines.append("")
    return lines


def _issue_details_text(row: dict[str, Any]) -> str:
    raw = row.get("issue_details")
    if isinstance(raw, list):
        items = [str(item or "").strip() for item in raw if str(item or "").strip()]
        if items:
            return "；".join(items)
    return _compact(row.get("issue_summary"))


def _rows_with_issue_details(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {**row, "export_issue_details": _issue_details_text(row)}
        for row in rows
    ]


def _rule_hit_lines(hit: dict[str, Any]) -> list[str]:
    evidence = _as_record(hit.get("evidence"))
    cell_refs = _as_records(evidence.get("table_cell_evidences"))
    kb_refs = _as_records(evidence.get("kb_chunk_evidences"))
    rows = ", ".join(str(item) for item in hit.get("involved_source_rows") or []) or "-"
    lines = [
        f"- {_compact(hit.get('display_text'))}",
        f"  - 触发行: {rows}",
        f"  - 证据状态: {_compact(hit.get('evidence_status'))}",
    ]
    if cell_refs:
        cell_text = []
        for ref in cell_refs[:10]:
            provenance = _as_record(ref.get("provenance"))
            cell_text.append(
                f"{_compact(provenance.get('sheet_name'))}!{_compact(provenance.get('col_letter'))}{_compact(provenance.get('row_idx'))}"
            )
        lines.append(f"  - 表格证据: {', '.join(cell_text)}")
    if kb_refs:
        kb_text = [
            "系统内置 PPI 规则依据" if _is_seed_ppi_ref(ref) else _compact(ref.get("rule_ref") or ref.get("doc_title") or ref.get("source_chunk_id"))
            for ref in kb_refs[:10]
        ]
        lines.append(f"  - 规则来源: {', '.join(kb_text)}")
    if bool(hit.get("needs_pharmacist_review")):
        lines.append("  - 状态: 需药师复核")
    return lines


def _table_batch_summary_lines(report: dict[str, Any]) -> list[str]:
    summary = _as_record(report.get("summary"))
    rules = _as_record(summary.get("rules_triggered"))
    return [
        f"- 患者数: {_compact(summary.get('total_patients'), '0')}",
        f"- 处方数: {_compact(summary.get('total_prescriptions'), '0')}",
        f"- 信息不足计数: {_compact(summary.get('insufficient_info_count'), '0')}",
        *[
            f"- {label}规则命中: {_compact(rules.get(group), '0')}"
            for group, label in _RULE_GROUP_LABELS
        ],
    ]


def _business_section_lines(report: dict[str, Any]) -> list[str]:
    views = _as_record(report.get("human_facing_views"))
    business = _as_record(views.get("business_summary"))
    prescription_rows = _as_records(views.get("prescription_screening_table"))
    hit_rows = _as_records(views.get("rule_hit_detail_table"))
    reason_rows = _as_records(views.get("reason_analysis"))
    actions = [str(item) for item in views.get("management_actions") or [] if str(item or "").strip()]
    lines = [
        "### 一、点评结果概况",
        "",
        f"- 审核患者数: {_compact(business.get('reviewed_patient_count'), '0')}",
        f"- 审核处方数: {_compact(business.get('reviewed_prescription_count'), '0')}",
        f"- 规则命中处方数: {_compact(business.get('rule_hit_prescription_count'), '0')}",
        f"- 规则命中患者数: {_compact(business.get('rule_hit_patient_count'), '0')}",
        f"- 规则命中率: {_compact(business.get('rule_hit_rate_percent'), '0')}%",
        "",
        "### 二、处方筛查明细表",
        "",
    ]
    lines.extend(_markdown_table(
        ["序号", "处方号", "患者ID", "科室", "诊断", "PPI药品名称及用法用量", "筛查状态", "具体复核点"],
        ["serial_no", "prescription_no", "patient_id", "department", "diagnoses", "ppi_medications", "screening_status", "export_issue_details"],
        _rows_with_issue_details(prescription_rows),
    ))
    lines.extend([
        "### 三、规则命中处方明细表",
        "",
    ])
    lines.extend(_markdown_table(
        ["序号", "处方号", "患者ID", "科室", "诊断", "PPI药品名称及用法用量", "具体复核点"],
        ["serial_no", "prescription_no", "patient_id", "department", "diagnoses", "ppi_medications", "export_issue_details"],
        _rows_with_issue_details(hit_rows),
    ))
    lines.extend([
        "### 四、主要规则命中原因分析",
        "",
    ])
    lines.extend(_markdown_table(
        ["维度", "命中患者数", "命中次数", "复核要点"],
        ["dimension", "patient_count", "finding_count", "review_point"],
        reason_rows,
    ))
    lines.extend([
        "### 五、药师复核与管理动作",
        "",
    ])
    if actions:
        lines.extend([f"- {item}" for item in actions])
    else:
        lines.append("- 需药师结合原始表格、病历信息和已绑定参考文献复核。")
    lines.append("")
    return lines


def render_table_batch_report_markdown(report: dict[str, Any], *, shared_safe: bool = False) -> str:
    patients = _as_records(report.get("patients"))
    lines = [
        f"# {_compact(report.get('report_title'), 'PPI 表格规则筛查 Pilot 报告')}",
        "",
        f"> {_PDF_WATERMARK}",
        "",
        f"- Pilot status: {_compact(report.get('pilot_status'))}",
        "",
        "## 总览",
        "",
        *_table_batch_summary_lines(report),
        "",
    ]
    if shared_safe:
        lines.append("> 此报告为共享视图，患者、处方、单元格和证据详情已隐藏。")
        return "\n".join(lines).strip() + "\n"

    lines[4:4] = [
        f"- Run ID: {_compact(report.get('run_id'))}",
        f"- Product: {_compact(report.get('product_id'))}",
        f"- Source file: {_compact(report.get('source_file_id'))}",
    ]
    lines.extend(_business_section_lines(report))
    for idx, patient in enumerate(patients, start=1):
        meta = _as_record(patient.get("patient_meta"))
        rule_hits = _as_record(patient.get("rule_hits"))
        prescriptions = _as_records(patient.get("prescriptions"))
        hit_count = sum(len(_as_records(rule_hits.get(group))) for group, _label in _RULE_GROUP_LABELS)
        lines.extend([
            f"## Patient {idx}: {_compact(patient.get('patient_id'))}",
            "",
            f"- Name: {_compact(meta.get('name_masked'))}",
            f"- Department: {_compact(meta.get('department'))}",
            f"- Prescriptions: {len(prescriptions)}",
            f"- Rule hits: {hit_count}",
            "",
        ])
        if prescriptions:
            lines.append("### Prescriptions")
            for prescription in prescriptions[:100]:
                raw_columns = _as_record(prescription.get("raw_columns"))
                normalized = _as_record(prescription.get("normalized"))
                lines.append(
                    f"- row {_compact(prescription.get('source_row_idx'))}: "
                    f"{_compact(raw_columns.get('raw_name'))} / {_compact(normalized.get('drug_class_normalized'))}"
                )
            lines.append("")
        for group, label in _RULE_GROUP_LABELS:
            hits = _as_records(rule_hits.get(group))
            if not hits:
                continue
            lines.append(f"### {label}")
            for hit in hits:
                lines.extend(_rule_hit_lines(hit))
            lines.append("")
        insufficient = patient.get("insufficient_facts") if isinstance(patient.get("insufficient_facts"), list) else []
        if insufficient:
            lines.append("### 信息不足")
            for item in insufficient:
                lines.append(f"- {_compact(item)}")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_table_batch_report_pdf(report: dict[str, Any], *, shared_safe: bool = False) -> bytes:
    import fitz  # type: ignore

    markdown = render_table_batch_report_markdown(report, shared_safe=shared_safe)
    doc = fitz.open()
    margin = 42
    page_width = 595
    page_height = 842
    line_height = 16
    y = margin
    page = doc.new_page(width=page_width, height=page_height)

    def add_line(text: str, *, font_size: int = 10) -> None:
        nonlocal page, y
        if y > page_height - margin:
            page = doc.new_page(width=page_width, height=page_height)
            y = margin
        page.insert_textbox(
            fitz.Rect(margin, y, page_width - margin, y + line_height),
            text[:160],
            fontsize=font_size,
            fontname="china-s",
            color=(0, 0, 0),
        )
        y += line_height

    add_line(_PDF_WATERMARK, font_size=11)
    y += 8
    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not line:
            y += 6
            continue
        if line.startswith("# "):
            add_line(line[2:], font_size=16)
            y += 4
        elif line.startswith("## "):
            y += 4
            add_line(line[3:], font_size=13)
        elif line.startswith("### "):
            add_line(line[4:], font_size=11)
        elif line.startswith("> "):
            add_line(line[2:], font_size=10)
        else:
            add_line(line, font_size=9)
    data = doc.tobytes(deflate=True)
    doc.close()
    return data
