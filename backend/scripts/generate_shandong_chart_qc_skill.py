#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from dataclasses import dataclass
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _BACKEND_DIR.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.api.v1.chart_studio import publish_chart_skill  # noqa: E402
from app.core.database import dumps_json, execute, fetch_one, get_conn
from app.schemas.auth import CurrentUser  # noqa: E402
from app.services.clinical_method_bundle_service import (  # noqa: E402
    CLINICAL_CASE_RUNTIME_ADAPTER,
    build_clinical_method_bundle,
)
from app.services.document_section_service import load_section_preset, normalize_section_schema  # noqa: E402
from app.services.facts_contract_validator import validate_facts_contract  # noqa: E402
from app.services.kb_service import bind_existing_doc, create_kb_document  # noqa: E402
from app.services.skill_service import create_skill_version  # noqa: E402
from app.services.upload_service import register_copied_file  # noqa: E402


SOURCE_RULE_DOC = _REPO_ROOT / "docs" / "shengli" / "山东省病历形式质控规则库.md"
SOURCE_DOC_TITLE = "山东省病历书写与管理基本规范（2020年版）"
SECTION_PRESET_ID = "shandong_inpatient_cn_v1"
FACTS_CONTRACT_ID = "shandong_chart_qc_v1"
REPORT_TEMPLATE_ID = "shandong_chart_qc_v1"

SECTION_PRESET_PATH = _BACKEND_DIR / "app" / "chart_platform" / "presets" / "sections" / f"{SECTION_PRESET_ID}.json"
FACTS_CONTRACT_DIR = _BACKEND_DIR / "app" / "chart_platform" / "presets" / "facts_contracts" / FACTS_CONTRACT_ID
REPORT_TEMPLATE_PATH = _BACKEND_DIR / "app" / "chart_platform" / "presets" / "report_templates" / f"{REPORT_TEMPLATE_ID}.json"

GLOBAL_RULE_CODES = {f"{idx:04d}" for idx in range(1, 10)}
DEFAULT_GLOBAL_LLM_RULE_IDS = [
    "sd_required_sections_gate",
    "sd_cross_document_consistency",
    "sd_homepage_priority_rules",
    "sd_timeliness_chain",
    "sd_consent_chain",
]
SINGLE_REJECT_RULE_CODES = {
    "0001",
    "0010",
    "0016",
    "0031",
    "0033",
    "0044",
    "0046",
    "0049",
    "0052",
    "0053",
    "0057",
    "0058",
    "0059",
    "0060",
    "0061",
    "0062",
    "0063",
    "0064",
    "0065",
    "0073",
    "0074",
}


@dataclass
class GeneratedSkillResult:
    skill_id: str
    skill_name: str
    skill_code: str
    version_id: str
    version_label: str
    rule_count: int
    global_rule_count: int
    checklist_category_count: int
    facts_contract_warnings: list[dict[str, Any]]
    section_schema_id: str
    facts_contract_id: str
    report_template_id: str
    source_doc_id: str | None = None
    source_doc_bound: bool = False
    source_doc_reused: bool = False
    published: bool = False
    publish_warnings: list[str] | None = None

