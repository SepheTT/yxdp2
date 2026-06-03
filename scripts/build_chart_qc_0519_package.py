#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import unicodedata
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from app.services.portable_method_package_contract import (
    build_checksums_manifest,
    compute_package_hash,
    sha256_uri,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_XLSX = Path(
    os.environ.get(
        "CHART_QC_0519_SOURCE_XLSX",
        "/Volumes/ryantt/Docs/重点病案质量评价系统-质控规则表.xlsx",
    )
)
BASE_PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0519_v1"

SHEET_NAME = "STD_EVALUATION_STANDARD-标准评价子表字"
SOURCE_WORKBOOK_NAME = "重点病案质量评价系统-质控规则表.xlsx"
PACKAGE_ID = "canonical-chart-qc-0519-package"
SKILL_CODE = "platform-chart-qc-0519-v1"
SKILL_NAME = "病历质控0519"
RULE_SET_ID = "chart_qc_0519_formal_rules_v1"
METHOD_VERSION = "chart-qc-0519-package-rules/v1.0.0"

NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "office_rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}

EVIDENCE_FIELDS = ["case_quote", "section_type", "page", "fact_path", "reference_rule"]
STATUS_ENUM = ["pass", "issue", "na", "insufficient_info", "skipped", "error"]
EXPECTED_RULE_CODES_0519 = [
    "1.1.1", "1.1.2", "1.1.3", "1.2.1", "1.2.2", "1.2.3", "1.3.1", "1.3.2", "1.3.3",
    "1.4.1", "1.4.2", "1.4.3", "1.5.1", "1.5.2", "1.5.3", "1.6.1", "1.6.2", "1.6.3",
    "1.7.1", "1.7.2", "1.7.3", "1.7.4", "1.8.1", "1.8.2", "1.8.3", "1.9.1", "1.9.2",
    "1.9.3", "1.10.1", "1.10.2", "1.10.3", "1.11.1", "1.11.2", "1.11.3", "2.1.1",
    "2.1.2", "2.1.3", "2.2.1", "2.2.2", "2.2.3", "2.3.1", "2.3.2", "2.3.3",
    "2.4.1", "2.4.2", "2.4.3", "2.5.1", "2.5.2", "2.6.1", "2.6.2", "2.7.1",
    "2.7.2", "2.8.1", "2.8.2", "2.8.3", "3.1.1", "3.1.2", "3.1.3", "3.1.4",
    "3.2.1", "3.2.2", "3.2.3", "3.3.1", "3.3.2", "3.3.3", "3.4.1", "3.4.2", "3.4.3",
]
EXPECTED_DEFAULT_PASS_COUNT = 26
EXPECTED_CHECK_RULE_COUNT = 42
FULL_RELEVANT_SECTION_CHECKPOINTS = frozenset({"1.1.1", "1.1.2", "1.3.3", "2.6.1"})

CHECK_FIELD_ROLE_PATTERNS: list[tuple[str, list[str]]] = [
    ("病案首页", ["cover_sheet", "administrative_summary"]),
    ("住院病案首页", ["cover_sheet", "administrative_summary"]),
    ("入院记录", ["admission_record", "history_and_physical"]),
    ("首次病程记录", ["initial_progress_note"]),
    ("术后首次病程记录", ["postoperative_initial_note"]),
    ("上级医师查房", ["attending_round_note"]),
    ("三级查房", ["attending_round_note"]),
    ("查房", ["attending_round_note", "daily_progress_note"]),
    ("病程记录-抢救记录", ["daily_progress_note", "resuscitation_note"]),
    ("抢救记录", ["resuscitation_note"]),
    ("病程", ["daily_progress_note"]),
    ("病程记录", ["daily_progress_note"]),
    ("出院记录", ["discharge_summary"]),
    ("24小时内入出院记录", ["discharge_summary"]),
    ("24小时内入院死亡记录", ["death_note", "discharge_summary"]),
    ("死亡记录", ["death_note"]),
    ("死亡病例讨论", ["death_discussion_note"]),
    ("疑难病例讨论", ["case_discussion_note"]),
    ("会诊记录单", ["consultation_note"]),
    ("会诊记录", ["consultation_note"]),
    ("手术安全核查表", ["surgical_safety_checklist"]),
    ("手术知情同意书", ["consent_form"]),
    ("输血知情同意书", ["consent_form"]),
    ("知情同意书", ["consent_form"]),
    ("麻醉术前访视", ["anesthesia_preop_visit"]),
    ("麻醉术后访视", ["anesthesia_postop_visit"]),
    ("麻醉记录单", ["anesthesia_record"]),
    ("麻醉记录", ["anesthesia_record"]),
    ("手术物品清点", ["surgical_count_sheet"]),
    ("手术记录", ["procedure_note"]),
    ("有创诊疗操作", ["invasive_procedure_note"]),
    ("术前讨论", ["preop_discussion_note"]),
    ("输血记录单", ["transfusion_nursing_note"]),
    ("输血护理记录", ["transfusion_nursing_note"]),
    ("输血病程记录", ["daily_progress_note", "transfusion_nursing_note"]),
    ("护理记录单", ["nursing_note", "critical_nursing_note"]),
    ("护理记录", ["nursing_note", "critical_nursing_note"]),
    ("体温单", ["nursing_temperature_sheet"]),
    ("检查检验报告单", ["diagnostic_report"]),
    ("检验检查记录单", ["diagnostic_report"]),
    ("检验检查报告", ["diagnostic_report"]),
    ("检验检查", ["diagnostic_report"]),
    ("检查检验", ["diagnostic_report"]),
    ("报告单", ["diagnostic_report"]),
    ("医嘱", ["orders"]),
]

SECTION_SELECTORS_BY_GROUP: dict[str, list[str]] = {
    "1.1": ["admission_record", "history_and_physical", "initial_progress_note"],
    "1.2": ["discharge_summary", "orders"],
    "1.3": ["admission_record", "discharge_summary", "initial_progress_note"],
    "1.4": ["invasive_procedure_note", "diagnostic_report"],
    "1.5": ["procedure_note", "preop_discussion_note", "consent_form", "surgical_safety_checklist", "anesthesia_record"],
    "1.6": ["daily_progress_note", "orders"],
    "1.7": ["orders", "daily_progress_note", "consent_form"],
    "1.8": ["nursing_note", "critical_nursing_note", "nursing_temperature_sheet"],
    "1.9": ["diagnostic_report"],
    "1.10": ["consultation_note"],
    "1.11": ["transfusion_nursing_note", "consent_form"],
    "2.1": ["admission_record", "initial_progress_note"],
    "2.2": ["attending_round_note"],
    "2.3": ["handoff_note"],
    "2.4": ["case_discussion_note", "consultation_note"],
    "2.5": ["resuscitation_note", "critical_nursing_note"],
    "2.6": ["death_note", "death_discussion_note"],
    "2.7": ["diagnostic_report", "orders", "anesthesia_record", "transfusion_nursing_note"],
    "2.8": ["diagnostic_report", "daily_progress_note"],
    "3.1": ["cover_sheet", "admission_record", "initial_progress_note", "discharge_summary", "orders", "diagnostic_report", "consent_form"],
    "3.2": ["admission_record", "initial_progress_note", "daily_progress_note"],
    "3.3": ["cover_sheet", "administrative_summary"],
    "3.4": ["consent_form"],
}

SELECTOR_STOP_TERMS = {
    "准确",
    "病案",
    "病历",
    "代码",
    "符合",
    "及时",
    "记录",
    "进行",
    "情况",
    "全面",
    "是否",
    "完整",
    "相关",
    "要求",
    "诊疗",
    "质量",
    "制度",
    "重点",
    "规则",
    "检查规则",
    "检查字段",
}

SELECTOR_CORE_TERMS = [
    "入院",
    "出院",
    "诊断",
    "操作",
    "手术",
    "治疗",
    "用药",
    "护理",
    "检验",
    "检查",
    "会诊",
    "输血",
    "查房",
    "交接班",
    "值班",
    "危急值",
    "知情告知",
    "抢救",
    "死亡",
    "疑难病例",
    "病程",
    "首页",
    "病历书写",
    "病历资料",
    "授权",
    "分级",
    "抗菌药物",
    "麻醉",
    "术前",
    "术后",
    "告知",
    "同意书",
    "医嘱",
    "护理记录",
    "体温单",
]


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json_bytes(value))


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value.rstrip() + "\n", encoding="utf-8")


