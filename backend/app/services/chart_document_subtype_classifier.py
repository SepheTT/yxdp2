from __future__ import annotations

import re
from typing import Any

from app.chart_parser.subtype_router import route_chart_document_subtype
from app.core.config import get_settings

CLASSIFIER_VERSION = "v1"

_TITLE_FIELDS = ("normalized_title", "document_title", "title")
_METADATA_FIELDS = (
    "normalized_title",
    "document_title",
    "title",
    "document_type",
    "section_type",
    "instance_name",
    "checklist_category",
    "text_preview",
)

_RULES: tuple[tuple[str, str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "pathology_report",
        "pathology_keyword",
        (
            re.compile(r"病理", re.IGNORECASE),
            re.compile(r"patholog", re.IGNORECASE),
        ),
    ),
    (
        "ecg_report",
        "ecg_keyword",
        (
            re.compile(r"心电", re.IGNORECASE),
            re.compile(r"十二导联", re.IGNORECASE),
            re.compile(r"动态心电", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z])ecg(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z])ekg(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"holter", re.IGNORECASE),
        ),
    ),
    (
        "imaging_report",
        "imaging_keyword",
        (
            re.compile(r"(?<![A-Za-z])ct(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z])mri?(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"X\s*线|X\s*光", re.IGNORECASE),
            re.compile(r"超声|B\s*超|彩超", re.IGNORECASE),
            re.compile(r"影像|放射|胸片|平扫|增强扫描", re.IGNORECASE),
            re.compile(r"胃镜|肠镜|内镜|支气管镜", re.IGNORECASE),
        ),
    ),
    (
        "lab_report",
        "lab_keyword",
        (
            re.compile(r"血常规|尿常规|便常规|粪便常规", re.IGNORECASE),
            re.compile(r"化验|检验结果|laboratory|(?<![A-Za-z])lab(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"血生化|生化|肝功能|肾功能|凝血|电解质", re.IGNORECASE),
            re.compile(r"白细胞|血红蛋白|血小板|尿蛋白|亚硝酸盐", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z])wbc(?![A-Za-z])|(?<![A-Za-z])hb(?![A-Za-z])|(?<![A-Za-z])plt(?![A-Za-z])", re.IGNORECASE),
            re.compile(r"(?<![A-Za-z])crp(?![A-Za-z])|(?<![A-Za-z])pct(?![A-Za-z])|D-?二聚体", re.IGNORECASE),
        ),
    ),
)


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _title_value(document: dict[str, Any]) -> tuple[str, str | None]:
    for field in _TITLE_FIELDS:
        value = _clean(document.get(field))
        if value:
            return value, field
    return "", None


def _metadata_values(document: dict[str, Any]) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    for field in _METADATA_FIELDS:
        value = _clean(document.get(field))
        if value:
            values.append((field, value))
    return values


def _unknown_payload(
    *,
    reason: str,
    title_field: str | None,
    matched_fields: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    audit_payload: dict[str, Any] = {
        "classifier_version": CLASSIFIER_VERSION,
        "matched_fields": matched_fields or [],
        "unknown_reason": reason,
    }
    if title_field:
        audit_payload["title_field"] = title_field
    if reason == "missing_title_fields":
        audit_payload["missing_title_fields"] = list(_TITLE_FIELDS)
    return {
        "rule_based_subtype": "unknown_report",
        "llm_subtype": None,
        "final_subtype": "unknown_report",
        "decision_source": "rule_based",
        "audit_payload": audit_payload,
    }


def classify_chart_document_subtype(document: dict[str, Any]) -> dict[str, Any]:
    """Classify chart document subtype from document metadata only.

    ``subtype_hint`` is intentionally ignored because fixtures use it as
    ground truth for assertions, not as classifier input.
    """
    if get_settings().chart_qc_new_catalog:
        return route_chart_document_subtype(document)

    title, title_field = _title_value(document)
    if not title:
        return _unknown_payload(reason="missing_title_fields", title_field=None)

    values = _metadata_values(document)
    for subtype, matched_rule, patterns in _RULES:
        for field, value in values:
            for pattern in patterns:
                if pattern.search(value):
                    matched = {
                        "field": field,
                        "value": value[:120],
                        "pattern": pattern.pattern,
                    }
                    return {
                        "rule_based_subtype": subtype,
                        "llm_subtype": None,
                        "final_subtype": subtype,
                        "decision_source": "rule_based",
                        "audit_payload": {
                            "classifier_version": CLASSIFIER_VERSION,
                            "title_field": title_field,
                            "matched_fields": [matched],
                            "matched_rule": matched_rule,
                        },
                    }

    return _unknown_payload(
        reason="no_subtype_keyword_matched",
        title_field=title_field,
        matched_fields=[{"field": title_field or "title", "value": title[:120]}],
    )
