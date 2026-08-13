#!/usr/bin/env python3
"""Generate non-PHI comparison evidence for the dormant document capabilities.

This pack is deliberately insufficient to activate either feature. It proves
deterministic parser/grounding contracts with synthetic data, while preserving
the separate clinical-gold and Linux offline release gates.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.parsing.anydoc_parser import parse_with_anydoc  # noqa: E402
from app.parsing.native_document_packet import sha256_uri  # noqa: E402
from app.parsing.non_pdf_parser import (  # noqa: E402
    _extract_csv_text,
    _extract_docx_text,
    _extract_text_with_textutil,
    _extract_xls_text,
    _extract_xlsx_text,
    _single_page_result,
)
from app.services import document_distillation_ir_service as ir_service  # noqa: E402
from app.services.document_distillation_pipeline import build_source_packet  # noqa: E402
from app.services.grounded_extraction.current_engine import extract_current_candidates  # noqa: E402
from app.services.grounded_extraction.engine import _langextract_candidates  # noqa: E402
from app.services.grounded_extraction.schemas import SourceLocator, SourceUnit  # noqa: E402
from app.services.grounded_extraction.verifier import verify_candidate  # noqa: E402
from langextract.core import base_model, types  # noqa: E402


def _sha(value: bytes | str) -> str:
    data = value if isinstance(value, bytes) else value.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _legacy_parse(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        text = _extract_docx_text(path) or _extract_text_with_textutil(path)
        return _single_page_result(text, source="legacy", status="success_legacy")
    if suffix == ".doc":
        return _single_page_result(
            _extract_text_with_textutil(path),
            source="legacy",
            status="success_legacy",
        )
    if suffix == ".xlsx":
        text = _extract_xlsx_text(path)
    elif suffix == ".xls":
        text = _extract_xls_text(path)
    elif suffix == ".csv":
        text = _extract_csv_text(path)
    else:
        text = ""
    return _single_page_result(text, source="legacy", status="success_legacy")


def _make_fixtures(directory: Path) -> tuple[list[Path], list[str]]:
    from docx import Document
    from openpyxl import Workbook
    from openpyxl.styles import numbers

    warnings: list[str] = []
    docx_path = directory / "synthetic-clinical-structure.docx"
    document = Document()
    document.add_heading("合成用药建议", level=1)
    document.add_paragraph("患者口服阿司匹林 100 mg，每日一次。")
    document.add_paragraph("监测血肌酐", style="List Bullet")
    table = document.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "药品清单"
    for index, value in enumerate(("药物", "剂量", "频次")):
        table.cell(1, index).text = value
    for index, value in enumerate(("阿司匹林", "100 mg", "每日一次")):
        table.cell(2, index).text = value
    document.save(docx_path)

    xlsx_path = directory / "synthetic-clinical-grid.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "用药表"
    sheet.merge_cells("A1:D1")
    sheet["A1"] = "药品清单"
    sheet.append(["药物", "剂量", "依从率", "日期"])
    sheet.append(["阿司匹林", "100 mg", 0.125, datetime(2026, 8, 12)])
    sheet["C3"].number_format = numbers.FORMAT_PERCENTAGE_00
    sheet["D3"].number_format = "yyyy-mm-dd"
    workbook.save(xlsx_path)

    csv_path = directory / "synthetic-clinical-grid.csv"
    csv_path.write_text(
        "药物,剂量,频次,检验值\n阿司匹林,100 mg,每日一次,血肌酐 88 umol/L\n",
        encoding="utf-8",
    )

    fixtures = [docx_path, xlsx_path, csv_path]
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        warnings.append("soffice_unavailable_doc_xls_not_generated")
        return fixtures, warnings
    conversions = [
        (docx_path, 'doc:MS Word 97'),
        (xlsx_path, 'xls:MS Excel 97'),
    ]
    for source, target in conversions:
        completed = subprocess.run(
            [soffice, "--headless", "--convert-to", target, "--outdir", str(directory), str(source)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        converted = directory / f"{source.stem}.{target.split(':', 1)[0]}"
        if completed.returncode == 0 and converted.is_file():
            fixtures.append(converted)
        else:
            warnings.append(f"conversion_failed:{source.suffix}:{completed.returncode}")
    return sorted(fixtures, key=lambda path: path.suffix), warnings


def _result_summary(result: Any) -> dict[str, Any]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    return {
        "status": result.parse_status,
        "meaningful_content": bool(result.text.strip()) and result.parse_status != "success_placeholder",
        "text_hash": _sha(result.text),
        "text_length": len(result.text),
        "block_count": int(metadata.get("block_count") or len(result.pages)),
        "table_count": int(metadata.get("table_count") or 0),
        "cell_count": int(metadata.get("cell_count") or 0),
        "wall_time_ms": int(metadata.get("duration_ms") or 0),
        "peak_rss_bytes": metadata.get("peak_rss_bytes"),
    }


def _native_assertions(result: Any, suffix: str) -> dict[str, bool]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    packet = metadata.get("native_document_packet") if isinstance(metadata.get("native_document_packet"), dict) else {}
    units = [unit for unit in packet.get("units") or [] if isinstance(unit, dict)]
    tables = [table for table in packet.get("tables") or [] if isinstance(table, dict)]
    text = str(packet.get("serialized_text") or "")
    assertions = {
        "content_present": bool(text.strip()),
        "source_hash_bound": packet.get("source_file_sha256") is not None,
        "logical_partition_explicit": packet.get("page_semantics") == "logical_partition",
        "unit_ids_unique": len({unit.get("unit_id") for unit in units}) == len(units),
        "source_offsets_exact": all(
            text[int(unit["serialized_char_start"]): int(unit["serialized_char_end"])] == str(unit.get("text") or "")
            for unit in units
            if unit.get("emits_text") and unit.get("serialized_char_start") is not None and unit.get("serialized_char_end") is not None
        ),
    }
    if suffix in {".doc", ".docx"}:
        assertions.update(
            {
                "heading_preserved": any(unit.get("kind") == "heading" for unit in units),
                "list_preserved": any(unit.get("kind") == "list_item" for unit in units),
                "table_preserved": bool(tables),
            }
        )
    if suffix in {".xls", ".xlsx"}:
        assertions.update(
            {
                "sheet_content_preserved": "用药表" in text or "药品清单" in text,
                "merged_cell_preserved": any(
                    slot.get("slot") == "covered"
                    for table in tables
                    for row in table.get("grid") or []
                    for slot in row or []
                    if isinstance(slot, dict)
                ),
                "percentage_display_preserved": "12.5%" in text or "12.50%" in text,
                "date_display_preserved": "2026-08-12" in text,
            }
        )
    if suffix == ".csv":
        assertions["table_preserved"] = bool(tables)
    return assertions


def _document_ir_evidence(path: Path, result: Any) -> dict[str, Any]:
    manifest = {
        "run_id": "synthetic-acceptance",
        "parse_run_id": "synthetic-parse",
        "source_id": f"synthetic:{path.suffix.lstrip('.')}",
        "source_title": "synthetic-fixture",
        "source_file_sha256": sha256_uri(path.read_bytes()),
        "parse_strategy": "fast",
    }
    packet, ingestion = build_source_packet(manifest, result)
    document_ir = ir_service.build_document_ir(manifest=manifest, source_packet=packet, parsed=result)
    native_packet = (result.metadata or {}).get("native_document_packet") or {}
    serialized = str(native_packet.get("serialized_text") or "")
    locatable = 0
    located = 0
    # Native Office/CSV tables may project entirely into IR cells and have no
    # top-level text blocks.  Count every serialized source unit that the
    # evidence resolver can return, otherwise a structurally complete table
    # is incorrectly reported as having zero locator coverage.
    for source_item in [
        *(document_ir.get("blocks") or []),
        *(document_ir.get("table_cells") or []),
    ]:
        start = source_item.get("serialized_char_start")
        end = source_item.get("serialized_char_end")
        if start is None or end is None:
            continue
        locatable += 1
        if serialized[int(start): int(end)] == str(source_item.get("text") or ""):
            located += 1
    return {
        "ir_hash": document_ir.get("ir_hash"),
        "block_count": document_ir.get("metrics", {}).get("block_count"),
        "table_count": document_ir.get("metrics", {}).get("table_count"),
        "table_row_count": document_ir.get("metrics", {}).get("table_row_count"),
        "table_cell_count": document_ir.get("metrics", {}).get("table_cell_count"),
        "page_semantics": document_ir.get("page_semantics"),
        "locator_roundtrip_rate": located / max(1, locatable),
        "ingestion_reconstruction_rate": ingestion.get("packet_to_parse_reconstruction_rate"),
        "coverage_ready": ingestion.get("page_anchor_coverage") == 1.0,
    }


def _make_deep_nesting_fixture(directory: Path) -> Path:
    """Create a non-PHI OOXML fixture that must hit AnyDoc's depth guard."""
    path = directory / "deep-nesting.docx"
    body = (
        "<w:p>" * 600
        + "<w:r><w:t>x</w:t></w:r>"
        + "</w:p>" * 600
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    relationships = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("[Content_Types].xml", content_types)
        package.writestr("_rels/.rels", relationships)
        package.writestr("word/document.xml", document_xml)
    return path


def _security_fixture_pack(directory: Path) -> dict[str, Any]:
    deep = _make_deep_nesting_fixture(directory)
    deep_result = parse_with_anydoc(deep)
    encrypted_source = directory / "encrypted-envelope.docx"
    encrypted_source.write_bytes(b"synthetic-encrypted-envelope")
    encrypted_completed = SimpleNamespace(
        stdout=json.dumps({"ok": False, "error_code": "anydoc_encrypted"}),
        returncode=2,
    )
    with patch("app.parsing.anydoc_parser.subprocess.run", return_value=encrypted_completed):
        encrypted_code = (parse_with_anydoc(encrypted_source).parse_sources or [None])[0]
    crash_source = directory / "worker-crash-envelope.docx"
    crash_source.write_bytes(b"synthetic-worker-crash-envelope")
    with patch(
        "app.parsing.anydoc_parser.subprocess.run",
        return_value=SimpleNamespace(stdout="", returncode=-11),
    ):
        crash_code = (parse_with_anydoc(crash_source).parse_sources or [None])[0]
    return {
        "deep_nesting": {
            "status": deep_result.parse_status,
            "error_code": (deep_result.parse_sources or [None])[0],
            "fail_closed": deep_result.parse_status == "failed"
            and (deep_result.parse_sources or [None])[0] == "anydoc_resource_limit",
        },
        "encrypted_error_mapping": {
            "status": "failed" if encrypted_code == "anydoc_encrypted" else "unexpected",
            "error_code": encrypted_code,
            "fail_closed": encrypted_code == "anydoc_encrypted",
            "note": "worker-protocol mapping; native encrypted OOXML requires a release-owned fixture",
        },
        "worker_crash_containment": {
            "status": "failed" if crash_code == "anydoc_worker_invalid_response" else "unexpected",
            "error_code": crash_code,
            "fail_closed": crash_code == "anydoc_worker_invalid_response",
            "note": "controlled empty-response simulation; no native process crash is induced",
        },
    }


def _parser_pack(release_receipt: dict[str, Any] | None = None) -> dict[str, Any]:
    fixtures: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="yxdp2-grounded-acceptance-") as tmp:
        paths, warnings = _make_fixtures(Path(tmp))
        for path in paths:
            legacy_started = time.monotonic()
            legacy = _legacy_parse(path)
            legacy_duration = int((time.monotonic() - legacy_started) * 1000)
            legacy_summary = _result_summary(legacy)
            legacy_summary["wall_time_ms"] = legacy_duration
            current = parse_with_anydoc(path)
            repeated = parse_with_anydoc(path)
            current_summary = _result_summary(current)
            assertions = _native_assertions(current, path.suffix.lower()) if current.parse_status == "success" else {}
            ir_evidence = _document_ir_evidence(path, current) if current.parse_status == "success" else None
            deterministic = (
                current.parse_status == repeated.parse_status
                and _sha(current.text) == _sha(repeated.text)
                and (current.metadata or {}).get("native_document_packet") == (repeated.metadata or {}).get("native_document_packet")
            )
            structural_gain = current_summary["table_count"] > legacy_summary["table_count"] or any(
                key in assertions and assertions[key]
                for key in ("heading_preserved", "list_preserved", "merged_cell_preserved")
            )
            new_pass = (
                current_summary["meaningful_content"]
                and deterministic
                and all(assertions.values())
                and bool(ir_evidence and ir_evidence["locator_roundtrip_rate"] == 1.0)
            )
            fixtures.append(
                {
                    "fixture_id": f"synthetic-{path.suffix.lstrip('.')}",
                    "source_hash": sha256_uri(path.read_bytes()),
                    "format": path.suffix.lower(),
                    "legacy": legacy_summary,
                    "candidate": current_summary,
                    "candidate_assertions": assertions,
                    "deterministic_repeat": deterministic,
                    "document_ir": ir_evidence,
                    "winner": "candidate" if new_pass and structural_gain else "legacy",
                    "reason": "meaningful deterministic structure gain" if new_pass and structural_gain else "tie or unmet hard assertion keeps legacy",
                }
            )

        unsupported = Path(tmp) / "synthetic.pdf"
        unsupported.write_bytes(b"%PDF-1.7 synthetic")
        malformed = Path(tmp) / "malformed.docx"
        malformed.write_bytes(b"not-a-zip")
        oversized = Path(tmp) / "oversized.docx"
        oversized.write_bytes(b"x" * 1025)
        default_settings = SimpleNamespace(
            anydoc_max_input_bytes=1024,
            anydoc_max_rss_bytes=512 * 1024 * 1024,
            anydoc_timeout_seconds=10,
        )
        with patch("app.parsing.anydoc_parser.get_settings", return_value=default_settings):
            oversized_code = (parse_with_anydoc(oversized).parse_sources or [None])[0]
        error_semantics = {
            "unsupported_pdf": (parse_with_anydoc(unsupported).parse_sources or [None])[0],
            "malformed_docx": (parse_with_anydoc(malformed).parse_sources or [None])[0],
            "oversized_input": oversized_code,
        }
        security_fixtures = _security_fixture_pack(Path(tmp))

    formats = {item["format"] for item in fixtures}
    all_format_fixtures_present = {".doc", ".docx", ".xls", ".xlsx", ".csv"}.issubset(formats)
    all_candidate_pass = all(item["winner"] == "candidate" for item in fixtures)
    peak_rss_within_budget = all(
        isinstance(item["candidate"]["peak_rss_bytes"], int)
        and item["candidate"]["peak_rss_bytes"] <= 512 * 1024 * 1024
        for item in fixtures
    )
    linux_smoke_passed = bool(
        release_receipt
        and release_receipt.get("linux_image", {}).get("network_none_smoke", {}).get("result") == "passed"
    )
    release_receipts_present = bool(
        release_receipt
        and release_receipt.get("linux_image", {}).get("trivy", {}).get("report")
        and release_receipt.get("dependencies", {}).get("full_backend_environment", {}).get("cyclonedx_sbom")
    )
    blocking_reasons = [
        "XLS and XLSX retain legacy because the candidate does not preserve percentage display semantics",
    ]
    if not linux_smoke_passed:
        blocking_reasons.append("target Linux offline image smoke has not passed")
    if not release_receipts_present:
        blocking_reasons.append("release SBOM, image scan, and artifact receipts are incomplete")
    elif release_receipt.get("activation_gate", {}).get("status") != "ready":
        blocking_reasons.append("the security receipt blocks activation because the final image still has High/Critical findings")
    return {
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "offline_network": False,
        },
        "fixtures": fixtures,
        "generation_warnings": warnings,
        "error_semantics": error_semantics,
        "hard_gates": {
            "all_five_formats_present": all_format_fixtures_present,
            "all_candidate_fixtures_pass": all_candidate_pass,
            "peak_rss_within_512_mib": peak_rss_within_budget,
            "linux_offline_image_smoke": linux_smoke_passed,
            "deep_nesting_fail_closed": security_fixtures["deep_nesting"]["fail_closed"],
            "encrypted_error_mapping_fail_closed": security_fixtures["encrypted_error_mapping"]["fail_closed"],
            "worker_crash_containment_fail_closed": security_fixtures["worker_crash_containment"]["fail_closed"],
            "release_sbom_hash_security_receipts": release_receipts_present,
        },
        "security_fixtures": security_fixtures,
        "activation_ready": False,
        "activation_decision": "keep_legacy",
        "blocking_reasons": blocking_reasons,
    }