def _load_base_json(rel_path: str) -> Any:
    return json.loads((BASE_PACKAGE_ROOT / rel_path).read_text(encoding="utf-8"))


def _selector_norm(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").casefold())


def _check_field_norm(value: Any) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    normalized = normalized.replace("“", "").replace("”", "").replace('"', "").replace("'", "")
    return re.sub(r"\s+", "", normalized).strip()


def _is_default_check_field(value: Any) -> bool:
    return _check_field_norm(value) == "默认符合"


def _dedupe_roles(roles: list[str]) -> list[str]:
    valid_roles = set(_section_keyword_seeds_by_role())
    result: list[str] = []
    seen: set[str] = set()
    for role in roles:
        role_text = str(role or "").strip()
        if not role_text or role_text in seen or role_text not in valid_roles:
            continue
        seen.add(role_text)
        result.append(role_text)
    return result


def _roles_from_check_field(value: Any) -> list[str]:
    normalized = _check_field_norm(value)
    roles: list[str] = []
    for pattern, mapped_roles in CHECK_FIELD_ROLE_PATTERNS:
        if _check_field_norm(pattern) in normalized:
            roles.extend(mapped_roles)
    return _dedupe_roles(roles)


def _inspection_scope(check_field: str, group_code: str, *, rule_code: str = "") -> dict[str, Any]:
    normalized = _check_field_norm(check_field)
    if _is_default_check_field(check_field):
        return {
            "check_field": check_field,
            "normalized_check_field": normalized,
            "default_pass": True,
            "scope_kind": "default_pass",
            "section_roles": [],
            "mapping_source": "xlsx_check_field_v1",
            "mapping_status": "default_pass",
        }
    if normalized == "全病历":
        return {
            "check_field": check_field,
            "normalized_check_field": normalized,
            "default_pass": False,
            "scope_kind": "all_chart",
            "section_roles": [],
            "mapping_source": "xlsx_check_field_v1",
            "mapping_status": "all_chart",
        }
    if str(rule_code).strip() == "2.6.1":
        return {
            "check_field": check_field,
            "normalized_check_field": normalized,
            "default_pass": False,
            "scope_kind": "document_roles",
            "section_roles": _dedupe_roles(["death_note", "death_discussion_note"]),
            "mapping_source": "xlsx_check_field_group_semantic_override_v1",
            "mapping_status": "mapped_2_6_1_death_discussion_override",
        }
    roles = _roles_from_check_field(check_field)
    if roles:
        return {
            "check_field": check_field,
            "normalized_check_field": normalized,
            "default_pass": False,
            "scope_kind": "document_roles",
            "section_roles": roles,
            "mapping_source": "xlsx_check_field_v1",
            "mapping_status": "mapped",
        }
    fallback_roles = _dedupe_roles(SECTION_SELECTORS_BY_GROUP.get(str(group_code), []))
    return {
        "check_field": check_field,
        "normalized_check_field": normalized,
        "default_pass": False,
        "scope_kind": "group_fallback",
        "section_roles": fallback_roles,
        "mapping_source": "xlsx_check_field_v1",
        "mapping_status": "fallback_group_selector",
    }


def _selector_terms_from_text(value: Any) -> list[str]:
    text = _selector_norm(value)
    terms: list[str] = []
    for term in SELECTOR_CORE_TERMS:
        if _selector_norm(term) in text:
            terms.append(term)
    for token in re.split(r"[，。、；;：:（）()\[\]【】\s/]+", text):
        token = token.strip()
        if 2 <= len(token) <= 8 and token not in SELECTOR_STOP_TERMS and not re.fullmatch(r"[0-9.]+", token):
            terms.append(token)
    for match in re.finditer(
        r"([\u4e00-\u9fff]{2,8})(记录|报告|医嘱|同意书|制度|管理|查房|会诊|护理|检验|检查|手术|操作)",
        text,
    ):
        terms.append(match.group(0))
        terms.append(match.group(1))
    return terms


@lru_cache(maxsize=1)
def _section_keyword_seeds_by_role() -> dict[str, list[str]]:
    schema = _load_base_json("source/section_schema.json")
    by_role: dict[str, list[str]] = {}
    for section in schema.get("sections") or []:
        if not isinstance(section, dict):
            continue
        keywords = [
            str(value)
            for value in [section.get("section_type"), *(section.get("keywords") or [])]
            if str(value or "").strip()
        ]
        for role in section.get("semantic_roles") or []:
            by_role.setdefault(str(role), [])
            by_role[str(role)].extend(keywords)
    return by_role


def _dedupe_selector_terms(values: list[str], *, limit: int = 24) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for raw in values:
        value = str(raw or "").strip()
        key = _selector_norm(value)
        if len(key) < 2 or key in SELECTOR_STOP_TERMS or key in seen:
            continue
        seen.add(key)
        terms.append(value)
        if len(terms) >= limit:
            break
    return terms


def _checkpoint_evidence_selectors(rule: dict[str, Any]) -> list[dict[str, Any]]:
    if rule.get("qc_lane") == "formal_qc" or rule.get("default_pass"):
        return []
    scope = rule.get("inspection_scope") if isinstance(rule.get("inspection_scope"), dict) else {}
    roles = list(scope.get("section_roles") or [])
    if str(rule.get("rule_code") or "").strip() in FULL_RELEVANT_SECTION_CHECKPOINTS:
        if not roles:
            return []
        return [
            {
                "type": "full_relevant_sections",
                "version": "checkpoint_full_relevant_sections_v1",
                "seed_source": "rule_table_scope_full_section_v1",
                "section_roles": roles,
                "max_sections": 4,
                "max_section_chars": 6000,
            }
        ]
    seed_terms: list[str] = []
    for key in ("rule_group_name", "rule_name", "trigger_condition", "check_field", "check_rule"):
        seed_terms.extend(_selector_terms_from_text(rule.get(key)))
    role_keywords = _section_keyword_seeds_by_role()
    for role in roles:
        seed_terms.extend(role_keywords.get(role, []))
    keywords = _dedupe_selector_terms(seed_terms)
    if not keywords and not roles:
        return []
    return [
        {
            "type": "keyword_window",
            "version": "checkpoint_snippets_v1",
            "seed_source": "rule_table_check_field_and_check_rule_v1",
            "keywords": keywords,
            "section_roles": roles,
            "max_snippets": 3,
        }
    ]


def _column_name_to_index(name: str) -> int:
    value = 0
    for char in name:
        value = value * 26 + (ord(char.upper()) - ord("A") + 1)
    return value


def _cell_text(cell: ET.Element, shared_strings: list[str]) -> str:
    raw = cell.find("main:v", NS)
    value = "" if raw is None else str(raw.text or "")
    if cell.attrib.get("t") == "s" and value:
        return shared_strings[int(value)]
    if cell.attrib.get("t") == "inlineStr":
        texts = [node.text or "" for node in cell.findall(".//main:t", NS)]
        return "".join(texts)
    return value


def _worksheet_target(zip_file: zipfile.ZipFile) -> str:
    workbook = ET.fromstring(zip_file.read("xl/workbook.xml"))
    rels = ET.fromstring(zip_file.read("xl/_rels/workbook.xml.rels"))
    rel_by_id = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in rels.findall("rel:Relationship", NS)
    }
    first_target = "worksheets/sheet1.xml"
    for sheet in workbook.findall("main:sheets/main:sheet", NS):
        if sheet.attrib.get("name") == SHEET_NAME:
            rel_id = sheet.attrib.get(f"{{{NS['office_rel']}}}id")
            if rel_id and rel_id in rel_by_id:
                return "xl/" + rel_by_id[rel_id].lstrip("/")
        rel_id = sheet.attrib.get(f"{{{NS['office_rel']}}}id")
        if rel_id and rel_id in rel_by_id:
            first_target = rel_by_id[rel_id]
    return "xl/" + first_target.lstrip("/")


