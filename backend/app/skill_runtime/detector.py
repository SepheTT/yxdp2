from __future__ import annotations

from typing import Any


def _capability(value: Any) -> str:
    return str(value or "").strip()


def has_any_chart_qc_skill(state: dict[str, Any]) -> bool:
    """Review-level predicate: did the selected skill set include chart_qc?

    This is intentionally broader than "current skill is chart_qc"; shared
    prelude code can use it to decide whether the *review* needs chart-QC
    assets. Per-skill code should use detect_capability_type instead.
    """
    selected = state.get("selected_skills")
    if isinstance(selected, list):
        return any(_capability((item or {}).get("capability_type")) == "chart_qc" for item in selected)

    # Legacy fallback for pre-v1 workflow state.
    review_types = state.get("review_types") or []
    meta_bundle = state.get("skill_meta_bundle") or {}
    for review_type in review_types:
        meta = meta_bundle.get(review_type) if isinstance(meta_bundle, dict) else None
        if isinstance(meta, dict) and _capability(meta.get("capability_type")) == "chart_qc":
            return True
    return False


def detect_capability_type(state: dict[str, Any]) -> str | None:
    """Return the capability for the current per-skill execution context."""
    current = _capability(state.get("current_capability_type"))
    if current:
        return current

    csr = state.get("current_case_skill_run") or {}
    if isinstance(csr, dict):
        current = _capability(csr.get("capability_type"))
        if current:
            return current

    # Legacy fallback: only return a capability when the legacy run has a
    # single unambiguous review_type. Mixed legacy state is intentionally None.
    review_types = state.get("review_types") or []
    meta_bundle = state.get("skill_meta_bundle") or {}
    capabilities: list[str] = []
    if isinstance(meta_bundle, dict):
        for review_type in review_types:
            meta = meta_bundle.get(review_type)
            if isinstance(meta, dict):
                cap = _capability(meta.get("capability_type"))
                if cap:
                    capabilities.append(cap)
    unique = list(dict.fromkeys(capabilities))
    return unique[0] if len(unique) == 1 else None


def is_pure_chart_qc_run(state: dict[str, Any]) -> bool:
    """True only when every selected skill/review_type is chart_qc."""
    selected = state.get("selected_skills")
    if isinstance(selected, list):
        return bool(selected) and all(
            _capability((item or {}).get("capability_type")) == "chart_qc" for item in selected
        )

    review_types = state.get("review_types") or []
    if not review_types:
        return False
    meta_bundle = state.get("skill_meta_bundle") or {}
    if not isinstance(meta_bundle, dict):
        return False
    return all(
        isinstance(meta_bundle.get(review_type), dict)
        and _capability(meta_bundle[review_type].get("capability_type")) == "chart_qc"
        for review_type in review_types
    )