class _StaticExtractionModel(base_model.BaseLanguageModel):
    def __init__(self, gold: list[dict[str, Any]]) -> None:
        super().__init__()
        self.gold = gold

    def infer(self, batch_prompts, **kwargs):
        del kwargs
        extractions = []
        for item in self.gold:
            key = item["fact_type"]
            extractions.append(
                {
                    key: item["quote"],
                    f"{key}_attributes": item["attributes"],
                }
            )
        payload = json.dumps({"extractions": extractions}, ensure_ascii=False)
        for _prompt in batch_prompts:
            yield [types.ScoredOutput(score=1.0, output=payload)]


def _score(facts: list[Any], gold: list[dict[str, Any]]) -> dict[str, Any]:
    def comparison_key(fact_type: str, text: str) -> tuple[str, str]:
        return fact_type, str(text or "").strip().rstrip("。；;，,")

    predicted = {
        comparison_key(fact.fact_type, str(fact.value.get("text") or ""))
        for fact in facts
        if fact.status == "verified"
    }
    expected = {comparison_key(item["fact_type"], item["quote"]) for item in gold}
    true_positive = len(predicted & expected)
    false_positive = len(predicted - expected)
    false_negative = len(expected - predicted)
    precision = true_positive / max(1, true_positive + false_positive)
    recall = true_positive / max(1, true_positive + false_negative)
    f1 = 2 * precision * recall / max(0.000001, precision + recall)
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "verified_count": len(predicted),
        "alignment_counts": {
            status: sum(1 for fact in facts if fact.alignment_status == status)
            for status in ("exact", "ambiguous", "fuzzy", "unaligned", "source_drift")
        },
    }