def _read_xlsx_rows(path: Path) -> list[dict[str, str]]:
    with zipfile.ZipFile(path) as zf:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            shared_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for item in shared_root.findall("main:si", NS):
                shared_strings.append("".join(node.text or "" for node in item.findall(".//main:t", NS)))
        sheet_root = ET.fromstring(zf.read(_worksheet_target(zf)))
        raw_rows: list[dict[int, str]] = []
        for row in sheet_root.findall(".//main:sheetData/main:row", NS):
            values: dict[int, str] = {}
            for cell in row.findall("main:c", NS):
                ref = cell.attrib.get("r", "")
                col_name = "".join(char for char in ref if char.isalpha())
                if not col_name:
                    continue
                values[_column_name_to_index(col_name)] = _cell_text(cell, shared_strings).strip()
            raw_rows.append(values)
    if not raw_rows:
        return []
    headers = raw_rows[0]
    rows: list[dict[str, str]] = []
    for raw in raw_rows[1:]:
        row = {headers.get(index, f"COL{index}"): value for index, value in raw.items() if headers.get(index)}
        rows.append(row)
    return rows


def _safe_id(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "_", value).strip("_")


def _group_code(rule_code: str) -> str:
    parts = str(rule_code).split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else str(rule_code)


def _classify_rule(rule_code: str) -> tuple[str, str]:
    if str(rule_code).startswith("3."):
        return "形式质控", "formal_qc"
    if str(rule_code).startswith("2."):
        return "内涵质控", "core_system_qc"
    return "内涵质控", "content_qc"


def _requires_system_data(rule_code: str, rule_name: str) -> bool:
    if str(rule_code).startswith("2."):
        return True
    markers = ("10分钟", "24小时", "每周", "分级管理", "授权", "越权", "会诊制度", "处方授权")
    return any(marker in rule_name for marker in markers)


