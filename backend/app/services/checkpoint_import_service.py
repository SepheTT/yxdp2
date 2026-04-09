"""Checkpoint import service — Markdown DSL v1 + JSON parser + preview/confirm.

See tasks/skill-types-implementation-plan.md (v7) D3-D6.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_UNITS = 50
MAX_CHECKPOINTS = 200
MAX_FILE_BYTES = 1_000_000  # 1 MB

VALID_SEVERITIES = {"严重不合理", "不合理", "需关注"}
SEVERITY_ALIASES: dict[str, str] = {
    "严重": "严重不合理",
    "critical": "严重不合理",
    "建议优化": "需关注",
    "提示": "需关注",
    "建议": "需关注",
    "medium": "需关注",
}

CATEGORY_ROLE_ALIASES: dict[str, list[str]] = {
    "入院记录": ["admission_record", "history_and_physical"],
    "首次病程记录": ["initial_progress_note"],
    "日常病程记录": ["daily_progress_note"],
    "查房记录": ["attending_round_note"],
    "上级医师查房记录": ["attending_round_note"],
    "出院记录": ["discharge_summary"],
    "手术记录": ["procedure_note"],
    "医嘱单": ["orders"],
    "病案首页": ["cover_sheet", "administrative_summary"],
    "知情同意书": ["consent_form"],
    "护理记录": ["nursing_note"],
    "会诊记录": ["consultation_note"],
    "检查检验报告": ["diagnostic_report"],
}


# ---------------------------------------------------------------------------
# Normalised intermediate structure
# ---------------------------------------------------------------------------

class ImportError(Exception):
    """Raised for user-facing import errors (not Python builtins)."""
    pass


def _normalise_severity(raw: str) -> str:
    """Normalise severity text.  Raises ImportError on unknown."""
    s = raw.strip()
    if s in VALID_SEVERITIES:
        return s
    mapped = SEVERITY_ALIASES.get(s.lower(), SEVERITY_ALIASES.get(s))
    if mapped:
        return mapped
    raise ImportError(f"无法识别的严重程度: '{s}'。合法值: 严重不合理, 不合理, 需关注")


def _slugify(name: str) -> str:
    """Create a stable key from standard_name — strip whitespace, colons, newlines."""
    return re.sub(r"[\s:：\n\r]+", "_", name.strip()).strip("_")


# ---------------------------------------------------------------------------
# Markdown DSL v1 parser
# ---------------------------------------------------------------------------

_RE_H1 = re.compile(r"^#\s+标准名称[：:]\s*(.+)", re.MULTILINE)
_RE_H2 = re.compile(r"^##\s*(.*)")
_RE_CP = re.compile(r"^-\s*\[([^\]]+)\]\s*(.+)", re.MULTILINE)
_RE_REF = re.compile(r"^\s*引用[：:]\s*(.+)")


def parse_markdown_dsl(content: str) -> dict[str, Any]:
    """Parse Markdown DSL v1 into NormalizedImportPayload dict.

    Returns: {"standard_name": str, "source_format": "markdown", "categories": [...]}
    Raises ImportError on format issues.
    """
    # Standard name
    m = _RE_H1.search(content)
    standard_name = m.group(1).strip() if m else ""

    lines = content.split("\n")
    categories: list[dict[str, Any]] = []
    current_category: Optional[str] = None
    current_checkpoints: list[dict[str, Any]] = []
    last_was_checkpoint = False

    for i, line in enumerate(lines):
        stripped = line.strip()

        # H2 = new category
        h2 = _RE_H2.match(stripped)
        if h2:
            # Flush previous
            if current_category is not None:
                categories.append({
                    "category": current_category,
                    "checkpoints": current_checkpoints,
                })
            cat_name = h2.group(1).strip()
            if not cat_name:
                raise ImportError(f"第 {i+1} 行: 空的类别名")
            current_category = cat_name
            current_checkpoints = []
            last_was_checkpoint = False
            continue

        # Checkpoint line
        cp_match = _RE_CP.match(stripped)
        if cp_match:
            severity_raw = cp_match.group(1).strip()
            rest = cp_match.group(2).strip()
            severity = _normalise_severity(severity_raw)

            # Split on ｜ or |
            parts = re.split(r"[｜|]", rest, maxsplit=1)
            if len(parts) == 2:
                rule_ref = parts[0].strip()
                check = parts[1].strip()
            else:
                rule_ref = ""
                check = rest

            if not check:
                raise ImportError(f"第 {i+1} 行: 检查点内容为空")

            current_checkpoints.append({
                "id": rule_ref or f"imported_{current_category}_{len(current_checkpoints)+1}",
                "check": check,
                "severity": severity,
                "rule_ref": rule_ref,
                "reference": "",
                "source_line_no": i + 1,
            })
            last_was_checkpoint = True
            continue

        # Reference line (must immediately follow checkpoint)
        ref_match = _RE_REF.match(stripped)
        if ref_match and last_was_checkpoint and current_checkpoints:
            current_checkpoints[-1]["reference"] = ref_match.group(1).strip()
            last_was_checkpoint = False
            continue

        # Empty line resets checkpoint adjacency; non-empty non-matched also resets
        if not stripped:
            last_was_checkpoint = False
        elif stripped:
            last_was_checkpoint = False

    # Flush last category
    if current_category is not None:
        categories.append({
            "category": current_category,
            "checkpoints": current_checkpoints,
        })

    if not categories:
        raise ImportError("未解析到任何类别（需要 ## 标题）")

    total_cps = sum(len(c["checkpoints"]) for c in categories)
    if total_cps == 0:
        raise ImportError("未解析到任何检查点")

    return {
        "standard_name": standard_name,
        "source_format": "markdown",
        "categories": categories,
    }


# ---------------------------------------------------------------------------
# JSON parser
# ---------------------------------------------------------------------------

def parse_json_import(content: str) -> dict[str, Any]:
    """Parse JSON import payload into NormalizedImportPayload dict.

    Expected structure: {"standard_name": str, "categories": [...]}
    """
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ImportError(f"JSON 解析失败: {exc}")

    if not isinstance(data, dict):
        raise ImportError("JSON 根元素必须是对象")

    standard_name = str(data.get("standard_name") or "").strip()
    raw_categories = data.get("categories")
    if not isinstance(raw_categories, list) or not raw_categories:
        raise ImportError("JSON 必须包含非空 categories 数组")

    categories: list[dict[str, Any]] = []
    for cat in raw_categories:
        if not isinstance(cat, dict):
            raise ImportError("categories 中的元素必须是对象")
        cat_name = str(cat.get("category") or "").strip()
        if not cat_name:
            raise ImportError("category 名称不能为空")
        raw_cps = cat.get("checkpoints")
        if not isinstance(raw_cps, list):
            raise ImportError(f"类别 '{cat_name}' 的 checkpoints 必须是数组")
        checkpoints: list[dict[str, Any]] = []
        for cp in raw_cps:
            if not isinstance(cp, dict):
                continue
            severity = _normalise_severity(str(cp.get("severity") or "需关注"))
            rule_ref = str(cp.get("rule_ref") or "").strip()
            check = str(cp.get("check") or "").strip()
            if not check:
                continue
            checkpoints.append({
                "id": str(cp.get("id") or rule_ref or f"imported_{cat_name}_{len(checkpoints)+1}"),
                "check": check,
                "severity": severity,
                "rule_ref": rule_ref,
                "reference": str(cp.get("reference") or ""),
            })
        categories.append({
            "category": cat_name,
            "checkpoints": checkpoints,
        })

    total_cps = sum(len(c["checkpoints"]) for c in categories)
    if total_cps == 0:
        raise ImportError("未解析到任何检查点")

    return {
        "standard_name": standard_name,
        "source_format": "json",
        "categories": categories,
    }


# ---------------------------------------------------------------------------
# Encoding handling
# ---------------------------------------------------------------------------

def decode_content(raw_bytes: bytes) -> str:
    """Decode file bytes with UTF-8 / BOM / GBK fallback."""
    # UTF-8 BOM
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes[3:].decode("utf-8")
    # UTF-8
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # GBK/GB18030 best-effort
    try:
        return raw_bytes.decode("gb18030")
    except UnicodeDecodeError:
        raise ImportError("编码不支持，请转成 UTF-8 后重试")


# ---------------------------------------------------------------------------
# Preview logic
# ---------------------------------------------------------------------------

def build_preview(
    payload: dict[str, Any],
    *,
    existing_schema: Optional[dict[str, Any]],
    section_schema: Optional[dict[str, Any]],
    base_version_id: str,
    conflict_strategy: str = "append",
) -> dict[str, Any]:
    """Build preview response from normalised import payload.

    Args:
        payload: NormalizedImportPayload from parse_markdown_dsl or parse_json_import
        existing_schema: current reasoning_schema from base version (may be None)
        section_schema: current section_schema for role mapping
        base_version_id: the version we're basing on
        conflict_strategy: "append" or "replace_standard"

    Returns: preview dict
    """
    standard_name = payload.get("standard_name") or ""
    categories = payload.get("categories") or []
    source_format = payload.get("source_format", "markdown")

    # Validate limits
    if len(categories) > MAX_UNITS:
        raise ImportError(f"类别数量 {len(categories)} 超过上限 {MAX_UNITS}")
    total_cps = sum(len(c.get("checkpoints", [])) for c in categories)
    if total_cps > MAX_CHECKPOINTS:
        raise ImportError(f"检查点总数 {total_cps} 超过上限 {MAX_CHECKPOINTS}")

    # Collect existing IDs
    existing_ids: set[str] = set()
    existing_unit_names: set[str] = set()
    existing_standard_units: list[str] = []
    if isinstance(existing_schema, dict):
        for u in existing_schema.get("reasoning_units") or []:
            if not isinstance(u, dict):
                continue
            uid = u.get("unit_id") or u.get("unit_name", "")
            existing_unit_names.add(u.get("unit_name", ""))
            for cp in u.get("checkpoints") or []:
                if isinstance(cp, dict):
                    existing_ids.add(str(cp.get("id", "")))
            # Track imported units with same standard
            im = u.get("import_meta")
            if isinstance(im, dict) and im.get("standard_name") == standard_name:
                existing_standard_units.append(uid)

    # Check ID conflicts and rename
    id_conflicts: list[str] = []
    id_renamed: dict[str, str] = {}
    for cat in categories:
        for cp in cat.get("checkpoints", []):
            cp_id = cp["id"]
            if cp_id in existing_ids or cp_id in id_renamed.values():
                new_id = f"{cp_id}__2"
                while new_id in existing_ids or new_id in id_renamed.values():
                    # Increment suffix
                    suffix = int(new_id.rsplit("__", 1)[-1]) + 1
                    new_id = f"{cp_id}__{suffix}"
                id_conflicts.append(cp_id)
                id_renamed[cp_id] = new_id
                cp["id"] = new_id
            existing_ids.add(cp["id"])

    # Unit name conflicts
    unit_name_conflicts: dict[str, str] = {}
    for cat in categories:
        cat_name = cat["category"]
        if cat_name in existing_unit_names:
            new_name = f"{cat_name}（导入）"
            unit_name_conflicts[cat_name] = new_name

    # Section role mapping
    available_roles = _extract_available_roles(section_schema)
    unmapped: list[str] = []
    warnings: list[str] = []
    for cat in categories:
        cat_name = cat["category"]
        roles = CATEGORY_ROLE_ALIASES.get(cat_name, [])
        matched_roles = [r for r in roles if r in available_roles]
        cat["_matched_roles"] = matched_roles
        if roles and not matched_roles:
            unmapped.append(cat_name)
            warnings.append(
                f"{cat_name}：当前切分方案未覆盖该文书类型，请导入后手动补充；"
                f"运行时将退化为读取全部病历文本，可能影响判定精度"
            )
        elif not roles:
            unmapped.append(cat_name)
            warnings.append(
                f"{cat_name}：未识别的文书类型；"
                f"运行时将退化为读取全部病历文本，可能影响判定精度"
            )

    return {
        "base_version_id": base_version_id,
        "standard_name": standard_name,
        "source_format": source_format,
        "units_to_create": len(categories),
        "checkpoints_to_create": total_cps,
        "existing_standard": len(existing_standard_units) > 0,
        "affected_unit_ids": existing_standard_units,
        "id_conflicts": id_conflicts,
        "id_renamed": id_renamed,
        "unit_name_conflicts": unit_name_conflicts,
        "unmapped_categories": unmapped,
        "warnings": warnings,
    }


def _extract_available_roles(section_schema: Optional[dict[str, Any]]) -> set[str]:
    """Extract all semantic_roles from section_schema."""
    roles: set[str] = set()
    if not isinstance(section_schema, dict):
        return roles
    for sec in section_schema.get("sections") or []:
        if isinstance(sec, dict):
            for r in sec.get("semantic_roles") or []:
                roles.add(str(r))
    return roles


# ---------------------------------------------------------------------------
# Confirm / merge logic
# ---------------------------------------------------------------------------

def merge_imported_units(
    payload: dict[str, Any],
    *,
    existing_schema: Optional[dict[str, Any]],
    section_schema: Optional[dict[str, Any]],
    conflict_strategy: str = "append",
) -> dict[str, Any]:
    """Merge imported units into existing reasoning_schema.

    Returns new reasoning_schema dict (does NOT mutate existing_schema).
    """
    standard_name = payload.get("standard_name") or ""
    standard_key = _slugify(standard_name) if standard_name else str(uuid.uuid4())[:8]
    source_format = payload.get("source_format", "markdown")
    import_batch_id = str(uuid.uuid4())

    # Deep copy existing units
    existing_units: list[dict[str, Any]] = []
    if isinstance(existing_schema, dict):
        for u in existing_schema.get("reasoning_units") or []:
            if isinstance(u, dict):
                existing_units.append(dict(u))  # shallow copy

    # Apply conflict strategy
    if conflict_strategy == "replace_standard" and standard_name:
        existing_units = [
            u for u in existing_units
            if not _is_same_standard(u, standard_name)
        ]

    # Build new units from categories
    available_roles = _extract_available_roles(section_schema)
    existing_unit_ids = {str(u.get("unit_id") or "") for u in existing_units}

    # Collect existing checkpoint IDs for dedup
    existing_cp_ids: set[str] = set()
    for u in existing_units:
        for cp in u.get("checkpoints") or []:
            if isinstance(cp, dict):
                existing_cp_ids.add(str(cp.get("id", "")))

    new_units: list[dict[str, Any]] = []
    for cat in payload.get("categories") or []:
        cat_name = cat["category"]
        checkpoints = cat.get("checkpoints") or []

        # Section selectors
        roles = CATEGORY_ROLE_ALIASES.get(cat_name, [])
        matched_roles = [r for r in roles if r in available_roles]
        section_selectors = []
        if matched_roles:
            section_selectors.append({
                "by": "semantic_role",
                "values": matched_roles,
                "required": True,
            })

        # Determine unit name (dedup against existing + already-added new units)
        existing_names = {u.get("unit_name", "") for u in existing_units + new_units}
        unit_name = cat_name
        if unit_name in existing_names:
            unit_name = f"{cat_name}（导入）"
            suffix = 2
            while unit_name in existing_names:
                unit_name = f"{cat_name}（导入{suffix}）"
                suffix += 1

        # Determine unit_id (dedup against existing + already-added new units)
        all_unit_ids = existing_unit_ids | {u.get("unit_id", "") for u in new_units}
        base_unit_id = f"imported_{standard_key}_{cat_name}"
        unit_id = base_unit_id
        if unit_id in all_unit_ids:
            suffix = 2
            while f"{base_unit_id}__{suffix}" in all_unit_ids:
                suffix += 1
            unit_id = f"{base_unit_id}__{suffix}"

        unit = {
            "unit_id": unit_id,
            "unit_name": unit_name,
            "unit_type": "review",
            "section_selectors": section_selectors,
            "fact_selectors": [],
            "evidence_plan": {
                "intents": [],
                "query_templates": [],
                "max_chunks": 8,
                "citation_policy": "require_for_fail",
            },
            "checkpoints": _dedup_checkpoint_ids(checkpoints, existing_cp_ids),
            "system_template": "",
            "task_template": f"按照「{standard_name}」中「{cat_name}」相关要求，逐项审核病历。",
            "policy_notes": "",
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
                "standard_name": standard_name,
                "standard_key": standard_key,
                "import_batch_id": import_batch_id,
                "source_format": source_format,
                "category": cat_name,
                "replace_key": f"quality_standard::{standard_key}::{cat_name}",
            },
        }
        new_units.append(unit)

    all_units = existing_units + new_units

    # Preserve other schema fields
    base = dict(existing_schema) if isinstance(existing_schema, dict) else {}
    base["reasoning_units"] = all_units
    return base


def _dedup_checkpoint_ids(
    checkpoints: list[dict[str, Any]],
    existing_ids: set[str],
) -> list[dict[str, Any]]:
    """Build checkpoint dicts with deduplicated IDs against existing_ids.

    Mutates existing_ids in place to track newly allocated IDs.
    """
    result = []
    for cp in checkpoints:
        cp_id = cp["id"]
        if cp_id in existing_ids:
            base = cp_id
            suffix = 2
            while f"{base}__{suffix}" in existing_ids:
                suffix += 1
            cp_id = f"{base}__{suffix}"
        existing_ids.add(cp_id)
        result.append({
            "id": cp_id,
            "check": cp["check"],
            "severity": cp["severity"],
            "source": "imported",
            "rule_ref": cp.get("rule_ref", ""),
            "reference": cp.get("reference", ""),
        })
    return result


def _is_same_standard(unit: dict[str, Any], standard_name: str) -> bool:
    """Check if unit was imported from the same standard."""
    im = unit.get("import_meta")
    if not isinstance(im, dict):
        return False
    return im.get("standard_name") == standard_name
