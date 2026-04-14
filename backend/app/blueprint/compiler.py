"""BlueprintIR → reasoning_schema deterministic compiler."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .mappings import FACT_NAME_MAP, SECTION_NAME_MAP
from .schema import BlueprintIR, ClinicalLineIR, CompileResult


def _slugify(text: str, max_len: int = 40) -> str:
    """Turn Chinese/English text into a safe identifier slug."""
    # Replace Chinese chars with pinyin-ish hex to keep them distinguishable
    parts: list[str] = []
    for ch in text:
        if ch.isascii() and (ch.isalnum() or ch == "_"):
            parts.append(ch.lower())
        elif ch in (" ", "-", "—", "·", "/"):
            parts.append("_")
        elif unicodedata.category(ch).startswith("Lo"):
            # CJK ideograph — use short hash for compactness
            parts.append(f"{ord(ch):x}")
        # skip other characters
    slug = re.sub(r"_+", "_", "".join(parts)).strip("_")
    if len(slug) > max_len:
        slug = slug[:max_len]
    return slug


def _make_unit_id(review_goal: str, line_name: str) -> str:
    """Generate a deterministic unit_id from review goal + line name."""
    base = f"{_slugify(review_goal)}_{_slugify(line_name)}"
    if len(base) > 60:
        suffix = hashlib.md5(base.encode()).hexdigest()[:6]
        base = base[:53] + "_" + suffix
    return base


def _compile_section_selectors(
    required: list[str], optional: list[str], warnings: list[str],
) -> list[dict]:
    """Map Chinese section names → one selector per role (role-wise AND).

    Each required name becomes its own selector so the runtime can detect
    when a specific role is missing and produce an insufficient outcome with
    the originating Chinese name in its rationale. `display_name` carries the
    author-visible label through to runtime diagnostics.
    """
    selectors: list[dict] = []
    seen_required: set[str] = set()
    for name in required:
        role = SECTION_NAME_MAP.get(name)
        if not role:
            warnings.append(f"未映射的必看病历部分: '{name}'")
            continue
        if role in seen_required:
            # Two aliases mapping to the same role — keep the first selector,
            # just note the extra display_name in warnings for transparency.
            warnings.append(
                f"必看病历部分 '{name}' 与此前条目共享角色 '{role}'，合并为同一 selector"
            )
            continue
        seen_required.add(role)
        selectors.append({
            "by": "semantic_role",
            "values": [role],
            "required": True,
            "display_name": name,
        })

    seen_optional: set[str] = set()
    for name in optional:
        role = SECTION_NAME_MAP.get(name)
        if not role:
            warnings.append(f"未映射的参考病历部分: '{name}'")
            continue
        # Skip if same role is already required (required supersedes optional)
        if role in seen_required or role in seen_optional:
            continue
        seen_optional.add(role)
        selectors.append({
            "by": "semantic_role",
            "values": [role],
            "required": False,
            "display_name": name,
        })

    return selectors


def _compile_fact_selectors(
    required: list[str], optional: list[str], warnings: list[str],
) -> list[dict]:
    """Map Chinese fact names → fact_selectors with dotted paths."""
    selectors: list[dict] = []

    for name in required:
        path = FACT_NAME_MAP.get(name)
        if path:
            alias = path.rsplit(".", 1)[-1]
            selectors.append({"path": path, "alias": alias, "required": True})
        else:
            warnings.append(f"未映射的必看结构化事实: '{name}'")

    for name in optional:
        path = FACT_NAME_MAP.get(name)
        if path:
            alias = path.rsplit(".", 1)[-1]
            selectors.append({"path": path, "alias": alias, "required": False})
        else:
            warnings.append(f"未映射的参考结构化事实: '{name}'")

    return selectors


def _compile_preconditions(applies_when: list[str], warnings: list[str]) -> list[dict]:
    """Compile applies_when conditions into Phase C precondition format.

    Currently supports a limited set of patterns; unrecognised conditions
    produce a warning and are skipped.
    """
    preconditions: list[dict] = []

    # Known condition patterns → fact path + operator
    CONDITION_MAP = {
        "出现真实消化道出血或其他实质性出血": {
            "type": "fact_flag",
            "path": "clinical_facts.clinical_typing.gi_bleeding_event",
            "operator": "truthy",
            "on_high_confidence_fail": "na",
            "on_low_confidence_fail": "skipped",
            "reason_code": "no_material_bleeding_signal",
        },
    }

    for cond in applies_when:
        mapped = CONDITION_MAP.get(cond)
        if mapped:
            preconditions.append(dict(mapped))
        else:
            warnings.append(f"未映射的 applies_when 条件: '{cond}'（将跳过 precondition 编译）")

    return preconditions


def _compile_task_template(line: ClinicalLineIR) -> str:
    """Generate the LLM task_template from a clinical line."""
    parts = [f"请只判断一个问题：{line.judge}"]

    if line.pass_when:
        joined = "，且".join(line.pass_when)
        parts.append(f"若整体{joined}，判 [pass]；")

    if line.needs_plan_when:
        joined = "，或".join(line.needs_plan_when)
        parts.append(f"若{joined}，判 [needs_plan]；")

    if line.issue_when:
        joined = "，或".join(line.issue_when)
        parts.append(f"若{joined}，判 [issue]；")

    parts.append("只有在连方向都无法判断时才判 [insufficient]。")

    return "\n".join(parts)


def _compile_policy_notes(line: ClinicalLineIR) -> str:
    """Generate policy_notes from ignore rules and pass preferences."""
    parts: list[str] = []

    if line.ignore:
        for item in line.ignore:
            parts.append(item)

    if line.pass_when:
        parts.append(f"临床优先规则：{'; '.join(line.pass_when)}")

    return "\n".join(parts)


def _compile_unit(
    line: ClinicalLineIR,
    review_goal: str,
    unit_idx: int,
    warnings: list[str],
) -> dict:
    """Compile a single ClinicalLineIR into a reasoning_unit dict."""
    unit_id = _make_unit_id(review_goal, line.name)
    checkpoint_id = f"CL-{unit_idx + 1:02d}"

    unit: dict = {
        "unit_id": unit_id,
        "unit_name": line.name,
        "unit_type": "review",
        "task_template": _compile_task_template(line),
        "policy_notes": _compile_policy_notes(line),
        "section_selectors": _compile_section_selectors(
            line.sections_required, line.sections_optional, warnings,
        ),
        "fact_selectors": _compile_fact_selectors(
            line.facts_required, line.facts_optional, warnings,
        ),
        "checkpoints": [
            {
                "id": checkpoint_id,
                "check": line.judge,
                "severity": "需关注",
            },
        ],
        "completion_policy": {
            "all_checkpoints_required": True,
            "allow_insufficient_info": True,
            "missing_evidence_action": "downgrade_to_insufficient",
        },
    }

    preconditions = _compile_preconditions(line.applies_when, warnings)
    if preconditions:
        unit["preconditions"] = preconditions

    return unit


def compile_blueprint(ir: BlueprintIR) -> CompileResult:
    """Compile a BlueprintIR into a reasoning_schema + metadata.

    This is a deterministic, rule-based compilation — no LLM involved.
    """
    warnings: list[str] = []
    units: list[dict] = []

    for idx, line in enumerate(ir.clinical_lines):
        unit = _compile_unit(line, ir.review_goal, idx, warnings)
        units.append(unit)

    reasoning_schema = {"reasoning_units": units}

    clinical_intent = ir.review_goal
    logic_notes = (
        f"由临床蓝图 v{ir.blueprint_version} 自动编译。"
        f"适用病种：{ir.applies_to_include}。"
        + (f"排除：{ir.applies_to_exclude}。" if ir.applies_to_exclude else "")
    )

    total_checkpoints = sum(len(u.get("checkpoints", [])) for u in units)

    return CompileResult(
        reasoning_schema=reasoning_schema,
        clinical_intent=clinical_intent,
        logic_notes=logic_notes,
        warnings=warnings,
        unit_count=len(units),
        checkpoint_count=total_checkpoints,
    )
