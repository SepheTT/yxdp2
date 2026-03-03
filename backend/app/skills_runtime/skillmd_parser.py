"""SKILL.md parser — unified frontmatter parsing and profile inference.

Supports both standard SKILL.md (name + description only) and
pharmacy-extended SKILL.md (pharma-* fields).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml


@dataclass
class SkillMdParseResult:
    frontmatter: dict[str, Any]
    body: str                           # markdown body after frontmatter
    full_content: str                   # complete original text (for storage)
    overrides: dict[str, Any]           # mapped parameters for create_skill_from_markdown
    is_pharma_skill: bool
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

    return SkillMdParseResult(
        frontmatter=frontmatter,
        body=body,
        full_content=raw,
        overrides=overrides,
        is_pharma_skill=is_pharma,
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
