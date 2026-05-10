from __future__ import annotations

from typing import Any

_PDF_WATERMARK = "Pilot 阶段，未完成临床签核"


def table_batch_report_from_detail(detail: dict[str, Any]) -> dict[str, Any] | None:
    analysis_result = detail.get("analysis_result") if isinstance(detail.get("analysis_result"), dict) else {}
    report = analysis_result.get("table_batch_report") if isinstance(analysis_result, dict) else None
    if not isinstance(report, dict):
        nested = analysis_result.get("report") if isinstance(analysis_result, dict) else {}
        report = nested.get("table_batch_report") if isinstance(nested, dict) else None
    if isinstance(report, dict) and report.get("schema_version") == "v2":
        return report
    return None


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _compact(value: Any, default: str = "-") -> str:
    text = str(value or "").strip()
    return text if text else default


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
            _compact(ref.get("rule_ref") or ref.get("source_chunk_id") or ref.get("doc_title"))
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
        f"- 重复用药规则命中: {_compact(rules.get('duplicate_medication'), '0')}",
        f"- 用法用量规则命中: {_compact(rules.get('dose_out_of_range'), '0')}",
        f"- DDI 规则命中: {_compact(rules.get('ddi_pair_hit'), '0')}",
    ]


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
    for idx, patient in enumerate(patients, start=1):
        meta = _as_record(patient.get("patient_meta"))
        rule_hits = _as_record(patient.get("rule_hits"))
        prescriptions = _as_records(patient.get("prescriptions"))
        hit_count = sum(len(_as_records(rule_hits.get(group))) for group in ("duplicate_medication", "dose_out_of_range", "ddi_pair_hit"))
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
        for group, label in (
            ("duplicate_medication", "重复用药"),
            ("dose_out_of_range", "用法用量"),
            ("ddi_pair_hit", "DDI"),
        ):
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
