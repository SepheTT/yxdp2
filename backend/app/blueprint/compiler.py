"""BlueprintIR → reasoning_schema deterministic compiler."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable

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


def _make_unit_id(review_goal: str, line_name: str, *, disambiguate: bool = False) -> str:
    """Generate a deterministic unit_id from review goal + line name.

    The snapshot differ (`diff_reasoning_schemas`) matches units by id, so
    stability across blueprint edits matters. Two orthogonal sources of
    collision:

    1. `_slugify` maps multiple inputs to the same slug — 'A/B', 'A-B',
       'A B' all collapse to 'a_b'. Callers that see this within a single
       blueprint pass `disambiguate=True`; we then derive the suffix from
       the *raw* goal + name so aliased names still differ.

    2. Length — if `{goal_slug}_{name_slug}` exceeds 60 chars we MUST
       truncate, and a plain truncate would collapse distinct long names.
       The pre-patch code handled this by tacking a 6-char md5(slug) onto
       the truncated form; we keep that exact shape so unit_ids for long
       non-colliding names stay identical to older snapshots.
    """
    slug = f"{_slugify(review_goal)}_{_slugify(line_name)}"

    if disambiguate:
        # Slug-level collision detected by caller — use raw-text hash so
        # visually distinct names that share a slug end up with different ids.
        raw_key = f"{review_goal}\x00{line_name}".encode()
        suffix = hashlib.md5(raw_key).hexdigest()[:4]
        base = f"{slug}_{suffix}"
        if len(base) > 60:
            base = slug[:55] + "_" + suffix
        return base

    # No slug collision. Preserve pre-patch shape exactly: short slugs pass
    # through unchanged; long slugs get truncated with a 6-char hash of the
    # full slug appended so distinct long names don't collapse on truncation.
    if len(slug) > 60:
        suffix = hashlib.md5(slug.encode()).hexdigest()[:6]
        return f"{slug[:53]}_{suffix}"
    return slug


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


# Known condition phrases → fact-flag precondition. Keys MUST be normalized
# (see _normalize_condition_text), so storage form is the canonical form.
CONDITION_MAP: dict[str, dict] = {
    "出现真实消化道出血或其他实质性出血": {
        "type": "fact_flag",
        "path": "clinical_facts.clinical_typing.gi_bleeding_event",
        "operator": "truthy",
        "on_high_confidence_fail": "na",
        "on_low_confidence_fail": "skipped",
        "reason_code": "no_material_bleeding_signal",
    },
    "存在消化道出血或实质性出血": {
        "type": "fact_flag",
        "path": "clinical_facts.clinical_typing.gi_bleeding_event",
        "operator": "truthy",
        "on_high_confidence_fail": "na",
        "on_low_confidence_fail": "skipped",
        "reason_code": "no_material_bleeding_signal",
    },
    "确诊房颤": {
        "type": "fact_flag",
        "path": "clinical_facts.clinical_typing.af_present",
        "operator": "equals",
        "value": "yes",
        "on_high_confidence_fail": "na",
        "on_low_confidence_fail": "skipped",
        "reason_code": "no_af",
    },
}

# Operators the runtime precondition checker supports — keep in sync with
# run_reasoning_units._check_precondition.
_SUPPORTED_OPS = frozenset({"truthy", "equals", "not_equals", "contains"})
_VALUE_REQUIRED_OPS = frozenset({"equals", "not_equals", "contains"})

# on_*_confidence_fail is piped straight into emit_outcome(status=…) at
# runtime; unknown values get coerced to 'error', which mis-surfaces a
# precondition miss as an execution failure. Only outcome statuses that
# describe "this unit is not applicable in this case" make sense here.
_FAIL_MODE_VALUES = frozenset({"na", "skipped", "insufficient"})


def _normalize_condition_text(text: str) -> str:
    """Canonicalize a natural-language applies_when phrase for dictionary lookup.

    Strips whitespace and common punctuation so trivial author edits
    (trailing 。, a stray space) don't silently drop the precondition.
    """
    # All whitespace (incl. CJK full-width) → none; common punctuation → none
    cleaned = re.sub(r"[\s\u3000]+", "", text)
    cleaned = re.sub(r"[。，,.;:、!！?？\"'“”‘’()（）\[\]【】·]+", "", cleaned)
    return cleaned.strip()


def _compile_structured_precondition(
    raw: dict,
    warnings: list[str],
    *,
    active_contract_ids: Iterable[str] | str | None = None,
) -> dict | None:
    """Validate and normalize a structured applies_when entry."""
    from .validator import _is_valid_fact_path

    path = str(raw.get("path") or "").strip()
    op = str(raw.get("op") or raw.get("operator") or "").strip()

    if not path:
        warnings.append(f"结构化 applies_when 缺少 'path' 字段：{raw!r}（跳过）")
        return None
    if not op:
        warnings.append(f"结构化 applies_when 缺少 'op' 字段：{raw!r}（跳过）")
        return None
    if op not in _SUPPORTED_OPS:
        warnings.append(
            f"结构化 applies_when op='{op}' 不支持（目前支持 {sorted(_SUPPORTED_OPS)}，跳过）"
        )
        return None
    if not _is_valid_fact_path(path, active_contract_ids=active_contract_ids):
        warnings.append(
            f"结构化 applies_when path='{path}' 不在已知 fact 白名单里（跳过）"
        )
        return None

    # Value-based ops without an explicit value silently compare against ""
    # at runtime (_check_precondition falls back to pc.get("value", "")), and
    # `contains ""` matches any non-empty fact — making what looks like a
    # narrowly-gated unit fire unconditionally. Reject at compile time.
    if op in _VALUE_REQUIRED_OPS and "value" not in raw:
        warnings.append(
            f"结构化 applies_when op='{op}' 需要显式 'value' 字段（跳过）"
        )
        return None

    def _coerce_fail_mode(key: str, default: str) -> str:
        raw_val = raw.get(key)
        if raw_val is None:
            return default
        val = str(raw_val).strip()
        if val in _FAIL_MODE_VALUES:
            return val
        warnings.append(
            f"结构化 applies_when {key}='{val}' 不在允许集 {sorted(_FAIL_MODE_VALUES)} 内，"
            f"回退为默认 '{default}'"
        )
        return default

    pc: dict = {
        "type": "fact_flag",
        "path": path,
        "operator": op,
        "on_high_confidence_fail": _coerce_fail_mode("on_high_confidence_fail", "na"),
        "on_low_confidence_fail": _coerce_fail_mode("on_low_confidence_fail", "skipped"),
        "reason_code": str(raw.get("reason_code") or "precondition_not_met"),
    }
    if op in _VALUE_REQUIRED_OPS:
        pc["value"] = raw["value"]
    return pc


def _compile_preconditions(
    applies_when: list,
    warnings: list[str],
    *,
    active_contract_ids: Iterable[str] | str | None = None,
) -> list[dict]:
    """Compile applies_when conditions into Phase C precondition format.

    Each entry is either:
      - dict → structured form, validated against the supported operator set
        and the fact-path whitelist.
      - str → natural language, normalized (whitespace/punctuation stripped)
        then matched against CONDITION_MAP.

    Unrecognised entries warn and are skipped (the clinical line still
    compiles; its precondition just isn't enforced).
    """
    preconditions: list[dict] = []

    for cond in applies_when:
        if isinstance(cond, dict):
            compiled = _compile_structured_precondition(
                cond,
                warnings,
                active_contract_ids=active_contract_ids,
            )
            if compiled:
                preconditions.append(compiled)
            continue

        key = _normalize_condition_text(str(cond))
        mapped = CONDITION_MAP.get(key)
        if mapped:
            preconditions.append(dict(mapped))
        else:
            warnings.append(
                f"未映射的 applies_when 条件: '{cond}'（将跳过 precondition 编译；"
                f"可改用结构化写法 {{path, op, value?}}）"
            )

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
    *,
    disambiguate: bool = False,
    active_contract_ids: Iterable[str] | str | None = None,
) -> dict:
    """Compile a single ClinicalLineIR into a reasoning_unit dict."""
    unit_id = _make_unit_id(review_goal, line.name, disambiguate=disambiguate)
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

    preconditions = _compile_preconditions(
        line.applies_when,
        warnings,
        active_contract_ids=active_contract_ids,
    )
    if preconditions:
        unit["preconditions"] = preconditions

    return unit


def compile_blueprint(
    ir: BlueprintIR,
    *,
    active_contract_ids: Iterable[str] | str | None = None,
) -> CompileResult:
    """Compile a BlueprintIR into a reasoning_schema + metadata.

    This is a deterministic, rule-based compilation — no LLM involved.
    """
    warnings: list[str] = []
    units: list[dict] = []

    # Detect slug collisions up front so only the conflicting lines carry a
    # disambiguating hash; otherwise snapshot diffs across versions that
    # didn't touch the blueprint would see every unit as removed+added.
    slugs = [_slugify(line.name) for line in ir.clinical_lines]
    colliding_slugs = {s for s in slugs if slugs.count(s) > 1}

    for idx, line in enumerate(ir.clinical_lines):
        needs_disambig = slugs[idx] in colliding_slugs
        unit = _compile_unit(
            line,
            ir.review_goal,
            idx,
            warnings,
            disambiguate=needs_disambig,
            active_contract_ids=active_contract_ids,
        )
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
