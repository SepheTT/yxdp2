"""SKILL.md parser — unified frontmatter parsing and profile inference.

Supports both standard SKILL.md (name + description only) and
pharmacy-extended SKILL.md (pharma-* fields).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# Pattern detection constants
# ---------------------------------------------------------------------------
VALID_PATTERNS = frozenset({
    "pipeline", "reviewer", "generator", "tool-wrapper", "inversion",
})
PATTERN_PRIORITY = [
    "pipeline", "reviewer", "generator", "tool-wrapper", "inversion",
]


@dataclass
class SkillMdParseResult:
    frontmatter: dict[str, Any]
    body: str                           # markdown body after frontmatter
    full_content: str                   # complete original text (for storage)
    overrides: dict[str, Any]           # mapped parameters for create_skill_from_markdown
    is_pharma_skill: bool
    pipeline: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


_PHARMA_FIELD_PREFIXES = ("pharma-",)
_PHARMA_EXPLICIT_FIELDS = {"review_type"}


def parse_skill_md(raw: str) -> SkillMdParseResult:
    """Parse a SKILL.md file and return structured result.

    Frontmatter mapping:
      name (required)        → skills.skill_name
      description (required) → skill_versions.clinical_intent
      version                → skill_versions.version_label
      execution_profile / pharma-profile → skills.execution_profile
      review_type / pharma-review-type   → skills.applicable_review_type
      category / pharma-category         → skills.skill_category
      tags                               → skill_market_listings.tags
      author / license                   → skill_market_listings.extra_meta_json

    Profile inference:
      1. Explicit execution_profile / pharma-profile → use it
      2. Any pharma-* field or review_type present   → medical_strict
      3. Everything else                             → general_flexible
    """
    frontmatter, body = _split_frontmatter(raw)
    warnings: list[str] = []

    if not frontmatter:
        return SkillMdParseResult(
            frontmatter={},
            body=raw,
            full_content=raw,
            overrides={},
            is_pharma_skill=False,
            warnings=["no frontmatter found"],
        )

    overrides: dict[str, Any] = {}

    # Required fields
    name = _str_field(frontmatter, "name")
    description = _str_field(frontmatter, "description")
    if name:
        overrides["skill_name"] = name[:120]
    if description:
        overrides["clinical_intent"] = description
        overrides["description"] = description

    # Optional standard fields
    version = _str_field(frontmatter, "version")
    if version:
        overrides["version_label"] = version

    # Profile inference
    is_pharma, execution_profile = _infer_profile(frontmatter)
    overrides["execution_profile"] = execution_profile

    # V2 declarative skill fields. These are passed through as normalized
    # metadata; runtime compilation can decide how much of the pipeline it
    # supports in each phase without reparsing the markdown.
    capability_type = _str_field(frontmatter, "capability_type")
    if capability_type:
        overrides["capability_type"] = capability_type[:120]

    skill_scope = _str_field(frontmatter, "skill_scope")
    if skill_scope:
        overrides["skill_scope"] = skill_scope

    for key in ("runtime_mode", "runtime_adapter", "skill_kind", "domain_engine", "capability_family"):
        value = _str_field(frontmatter, key)
        if value:
            overrides[key] = value

    pipeline = _normalize_pipeline(frontmatter.get("pipeline"))
    if pipeline:
        skill_config = dict(overrides.get("skill_config") or {})
        skill_config["pipeline"] = pipeline
        effective_capability = capability_type or _str_field(frontmatter, "capability")
        if effective_capability:
            from app.skills_runtime.pipeline_plan import compile_pipeline_plan, pipeline_plan_to_dict

            plan = compile_pipeline_plan(pipeline, capability_type=effective_capability)
            skill_config["pipeline_plan"] = pipeline_plan_to_dict(plan)
            skill_config["pipeline_plan_status"] = "valid" if plan.is_valid else "invalid"
            warnings.extend(plan.errors)
            warnings.extend(plan.warnings)
        overrides["skill_config"] = skill_config

    # Review type
    review_type = (
        _str_field(frontmatter, "pharma-review-type")
        or _str_field(frontmatter, "review_type")
    )
    if review_type:
        overrides["applicable_review_type"] = review_type

    # Category
    category = (
        _str_field(frontmatter, "pharma-category")
        or _str_field(frontmatter, "category")
    )
    if category:
        overrides["skill_category"] = category

    # Tags (pass through for listing creation)
    tags = frontmatter.get("tags")
    if isinstance(tags, list):
        overrides["tags"] = tags

    # Extra metadata (author, license)
    extra_meta: dict[str, str] = {}
    for key in ("author", "license"):
        val = _str_field(frontmatter, key)
        if val:
            extra_meta[key] = val
    if extra_meta:
        overrides["extra_meta"] = extra_meta

    # Required packages (sandbox dependencies)
    from app.services.sandbox_package_metadata import parse_required_packages
    req_pkgs = parse_required_packages(frontmatter)
    if req_pkgs.get("python") or req_pkgs.get("npm"):
        overrides["required_packages"] = req_pkgs

    return SkillMdParseResult(
        frontmatter=frontmatter,
        body=body,
        full_content=raw,
        overrides=overrides,
        is_pharma_skill=is_pharma,
        pipeline=pipeline,
        warnings=warnings,
    )


def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter and body from raw markdown."""
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)", raw, re.DOTALL)
    if not match:
        return {}, raw
    yaml_block = match.group(1)
    body = match.group(2)
    try:
        meta = yaml.safe_load(yaml_block)
    except yaml.YAMLError:
        return {}, raw
    if not isinstance(meta, dict):
        return {}, raw
    return meta, body