SECTION_LAYOUT: list[dict[str, Any]] = [
    {
        "section_type": "病案首页",
        "checklist_category": "病案首页",
        "semantic_roles": ["cover_sheet", "administrative_summary"],
        "keywords": ["病案首页", "病历首页", "住院病案首页", "出院病案首页"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "入院记录",
        "checklist_category": "入院记录",
        "semantic_roles": ["admission_record", "history_and_physical"],
        "keywords": ["入院记录", "住院记录", "入院病历"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "首次病程记录",
        "checklist_category": "首次病程记录",
        "semantic_roles": ["initial_progress_note"],
        "keywords": ["首次病程记录", "首次病程"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "术后首次病程记录",
        "checklist_category": "术后首次病程记录",
        "semantic_roles": ["postoperative_initial_note"],
        "keywords": ["术后首次病程记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "上级医师查房记录",
        "checklist_category": "上级医师查房记录",
        "semantic_roles": ["attending_round_note"],
        "keywords": ["主任医师查房", "副主任医师查房", "主治医师查房", "上级医师查房", "三级查房"],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "疑难病例讨论记录",
        "checklist_category": "疑难病例讨论记录",
        "semantic_roles": ["case_discussion_note"],
        "keywords": ["疑难病例讨论"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "会诊记录",
        "checklist_category": "会诊记录",
        "semantic_roles": ["consultation_note"],
        "keywords": ["会诊记录", "会诊意见", "会诊申请"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "抢救记录",
        "checklist_category": "抢救记录",
        "semantic_roles": ["resuscitation_note"],
        "keywords": ["抢救记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "有创诊疗操作记录",
        "checklist_category": "有创诊疗操作记录",
        "semantic_roles": ["invasive_procedure_note"],
        "keywords": ["有创诊疗操作记录", "穿刺记录", "置管记录", "胸腔穿刺", "腹腔穿刺", "腰椎穿刺", "骨髓穿刺"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "术前讨论及小结记录",
        "checklist_category": "术前讨论及小结记录",
        "semantic_roles": ["preop_discussion_note"],
        "keywords": ["术前小结", "术前讨论"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "麻醉术前访视记录",
        "checklist_category": "麻醉术前访视记录",
        "semantic_roles": ["anesthesia_preop_visit"],
        "keywords": ["麻醉术前访视"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "麻醉记录",
        "checklist_category": "麻醉记录",
        "semantic_roles": ["anesthesia_record"],
        "keywords": ["麻醉记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "麻醉术后访视记录",
        "checklist_category": "麻醉术后访视记录",
        "semantic_roles": ["anesthesia_postop_visit"],
        "keywords": ["麻醉术后访视"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "手术安全核查表",
        "checklist_category": "手术安全核查表",
        "semantic_roles": ["surgical_safety_checklist"],
        "keywords": ["手术安全核查表", "手术安全核查记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "手术物品清点记录",
        "checklist_category": "手术物品清点记录",
        "semantic_roles": ["surgical_count_sheet"],
        "keywords": ["手术物品清点记录", "器械清点记录", "敷料清点记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "手术记录",
        "checklist_category": "手术记录",
        "semantic_roles": ["procedure_note"],
        "keywords": ["手术记录", "手术操作记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "死亡病例讨论记录",
        "checklist_category": "死亡病例讨论记录",
        "semantic_roles": ["death_discussion_note"],
        "keywords": ["死亡病例讨论"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "死亡记录",
        "checklist_category": "死亡记录",
        "semantic_roles": ["death_note"],
        "keywords": ["死亡记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "出院记录",
        "checklist_category": "出院记录",
        "semantic_roles": ["discharge_summary"],
        "keywords": ["出院记录", "出院小结", "出院摘要"],
        "is_required": True,
        "is_multi_instance": False,
    },
    {
        "section_type": "知情同意书",
        "checklist_category": "知情同意书",
        "semantic_roles": ["consent_form"],
        "keywords": ["知情同意书", "手术同意书", "麻醉同意书", "输血治疗知情同意书", "特殊检查", "特殊治疗"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "体温单",
        "checklist_category": "体温单",
        "semantic_roles": ["nursing_temperature_sheet"],
        "keywords": ["体温单"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "病重（病危）患者护理记录",
        "checklist_category": "病重（病危）患者护理记录",
        "semantic_roles": ["critical_nursing_note"],
        "keywords": ["病重（病危）患者护理记录", "病危护理记录", "病重护理记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "输血护理记录",
        "checklist_category": "输血护理记录",
        "semantic_roles": ["transfusion_nursing_note"],
        "keywords": ["输血护理记录"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "血糖测量记录单",
        "checklist_category": "血糖测量记录单",
        "semantic_roles": ["glucose_sheet"],
        "keywords": ["血糖测量记录", "血糖记录单"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "交接班/转科/阶段小结",
        "checklist_category": "交接班/转科/阶段小结",
        "semantic_roles": ["handoff_note"],
        "keywords": ["交班记录", "接班记录", "转出记录", "转入记录", "阶段小结"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "日常病程记录",
        "checklist_category": "日常病程记录",
        "semantic_roles": ["daily_progress_note"],
        "keywords": ["日常病程记录", "病程记录", "病程录"],
        "is_required": True,
        "is_multi_instance": True,
    },
    {
        "section_type": "医嘱单",
        "checklist_category": "医嘱单",
        "semantic_roles": ["orders"],
        "keywords": ["医嘱单", "长期医嘱", "临时医嘱"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "检查检验报告",
        "checklist_category": "检查检验报告",
        "semantic_roles": ["diagnostic_report"],
        "keywords": ["检查报告", "检验报告", "报告单", "病理报告", "超声", "心电图", "CT", "MRI", "内镜"],
        "is_required": False,
        "is_multi_instance": True,
    },
    {
        "section_type": "住院个人信息确认单",
        "checklist_category": None,
        "semantic_roles": ["administrative_confirmation"],
        "keywords": ["个人信息确认", "住院信息确认", "患者信息确认"],
        "is_required": False,
        "is_multi_instance": False,
    },
    {
        "section_type": "护理记录",
        "checklist_category": None,
        "semantic_roles": ["nursing_note"],
        "keywords": ["护理记录", "护理单"],
        "is_required": False,
        "is_multi_instance": True,
    },
]


def _slug_category(value: str) -> str:
    mapping = {
        "病案首页": "binganshouye",
        "入院记录": "ruyuanjilu",
        "首次病程记录": "shoucibingcheng",
        "术后首次病程记录": "shuhoushouci",
        "上级医师查房记录": "shangjichafang",
        "疑难病例讨论记录": "yinantao_lun",
        "交接班/转科/阶段小结": "jiaojieban",
        "会诊记录": "huizhenjilu",
        "抢救记录": "qiangjiujilu",
        "有创诊疗操作记录": "youchuangcaozuo",
        "术前讨论及小结记录": "shuqiantao_lun",
        "手术记录": "shoushujilu",
        "麻醉术前访视记录": "mazuiqianfangshi",
        "麻醉记录": "mazuijilu",
        "手术安全核查表": "shoushuanquanhecha",
        "麻醉术后访视记录": "mazuihoufangshi",
        "出院记录": "chuyuanjilu",
        "死亡记录": "siwangjilu",
        "死亡病例讨论记录": "siwangtaolun",
        "知情同意书": "zhiqingtongyi",
        "医嘱单": "yizhudan",
        "检查检验报告": "jianchabaogao",
        "体温单": "tiwendan",
        "病重（病危）患者护理记录": "weizhonghulijilu",
        "手术物品清点记录": "shoushuqingdian",
        "输血护理记录": "shuxuehuli",
        "血糖测量记录单": "xuetangjilu",
    }
    return mapping.get(value, re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "section")


def _parse_rules(text: str) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    current_heading = ""
    current_lines: list[str] = []
    current_rule_heading = ""

    def flush() -> None:
        nonlocal current_lines, current_rule_heading
        if not current_lines:
            return
        block = "\n".join(current_lines)
        first = current_lines[0]
        match = re.match(r"^### 规则\s*(\d+)：(.+)$", first)
        if not match:
            current_lines = []
            return

        def extract(label: str) -> str:
            item_match = re.search(rf"- \*\*{label}\*\*：(.*)", block)
            return item_match.group(1).strip() if item_match else ""

        rules.append(
            {
                "code": match.group(1),
                "title": match.group(2).strip(),
                "heading": current_rule_heading,
                "rule_type": extract("规则类型"),
                "description": extract("规则描述"),
                "field": extract("检查字段"),
                "condition": extract("检查条件"),
                "suggestion": extract("整改建议"),
            }
        )
        current_lines = []

    for line in text.splitlines():
        if line.startswith("## "):
            current_heading = line[3:].strip()
        if line.startswith("### 规则 "):
            flush()
            current_rule_heading = current_heading
            current_lines = [line]
            continue
        if current_lines:
            current_lines.append(line)
    flush()
    return rules


def _category_for_rule(rule_code: str) -> str | None:
    code = int(rule_code)
    if code in range(10, 16):
        return "病案首页"
    if code in range(16, 31):
        return "入院记录"
    if code in (31, 32):
        return "首次病程记录"
    if code in (33, 34):
        return "上级医师查房记录"
    if code in range(35, 39):
        return "日常病程记录"
    if code == 39:
        return "疑难病例讨论记录"
    if code == 40:
        return "交接班/转科/阶段小结"
    if code in range(41, 44):
        return "会诊记录"
    if code in (44, 45):
        return "抢救记录"
    if code in (46, 47):
        return "有创诊疗操作记录"
    if code == 48:
        return "术前讨论及小结记录"
    if code in (49, 50, 56):
        return "手术记录"
    if code == 51:
        return "麻醉术前访视记录"
    if code == 52:
        return "麻醉记录"
    if code == 53:
        return "手术安全核查表"
    if code == 54:
        return "术后首次病程记录"
    if code == 55:
        return "麻醉术后访视记录"
    if code in (57, 58):
        return "出院记录"
    if code == 59:
        return "死亡记录"
    if code == 60:
        return "死亡病例讨论记录"
    if code in range(61, 67):
        return "知情同意书"
    if code in range(67, 70):
        return "医嘱单"
    if code in range(70, 72):
        return "检查检验报告"
    if code == 72:
        return "体温单"
    if code == 73:
        return "病重（病危）患者护理记录"
    if code == 74:
        return "手术物品清点记录"
    if code == 75:
        return "输血护理记录"
    if code == 76:
        return "血糖测量记录单"
    return None


def _build_section_schema() -> dict[str, Any]:
    base = load_section_preset("inpatient_cn_base_v1")
    batch_keys = dict(base.get("batch_category_keys") or {})
    for item in SECTION_LAYOUT:
        category = item.get("checklist_category")
        if isinstance(category, str) and category:
            batch_keys.setdefault(category, _slug_category(category))
    schema = {
        "schema_id": SECTION_PRESET_ID,
        "schema_name": "山东省住院病历形式质控切分方案 V1",
        "dedupe_window_chars": base.get("dedupe_window_chars") or 50,
        "short_section_merge_threshold_chars": base.get("short_section_merge_threshold_chars") or 200,
        "max_sections_per_batch": base.get("max_sections_per_batch") or 3,
        "batch_category_keys": batch_keys,
        "sections": SECTION_LAYOUT,
    }
    return normalize_section_schema(schema)


def _format_check_text(rule: dict[str, Any]) -> str:
    pieces: list[str] = []
    description = str(rule.get("description") or "").strip()
    condition = str(rule.get("condition") or "").strip()
    if description:
        pieces.append(description)
    if condition:
        pieces.append(f"触发条件：{condition}")
    return "；".join(pieces).strip()


def _field_label(rule: dict[str, Any]) -> str:
    field = str(rule.get("field") or "").strip() or str(rule.get("title") or "").strip()
    if rule["code"] in SINGLE_REJECT_RULE_CODES or "单项否决" in str(rule.get("title") or ""):
        return f"【单项否决】{field}"
    if "高权重" in str(rule.get("title") or ""):
        return f"【高权重】{field}"
    return field


def _build_checklist_item(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": f"SD-{rule['code']}",
        "group": str(rule.get("rule_type") or "规范性"),
        "field": _field_label(rule),
        "check": _format_check_text(rule),
        "rule_ref": f"规则{rule['code']}",
        "rule_source": SOURCE_DOC_TITLE,
        "result": None,
        "evidence": None,
        "detail": None,
        "suggestion": str(rule.get("suggestion") or "").strip(),
        "single_reject": rule["code"] in SINGLE_REJECT_RULE_CODES,
        "source_heading": str(rule.get("heading") or "").strip(),
    }


def _build_facts_contract(rules: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rule in rules:
        category = _category_for_rule(rule["code"])
        if category:
            grouped[category].append(rule)

    checklists: dict[str, dict[str, Any]] = {}
    for item in SECTION_LAYOUT:
        category = item.get("checklist_category")
        if not isinstance(category, str) or not category:
            continue
        rules_for_category = grouped.get(category, [])
        if not rules_for_category:
            continue
        checklist = {
            "section_type": item["section_type"],
            "description": f"依据《{SOURCE_DOC_TITLE}》整理的 {category} 形式质控检查表",
            "source_document": str(SOURCE_RULE_DOC.relative_to(_REPO_ROOT)),
            "items": [_build_checklist_item(rule) for rule in rules_for_category],
        }
        checklists[category] = checklist

    outputs = []
    for item in SECTION_LAYOUT:
        category = item.get("checklist_category")
        if not isinstance(category, str) or not category or category not in checklists:
            continue
        outputs.append(
            {
                "section_type": item["section_type"],
                "checklist_category": category,
                "result_file_key": _slug_category(category),
                "checklist": checklists[category],
            }
        )

    facts_contract = {
        "contract_id": FACTS_CONTRACT_ID,
        "contract_name": "山东省住院病历形式质控事实契约 V1",
        "source_schema_id": SECTION_PRESET_ID,
        "required_facts": [
            "scan_summary",
            "section_batches",
            "section_level_results",
            "not_identified_in_file",
            "completeness_warnings",
        ],
        "fact_groups": [
            {
                "key": "document_structure",
                "label": "文书结构识别",
                "required_outputs": ["scan_summary", "not_identified_in_file"],
            },
            {
                "key": "section_checklists",
                "label": "分段质控结果",
                "required_outputs": ["section_batches", "section_level_results"],
            },
            {
                "key": "report_quality",
                "label": "报告完整性校验",
                "required_outputs": ["completeness_warnings"],
            },
        ],
        "enabled_extensions": ["document_structure_facts_v1"],
        "section_result_contract": {
            "mode": "batch_section_results",
            "required_keys": ["section_index", "instance_name", "total", "pass_ids", "na_ids", "fails"],
            "fail_item_keys": ["id", "evidence", "detail"],
            "evidence_max_chars": 20,
            "detail_max_chars": 30,
        },
        "outputs": outputs,
    }
    return facts_contract, checklists


def _build_report_template() -> dict[str, Any]:
    return {
        "template_id": REPORT_TEMPLATE_ID,
        "template_name": "山东省住院病历形式质控审核报告模板 V1",
        "format": "markdown",
        "output_path": "/output/report.md",
        "header": {
            "title": "山东省住院病历形式质控审核报告",
            "patient_name_cli_arg": "--patient-name",
        },
        "metrics": [
            {"key": "total_items", "label": "检查项目总数"},
            {"key": "pass_count", "label": "合格项"},
            {"key": "fail_count", "label": "不合格项"},
            {"key": "na_count", "label": "不适用"},
            {"key": "missing_required_count", "label": "未识别到的必需文书"},
            {"key": "issue_total", "label": "问题总数", "highlight": True},
        ],
        "sections": [
            {"key": "overview", "title": "一、审核概览", "kind": "metrics_table"},
            {"key": "missing_required_documents", "title": "二、当前文件中未识别到的必需文书", "kind": "missing_required_table"},
            {"key": "finding_details", "title": "三、质控问题明细", "kind": "grouped_issue_tables"},
            {"key": "completeness_warnings", "title": "四、审核完整性警告", "kind": "warnings_list"},
            {"key": "detected_documents", "title": "五、已识别文书清单", "kind": "sections_table"},
        ],
        "severity_order": ["严重缺陷", "一般缺陷", "提示"],
        "severity_rules": [
            {"field_contains": ["【单项否决】"], "severity": "严重缺陷"},
            {"field_contains": ["签名"], "detail_any": ["缺失", "为空", "空白", "未签"], "severity": "严重缺陷"},
            {"field_contains": ["主要诊断"], "severity": "严重缺陷"},
            {"detail_any": ["不一致"], "severity": "严重缺陷"},
        ],
        "footer_note": "本报告基于《山东省病历书写与管理基本规范（2020年版）》生成。平台先进行文书结构识别，再按山东省规则库逐项审核；最终结论仍建议结合临床实际复核。",
    }


def _build_logic_notes() -> str:
    return (
        "本 skill 基于《山东省病历书写与管理基本规范（2020年版）》与《山东省病历形式质控规则库》整理，"
        "用于住院病历形式质控。运行时先按文书结构切分，再对病案首页、入院记录、首次病程、上级医师查房、"
        "会诊、抢救、手术/麻醉、知情同意、医嘱、检查检验、护理等文书逐项审核。"
        "默认采用“确定性优先 + 少量全文级 LLM 复核”的轻量混合模式："
        "分段 checklist 先依赖结构化字段提示与文书切分结果完成大部分判定，"
        "仅对必需文书缺失、跨文书一致性、首页高权重字段、关键时限链条和知情同意链条"
        "保留全文级复核。判定时坚持“宁可不判，也不误判；缺失即问题；无证据不下结论；"
        "不得推测或脑补未出现内容”的原则。"
    )


def _build_authoring_meta(rules: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "preset_bundle_id": FACTS_CONTRACT_ID,
        "preset_refs": {
            "section_schema_id": SECTION_PRESET_ID,
            "facts_contract_id": FACTS_CONTRACT_ID,
            "report_template_id": REPORT_TEMPLATE_ID,
        },
        "local_policy_notes": (
            f"规则来源：{SOURCE_DOC_TITLE}；源文件：{SOURCE_RULE_DOC.relative_to(_REPO_ROOT)}。"
            "当前采用轻量混合模式：保留全部分段 checklist 单元，"
            "仅将高价值全文复核规则编译为 LLM 单元；"
            "单项否决规则优先升级为严重缺陷。"
        ),
        "source_document_title": SOURCE_DOC_TITLE,
        "source_document_path": str(SOURCE_RULE_DOC.relative_to(_REPO_ROOT)),
        "single_reject_rules": [f"规则{code}" for code in sorted(SINGLE_REJECT_RULE_CODES)],
        "rule_count": len(rules),
    }


def _build_skill_config() -> dict[str, Any]:
    return {
        "clinical_domains": ["chart_qc"],
        "required_case_views": ["patient_facts", "clinical_typing", "missing_critical_info"],
        "required_assets": [],
        "run_contract": {
            "needs_case": True,
            "supports_case_upload": True,
            "needs_data_source": False,
            "needs_kb_selector": False,
            "needs_rule_selector": False,
        },
        "derived_views": {
            "enabled": True,
            "optional_views": ["clinical_phase_draft"],
            "persistence": "run_local",
        },
        "evidence_policy": {
            "priority": ["case_chunk"],
        },
        "ui_manifest": {
            "display_name": "省里病历质控",
            "short_description": "按山东省住院病历形式质控规则库逐项审核病例文书。",
            "badges": ["病例分析", "山东省", "形式质控", "规则驱动"],
            "empty_state_hint": "请选择住院病历后运行，系统会按山东省规则库分段审核并生成质控报告。",
        },
    }


def _checkpoint_severity(item: dict[str, Any]) -> str:
    field = str(item.get("field") or "")
    if bool(item.get("single_reject")) or "单项否决" in field:
        return "严重缺陷"
    if "高权重" in field:
        return "严重缺陷"
    return "一般缺陷"


def _build_category_unit(
    *,
    section_def: dict[str, Any],
    checklist: dict[str, Any],
) -> dict[str, Any]:
    category = str(section_def.get("checklist_category") or section_def.get("section_type") or "未命名规则组")
    semantic_roles = [
        str(role).strip()
        for role in (section_def.get("semantic_roles") or [])
        if str(role).strip()
    ]
    section_selectors: list[dict[str, Any]] = []
    if semantic_roles:
        section_selectors.append(
            {
                "by": "semantic_role",
                "values": semantic_roles,
                "required": bool(section_def.get("is_required")),
                "display_name": category,
            }
        )

    checkpoints: list[dict[str, Any]] = []
    for item in checklist.get("items") or []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "").strip()
        check = str(item.get("check") or "").strip()
        suggestion = str(item.get("suggestion") or "").strip()
        checkpoint_text = "；".join(
            part for part in (
                field,
                check,
                f"整改建议：{suggestion}" if suggestion else "",
            )
            if part
        ).strip()
        checkpoints.append(
            {
                "id": str(item.get("id") or "").strip(),
                "check": checkpoint_text,
                "severity": _checkpoint_severity(item),
                "source": "shandong_checklist",
                "rule_ref": str(item.get("rule_ref") or "").strip(),
                "reference": str(item.get("source_heading") or item.get("rule_source") or "").strip(),
                "field": field,
                "group": str(item.get("group") or "").strip(),
                "suggestion": suggestion,
                "single_reject": bool(item.get("single_reject")),
            }
        )

    return {
        "unit_id": f"sd_unit_{_slug_category(category)}",
        "unit_name": category,
        "unit_type": "review",
        "section_selectors": section_selectors,
        "fact_selectors": [
            {"path": "patient_facts.diagnoses", "required": False, "alias": "当前诊断"},
            {"path": "patient_facts.procedures", "required": False, "alias": "手术/操作"},
            {"path": "clinical_facts.missing_critical_info", "required": False, "alias": "关键信息缺失"},
        ],
        "evidence_plan": {
            "intents": [category, "山东省病历形式质控"],
            "query_templates": [f"山东省 {category} 病历 形式质控 规则"],
            "max_chunks": 8,
            "citation_policy": "require_for_fail",
        },
        "checkpoints": checkpoints,
        "system_template": (
            "你是一名病历形式质控专家，严格依据山东省住院病历书写规范审核当前文书。"
            "只能根据病历原文作出判断，不得猜测未出现内容。"
        ),
        "task_template": (
            f"请围绕「{category}」逐项执行检查点。"
            "若当前病例不存在该类情形且该检查点不适用，可返回 [na]；"
            "若病历没有提供足够原文依据，不得硬判，返回 [insufficient]。"
        ),
        "policy_notes": (
            f"规则来源：{SOURCE_DOC_TITLE}。"
            "对单项否决、高权重字段、签名和时限问题要格外谨慎；"
            "只有在病历原文中存在明确事实依据时，才可返回 [issue] 或 [pass]。"
        ),
        "output_schema": {
            "schema_version": "v0",
            "type": "checklist_review",
            "per_item": ["result", "evidence", "detail", "severity"],
            "citation_policy": "require_for_fail",
        },
        "completion_policy": {
            "all_checkpoints_required": True,
            "allow_insufficient_info": True,
            "missing_evidence_action": "downgrade_to_insufficient",
        },
        "import_meta": {
            "import_kind": "quality_standard",
            "standard_name": SOURCE_DOC_TITLE,
            "standard_key": "shandong_chart_qc_v1",
            "source_format": "generated",
            "category": category,
            "replace_key": f"quality_standard::shandong_chart_qc_v1::{category}",
        },
    }


def _build_global_rule_unit(
    *,
    rule: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    checkpoint_text = "；".join(
        part
        for part in (
            str(rule.get("checkpoint") or "").strip(),
            f"触发条件：{str(rule.get('condition') or '').strip()}",
            f"输出动作：{str(rule.get('action') or '').strip()}",
        )
        if part and not part.endswith("：")
    )
    severity = "严重缺陷" if str(rule.get("severity") or "").strip().lower() == "high" else "一般缺陷"
    rule_id = str(rule.get("rule_id") or f"sd_global_{index + 1}")
    checkpoint_label = str(rule.get("checkpoint") or f"全局复核 {index + 1}").strip()
    return {
        "unit_id": f"sd_global_unit_{index + 1}",
        "unit_name": f"全局复核·{checkpoint_label}",
        "unit_type": "review",
        "section_selectors": [],
        "fact_selectors": [
            {"path": "patient_facts.diagnoses", "required": False, "alias": "当前诊断"},
            {"path": "patient_facts.procedures", "required": False, "alias": "手术/操作"},
            {"path": "patient_facts.course_events", "required": False, "alias": "关键病程事件"},
            {"path": "clinical_facts.missing_critical_info", "required": False, "alias": "关键信息缺失"},
            {"path": "clinical_facts.clinical_typing.primary_problem_tags", "required": False, "alias": "临床主题标签"},
        ],
        "evidence_plan": {
            "intents": ["山东省病历形式质控", checkpoint_label],
            "query_templates": [str(rule.get("retrieval_query_template") or "").strip()],
            "max_chunks": 8,
            "citation_policy": "require_for_fail",
        },
        "checkpoints": [
            {
                "id": f"SDG-{index + 1:03d}",
                "check": checkpoint_text,
                "severity": severity,
                "source": "shandong_global_rule",
                "rule_ref": rule_id,
                "reference": SOURCE_DOC_TITLE,
            }
        ],
        "system_template": (
            "你是一名病历形式质控专家，需要站在全病历视角做跨文书复核。"
            "必须对照病历原文，不得用常识替代病历事实。"
        ),
        "task_template": (
            f"请执行全局复核任务「{checkpoint_label}」。"
            "优先检查跨文书一致性、文书缺失、时间先后、签名资质和单项否决情形。"
        ),
        "policy_notes": (
            "本单元是全文级复核，不限于某一份文书。"
            "若病历原文不足以支撑明确判定，应返回 [insufficient]；"
            "若已能从多份文书互相印证出缺陷，可返回 [issue]。"
        ),
        "output_schema": {
            "schema_version": "v0",
            "type": "checklist_review",
            "per_item": ["result", "evidence", "detail", "severity"],
            "citation_policy": "require_for_fail",
        },
        "completion_policy": {
            "all_checkpoints_required": True,
            "allow_insufficient_info": True,
            "missing_evidence_action": "downgrade_to_insufficient",
        },
        "import_meta": {
            "import_kind": "quality_standard",
            "standard_name": SOURCE_DOC_TITLE,
            "standard_key": "shandong_chart_qc_global_v1",
            "source_format": "generated",
            "category": "全局复核",
            "replace_key": f"quality_standard::shandong_chart_qc_global_v1::{rule_id}",
        },
    }


def _select_default_global_reasoning_rules(compiled_dsl: dict[str, Any]) -> list[dict[str, Any]]:
    rules = [rule for rule in (compiled_dsl.get("rules") or []) if isinstance(rule, dict)]
    if not rules:
        return []

    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for target_rule_id in DEFAULT_GLOBAL_LLM_RULE_IDS:
        for rule in rules:
            current_rule_id = str(rule.get("rule_id") or "").strip()
            if current_rule_id != target_rule_id or current_rule_id in seen:
                continue
            selected.append(rule)
            seen.add(current_rule_id)
            break

    if selected:
        return selected

    return rules[:5]


def _build_reasoning_schema(
    *,
    section_schema: dict[str, Any],
    checklists: dict[str, dict[str, Any]],
    compiled_dsl: dict[str, Any],
) -> dict[str, Any]:
    section_defs = {
        str(item.get("checklist_category") or item.get("section_type") or "").strip(): item
        for item in (section_schema.get("sections") or [])
        if isinstance(item, dict)
    }

    checklist_units: list[dict[str, Any]] = []
    for category, checklist in checklists.items():
        section_def = section_defs.get(category)
        if not isinstance(section_def, dict):
            continue
        checklist_units.append(
            _build_category_unit(section_def=section_def, checklist=checklist)
        )

    selected_global_rules = _select_default_global_reasoning_rules(compiled_dsl)
    global_units = [
        _build_global_rule_unit(rule=rule, index=index)
        for index, rule in enumerate(selected_global_rules)
        if isinstance(rule, dict)
    ]

    return {
        "schema_version": "reasoning_schema_v0",
        "execution_mode": "hybrid_deterministic_first",
        "deterministic_hint_policy": {
            "enabled": True,
            "hint_source": "document_field_hints",
            "fail_confidence_min": "high",
            "pass_confidence_min": "medium",
            "unresolved_action": "fallback_to_llm",
        },
        "reasoning_units": checklist_units + global_units,
        "aggregation_policy": {
            "merge_strategy": "concatenate_by_unit",
            "report_template_ref": REPORT_TEMPLATE_ID,
            "severity_order": ["严重缺陷", "一般缺陷", "提示"],
            "include_unit_metadata": True,
        },
        "severity_levels": ["严重缺陷", "一般缺陷", "提示"],
        "source": "shandong_chart_qc_generated",
        "global_llm_rule_ids": [
            str(rule.get("rule_id") or "").strip()
            for rule in selected_global_rules
            if str(rule.get("rule_id") or "").strip()
        ],
        "total_units": len(checklist_units) + len(global_units),
        "total_items": sum(len(unit.get("checkpoints") or []) for unit in checklist_units + global_units),
    }


def _build_compiled_dsl() -> dict[str, Any]:
    return {
        "domain_profile": {
            "primary_domain": "chart_qc",
            "required_topics": [
                "山东省病历书写规范",
                "病历形式质控",
                "单项否决",
                "文书完整性",
                "时限性",
                "签名资质",
                "诊断一致性",
            ],
            "evidence_intents": [
                "形式质控条款",
                "文书结构完整性",
                "单项否决识别",
                "跨文书一致性",
            ],
            "confidence": 0.72,
        },
        "rules": [
            {
                "rule_id": "sd_global_document_integrity",
                "checkpoint": "复核全文基础书写规范与页面完整性",
                "condition": "结合全文与页面结构，检查修改规范、日期时间格式、分钟级记录要求、页码连续性、姓名和病案号标注、签名资质。",
                "action": "对 0001-0008 号规则涉及的问题统一汇总，优先标出单项否决、签名资质和页面缺失。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "山东省 病历 书写规范 页面完整 签名资质 日期时间 分钟级",
            },
            {
                "rule_id": "sd_cross_document_consistency",
                "checkpoint": "复核跨文书一致性",
                "condition": "比较病案首页、入院记录、病程记录、出院记录中的诊断、时间、手术名称和关键事件是否互相印证。",
                "action": "列出跨文书矛盾点，并按严重程度标注为一致性缺陷。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "病历 一致性 首页 入院记录 出院记录 诊断 时间 手术名称",
            },
            {
                "rule_id": "sd_required_sections_gate",
                "checkpoint": "检查必需文书是否缺失",
                "condition": "结合文书结构识别结果，确认病案首页、入院记录、首次病程记录、日常病程记录、上级医师查房记录、出院记录等核心文书是否出现。",
                "action": "缺失核心文书时直接输出严重缺陷，并说明这是当前上传文件中未识别到的必需文书。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "病历 必需文书 缺失 入院记录 首次病程 查房 出院记录",
            },
            {
                "rule_id": "sd_homepage_priority_rules",
                "checkpoint": "复核病案首页主诊断、手术选择和高权重字段",
                "condition": "病案首页存在时，重点关注主要诊断、主要手术、身份证号、费用、ICU/呼吸机时间等首页高权重字段。",
                "action": "对首页核心字段、高权重字段和正文一致性单独汇总，单项否决项优先升级。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "病案首页 主要诊断 主要手术 ICU 呼吸机 总费用 一致性",
            },
            {
                "rule_id": "sd_timeliness_chain",
                "checkpoint": "复核关键时限链条",
                "condition": "检查入院记录、首次病程、首次上级查房、抢救记录、有创操作记录、手术记录、出院/死亡记录、知情同意书签署时间等是否满足规定时限。",
                "action": "将超时或先实施后签署的问题归并为时限性严重缺陷。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "病历 时限 入院记录 首次病程 查房 抢救 手术记录 知情同意 出院记录",
            },
            {
                "rule_id": "sd_surgery_anesthesia_chain",
                "checkpoint": "复核手术麻醉链条完整性",
                "condition": "若病例包含手术或麻醉事件，检查术前讨论、手术记录、麻醉记录、术后首次病程、麻醉访视、手术安全核查表及器械条码记录是否齐全。",
                "action": "输出手术麻醉链条的缺失记录、签名缺失和关键内容缺项。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "手术 麻醉 术前讨论 手术记录 麻醉记录 安全核查表 器械条码",
            },
            {
                "rule_id": "sd_consent_chain",
                "checkpoint": "复核知情同意链条",
                "condition": "若病例中出现手术、麻醉、输血或特殊检查/治疗，应复核对应知情同意书是否在实施前签署，且医患双方签名完整。",
                "action": "缺签、代签、签名人不合法或签署晚于实施时间时，按单项否决规则输出严重缺陷。",
                "emits_finding": True,
                "severity": "high",
                "rule_type": "decision",
                "retrieval_query_template": "知情同意 手术 麻醉 输血 特殊检查 签署时间 医患签名",
            },
            {
                "rule_id": "sd_orders_reports_nursing",
                "checkpoint": "复核医嘱、报告单和护理记录",
                "condition": "结合医嘱单、检查检验报告、体温单、危重护理记录、输血护理记录和血糖记录，检查时间精度、签名、执行痕迹和对应单据是否齐全。",
                "action": "输出医嘱/报告/护理链条中的缺项、签名缺失和单据不对应问题。",
                "emits_finding": True,
                "severity": "medium",
                "rule_type": "decision",
                "retrieval_query_template": "医嘱 报告单 体温单 护理记录 输血护理 血糖记录 质控",
            },
        ],
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _safe_filename(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return "unnamed.json"
    return f"{text.replace('/', '_')}.json"


def _write_presets(section_schema: dict[str, Any], facts_contract: dict[str, Any], report_template: dict[str, Any], checklists: dict[str, dict[str, Any]]) -> None:
    _write_json(SECTION_PRESET_PATH, section_schema)
    if FACTS_CONTRACT_DIR.exists():
        shutil.rmtree(FACTS_CONTRACT_DIR)
    FACTS_CONTRACT_DIR.mkdir(parents=True, exist_ok=True)

    manifest = {
        "contract_id": facts_contract["contract_id"],
        "contract_name": facts_contract["contract_name"],
        "source_schema_id": facts_contract["source_schema_id"],
        "required_facts": facts_contract["required_facts"],
        "fact_groups": facts_contract["fact_groups"],
        "enabled_extensions": facts_contract.get("enabled_extensions") or [],
        "section_result_contract": facts_contract["section_result_contract"],
        "checklist_files": [],
    }
    for output in facts_contract.get("outputs") or []:
        category = str(output.get("checklist_category") or "").strip()
        filename = _safe_filename(category)
        manifest["checklist_files"].append(
            {
                "section_type": output.get("section_type"),
                "checklist_category": category,
                "result_file_key": output.get("result_file_key"),
                "filename": filename,
            }
        )
        _write_json(FACTS_CONTRACT_DIR / filename, checklists[category])

    _write_json(FACTS_CONTRACT_DIR / "manifest.json", manifest)
    _write_json(REPORT_TEMPLATE_PATH, report_template)


def _build_version_payload(
    *,
    section_schema: dict[str, Any],
    facts_contract: dict[str, Any],
    report_template: dict[str, Any],
    authoring_meta: dict[str, Any],
    skill_config: dict[str, Any],
    compiled_dsl: dict[str, Any],
    reasoning_schema: dict[str, Any],
) -> dict[str, Any]:
    clinical_intent = (
        "依据《山东省病历书写与管理基本规范（2020年版）》对住院病历进行形式质控："
        "覆盖首页、入院记录、病程记录、会诊、手术麻醉、知情同意、医嘱、检查检验和护理病历，并优先识别单项否决问题。"
    )
    logic_notes = _build_logic_notes()
    runtime_bundle = build_clinical_method_bundle(
        review_type="chart_qc_case_review",
        capability_type="chart_qc",
        clinical_intent=clinical_intent,
        logic_notes=logic_notes,
        section_schema=section_schema,
        facts_contract=facts_contract,
        report_template=report_template,
        authoring_meta=authoring_meta,
        reasoning_schema=reasoning_schema,
        explicit_fields={"section_schema", "facts_contract", "report_template", "authoring_meta"},
        source="shandong_chart_qc_generator",
        runtime_adapter=CLINICAL_CASE_RUNTIME_ADAPTER,
    )
    authoring_bundle = runtime_bundle.get("authoring_bundle") or {
        "section_schema": section_schema,
        "facts_contract": facts_contract,
        "report_template": report_template,
        "authoring_meta": authoring_meta,
        "reasoning_schema": reasoning_schema,
        "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
    }
    version_stamp = datetime.now().strftime("%Y%m%d%H%M")
    return {
        "version_label": f"sd-{version_stamp}",
        "clinical_intent": clinical_intent,
        "logic_notes": logic_notes,
        "section_schema": section_schema,
        "facts_contract": facts_contract,
        "report_template": report_template,
        "authoring_meta": authoring_meta,
        "reasoning_schema": reasoning_schema,
        "skill_config": skill_config,
        "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
        "runtime_bundle": runtime_bundle,
        "authoring_bundle": authoring_bundle,
        "compiled_dsl": compiled_dsl,
    }


def _update_compiled_dsl(conn: Any, version_id: str, compiled_dsl: dict[str, Any]) -> None:
    execute(
        conn,
        """
        UPDATE skill_versions
        SET compiled_dsl_json = %s,
            validation_result = %s,
            validation_messages_json = %s
        WHERE skill_version_id = %s
        """,
        (
            dumps_json(compiled_dsl),
            "pass",
            dumps_json(["shandong_chart_qc_generated"]),
            version_id,
        ),
    )


def _load_skill(conn: Any, skill_name: str) -> dict[str, Any]:
    skill = fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, skill_code, status, applicable_review_type, capability_type,
               owner_user_id, updated_by, visibility_scope
        FROM skills
        WHERE skill_name = %s
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (skill_name,),
    )
    if not skill:
        raise RuntimeError(f"skill not found: {skill_name}")
    return skill


def _find_existing_source_doc(conn: Any, *, owner_user_id: str) -> dict[str, Any] | None:
    return fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.parse_status, d.index_status, d.source_file_id,
               f.original_name, f.owner_user_id, f.visibility_scope, f.source_channel
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_title = %s
          AND f.original_name = %s
          AND f.owner_user_id = %s
          AND f.lifecycle_status = 'active'
        ORDER BY d.created_at DESC
        LIMIT 1
        """,
        (SOURCE_DOC_TITLE, SOURCE_RULE_DOC.name, owner_user_id),
    )


def _ensure_source_doc(conn: Any, *, skill: dict[str, Any]) -> tuple[str, bool]:
    owner_user_id = str(skill.get("owner_user_id") or skill.get("updated_by") or "default")
    existing = _find_existing_source_doc(conn, owner_user_id=owner_user_id)
    if existing and str(existing.get("index_status") or "") == "success":
        return str(existing["doc_id"]), True

    file_record = register_copied_file(
        conn,
        source_path=SOURCE_RULE_DOC,
        original_name=SOURCE_RULE_DOC.name,
        user_id=owner_user_id,
        source_channel="library_upload",
        visibility_scope=str(skill.get("visibility_scope") or "user"),
        owner_user_id=owner_user_id,
    )
    doc_id = create_kb_document(
        conn,
        file_id=str(file_record["file_id"]),
        doc_title=SOURCE_DOC_TITLE,
        doc_type="other",
        version_label="2020",
        effective_date=None,
    )
    return doc_id, False


def _ensure_source_doc_binding(conn: Any, *, skill: dict[str, Any], doc_id: str) -> bool:
    try:
        bind_existing_doc(
            conn,
            str(skill["skill_id"]),
            doc_id,
            binding_scope="specific_skill",
            enabled=True,
            priority=100,
            binding_role="reference",
        )
        return True
    except ValueError as exc:
        if "already_bound" in str(exc):
            return False
        raise


def _publish_generated_version(conn: Any, *, skill: dict[str, Any]) -> list[str]:
    current_user = CurrentUser(
        user_id=str(skill.get("updated_by") or skill.get("owner_user_id") or "default"),
        role="member",
        display_name=str(skill.get("skill_name") or "skill-owner"),
        auth_method="script",
    )
    response = publish_chart_skill(str(skill["skill_id"]), conn=conn, current_user=current_user)
    data = (response or {}).get("data") or {}
    warnings = data.get("warnings") or []
    return [str(item) for item in warnings]


def generate(skill_name: str, *, bind_source_doc: bool = False, publish: bool = False) -> GeneratedSkillResult:
    rules = _parse_rules(SOURCE_RULE_DOC.read_text(encoding="utf-8"))
    section_schema = _build_section_schema()
    facts_contract, checklists = _build_facts_contract(rules)
    report_template = _build_report_template()
    authoring_meta = _build_authoring_meta(rules)
    skill_config = _build_skill_config()
    compiled_dsl = _build_compiled_dsl()
    reasoning_schema = _build_reasoning_schema(
        section_schema=section_schema,
        checklists=checklists,
        compiled_dsl=compiled_dsl,
    )

    blockers, warnings = validate_facts_contract(facts_contract)
    if blockers:
        raise RuntimeError(f"facts_contract blockers: {blockers}")
    normalize_section_schema(section_schema)

    _write_presets(section_schema, facts_contract, report_template, checklists)

    with get_conn() as conn:
        skill = _load_skill(conn, skill_name)

        payload = _build_version_payload(
            section_schema=section_schema,
            facts_contract=facts_contract,
            report_template=report_template,
            authoring_meta=authoring_meta,
            skill_config=skill_config,
            compiled_dsl=compiled_dsl,
            reasoning_schema=reasoning_schema,
        )
        version_id = create_skill_version(conn, str(skill["skill_id"]), payload)
        _update_compiled_dsl(conn, version_id, compiled_dsl)
        source_doc_id: str | None = None
        source_doc_reused = False
        source_doc_bound = False
        if bind_source_doc:
            source_doc_id, source_doc_reused = _ensure_source_doc(conn, skill=skill)
            source_doc_bound = _ensure_source_doc_binding(conn, skill=skill, doc_id=source_doc_id)

        publish_warnings: list[str] | None = None
        if publish:
            publish_warnings = _publish_generated_version(conn, skill=skill)

        conn.commit()

        return GeneratedSkillResult(
            skill_id=str(skill["skill_id"]),
            skill_name=str(skill["skill_name"]),
            skill_code=str(skill["skill_code"]),
            version_id=version_id,
            version_label=payload["version_label"],
            rule_count=len(rules),
            global_rule_count=len(compiled_dsl.get("rules") or []),
            checklist_category_count=len(checklists),
            facts_contract_warnings=warnings,
            section_schema_id=section_schema["schema_id"],
            facts_contract_id=facts_contract["contract_id"],
            report_template_id=report_template["template_id"],
            source_doc_id=source_doc_id,
            source_doc_bound=source_doc_bound,
            source_doc_reused=source_doc_reused,
            published=publish,
            publish_warnings=publish_warnings,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the Shandong chart-QC skill bundle and apply it to an existing chart skill.")
    parser.add_argument("--skill-name", default="省里病历质控", help="Target skill name. Default: 省里病历质控")
    parser.add_argument("--bind-source-doc", action="store_true", help="Copy the source markdown into KB and bind it to the target skill.")
    parser.add_argument("--publish", action="store_true", help="Publish the latest generated version via the chart-studio publish flow.")
    args = parser.parse_args()
    result = generate(args.skill_name, bind_source_doc=args.bind_source_doc, publish=args.publish)
    print(json.dumps(result.__dict__, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