def _normalize_rows(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for row in rows:
        row_id = str(row.get("ID") or "").strip()
        code = str(row.get("CODE") or "").strip()
        source_name = str(row.get("NAME") or "").strip()
        if not row_id.isdigit() or not code or not source_name:
            continue
        group_code = _group_code(code)
        group_name = str(row.get("STD_EVALUATION_NAME") or "").strip()
        check_field = str(row.get("检查字段") or "").strip()
        check_rule = str(row.get("检查规则") or "").strip()
        default_pass = not bool(check_rule)
        inspection_scope = _inspection_scope(check_field, group_code, rule_code=code)
        if default_pass:
            inspection_scope = {
                **inspection_scope,
                "default_pass": True,
                "scope_kind": "default_pass",
                "section_roles": [],
                "mapping_source": "xlsx_blank_check_rule_v1",
                "mapping_status": "default_pass",
            }
        rule_requirement = check_rule or "检查规则为空，按 0519 规则配置默认符合"
        qc_category, qc_lane = _classify_rule(code)
        requires_system_data = _requires_system_data(code, check_rule)
        trigger_condition = (
            f"病历证据显示不符合规则 {code}。检查规则：{check_rule}"
            if check_rule
            else f"规则 {code} 检查规则为空，按配置默认符合。"
        )
        rule = {
            "source_row_id": row_id,
            "source_workbook": SOURCE_WORKBOOK_NAME,
            "source_sheet": SHEET_NAME,
            "source_columns": {
                "ID": row_id,
                "STD_EVALUATION_CODE": str(row.get("STD_EVALUATION_CODE") or "").strip(),
                "STD_EVALUATION_NAME": group_name,
                "CODE": code,
                "NAME": source_name,
                "检查字段": check_field,
                "检查规则": check_rule,
            },
            "rule_id": f"chart_qc_0519_rule_{_safe_id(code)}",
            "rule_code": code,
            "rule_name": rule_requirement,
            "rule_title": source_name,
            "source_name": source_name,
            "rule_requirement": rule_requirement,
            "rule_group_code": group_code,
            "rule_group_name": group_name,
            "parent_number": str(row.get("PARENT_NUMBER") or "").strip(),
            "qc_category": qc_category,
            "qc_lane": qc_lane,
            "severity": "一般缺陷",
            "risk_level": "medium",
            "deduct_points": 0,
            "scoring_source": "default_not_scored",
            "single_reject": False,
            "check_field": check_field,
            "check_rule": check_rule,
            "default_pass": default_pass,
            "inspection_scope": inspection_scope,
            "trigger_condition": trigger_condition,
            "evidence_required": True,
            "evidence_fields": EVIDENCE_FIELDS,
            "applicable_when": "病历中存在相关诊疗、文书或制度场景；通用病历要求在住院病历中默认适用。",
            "not_applicable_when": "病历明确不存在相关诊疗场景，且该规则不是住院病历通用必查项。",
            "missing_evidence_action": "insufficient_info",
            "requires_system_data": requires_system_data,
            "default_result_when_unjudged": "insufficient_info",
            "result_status_enum": STATUS_ENUM,
            "reference": f"{SOURCE_WORKBOOK_NAME} / {group_code} {group_name}",
            "rule_ref": f"0519规则{code}",
            "suggestion": f"请围绕「{group_name}」核对并补充/修正：{rule_requirement}",
        }
        if default_pass:
            rule["default_outcome"] = {
                "enabled": True,
                "status": "pass",
                "raw_result": "pass",
                "source": "rule_table_default",
                "reason": "规则表“检查规则”为空，按 0519 规则配置直接判定通过；本项未进行病历内容核查。",
                "conclusion": "默认符合（检查规则为空，未实际核查）",
                "confidence": None,
                "policy_source": "xlsx_blank_check_rule_default_pass_v1",
            }
        rules.append(rule)
    return rules


def _group_rules(rules: list[dict[str, Any]]) -> list[tuple[str, str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for rule in rules:
        grouped.setdefault(str(rule["rule_group_code"]), []).append(rule)
        names[str(rule["rule_group_code"])] = str(rule["rule_group_name"])
    return [(code, names[code], grouped[code]) for code in sorted(grouped, key=lambda c: [int(p) for p in c.split(".")])]


def _section_roles_for_group(group_code: str, group_rules: list[dict[str, Any]]) -> list[str]:
    roles: list[str] = []
    for rule in group_rules:
        scope = rule.get("inspection_scope") if isinstance(rule.get("inspection_scope"), dict) else {}
        roles.extend(str(role) for role in scope.get("section_roles") or [])
    roles.extend(SECTION_SELECTORS_BY_GROUP.get(group_code, []))
    return _dedupe_roles(roles)


def _section_selectors(group_code: str, group_rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    roles = _section_roles_for_group(group_code, group_rules)
    if not roles:
        return []
    return [
        {
            "by": "semantic_role",
            "display_name": f"{group_code}相关文书",
            "required": False,
            "values": roles,
        }
    ]


def _base_checkpoint(rule: dict[str, Any], *, source: str) -> dict[str, Any]:
    if rule.get("default_pass"):
        check_text = (
            f"{rule['qc_category']}规则 {rule['rule_code']}；"
            "规则表检查规则为空，本检查点按配置直接通过（未实际核查病历内容）。"
        )
    else:
        check_text = (
            f"{rule['qc_category']}规则 {rule['rule_code']}；"
            f"检查文书：{rule.get('check_field') or '未指定'}；"
            f"检查规则：{rule['rule_name']}"
        )
    checkpoint = {
        "id": rule["rule_code"],
        "check": check_text,
        "severity": rule["severity"],
        "source": source,
        "rule_id": rule["rule_id"],
        "rule_code": rule["rule_code"],
        "rule_name": rule["rule_name"],
        "rule_title": rule["rule_title"],
        "source_name": rule["source_name"],
        "rule_requirement": rule["rule_requirement"],
        "rule_group_code": rule["rule_group_code"],
        "rule_group_name": rule["rule_group_name"],
        "qc_category": rule["qc_category"],
        "qc_lane": rule["qc_lane"],
        "deduct_points": rule["deduct_points"],
        "scoring_source": rule["scoring_source"],
        "single_reject": rule["single_reject"],
        "trigger_condition": rule["trigger_condition"],
        "evidence_required": rule["evidence_required"],
        "evidence_fields": rule["evidence_fields"],
        "applicable_when": rule["applicable_when"],
        "not_applicable_when": rule["not_applicable_when"],
        "requires_system_data": rule["requires_system_data"],
        "source_row_id": rule["source_row_id"],
        "source_workbook": rule["source_workbook"],
        "rule_ref": rule["rule_ref"],
        "reference": rule["reference"],
        "suggestion": rule["suggestion"],
        "check_field": rule.get("check_field") or "",
        "check_rule": rule.get("check_rule") or "",
        "default_pass": bool(rule.get("default_pass")),
        "inspection_scope": rule.get("inspection_scope") or {},
    }
    if isinstance(rule.get("default_outcome"), dict):
        checkpoint["default_outcome"] = dict(rule["default_outcome"])
    selectors = _checkpoint_evidence_selectors(rule)
    if selectors:
        checkpoint["evidence_selectors"] = selectors
    return checkpoint


def _formal_rule_id(rule_code: str) -> str:
    return f"chart_qc_0519_formal_{_safe_id(rule_code)}"


def _formal_checkpoint_stub(rule: dict[str, Any]) -> dict[str, Any]:
    formal_rule_id = _formal_rule_id(str(rule["rule_code"]))
    checkpoint = _base_checkpoint(rule, source="formal_rules")
    checkpoint.update({
        "formal_rule_id": formal_rule_id,
        "formal_rules_ref": f"source/formal_rules.json#{formal_rule_id}",
        "deterministic_formal_qc": {
            "enabled": True,
            "engine": "document_field_hints_v1",
            "formal_rule_id": formal_rule_id,
            "unresolved_action": "insufficient_info",
        },
    })
    return checkpoint


def _full_formal_checkpoint(rule: dict[str, Any]) -> dict[str, Any]:
    formal_rule_id = _formal_rule_id(str(rule["rule_code"]))
    checkpoint = _base_checkpoint(rule, source="formal_rules")
    checkpoint["formal_rule_id"] = formal_rule_id
    checkpoint["formal_rules_ref"] = f"source/formal_rules.json#{formal_rule_id}"
    checkpoint["deterministic_formal_qc"] = {
        "enabled": True,
        "version": "2026-05-19-v1",
        "checker_type": "formal_qc",
        "engine": "document_field_hints_v1",
        "hint_source": "document_field_hints",
        "unresolved_action": "insufficient_info",
        "evidence_required": True,
        "formal_rule_id": formal_rule_id,
        "formal_rules_ref": f"source/formal_rules.json#{formal_rule_id}",
        "clinical_meaning_inference_allowed": False,
    }
    return checkpoint


def _reasoning_unit(group_code: str, group_name: str, group_rules: list[dict[str, Any]]) -> dict[str, Any]:
    checkpoints: list[dict[str, Any]] = []
    for rule in group_rules:
        if rule["qc_lane"] == "formal_qc":
            checkpoints.append(_formal_checkpoint_stub(rule))
        else:
            checkpoints.append(_base_checkpoint(rule, source="rules_0519"))
    lanes = sorted({str(rule["qc_lane"]) for rule in group_rules})
    return {
        "unit_id": f"chart_qc_0519_unit_{_safe_id(group_code)}",
        "unit_name": f"0519·{group_name}",
        "unit_type": "review",
        "method_version": METHOD_VERSION,
        "qc_category": "形式质控" if lanes == ["formal_qc"] else "内涵质控",
        "qc_lanes": lanes,
        "section_selectors": _section_selectors(group_code, group_rules),
        "fact_selectors": [
            {"alias": "诊断", "path": "patient_facts.diagnoses", "required": False},
            {"alias": "手术/操作", "path": "patient_facts.procedures", "required": False},
            {"alias": "用药", "path": "patient_facts.medications", "required": False},
            {"alias": "关键信息缺失", "path": "clinical_facts.missing_critical_info", "required": False},
        ],
        "evidence_plan": {
            "citation_policy": "require_for_fail",
            "intents": [group_name, "重点病案质量评价", "病历质控"],
            "max_chunks": 8,
            "query_templates": [f"重点病案质量评价 {group_name} 病历质控"],
        },
        "completion_policy": {
            "all_checkpoints_required": True,
            "allow_insufficient_info": True,
            "missing_evidence_action": "downgrade_to_insufficient",
        },
        "output_schema": {
            "schema_version": "v0",
            "type": "checklist_review",
            "citation_policy": "require_for_fail",
            "per_item": ["id", "result", "reasoning", "recommendation", "severity", "kb_query_hints"],
            "result_status_enum": STATUS_ENUM,
        },
        "system_template": (
            "你是一名病历质量评价专家，按照重点病案质量评价规则审核住院病历。"
            "只能根据病历原文、结构化事实和已绑定规范作出判断；不得猜测未出现内容。"
        ),
        "task_template": (
            f"请围绕「{group_name}」逐项执行检查点。"
            "必须只输出 JSON 对象，顶层格式为 {\"results\":[...]}。"
            "results 必须覆盖本批次所有检查点 id，不得新增 id。"
            "result 只能使用 pass、fail、insufficient_info、na。"
            "问题项必须在 reasoning 中写出最短必要病历原文依据；证据不足时返回 insufficient_info。"
        ),
        "policy_notes": (
            "0519规则来自《重点病案质量评价系统-质控规则表.xlsx》。"
            "严重程度、扣分、单项否决等字段在本版先采用保守默认值：一般缺陷、0分、不单项否决。"
            "调用方完整展示以 rule_code/rule_name/qc_category/qc_lane/status 为准。"
        ),
        "checkpoints": checkpoints,
    }


def _formal_rules(rules: list[dict[str, Any]]) -> dict[str, Any]:
    formal = [rule for rule in rules if rule["qc_lane"] == "formal_qc"]
    units = []
    for group_code, group_name, group_rules in _group_rules(formal):
        units.append(
            {
                "unit_id": f"chart_qc_0519_unit_{_safe_id(group_code)}",
                "unit_name": f"0519·{group_name}",
                "rule_count": len(group_rules),
                "rule_codes": [rule["rule_code"] for rule in group_rules],
            }
        )
    return {
        "schema_version": "chart-qc-formal-rules/v1",
        "rule_set_id": RULE_SET_ID,
        "source": {
            "kind": "xlsx",
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
            "source_file_hint": str(DEFAULT_SOURCE_XLSX),
        },
        "defaults": {
            "severity": "一般缺陷",
            "deduct_points": 0,
            "single_reject": False,
            "missing_evidence_action": "insufficient_info",
        },
        "units": units,
        "rules": [
            {
                "formal_rule_id": _formal_rule_id(str(rule["rule_code"])),
                "checkpoint_id": rule["rule_code"],
                "unit_id": f"chart_qc_0519_unit_{_safe_id(str(rule['rule_group_code']))}",
                "unit_name": f"0519·{rule['rule_group_name']}",
                "field": rule.get("check_rule") or rule["rule_name"],
                "check": f"形式质控规则 {rule['rule_code']}：{rule['rule_name']}",
                "severity": rule["severity"],
                "single_reject": rule["single_reject"],
                "source": "chart_qc_0519_xlsx",
                "rule_ref": rule["rule_ref"],
                "reference": rule["reference"],
                "suggestion": rule["suggestion"],
                "marker_version": "2026-05-19-v1",
                "checkpoint": _full_formal_checkpoint(rule),
                "execution": {
                    "engine": "document_field_hints_v1",
                    "hint_source": "document_field_hints",
                    "evidence_required": True,
                    "unresolved_action": "insufficient_info",
                    "review_to_fail_min_confidence": "medium",
                    "review_to_fail_reasons": ["empty_value", "placeholder_value", "missing_time_component"],
                    "unsafe_pass_reasons": ["value_present"],
                },
            }
            for rule in formal
        ],
    }


def _reasoning_schema(rules: list[dict[str, Any]], formal_rules: dict[str, Any]) -> dict[str, Any]:
    units = [_reasoning_unit(code, name, group_rules) for code, name, group_rules in _group_rules(rules)]
    formal_rule_count = len(formal_rules["rules"])
    formal_unit_count = len(formal_rules["units"])
    default_pass_count = sum(1 for rule in rules if rule.get("default_pass"))
    return {
        "schema_version": "reasoning_schema_v0",
        "schema_id": "chart_qc_0519_v1",
        "review_type": "chart_qc_case_review",
        "method_version": METHOD_VERSION,
        "max_parallel": 2,
        "reference_kb_titles": ["卫健委2025病历质控规范", "病历内涵质控规则"],
        "deterministic_hint_policy": {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "high",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
        },
        "evidence_selection_policy": {
            "enabled": True,
            "mode": "checkpoint_snippets_v1",
            "applies_to_qc_lanes": ["content_qc", "core_system_qc"],
            "max_snippets_per_checkpoint": 3,
            "snippet_window_chars": 520,
            "max_selected_chars_per_batch": 4200,
            "fallback_policy": "batch_section_text_when_any_checkpoint_misses",
            "trace_max_chars": 4000,
            "seed_source": "rule_table_check_field_and_check_rule_v1",
            "clinical_meaning_inference_allowed": False,
        },
        "default_outcome_policy": {
            "enabled": True,
            "directive_field": "checkpoint.default_outcome",
            "default_source": "rule_table_default",
            "checkpoint_count": default_pass_count,
            "result_semantics": "Rules with blank 检查规则 in the workbook emit pass without LLM; conclusion must remain distinguishable as 默认符合（检查规则为空，未实际核查）.",
        },
        "rule_catalog": {
            "source_file": "source/rules_0519.json",
            "rule_count": len(rules),
            "group_count": len(units),
            "rule_code_is_authoritative": True,
            "default_pass_count": default_pass_count,
            "check_rule_count": sum(1 for rule in rules if str(rule.get("check_rule") or "").strip()),
            "note": "Do not derive group identity from STD_EVALUATION_CODE because Excel stores 1.10 as numeric 1.1.",
        },
        "formal_rules": formal_rules,
        "formal_qc_deterministic_subset": {
            "schema_version": "chart-qc-formal-deterministic-subset/v2",
            "subset_id": "chart_qc_0519_formal_qc_v1",
            "rule_set_id": RULE_SET_ID,
            "checker_type": "formal_qc",
            "engine": "document_field_hints_v1",
            "hint_source": "document_field_hints",
            "execution_point": "run_reasoning_units.formal_rules_engine",
            "checkpoint_source_filter": "formal_rules",
            "formal_rules_file": "source/formal_rules.json",
            "compiled_formal_rules_file": "compiled/formal_rules.json",
            "checkpoint_count": formal_rule_count,
            "unit_count": formal_unit_count,
            "clinical_meaning_inference_allowed": False,
            "deterministic_when": "A compiled formal rule matches an evidence-backed document field hint.",
            "unresolved_action": "insufficient_info",
            "evidence_policy": "Deterministic findings must carry field-hint evidence; unresolved formal rules are emitted as insufficient_info without LLM fallback.",
            "marker_version": "2026-05-19-v1",
        },
        "reasoning_units": units,
    }


def _rules_payload(rules: list[dict[str, Any]]) -> dict[str, Any]:
    groups = [
        {
            "rule_group_code": code,
            "rule_group_name": name,
            "rule_count": len(group_rules),
            "qc_lanes": sorted({str(rule["qc_lane"]) for rule in group_rules}),
            "rule_codes": [rule["rule_code"] for rule in group_rules],
        }
        for code, name, group_rules in _group_rules(rules)
    ]
    return {
        "schema_version": "chart-qc-rule-catalog/v1",
        "catalog_id": "chart_qc_0519_rules_v1",
        "source": {
            "kind": "xlsx",
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
            "effective_rule_rows": len(rules),
            "default_pass_rows": sum(1 for rule in rules if rule.get("default_pass")),
            "check_rule_rows": sum(1 for rule in rules if str(rule.get("check_rule") or "").strip()),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "defaults": {
            "severity": "一般缺陷",
            "deduct_points": 0,
            "scoring_source": "default_not_scored",
            "single_reject": False,
            "missing_evidence_action": "insufficient_info",
            "result_status_enum": STATUS_ENUM,
            "default_outcome_source": "rule_table_default",
        },
        "groups": groups,
        "rules": rules,
    }


def _output_contract() -> dict[str, Any]:
    return {
        "schema_version": "chart-qc-output-contract/v1",
        "result_shape": "case_review_report",
        "public_full_result_field": "rule_results",
        "summary": "External callers should use rule_results for full rule display and actionable_findings for issue-only workflows. For 0519, internal insufficient_info outcomes are publicly projected as issue/result=0 because an unmatched or unprovable checkpoint is a QC problem.",
        "compatibility": {
            "actionable_findings": "issue/needs_plan only after 0519 public projection; internal raw diagnostics may still preserve insufficient_info",
            "findings": "compatibility alias of actionable_findings",
            "rule_results": "all checkpoint outcomes; pass/issue/na/skipped/error are public statuses, and internal insufficient_info is converted to issue with original_status preserved",
        },
        "rule_result_fields": {
            "evaluationId": "string; caller alias of rule_group_code, derived from CODE parent such as 1.10",
            "evaluationName": "string; caller alias of rule_group_name",
            "standardId": "string; caller alias of rule_code, original CODE from workbook",
            "standardName": "string; caller alias of rule_name, executable 检查规则 from workbook; blank 检查规则 rows use the default-pass label",
            "result": "1|0|NULL; pass=1, issue/needs_plan=0, na/skipped/error=NULL; internal insufficient_info is publicly exposed as issue=0 for 0519",
            "reason": "string; caller alias of rationale",
            "conclusion": "string; caller-facing status label",
            "standardOriginalId": "string; original workbook ID row value when available",
            "rule_id": "string",
            "rule_code": "string; original CODE from workbook",
            "rule_name": "string; executable 检查规则 from workbook; blank 检查规则 rows use the default-pass label",
            "rule_title": "string; original NAME from workbook, retained only as source/display title and not used as executable QC requirement",
            "rule_group_code": "string",
            "rule_group_name": "string",
            "qc_category": "形式质控|内涵质控",
            "qc_lane": "formal_qc|content_qc|core_system_qc",
            "severity": "string; default 一般缺陷",
            "deduct_points": "number; default 0",
            "single_reject": "boolean; default false",
            "status": "pass|issue|needs_plan|na|skipped|error; 0519 public projection maps internal insufficient_info to issue",
            "result_label": "string",
            "original_status": "string|null; present when a raw internal insufficient_info/insufficient outcome was publicly converted to issue",
            "conversion_policy": "string|null; chart_qc_0519_insufficient_as_issue_v1 when converted",
            "trigger_condition": "string",
            "applicable_when": "string",
            "not_applicable_when": "string",
            "evidence": "array<object>",
            "rationale": "string",
            "recommendation": "string",
        },
    }


def _rule_pack(rules: list[dict[str, Any]], formal_rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "clinical-rule-pack/v1",
        "rule_pack_id": "chart_qc_0519_v1",
        "review_type": "chart_qc_case_review",
        "dimensions": ["formal_qc", "content_qc", "core_system_qc"],
        "coverage_status": "xlsx_rule_catalog_plus_reasoning_units",
        "rule_schema": {
            "rule_code_source": "CODE",
            "rule_code_is_authoritative": True,
            "metadata_defaults": {
                "severity": "一般缺陷",
                "deduct_points": 0,
                "single_reject": False,
            },
        },
        "formal_qc_deterministic_subset": {
            "runtime_source_of_truth": "source/formal_rules.json",
            "rule_set_id": RULE_SET_ID,
            "checkpoint_count": len(formal_rules["rules"]),
            "unit_count": len(formal_rules["units"]),
            "rule_pack_runtime_enabled": True,
        },
        "rules": [
            {
                "rule_id": rule["rule_id"],
                "rule_code": rule["rule_code"],
                "rule_name": rule["rule_name"],
                "rule_title": rule["rule_title"],
                "rule_group_code": rule["rule_group_code"],
                "rule_group_name": rule["rule_group_name"],
                "qc_category": rule["qc_category"],
                "qc_lane": rule["qc_lane"],
                "severity": rule["severity"],
                "deduct_points": rule["deduct_points"],
                "single_reject": rule["single_reject"],
                "runtime_enabled": False,
                "runtime_source": "source/reasoning_schema.json",
                "default_pass": bool(rule.get("default_pass")),
            }
            for rule in rules
        ],
        "notes": [
            "0519 uses source/reasoning_schema.json as the runtime checklist.",
            "source/rules_0519.json keeps the original Excel CODE/NAME rows; executable rule_name is compiled from 检查规则.",
            "Rules with blank 检查规则 are emitted by runtime default_outcome with source=rule_table_default.",
            "source/output_contract.json documents the rule_results public projection expected by external callers.",
        ],
    }


def _compiled_dsl(rules: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "compiled-dsl/v1",
        "compiled_from": "source/rules_0519.json",
        "review_type": "chart_qc_case_review",
        "rules": [
            {
                "rule_id": rule["rule_id"],
                "rule_code": rule["rule_code"],
                "rule_name": rule["rule_name"],
                "rule_title": rule["rule_title"],
                "qc_lane": rule["qc_lane"],
                "runtime_source": "reasoning_schema",
            }
            for rule in rules
        ],
    }


def _runtime_bundle(reasoning_schema: dict[str, Any], rules_payload: dict[str, Any], output_contract: dict[str, Any]) -> dict[str, Any]:
    return {
        "bundle_type": "clinical_method_bundle",
        "schema_version": "clinical-method-runtime-bundle/v1",
        "clinical_intent": "基于重点病案质量评价系统规则，对住院病历 PDF 进行形式质控与内涵质控。",
        "logic_notes": "0519版保留每条规则的编号、分类和保守默认扣分/否决元数据；全量质控结果通过 rule_results 返回。",
        "reasoning_mode": "platform_prompt",
        "reasoning_schema": reasoning_schema,
        "rules_catalog": rules_payload,
        "output_contract": output_contract,
        "section_schema": _load_base_json("source/section_schema.json"),
        "facts_contract": _load_base_json("source/facts_contract.json"),
        "report_template": _report_template(),
        "skill_config": _skill_config(),
    }


def _authoring_bundle(reasoning_schema: dict[str, Any], rules_payload: dict[str, Any], output_contract: dict[str, Any]) -> dict[str, Any]:
    return {
        "bundle_type": "clinical_method_authoring_bundle",
        "schema_version": "clinical-method-authoring-bundle/v1",
        "source": "method_package",
        "authoring_status": "pilot",
        "reasoning_schema": reasoning_schema,
        "rules_catalog": rules_payload,
        "output_contract": output_contract,
        "section_schema": _load_base_json("source/section_schema.json"),
        "facts_contract": _load_base_json("source/facts_contract.json"),
    }


def _skill_config() -> dict[str, Any]:
    config = _load_base_json("source/skill_config.json")
    config["rule_asset_collection_id"] = "chart_qc_0519_rules_v1"
    config["required_case_views"] = ["patient_facts", "clinical_typing", "missing_critical_info"]
    config["ui_manifest"] = {
        "display_name": SKILL_NAME,
        "short_description": "重点病案质量评价：68条规则，区分形式质控、内涵质控和核心制度质控，并保留全量规则结果。",
        "empty_state_hint": "上传住院病历 PDF 后运行；调用方可用 rule_results 展示每条规则的质控结果。",
        "badges": ["病历质控", "0519", "形式+内涵", "rule_results"],
    }
    return config


def _report_template() -> dict[str, Any]:
    template = _load_base_json("source/report_template.json")
    template["template_id"] = "chart_qc_0519_v1"
    template["template_name"] = "重点病案质量评价0519审核报告模板 V1"
    template["header"]["title"] = "重点病案质量评价0519审核报告"
    template["footer_note"] = "本报告基于《重点病案质量评价系统-质控规则表.xlsx》生成；扣分、严重程度、单项否决字段在本版先采用保守默认值，需临床/管理方复核后再用于正式评分。"
    return template


def _input_contract() -> dict[str, Any]:
    return {
        "schema_version": "clinical-input-contract/v1",
        "input_kind": "case_pdf",
        "accepted_file_types": ["pdf"],
        "max_files_per_run": 1,
        "max_file_size_mb": 50,
        "requires_upload": True,
        "case_document": {
            "required": True,
            "semantic": "inpatient_medical_record_pdf",
            "deidentified_examples_only": True,
        },
        "disallowed_file_types": ["xlsx", "xls", "csv"],
    }


def _launch_contract() -> dict[str, Any]:
    return {
        "schema_version": "clinical-launch-contract/v1",
        "result_surface": "case_review_report",
        "needs_case_pdf": True,
        "accepts_file_types": ["pdf"],
        "max_files_per_run": 1,
        "needs_table_file": False,
        "external_output_fields": ["actionable_findings", "findings", "rule_results"],
    }


def _authoring_meta(source_path: Path) -> dict[str, Any]:
    return {
        "schema_version": "clinical-authoring-meta/v1",
        "authoring_source": "method_package",
        "method_owner": "clinical-platform",
        "clinical_owner": None,
        "pilot_status": "pilot",
        "source_rule_workbook": {
            "path_hint": str(source_path),
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
        },
        "materialized_skill_name": SKILL_NAME,
        "materialized_package_id": PACKAGE_ID,
    }


def _source_compile_hash(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path in (
        "source/rules_0519.json",
        "source/reasoning_schema.json",
        "source/output_contract.json",
        "source/check_field_mapping_audit.json",
    ):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[path])
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _skill_manifest(
    files: dict[str, bytes],
    *,
    package_hash: str = "sha256:pending",
    source_compile_hash: str = "sha256:pending",
) -> dict[str, Any]:
    return {
        "schema_version": "portable-skill-package/v2",
        "export_kind": "portable_method_package",
        "pack_format": "clinical_method_bundle",
        "export_mode": "portable",
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source_environment": {"app": "yxdp2", "runtime_contract_version": "v1"},
        "source_skill": {
            "skill_id": PACKAGE_ID,
            "skill_name": SKILL_NAME,
            "skill_code": SKILL_CODE,
            "skill_kind": "package",
            "domain_engine": "clinical",
            "capability_type": "chart_qc",
            "capability_family": "chart_qc",
            "execution_profile": "medical_strict",
            "source_of_truth": "xlsx_rule_workbook",
            "source_workbook": SOURCE_WORKBOOK_NAME,
        },
        "source_version": {
            "skill_version_id": "canonical-chart-qc-0519-package-v1",
            "version_label": "v1.0.0-package-rules",
            "method_version": METHOD_VERSION,
            "method_compile_hash": source_compile_hash,
            "is_published": False,
            "source_version_label": "重点病案质量评价系统-质控规则表-0519",
        },
        "method": {
            "method_type": "chart_qc_case_review",
            "review_type": "chart_qc_case_review",
            "product_id": "chart_qc_case_review",
            "runtime_adapter": "clinical_case",
            "capability_type": "chart_qc",
            "human_review_required": True,
        },
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
        },
        "files": [
            {"path": path, "sha256": sha256_uri(payload)}
            for path, payload in sorted(files.items())
            if path not in {"checksums.json", "skill.pkg.json"}
        ],
        "package_hash": package_hash,
    }


def _validate_rule_table_v2(rules: list[dict[str, Any]]) -> None:
    codes = [str(rule.get("rule_code") or "") for rule in rules]
    if codes != EXPECTED_RULE_CODES_0519:
        raise RuntimeError("0519 rule CODE set/order changed; rebuild requires an explicit migration decision")
    default_rules = [rule for rule in rules if rule.get("default_pass")]
    if len(default_rules) != EXPECTED_DEFAULT_PASS_COUNT:
        raise RuntimeError(
            f"expected {EXPECTED_DEFAULT_PASS_COUNT} 默认符合 rules, got {len(default_rules)}"
        )
    check_rule_rules = [rule for rule in rules if str(rule.get("check_rule") or "").strip()]
    if len(check_rule_rules) != EXPECTED_CHECK_RULE_COUNT:
        raise RuntimeError(
            f"expected {EXPECTED_CHECK_RULE_COUNT} rules with 检查规则, got {len(check_rule_rules)}"
        )
    default_with_rule = [
        str(rule.get("rule_code"))
        for rule in rules
        if rule.get("default_pass") and str(rule.get("check_rule") or "").strip()
    ]
    if default_with_rule:
        raise RuntimeError(
            "default-pass rules must have blank 检查规则: " + ", ".join(default_with_rule)
        )
    non_default_without_rule = [
        str(rule.get("rule_code"))
        for rule in rules
        if not rule.get("default_pass") and not str(rule.get("check_rule") or "").strip()
    ]
    if non_default_without_rule:
        raise RuntimeError(
            "non-default rules missing 检查规则: " + ", ".join(non_default_without_rule)
        )
    missing_check_field = [
        str(rule.get("rule_code"))
        for rule in rules
        if not str(rule.get("check_field") or "").strip()
    ]
    if missing_check_field:
        raise RuntimeError("rules missing 检查字段: " + ", ".join(missing_check_field))


def _check_field_mapping_audit(rules: list[dict[str, Any]]) -> dict[str, Any]:
    entries = []
    for rule in rules:
        scope = rule.get("inspection_scope") if isinstance(rule.get("inspection_scope"), dict) else {}
        entries.append({
            "rule_code": rule.get("rule_code"),
            "rule_name": rule.get("rule_name"),
            "rule_title": rule.get("rule_title"),
            "qc_lane": rule.get("qc_lane"),
            "check_field": rule.get("check_field"),
            "normalized_check_field": scope.get("normalized_check_field"),
            "default_pass": bool(rule.get("default_pass")),
            "check_rule_present": bool(str(rule.get("check_rule") or "").strip()),
            "scope_kind": scope.get("scope_kind"),
            "section_roles": scope.get("section_roles") or [],
            "mapping_status": scope.get("mapping_status"),
        })
    return {
        "schema_version": "chart-qc-0519-check-field-mapping-audit/v1",
        "source": {
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
            "mapping_source": "xlsx_check_field_v1",
            "default_pass_source": "xlsx_blank_check_rule_v1",
        },
        "summary": {
            "rule_count": len(entries),
            "default_pass_count": sum(1 for item in entries if item["default_pass"]),
            "check_rule_count": sum(1 for item in entries if item["check_rule_present"]),
            "fallback_group_selector_count": sum(
                1 for item in entries if item["mapping_status"] == "fallback_group_selector"
            ),
        },
        "entries": entries,
    }


def _build_files(source_path: Path) -> dict[str, bytes]:
    rows = _read_xlsx_rows(source_path)
    rules = _normalize_rows(rows)
    if len(rules) != 68:
        raise RuntimeError(f"expected 68 effective rules, got {len(rules)}")
    _validate_rule_table_v2(rules)

    formal_rules = _formal_rules(rules)
    compiled_formal_rules = {
        **formal_rules,
        "schema_version": "chart-qc-compiled-formal-rules/v1",
        "compiled_from": "source/formal_rules.json",
    }
    reasoning_schema = _reasoning_schema(rules, formal_rules)
    rules_payload = _rules_payload(rules)
    output_contract = _output_contract()

    files: dict[str, bytes] = {
        "SKILL.md": (
            f"# {SKILL_NAME}\n\n"
            "重点病案质量评价0519规则包。规则来源为 `重点病案质量评价系统-质控规则表.xlsx`，"
            "有效规则 68 条，按原始 `CODE` 保留编号，并区分形式质控、内涵质控和核心制度质控。\n\n"
            "本包采用保守默认评分元数据：严重程度=一般缺陷，扣分=0，单项否决=false。"
            "这些字段用于发布和调用方展示，不代表最终评分标准已经完成临床/管理确认。\n\n"
            "外部调用方完整展示应使用 `rule_results`；`actionable_findings` 只表示问题项/待处理项。"
            "0519 公开结果会将内部 raw insufficient_info 投影为 issue/result=0，并保留 original_status 供排障。\n"
        ).encode("utf-8"),
        "source/rules_0519.json": _json_bytes(rules_payload),
        "source/check_field_mapping_audit.json": _json_bytes(_check_field_mapping_audit(rules)),
        "source/output_contract.json": _json_bytes(output_contract),
        "source/formal_rules.json": _json_bytes(formal_rules),
        "compiled/formal_rules.json": _json_bytes(compiled_formal_rules),
        "source/reasoning_schema.json": _json_bytes(reasoning_schema),
        "compiled/runtime_bundle.json": _json_bytes(_runtime_bundle(reasoning_schema, rules_payload, output_contract)),
        "compiled/authoring_bundle.json": _json_bytes(_authoring_bundle(reasoning_schema, rules_payload, output_contract)),
        "compiled/compiled_dsl.json": _json_bytes(_compiled_dsl(rules)),
        "compiled/launch_contract.json": _json_bytes(_launch_contract()),
        "source/input_contract.json": _json_bytes(_input_contract()),
        "source/parser_preset.json": _json_bytes(_load_base_json("source/parser_preset.json")),
        "source/section_schema.json": _json_bytes(_load_base_json("source/section_schema.json")),
        "source/facts_contract.json": _json_bytes(_load_base_json("source/facts_contract.json")),
        "source/report_template.json": _json_bytes(_report_template()),
        "source/skill_config.json": _json_bytes(_skill_config()),
        "source/rule_pack.json": _json_bytes(_rule_pack(rules, formal_rules)),
        "source/authoring_meta.json": _json_bytes(_authoring_meta(source_path)),
        "source/known_limits.md": (
            "# Known Limits\n\n"
            "- 0519 规则来自 Excel 表，未包含正式扣分、严重程度、单项否决配置；本包先采用保守默认值。\n"
            "- Excel `检查规则` 为空的规则会以 `source=rule_table_default` 直出通过，并在结论中标注未实际核查。\n"
            "- 运行时质控要求以 Excel `检查规则` 为准；`NAME` 仅作为 `rule_title`/来源标题保留，不作为可执行判定规则。\n"
            "- Excel `检查字段` 到病历文书 role 的映射见 `source/check_field_mapping_audit.json`；未知映射只能回退到规则组既有 selectors。\n"
            "- `2.*` 核心制度类规则多依赖 HIS/医嘱/时间轴等系统数据；运行内部可保留 raw `insufficient_info` 供诊断，公开 0519 结果会投影为 `issue/result=0`。\n"
            "- `STD_EVALUATION_CODE` 在 Excel 中为数值字段，`1.10` 会显示为 `1.1`；规则编号必须以 `CODE` 为准。\n"
            "- 本包为可发布试点资产，正式评分前需要临床和质控管理方 signoff。\n"
        ).encode("utf-8"),
        "dependencies/capabilities.json": _json_bytes(
            {
                "schema_version": "package-capabilities/v1",
                "capabilities": ["chart_qc", "clinical_case", "case_pdf", "llm_reasoning", "rule_results_projection"],
                "non_capabilities": ["clinical_table_batch", "spreadsheet_input", "final_scoring_standard"],
            }
        ),
        "dependencies/kb_dependencies.json": _json_bytes(
            {
                **_load_base_json("dependencies/kb_dependencies.json"),
                "source_rule_workbook": SOURCE_WORKBOOK_NAME,
                "reason": "0519 rules are packaged from the source workbook; existing chart-QC KB titles are retained as optional reference evidence.",
            }
        ),
        "dependencies/runtime_dependencies.json": _json_bytes(_load_base_json("dependencies/runtime_dependencies.json")),
        "dependencies/package_dependency_report.json": _json_bytes(
            {
                "schema_version": "package-dependency-report/v1",
                "status": "ready",
                "blocking": [],
                "warnings": [
                    "正式扣分、严重程度和单项否决标准未在源表给出，当前使用保守默认值。",
                    "核心制度类规则可能需要系统数据；运行内部可保留 raw insufficient_info，公开 0519 结果投影为 issue/result=0。",
                ],
            }
        ),
        "examples/chart_qc_0519_sample_001.input.json": _json_bytes(
            {
                "schema_version": "clinical-example-input/v1",
                "example_id": "chart_qc_0519_sample_001",
                "input_kind": "case_pdf",
                "source_file_ref": "deidentified-inpatient-record.pdf",
                "deidentified": True,
                "expected_rule_count": len(rules),
            }
        ),
        "expected_outputs/chart_qc_0519_sample_001.expected.json": _json_bytes(
            {
                "schema_version": "clinical-expected-output/v1",
                "example_id": "chart_qc_0519_sample_001",
                "assertions": [
                    {
                        "assertion_id": "report_section_present_overview",
                        "kind": "report_section_present",
                        "args": {"section": "overview"},
                        "expected": True,
                    },
                    {
                        "assertion_id": "finding_count_non_negative",
                        "kind": "finding_count_at_least",
                        "args": {"finding_type": "issue"},
                        "expected": 0,
                    },
                ],
            }
        ),
        "signoff/clinical_signoff.json": _json_bytes(
            {
                "schema_version": "clinical-signoff/v1",
                "product_validation_status": "pending",
                "clinical_decision_status": "pending",
                "signed_by": None,
                "signed_at": None,
                "notes": "0519 rule catalog is generated from the workbook with conservative default scoring metadata.",
            }
        ),
    }
    source_compile_hash = _source_compile_hash(files)
    manifest = _skill_manifest(files, source_compile_hash=source_compile_hash)
    files["skill.pkg.json"] = _json_bytes(manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    package_hash = compute_package_hash(files)
    manifest = _skill_manifest(files, package_hash=package_hash, source_compile_hash=source_compile_hash)
    files["skill.pkg.json"] = _json_bytes(manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    return files


def write_package(source_path: Path, package_root: Path = PACKAGE_ROOT) -> dict[str, Any]:
    files = _build_files(source_path)
    if package_root.exists():
        shutil.rmtree(package_root)
    for rel_path, payload in files.items():
        target = package_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    rules_payload = json.loads(files["source/rules_0519.json"].decode("utf-8"))
    manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
    return {
        "package_root": str(package_root),
        "rule_count": len(rules_payload["rules"]),
        "group_count": len(rules_payload["groups"]),
        "formal_rule_count": sum(1 for rule in rules_payload["rules"] if rule["qc_lane"] == "formal_qc"),
        "content_rule_count": sum(1 for rule in rules_payload["rules"] if rule["qc_lane"] == "content_qc"),
        "core_system_rule_count": sum(1 for rule in rules_payload["rules"] if rule["qc_lane"] == "core_system_qc"),
        "default_pass_count": sum(1 for rule in rules_payload["rules"] if rule.get("default_pass")),
        "check_rule_count": sum(1 for rule in rules_payload["rules"] if str(rule.get("check_rule") or "").strip()),
        "package_hash": manifest["package_hash"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build chart_qc_0519_v1 method package from the 0519 rules workbook.")
    parser.add_argument("--source-xlsx", type=Path, default=DEFAULT_SOURCE_XLSX)
    parser.add_argument("--package-root", type=Path, default=PACKAGE_ROOT)
    args = parser.parse_args()
    if not args.source_xlsx.exists():
        raise SystemExit(f"source workbook not found: {args.source_xlsx}")
    report = write_package(args.source_xlsx, args.package_root)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