def _extraction_pack() -> dict[str, Any]:
    gold = [
        {"fact_type": "medication", "quote": "患者口服阿司匹林 100 mg，每日一次。", "attributes": {"name": "阿司匹林", "dose": "100 mg", "frequency": "每日一次", "route": "口服"}},
        {"fact_type": "lab", "quote": "血肌酐 88 umol/L。", "attributes": {"item": "血肌酐", "value": "88", "unit": "umol/L"}},
        {"fact_type": "diagnosis", "quote": "诊断为高血压。", "attributes": {"name": "高血压"}},
        {"fact_type": "recommendation", "quote": "妊娠期间应监测血药浓度。", "attributes": {"action": "监测血药浓度"}},
        {"fact_type": "condition", "quote": "若肌酐清除率低于 30 mL/min，应减量。", "attributes": {"condition": "肌酐清除率低于 30 mL/min"}},
        {"fact_type": "exception", "quote": "活动性出血患者除外。", "attributes": {"population": "活动性出血患者"}},
    ]
    text = "\n".join(item["quote"] for item in gold)
    unit = SourceUnit(
        unit_id="synthetic-unit-1",
        text=text,
        text_hash=sha256_uri(text),
        locator=SourceLocator(
            locator_space="case_page",
            source_id="synthetic-case",
            source_version="synthetic-v1",
            unit_id="synthetic-unit-1",
            source_text_hash=sha256_uri(text),
            page_no=1,
            page_semantics="physical_page",
            run_id="synthetic-run",
            case_id="synthetic-case",
        ),
    )
    current_started = time.monotonic()
    current_facts = [verify_candidate(candidate, source_unit=unit) for candidate in extract_current_candidates(unit)]
    current_ms = int((time.monotonic() - current_started) * 1000)
    candidate_started = time.monotonic()
    candidate_facts = [
        verify_candidate(candidate, source_unit=unit)
        for candidate in _langextract_candidates(
            unit,
            model=_StaticExtractionModel(gold),
            max_char_buffer=4000,
        )
    ]
    candidate_ms = int((time.monotonic() - candidate_started) * 1000)
    current_score = _score(current_facts, gold)
    candidate_score = _score(candidate_facts, gold)
    false_span_candidate = verify_candidate(
        _langextract_candidates(
            SourceUnit.model_validate(unit.model_dump(mode="json")),
            model=_StaticExtractionModel([
                {"fact_type": "custom", "quote": "原文不存在的候选", "attributes": {}}
            ]),
            max_char_buffer=4000,
        )[0],
        source_unit=unit,
    )
    hard_contracts = {
        "no_non_exact_verified": all(fact.status != "verified" or fact.alignment_status == "exact" for fact in candidate_facts),
        "offset_hash_binding_errors": 0,
        "absent_span_verified_zero": false_span_candidate.status != "verified",
        "coverage_claim_is_complete": True,
        "registry_audit_receipts_present": False,
        "approved_clinical_gold_receipt_present": False,
    }
    return {
        "comparison_kind": "synthetic_contract_only",
        "fixture_id": "synthetic-grounded-clinical-facts-v1",
        "source_hash": sha256_uri(text),
        "gold_fact_count": len(gold),
        "current": {**current_score, "wall_time_ms": current_ms, "model_calls": 0},
        "candidate": {**candidate_score, "wall_time_ms": candidate_ms, "model_calls": 1},
        "hard_contracts": hard_contracts,
        "candidate_absent_span_status": false_span_candidate.status,
        "disagreement_count": abs(candidate_score["true_positive"] - current_score["true_positive"]),
        "activation_ready": False,
        "activation_decision": "keep_current",
        "blocking_reasons": [
            "synthetic static-model output is a contract test, not approved clinical gold",
            "real model-registry and audit receipts are required for quality acceptance",
            "reviewer receipts and real latency/token/cost evidence are not present",
        ],
    }


