#!/usr/bin/env python3
"""Run a bounded, non-PHI real-document comparison for the dormant gates.

The inputs are the repository's desensitized Phase-0 DOCX fixtures.  The
report deliberately stores hashes, locator paths, counts, and gold-target
coverage only; it never stores source text or model quotes.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402
from app.parsing.anydoc_parser import parse_with_anydoc  # noqa: E402
from app.parsing.native_document_packet import sha256_uri  # noqa: E402
from app.parsing.non_pdf_parser import _extract_docx_text  # noqa: E402
from app.parsing.types import ParseResult  # noqa: E402
from app.services import document_distillation_ir_service as ir_service  # noqa: E402
from app.services.document_distillation_pipeline import build_source_packet  # noqa: E402
from app.services.grounded_extraction.engine import extract_grounded_fact_set  # noqa: E402
from app.services.grounded_extraction.schemas import GroundedFact, SourceUnit  # noqa: E402
from app.services.grounded_extraction.sources import build_document_ir_source_units  # noqa: E402
from app.services.grounded_extraction.current_engine import extract_current_candidates  # noqa: E402
from app.services.grounded_extraction.verifier import verify_candidate  # noqa: E402
from app.services.llm_registry_service import get_config_version  # noqa: E402


MEDICATION_ALIASES: dict[str, tuple[str, ...]] = {
    "阿司匹林": ("阿司匹林", "拜阿司匹林", "拜阿司匹灵"),
    "氯吡格雷": ("氯吡格雷", "波立维", "硫酸氢氯吡格雷"),
    "瑞舒伐他汀": ("瑞舒伐他汀", "瑞舒伐他汀钙"),
    "依折麦布": ("依折麦布",),
    "依洛尤单抗": ("依洛尤单抗", "依洛尤单抗注射液", "瑞百安"),
    "兰索拉唑": ("兰索拉唑",),
    "替罗非班": ("替罗非班",),
    "艾司奥美拉唑": ("艾司奥美拉唑", "艾司奥美拉唑钠"),
}
ROUTE_NORMALIZATION = {
    "口服": "po",
    "po": "po",
    "静脉滴注": "infusion",
    "静脉注射": "infusion",
    "泵入": "infusion",
    "静滴": "infusion",
    "infusion": "infusion",
    "皮下注射": "sc",
    "皮下": "sc",
    "sc": "sc",
}
FREQUENCY_NORMALIZATION = {
    "每日一次": "qd",
    "每日晨": "qd",
    "qd": "qd",
    "每日两次": "bid",
    "bid": "bid",
    "每晚睡前": "qn",
    "qn": "qn",
    "持续": "continuous",
    "continuous": "continuous",
}


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _safe_error(exc: Exception) -> dict[str, str]:
    # Do not put provider URLs, prompts, or source text into the report.
    # Error codes are local, bounded contract identifiers; unlike exception
    # messages they cannot leak provider payloads or document content.
    code = str(exc).strip()
    if not re.fullmatch(r"[a-z0-9_]{1,96}", code):
        code = ""
    return {"type": type(exc).__name__, "code": code}


def _legacy_docx(path: Path) -> ParseResult:
    text = _extract_docx_text(path)
    return ParseResult(
        text=text,
        pages=[{"page_no": 1, "text": text, "source": "docx_native"}] if text else [],
        total_pages=1,
        ocr_pages=0,
        parse_status="success_docx_native" if text else "success_placeholder",
        parse_sources=["docx_native"],
        metadata={"block_count": 1 if text else 0},
    )


def _parse_summary(result: ParseResult) -> dict[str, Any]:
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    return {
        "status": result.parse_status,
        "text_length": len(result.text or ""),
        "text_hash": sha256_uri(result.text or ""),
        "sources": list(result.parse_sources or []),
        "block_count": int(metadata.get("block_count") or 0),
        "table_count": int(metadata.get("table_count") or 0),
        "cell_count": int(metadata.get("cell_count") or 0),
        "warning_count": int(metadata.get("warning_count") or 0),
    }


def _ir_context(case_key: str, path: Path, parsed: ParseResult) -> tuple[dict[str, Any], dict[str, Any], list[SourceUnit]]:
    manifest = {
        "run_id": f"real-comparison-{case_key}",
        "parse_run_id": f"real-comparison-parse-{case_key}",
        "source_id": f"deidentified:{case_key}",
        "source_title": f"deidentified-{case_key}",
        "source_file_sha256": sha256_uri(path.read_bytes()),
        "parse_strategy": "fast",
    }
    packet, _ingestion = build_source_packet(manifest, parsed)
    document_ir = ir_service.build_document_ir(manifest=manifest, source_packet=packet, parsed=parsed)
    units = build_document_ir_source_units(document_ir)
    return manifest, document_ir, units


def _canonical_medication(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    for canonical, aliases in sorted(MEDICATION_ALIASES.items(), key=lambda item: -max(map(len, item[1]))):
        if any(alias in text for alias in aliases):
            return canonical
    return None


def _norm_attr(key: str, value: Any) -> str:
    text = re.sub(r"\s+", "", str(value or "")).lower()
    if key == "route":
        return ROUTE_NORMALIZATION.get(text, text)
    if key == "frequency":
        return FREQUENCY_NORMALIZATION.get(text, text)
    return text


def _gold_targets(case_key: str) -> list[dict[str, Any]]:
    gold = _load_json(ROOT / "tasks/phase0/model-fit-eval" / f"{case_key}-patient-facts-gold.json")
    targets: list[dict[str, Any]] = []
    for item in gold.get("medications") or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        targets.append({
            "kind": "medication",
            "name": str(item["name"]),
            "aliases": list(MEDICATION_ALIASES.get(str(item["name"]), (str(item["name"]),))),
            "required_attributes": {
                key: value for key, value in item.items() if key in {"dose", "frequency", "route"} and value
            },
        })
    for item in gold.get("diagnoses") or []:
        if isinstance(item, dict) and item.get("name"):
            targets.append({"kind": "diagnosis", "name": str(item["name"]), "aliases": [str(item["name"])]})
    for item in gold.get("labs") or []:
        if isinstance(item, dict) and item.get("name"):
            targets.append({"kind": "lab", "name": str(item["name"]), "aliases": [str(item["name"])]})
    return targets


def _select_units(case_key: str, units: list[SourceUnit], max_units: int) -> tuple[list[SourceUnit], list[dict[str, Any]]]:
    targets = _gold_targets(case_key)
    chosen: list[SourceUnit] = []
    seen: set[str] = set()

    def score(unit: SourceUnit, aliases: list[str]) -> int:
        text = unit.text
        value = sum(5 for alias in aliases if alias and alias in text)
        if re.search(r"\d+(?:\.\d+)?\s*(?:mg|g|ml|片|粒|%|umol|mmol)", text, re.IGNORECASE):
            value += 4
        if re.search(r"qd|bid|每日|口服|泵入|停用|出院后", text, re.IGNORECASE):
            value += 2
        if "/items/" in str(unit.locator.structural_path or ""):
            value += 1
        return value

    for target in targets:
        options = [unit for unit in units if any(alias in unit.text for alias in target["aliases"])]
        if not options:
            continue
        selected = max(options, key=lambda unit: (score(unit, target["aliases"]), -len(unit.text)))
        if selected.unit_id not in seen:
            chosen.append(selected)
            seen.add(selected.unit_id)

    anchor_terms = {
        "case_a": ("造影", "诊断", "出院", "抗血小板"),
        "case_b": ("潜血", "消化道出血", "造影", "出院", "抗血小板"),
    }.get(case_key, ())
    anchor_options = [unit for unit in units if any(term in unit.text for term in anchor_terms)]
    for unit in sorted(anchor_options, key=lambda value: (len(value.text), value.unit_id)):
        if len(chosen) >= max_units:
            break
        if unit.unit_id not in seen:
            chosen.append(unit)
            seen.add(unit.unit_id)

    selected = chosen[:max_units]
    selected_targets = []
    for target in targets:
        selected_targets.append({
            "kind": target["kind"],
            "name": target["name"],
            "aliases": target["aliases"],
            "source_present": any(
                any(alias in unit.text for alias in target["aliases"]) for unit in selected
            ),
            "required_attributes": target.get("required_attributes", {}),
        })
    return selected, selected_targets


def _fact_summary(facts: list[GroundedFact]) -> dict[str, Any]:
    verified = [fact for fact in facts if fact.status == "verified" and fact.source_refs]
    statuses = Counter(fact.status for fact in facts)
    alignments = Counter(fact.alignment_status for fact in facts)
    medications = sorted({name for fact in verified if fact.fact_type == "medication" for name in [_canonical_medication(fact.value.get("name") or fact.value.get("text"))] if name})
    return {
        "fact_count": len(facts),
        "verified_count": len(verified),
        "review_required_count": statuses.get("review_required", 0),
        "status_counts": dict(statuses),
        "alignment_counts": dict(alignments),
        "verified_fact_types": dict(Counter(fact.fact_type for fact in verified)),
        "verified_canonical_medications": medications,
        "verified_fact_hashes": [sha256_uri(json.dumps(fact.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)) for fact in verified],
    }


def _run_engine(
    *,
    engine: str,
    case_key: str,
    document_ir: dict[str, Any],
    units: list[SourceUnit],
    config_version: int,
    task_name: str,
    scope: str | None = None,
) -> tuple[dict[str, Any], list[GroundedFact]]:
    source_scope = {
        "source_kind": "real_deidentified_comparison",
        "source_id": f"deidentified:{case_key}",
        "document_ir_hash": document_ir.get("ir_hash"),
    }
    if scope:
        source_scope["scope"] = scope
    source_context = {
        "source_kind": "document_distillation",
        "source_id": f"real-comparison-{case_key}",
        "run_id": f"real-comparison-{case_key}",
        "stage": "real_deidentified_comparison",
        "config_version": config_version,
    }
    try:
        fact_set = extract_grounded_fact_set(
            source_units=units,
            source_scope=source_scope,
            task_name=task_name,
            source_context=source_context,
            engine=engine,
            mode="batch",
            max_model_calls_override=max(1, len(units)),
        )
        return {
            "status": "completed",
            "coverage": fact_set.coverage.model_dump(mode="json"),
            "summary": _fact_summary(fact_set.facts),
            "unresolved_count": len(fact_set.unresolved),
            "warning_codes": [str(item.get("code") or "") for item in fact_set.warnings if isinstance(item, dict)],
            "receipt_count": len(fact_set.extractor.model_registry_snapshot.get("receipts") or []),
            "receipt_model_ids": sorted({str(item.get("model_id") or "") for item in fact_set.extractor.model_registry_snapshot.get("receipts") or []}),
        }, list(fact_set.facts)
    except Exception as exc:  # noqa: BLE001 - the report must capture a failed gate
        return {"status": "failed", "error": _safe_error(exc)}, []


def _target_matches(target: dict[str, Any], facts: list[GroundedFact]) -> dict[str, Any]:
    matching = [
        fact for fact in facts
        if fact.status == "verified"
        and fact.source_refs
        and fact.fact_type == target["kind"]
        and (
            (_canonical_medication(fact.value.get("name") or fact.value.get("text")) == target["name"])
            if target["kind"] == "medication"
            else any(alias in str(fact.value.get("name") or fact.value.get("text") or "") for alias in target["aliases"])
        )
    ]
    attributes = target.get("required_attributes") or {}
    attr_hits = 0
    attr_total = len(attributes)
    for fact in matching:
        attr_hits = max(
            attr_hits,
            sum(
                _norm_attr(key, fact.value.get(key)) == _norm_attr(key, value)
                for key, value in attributes.items()
            ),
        )
    return {
        "verified_hit": bool(matching),
        "verified_fact_count": len(matching),
        "attribute_matches": attr_hits,
        "attribute_total": attr_total,
    }


def _coverage_report(targets: list[dict[str, Any]], results: dict[str, dict[str, Any]], facts_by_engine: dict[str, list[GroundedFact]]) -> list[dict[str, Any]]:
    output = []
    for target in targets:
        row = {key: value for key, value in target.items() if key not in {"required_attributes", "aliases"}}
        row["required_attribute_count"] = len(target.get("required_attributes") or {})
        for engine in ("current", "langextract"):
            result = results.get(engine) or {}
            row[engine] = _target_matches(target, facts_by_engine.get(engine, [])) if result.get("status") == "completed" else {"verified_hit": False, "verified_fact_count": 0, "attribute_matches": 0, "attribute_total": len(target.get("required_attributes") or {})}
        output.append(row)
    return output


def _parser_comparison(case_key: str, path: Path) -> tuple[dict[str, Any], dict[str, Any], list[SourceUnit]]:
    legacy = _legacy_docx(path)
    candidate = parse_with_anydoc(path)
    manifest, document_ir, units = _ir_context(case_key, path, candidate)
    packet = (candidate.metadata or {}).get("native_document_packet") or {}
    source_items = [*(document_ir.get("blocks") or []), *(document_ir.get("table_cells") or [])]
    locatable = [item for item in source_items if item.get("serialized_char_start") is not None and item.get("serialized_char_end") is not None]
    serialized = str(packet.get("serialized_text") or "")
    located = sum(
        serialized[int(item["serialized_char_start"]): int(item["serialized_char_end"])] == str(item.get("text") or "")
        for item in locatable
    )
    return (
        {
            "case_key": case_key,
            "source_file_sha256": sha256_uri(path.read_bytes()),
            "legacy": _parse_summary(legacy),
            "candidate": _parse_summary(candidate),
            "document_ir": {
                "ir_hash": document_ir.get("ir_hash"),
                "block_count": document_ir.get("metrics", {}).get("block_count"),
                "table_count": document_ir.get("metrics", {}).get("table_count"),
                "cell_count": document_ir.get("metrics", {}).get("table_cell_count"),
                "page_semantics": document_ir.get("page_semantics"),
                "locator_roundtrip_rate": located / max(1, len(locatable)),
                "source_unit_count": len(units),
            },
        },
        document_ir,
        units,
    )


def _guideline_probe(path: Path, config_version: int, task_name: str) -> dict[str, Any]:
    parsed = parse_with_anydoc(path)
    manifest, document_ir, units = _ir_context("guideline", path, parsed)
    selected = [unit for unit in units if any(term in unit.text for term in ("建议", "监测", "适用", "推荐"))][:3]
    current, _current_facts = _run_engine(
        engine="current",
        case_key="guideline",
        document_ir=document_ir,
        units=selected,
        config_version=config_version,
        task_name=task_name,
        scope="guideline",
    )
    candidate, _candidate_facts = _run_engine(
        engine="langextract",
        case_key="guideline",
        document_ir=document_ir,
        units=selected,
        config_version=config_version,
        task_name=task_name,
        scope="guideline",
    )
    return {
        "source_file_sha256": sha256_uri(path.read_bytes()),
        "parser": _parse_summary(parsed),
        "document_ir": {"ir_hash": document_ir.get("ir_hash"), "source_unit_count": len(units)},
        "selected_unit_count": len(selected),
        "candidate": candidate,
        "current_engine": current,
    }


def run(
    output_prefix: Path,
    *,
    max_units_per_case: int = 12,
    task_name: str = "document_distillation_extract",
) -> dict[str, Any]:
    with get_conn() as conn:
        config_version = get_config_version(conn)
    cases = []
    for case_key in ("case-a", "case-b"):
        path = ROOT / "tasks/phase0/raw-doc-inputs" / f"{case_key}.docx"
        parser, document_ir, all_units = _parser_comparison(case_key, path)
        selected_units, targets = _select_units(case_key, all_units, max_units_per_case)
        results: dict[str, dict[str, Any]] = {}
        facts_by_engine: dict[str, list[GroundedFact]] = {}
        # Run the two engines separately so their coverage and receipts remain
        # directly comparable on the exact same source-unit selection.
        for engine in ("current", "langextract"):
            result, facts = _run_engine(
                engine=engine,
                case_key=case_key,
                document_ir=document_ir,
                units=selected_units,
                config_version=config_version,
                task_name=task_name,
            )
            results[engine] = result
            facts_by_engine[engine] = facts
        coverage = _coverage_report(targets, results, facts_by_engine)
        source_targets = [item for item in coverage if item.get("source_present")]
        cases.append({
            "case_key": case_key,
            "parser": parser,
            "selected_units": [{"unit_id": unit.unit_id, "text_hash": unit.text_hash, "structural_path": unit.locator.structural_path, "char_count": len(unit.text)} for unit in selected_units],
            "selected_unit_count": len(selected_units),
            "results": results,
            "target_coverage": coverage,
            "metrics": {
                "source_present_target_count": len(source_targets),
                "current_target_recall": sum(bool(item["current"]["verified_hit"]) for item in source_targets) / max(1, len(source_targets)),
                "langextract_target_recall": sum(bool(item["langextract"]["verified_hit"]) for item in source_targets) / max(1, len(source_targets)),
                "current_attribute_field_match_rate": sum(item["current"]["attribute_matches"] for item in source_targets) / max(1, sum(item["current"]["attribute_total"] for item in source_targets)),
                "langextract_attribute_field_match_rate": sum(item["langextract"]["attribute_matches"] for item in source_targets) / max(1, sum(item["langextract"]["attribute_total"] for item in source_targets)),
            },
        })
    guideline_path = ROOT / "docs/关于开展医疗质量安全核心制度相关指标信息化监测工作的通知-新.docx"
    report = {
        "schema_version": "grounded_document_real_comparison/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_mode": "deidentified_repo_phase0_fixtures",
        "model_route": task_name,
        "config_version": config_version,
        "default_switches_unchanged": {"non_pdf_parser_backend": "legacy", "grounded_extraction_engine": "current"},
        "cases": cases,
        "guideline_probe": _guideline_probe(guideline_path, config_version, task_name),
        "activation_decision": "not_ready",
        "activation_reasons": [
            "Phase-0 gold files are provisional seed artifacts, not final clinical expert sign-off",
            "comparison is bounded to selected source units, not full-document production coverage",
            "new capability defaults remain legacy/current",
        ],
    }
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    output_prefix.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_markdown(output_prefix.with_suffix(".md"), report)
    return report


def _write_markdown(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# 脱敏真实文档对照验收报告",
        "",
        f"生成时间：{report['generated_at']}",
        "",
        "范围：仓库内 Phase-0 脱敏病例 DOCX + 医疗质量通知 DOCX；只保存哈希、结构路径和统计，不保存原文。",
        "",
        "结论：真实文档对照已执行；本报告不授权激活，当前默认仍为 `legacy/current`。",
        "",
        "## 病例对照",
        "",
        "| 病例 | 选取单元 | 当前引擎 verified | 候选引擎 verified | 当前目标召回 | 候选目标召回 | 候选审计收据 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for case in report["cases"]:
        current = case["results"].get("current", {})
        candidate = case["results"].get("langextract", {})
        lines.append(
            f"| {case['case_key']} | {case['selected_unit_count']} | "
            f"{(current.get('summary') or {}).get('verified_count', 0)} | "
            f"{(candidate.get('summary') or {}).get('verified_count', 0)} | "
            f"{case['metrics']['current_target_recall']:.3f} | "
            f"{case['metrics']['langextract_target_recall']:.3f} | "
            f"{candidate.get('receipt_count', 0)} |"
        )
    lines.extend([
        "",
        "## 指南探针",
        "",
        "current 对 `guideline` scope 必须实际 fail closed；候选路径只验证接线、来源校验和审计收据，不以无金标准结果宣称质量提升。",
        "",
        f"- 候选状态：`{report['guideline_probe']['candidate'].get('status')}`",
        f"- 候选 verified：`{(report['guideline_probe']['candidate'].get('summary') or {}).get('verified_count', 0)}`",
        f"- 候选审计收据：`{report['guideline_probe']['candidate'].get('receipt_count', 0)}`",
        f"- current 状态：`{report['guideline_probe']['current_engine'].get('status')}`，错误码：`{(report['guideline_probe']['current_engine'].get('error') or {}).get('code', '')}`",
        "",
        "## 解释边界",
        "",
        "- 目标召回只针对本次选取且在原文中出现的金标准目标，不等于整份病历召回率。",
        "- Phase-0 gold 是 provisional seed，不是临床专家最终签字版。",
        f"- 候选调用通过现有 registry 的 `{report['model_route']}` 路由，未修改数据库路由。",
        "- 两个开关未改变；激活前仍需正式临床金标、完整文档覆盖、真实运行审计和安全/离线 Gate。",
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-prefix", default=str(ROOT / "tasks/grounded-document-real-comparison-2026-08-13"))
    parser.add_argument("--max-units-per-case", type=int, default=12)
    parser.add_argument(
        "--task-name",
        default="document_distillation_extract",
        help="Existing registry task route used by the candidate model; no DB route is changed.",
    )
    args = parser.parse_args()
    report = run(
        Path(args.output_prefix),
        max_units_per_case=max(1, min(20, args.max_units_per_case)),
        task_name=str(args.task_name),
    )
    print(json.dumps({
        "json": str(Path(args.output_prefix).with_suffix(".json")),
        "markdown": str(Path(args.output_prefix).with_suffix(".md")),
        "cases": [{"case_key": item["case_key"], "metrics": item["metrics"]} for item in report["cases"]],
        "guideline": report["guideline_probe"]["candidate"].get("status"),
        "activation_decision": report["activation_decision"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