def _str_field(meta: dict, key: str) -> str:
    """Get a string field from frontmatter, stripped."""
    val = meta.get(key)
    if val is None:
        return ""
    return str(val).strip()


def _normalize_pipeline(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            step = item.strip()
            config: dict[str, Any] = {}
        elif isinstance(item, dict):
            if "step" in item:
                step = str(item.get("step") or "").strip()
                config = {
                    str(key): value
                    for key, value in item.items()
                    if str(key) not in {"step", "name"}
                }
            elif len(item) == 1:
                step, value = next(iter(item.items()))
                step = str(step or "").strip()
                config = value if isinstance(value, dict) else {"value": value}
            else:
                step = str(item.get("name") or "").strip()
                config = {
                    str(key): value
                    for key, value in item.items()
                    if str(key) != "name"
                }
        else:
            continue
        if not step:
            continue
        normalized.append(
            {
                "step": step[:120],
                "sequence_no": index,
                "config": config,
            }
        )
    return normalized


def _infer_profile(frontmatter: dict) -> tuple[bool, str]:
    """Infer (is_pharma_skill, execution_profile) from frontmatter.

    Rules:
      1. Explicit execution_profile / pharma-profile → use it
      2. Any pharma-* prefixed field or review_type → medical_strict
      3. Otherwise → general_flexible
    """
    # Rule 1: explicit profile
    explicit = (
        _str_field(frontmatter, "execution_profile")
        or _str_field(frontmatter, "pharma-profile")
    )
    if explicit:
        return explicit == "medical_strict", explicit

    # Rule 2: pharma-* fields or review_type
    has_pharma = any(
        str(key).startswith(prefix)
        for key in frontmatter
        for prefix in _PHARMA_FIELD_PREFIXES
    )
    has_review_type = bool(frontmatter.get("review_type"))

    if has_pharma or has_review_type:
        return True, "medical_strict"

    # Rule 3: default to general_flexible
    return False, "general_flexible"


# ---------------------------------------------------------------------------
# Pattern detection & normalization (shared helpers for all 5 write paths)
# ---------------------------------------------------------------------------

def normalize_skill_meta(
    declared_raw: str | list[str] | None,
    frontmatter: dict | None,
    body: str,
    source_type: str,
) -> dict:
    """Construct a validated, normalized skill_meta dict.

    This is the **sole entry point** for all 5 write paths.  No caller should
    build a skill_meta dict by hand.

    Args:
        declared_raw: Author-declared patterns (str, list, or None).
        frontmatter: Parsed YAML frontmatter dict (for field-signal detection).
                     Pass {} for Studio / API paths that have no frontmatter.
        body: Prompt text after frontmatter (for structural-signal detection).
        source_type: "frontmatter" | "studio" | "api" — origin channel.

    Returns:
        dict with declared_patterns, detected_patterns, pattern_source,
        detected_at.
    """
    # 0. Coerce declared_raw → list
    if declared_raw is None:
        declared_raw_list: list = []
    elif isinstance(declared_raw, str):
        declared_raw_list = [declared_raw]
    else:
        declared_raw_list = list(declared_raw)

    # 1. Filter + sort
    declared = _normalize_pattern_list(declared_raw_list)

    # 2. Rule engine (always runs, even if declared non-empty)
    engine_patterns = detect_patterns(frontmatter or {}, body or "")
    engine_patterns = _normalize_pattern_list(engine_patterns)

    # 3. detected = dedupe(declared ∪ engine), sorted
    detected = _normalize_pattern_list(list(set(declared + engine_patterns)))

    # 4. Compute pattern_source
    has_declared = len(declared) > 0
    has_engine_extra = any(p not in declared for p in engine_patterns)
    if has_declared and has_engine_extra:
        pattern_source = f"{source_type}+rule_engine"
    elif has_declared:
        pattern_source = source_type
    elif engine_patterns:
        pattern_source = "rule_engine"
    else:
        pattern_source = "none"

    return {
        "declared_patterns": declared,
        "detected_patterns": detected,
        "pattern_source": pattern_source,
        "detected_at": datetime.now(timezone.utc).isoformat(),
    }


def detect_patterns(frontmatter: dict, body: str) -> list[str]:
    """Rule-engine: detect patterns from frontmatter field signals + body
    structural signals.

    Conservative strategy: prefer false-negatives over false-positives.
    """
    clean = _strip_fenced_blocks(body)
    clean_lower = clean.lower()
    results: list[str] = []

    # --- Pipeline: ≥2 Step/步骤 headings ---
    step_re = re.compile(r"(?mi)^#{1,3}\s*(?:step|步骤)\s*\d+")
    if len(step_re.findall(clean)) >= 2:
        results.append("pipeline")

    # --- Reviewer: numbered list ≥3 + (review keywords OR severity keywords) ---
    numbered = re.findall(r"(?m)^\s*\d+[.、]\s*.+", clean)
    review_kw = re.search(
        r"检查|审查|核验|审计|review|checklist|check", clean_lower,
    )
    severity_kw = re.search(
        r"error|warning|info|严重|高风险|中风险|低风险|severity", clean_lower,
    )
    if len(numbered) >= 3 and (review_kw or severity_kw):
        results.append("reviewer")

    # --- Generator: frontmatter field OR (template keywords + ≥3 headings) ---
    # Check both top-level and nested metadata.output-template / metadata.output-format
    _fm_metadata = frontmatter.get("metadata", {}) if isinstance(frontmatter.get("metadata"), dict) else {}
    fm_has_template = bool(
        frontmatter.get("output-template") or frontmatter.get("output-format")
        or _fm_metadata.get("output-template") or _fm_metadata.get("output-format")
    )
    if fm_has_template:
        results.append("generator")
    else:
        template_kw = re.search(
            r"按以下模板|按照以下格式|严格按照以下|template", clean_lower,
        )
        headings = re.findall(r"(?m)^##\s+.+", clean)
        non_step_headings = [
            h for h in headings
            if not re.search(r"(?i)step|步骤", h)
        ]
        if template_kw and len(non_step_headings) >= 3:
            results.append("generator")

    # --- Tool Wrapper: frontmatter references OR (kb tool ref + on-demand kw) ---
    # Check both top-level and nested metadata.references
    fm_has_refs = bool(frontmatter.get("references") or _fm_metadata.get("references"))
    if fm_has_refs:
        results.append("tool-wrapper")
    else:
        kb_kw = re.search(
            r"search_skill_kb|查询知识库|检索知识库", clean_lower,
        )
        ondemand_kw = re.search(
            r"按需加载|需要时查询|when needed.{0,10}search", clean_lower,
        )
        if kb_kw and ondemand_kw:
            results.append("tool-wrapper")

    # --- Inversion: (Phase structure OR Q-list) + gating keywords ---
    phase_re = re.compile(r"(?mi)^#{1,3}\s*(?:phase|阶段)\s*\d+")
    qlist_re = re.compile(r"(?mi)^\s*(?:Q\d+|问题\s*\d+)[：:.]")
    gate_kw = re.search(
        r"先确认|先收集|在执行前|before executing|do not start", clean_lower,
    )
    if (phase_re.search(clean) or qlist_re.search(clean)) and gate_kw:
        results.append("inversion")

    return results


def _normalize_pattern_list(raw: list) -> list[str]:
    """Filter invalid values, deduplicate, sort by PATTERN_PRIORITY."""
    valid = [p for p in raw if isinstance(p, str) and p in VALID_PATTERNS]
    return sorted(set(valid), key=lambda p: PATTERN_PRIORITY.index(p))


def _strip_fenced_blocks(text: str) -> str:
    """Remove code fences, blockquotes, and inline code to avoid false
    positives from example/tutorial content."""
    # Remove fenced code blocks (```...```)
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    # Remove blockquote lines (> ...)
    text = re.sub(r"(?m)^>.*$", "", text)
    # Remove inline code (`...`)
    text = re.sub(r"`[^`]+`", "", text)
    return text