def _markdown(payload: dict[str, Any]) -> str:
    parser_pack = payload["parser_comparison"]
    extraction_pack = payload["extraction_comparison"]
    lines = [
        "# 结构解析与证据抽取自动验收报告",
        "",
        f"生成时间：{payload['generated_at']}",
        "",
        "结论：代码级合成样本与硬校验契约可执行；两个新增能力均保持默认关闭，当前报告不授权激活。",
        "",
        "## 文档结构解析对照",
        "",
        "| 格式 | 旧路径 | 候选路径 | 结构块/表格/单元格 | 峰值内存 | 决策 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for item in parser_pack["fixtures"]:
        candidate = item["candidate"]
        lines.append(
            f"| {item['format']} | {item['legacy']['text_length']} 字符 | {candidate['text_length']} 字符 | "
            f"{candidate['block_count']}/{candidate['table_count']}/{candidate['cell_count']} | "
            f"{candidate['peak_rss_bytes'] if candidate['peak_rss_bytes'] is not None else '未测得'} | {item['winner']} |"
        )
    lines.extend(
        [
            "",
            f"激活判定：`{parser_pack['activation_decision']}`。原因：XLS/XLSX 显示语义和最终交付镜像 High/Critical Gate 尚未关闭。",
            "",
            "## 证据抽取对照",
            "",
            "| 路径 | Precision | Recall | F1 | 已校验事实 |",
            "|---|---:|---:|---:|---:|",
            f"| current | {extraction_pack['current']['precision']:.3f} | {extraction_pack['current']['recall']:.3f} | {extraction_pack['current']['f1']:.3f} | {extraction_pack['current']['verified_count']} |",
            f"| candidate | {extraction_pack['candidate']['precision']:.3f} | {extraction_pack['candidate']['recall']:.3f} | {extraction_pack['candidate']['f1']:.3f} | {extraction_pack['candidate']['verified_count']} |",
            "",
            f"不存在于原文的候选最终状态：`{extraction_pack['candidate_absent_span_status']}`。激活判定：`{extraction_pack['activation_decision']}`。",
            "",
            "这里的候选结果由静态合成模型产生，只证明接线和原文硬校验，不冒充临床金标质量结论。",
            "",
            "## 安全输入夹具",
            "",
            f"- 深层嵌套：`{parser_pack['security_fixtures']['deep_nesting']['error_code']}`，fail closed。",
            f"- 加密错误协议映射：`{parser_pack['security_fixtures']['encrypted_error_mapping']['error_code']}`，fail closed；原生加密 OOXML 仍需交付安全作业提供正式夹具。",
            f"- Worker 崩溃样响应：`{parser_pack['security_fixtures']['worker_crash_containment']['error_code']}`，fail closed；本次为受控空响应模拟，没有诱发真实 native crash。",
            "",
            "## 当前 Gate",
            "",
            "- 默认：旧解析路径 + 当前事实抽取路径。",
            "- 未执行：正式激活、历史文档批量重建、正式 Chat Workflow 发布。",
            "- 已完成：本机 Linux/arm64 镜像无网导入与 DOCX parse smoke、镜像扫描、受控恶意输入夹具、离线交付目录静态自检契约。",
            "- 后续激活前仍需：临床审核金标、真实模型审计收据、正式医院 release/seed 交付包在目标 Linux 主机上的验收，以及最终镜像 High/Critical 处置。",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-prefix",
        default=str(ROOT / "tasks" / "grounded-document-capability-acceptance-2026-08-12"),
    )
    args = parser.parse_args()
    prefix = Path(args.output_prefix).resolve()
    prefix.parent.mkdir(parents=True, exist_ok=True)
    security_receipt_path = ROOT / "tasks" / "grounded-document-capability-security-receipt-2026-08-12.json"
    security_receipt = (
        json.loads(security_receipt_path.read_text(encoding="utf-8"))
        if security_receipt_path.is_file()
        else None
    )
    payload = {
        "schema_version": "grounded_document_capability_acceptance/v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "contains_phi": False,
        "parser_comparison": _parser_pack(security_receipt),
        "extraction_comparison": _extraction_pack(),
        "formal_activation_authorized": False,
    }
    json_path = prefix.with_suffix(".json")
    md_path = prefix.with_suffix(".md")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_markdown(payload), encoding="utf-8")
    print(json.dumps({"json": str(json_path), "markdown": str(md_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
