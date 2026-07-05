from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook


REPO_ROOT = Path(__file__).resolve().parents[3]
ASSET_GOLDEN_DIR = REPO_ROOT / "backend" / "tests" / "fixtures" / "asset_v1a_golden"
LEGACY_BASELINE_PATH = ASSET_GOLDEN_DIR / "legacy_baseline.json"
PPI_REVIEW_TYPE = "ppi_medication_review"
PPI_PACKAGE_ROOT = (
    REPO_ROOT
    / "backend"
    / "app"
    / "chart_platform"
    / "method_packages"
    / "ppi_table_batch_v1"
)


def _write_five_dimension_ppi_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PPI明细"
    ws.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "诊断"])
    ws.append(["p-indication", "张三", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "头痛"])
    ws.append(["p-selection", "李四", "45岁", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流；肝功能不全"])
    ws.append(["p-dose", "王五", "45岁", "泮托拉唑钠肠溶片", "100mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-duplicate", "赵六", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-duplicate", "赵六", "45岁", "艾司奥美拉唑片", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-ddi", "钱七", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-ddi", "钱七", "45岁", "华法林片", "2.5mg", "qd", "口服", "房颤"])
    ws.append(["p-ok", "孙八", "45岁", "兰索拉唑肠溶片", "30mg", "qd", "口服", "胃食管反流"])
    wb.save(path)


def _write_pilot_dual_evidence_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PPI明细"
    ws.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "疗程", "诊断"])
    ws.append(["p-merge-1", "张三", "68", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "7天", "胃食管反流"])
    ws.append([None, None, None, "艾司奥美拉唑片", "20mg", "qd", "口服", "7天", "胃食管反流"])
    ws.append([None, None, None, "氯吡格雷片", "75mg", "qd", "口服", "30天", "冠心病"])
    ws.merge_cells("A2:A4")
    ws.merge_cells("B2:B4")
    ws.merge_cells("C2:C4")

    ws2 = wb.create_sheet("第二页")
    ws2.append(["导出时间", "2026-05-10"])
    ws2.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "疗程", "诊断"])
    ws2.append(["p-sheet-2", "李四", "62", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "5天", "消化性溃疡"])
    ws2.append(["p-sheet-2", "李四", "62", "华法林片", "2.5mg", "qd", "口服", "30天", "房颤"])
    wb.save(path)


def _state_from_workbook(path: Path, *, file_id: str, file_name: str) -> dict[str, Any]:
    from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
    from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

    sheet = parse_table_file(path, file_id=file_id, file_name=file_name, parser_preset={})
    patients, _metrics = build_table_patient_facts(sheet)
    rule_pack = json.loads((PPI_PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
    return {
        "table_patient_facts": patients,
        "skill_dsl_bundle": {
            PPI_REVIEW_TYPE: {
                "rules": rule_pack["rules"],
            },
        },
    }


def iter_fixture_states() -> Iterable[tuple[str, dict[str, Any]]]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        five_path = root / "ppi-five-dimension.xlsx"
        _write_five_dimension_ppi_workbook(five_path)
        yield (
            "five_dimension_matrix",
            _state_from_workbook(five_path, file_id="asset-golden-five", file_name=five_path.name),
        )

        pilot_path = root / "ppi-pilot-dual-evidence.xlsx"
        _write_pilot_dual_evidence_workbook(pilot_path)
        yield (
            "pilot_dual_evidence",
            _state_from_workbook(pilot_path, file_id="asset-golden-pilot", file_name=pilot_path.name),
        )


def normalize_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    volatile_keys = {
        "finding_id",
        "evidence_id",
        "created_at",
        "updated_at",
        "timestamp",
    }

    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                str(key): normalize(item)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
                if key not in volatile_keys
            }
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value

    normalized = [normalize(deepcopy(item)) for item in findings]
    return sorted(
        normalized,
        key=lambda item: (
            str(item.get("patient_id") or ""),
            str(item.get("rule_id") or ""),
            str(item.get("rule_group") or ""),
            str(item.get("finding_type") or ""),
        ),
    )


def build_legacy_baseline_payload() -> dict[str, Any]:
    from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine

    cases: dict[str, Any] = {}
    coverage: dict[str, list[str]] = {}
    for case_key, state in iter_fixture_states():
        findings, summary = run_ppi_rule_engine(state)
        normalized = normalize_findings(findings)
        cases[case_key] = {
            "summary": {
                "schema_version": summary.get("schema_version"),
                "patient_count": summary.get("patient_count"),
                "finding_count": summary.get("finding_count"),
            },
            "findings": normalized,
        }
        for finding in normalized:
            coverage.setdefault(str(finding.get("dimension") or ""), []).append(case_key)

    return {
        "schema_version": "asset_v1a_legacy_golden_v1",
        "description": "Legacy deterministic PPI engine baseline for knowledge asset v1a.",
        "coverage_matrix": {
            key: sorted(set(value))
            for key, value in sorted(coverage.items())
            if key
        },
        "cases": cases,
    }


def write_legacy_baseline(path: Path = LEGACY_BASELINE_PATH) -> dict[str, Any]:
    payload = build_legacy_baseline_payload()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload
