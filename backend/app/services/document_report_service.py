from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from app.services.document_rule_citation_service import normalize_rule_ref, resolve_rule_citation


_SMART_QUOTE_MAP = str.maketrans(
    {
        "\u201c": '"',  # LEFT DOUBLE QUOTATION MARK
        "\u201d": '"',  # RIGHT DOUBLE QUOTATION MARK
        "\u201e": '"',  # DOUBLE LOW-9 QUOTATION MARK
        "\u2018": "'",  # LEFT SINGLE QUOTATION MARK
        "\u2019": "'",  # RIGHT SINGLE QUOTATION MARK
        "\u201a": "'",  # SINGLE LOW-9 QUOTATION MARK
    }
)

_ZERO_WIDTH_CHARS = "\u200b\u200c\u200d\u200e\u200f\ufeff"
_ZERO_WIDTH_STRIP = str.maketrans("", "", _ZERO_WIDTH_CHARS)
_WHITESPACE_FOLD_RE = re.compile(r"\s+")


def _normalize_instance_name_for_compare(value: str) -> str:
    """Normalize an instance_name for equality comparison only.

    Collapses character-representation differences that change the bytes but
    not the meaning between what the LLM produced and what the batch file
    carries:
      - NFKC canonical compatibility (full-width ASCII, ligatures, etc.)
      - smart quotes (U+201C/U+201D/U+2018/U+2019/…) mapped to straight
      - zero-width characters (U+200B..U+200F, U+FEFF) stripped
      - whitespace folded to a single space and trimmed

    Used only inside the validator's equality check. The raw value stays
    intact in the result file and in error messages so the source of truth
    is never silently rewritten.
    """
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value))
    s = s.translate(_SMART_QUOTE_MAP)
    s = s.translate(_ZERO_WIDTH_STRIP)
    s = _WHITESPACE_FOLD_RE.sub(" ", s).strip()
    return s


def _build_template_registry(
    *,
    section_files: list[dict[str, Any]],
    batch_files: list[dict[str, Any]],
) -> dict[Any, dict[str, Any]]:
    templates: dict[Any, dict[str, Any]] = {}
    for item in section_files:
        index = item.get("index")
        checklist = item.get("checklist")
        if index is None or not isinstance(checklist, dict):
            continue
        templates[index] = {
            "section_type": str(item.get("section_type") or ""),
            "instance_name": str(checklist.get("section_instance") or item.get("instance_name") or ""),
            "items_map": {entry["id"]: entry for entry in checklist.get("items", []) if entry.get("id")},
            "items_order": [entry["id"] for entry in checklist.get("items", []) if entry.get("id")],
        }
    for item in batch_files:
        category = str(item.get("checklist_category") or "").strip()
        checklist = item.get("checklist")
        if not category or not isinstance(checklist, dict):
            continue
        templates[category] = {
            "section_type": category,
            "instance_name": category,
            "items_map": {entry["id"]: entry for entry in checklist.get("items", []) if entry.get("id")},
            "items_order": [entry["id"] for entry in checklist.get("items", []) if entry.get("id")],
        }
    return templates


def merge_document_results(
    *,
    section_files: list[dict[str, Any]],
    batch_files: list[dict[str, Any]],
    result_files: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    templates = _build_template_registry(section_files=section_files, batch_files=batch_files)
    merged: list[dict[str, Any]] = []

    for result in result_files:
        if "section_results" in result:
            category = str(result.get("checklist_category") or "").strip()
            expanded_results = []
            for section_result in result.get("section_results") or []:
                if not isinstance(section_result, dict):
                    continue
                expanded_results.append(
                    {
                        **section_result,
                        "_batch_category": category,
                        "section_type": category,
                        "section_instance": str(section_result.get("instance_name") or category),
                    }
                )
        else:
            expanded_results = [result]

        for section_result in expanded_results:
            section_type = str(section_result.get("section_type") or "")
            section_instance = str(section_result.get("section_instance") or section_type)
            template = {}
            batch_category = str(section_result.get("_batch_category") or "").strip()
            if batch_category and batch_category in templates:
                template = templates[batch_category]
            else:
                section_index = section_result.get("section_index")
                if section_index in templates:
                    template = templates[section_index]

            items_map = template.get("items_map", {})
            merged_items: list[dict[str, Any]] = []
            if "fails" in section_result and "pass_ids" in section_result:
                pass_ids = set(section_result.get("pass_ids") or [])
                na_ids = set(section_result.get("na_ids") or [])
                fail_map = {
                    item["id"]: item
                    for item in section_result.get("fails") or []
                    if isinstance(item, dict) and item.get("id")
                }
                if items_map:
                    for item_id in template.get("items_order") or []:
                        base = dict(items_map.get(item_id, {"id": item_id}))
                        if item_id in fail_map:
                            base["result"] = "fail"
                            base["evidence"] = fail_map[item_id].get("evidence", "")
                            base["detail"] = fail_map[item_id].get("detail", "")
                        elif item_id in pass_ids:
                            base["result"] = "pass"
                            base["evidence"] = ""
                            base["detail"] = ""
                        elif item_id in na_ids:
                            base["result"] = "na"
                            base["evidence"] = ""
                            base["detail"] = ""
                        else:
                            base["result"] = None
                            base["evidence"] = ""
                            base["detail"] = ""
                        merged_items.append(base)
                else:
                    for item in section_result.get("fails") or []:
                        if not isinstance(item, dict):
                            continue
                        merged_items.append(
                            {
                                "id": item.get("id", ""),
                                "result": "fail",
                                "evidence": item.get("evidence", ""),
                                "detail": item.get("detail", ""),
                                "field": item.get("id", ""),
                                "group": "",
                                "rule_ref": "",
                            }
                        )
            else:
                llm_items = section_result.get("results", section_result.get("items", []))
                llm_map = {
                    item.get("id", ""): item
                    for item in llm_items
                    if isinstance(item, dict) and item.get("id")
                }
                if items_map:
                    for item_id in template.get("items_order") or []:
                        base = dict(items_map.get(item_id, {"id": item_id}))
                        if item_id in llm_map:
                            base["result"] = llm_map[item_id].get("result")
                            base["evidence"] = llm_map[item_id].get("evidence", "")
                            base["detail"] = llm_map[item_id].get("detail", "")
                        else:
                            base["result"] = None
                            base["evidence"] = ""
                            base["detail"] = ""
                        merged_items.append(base)
                else:
                    merged_items = [dict(item) for item in llm_items if isinstance(item, dict)]

            merged.append(
                {
                    "section_type": section_type,
                    "section_instance": section_instance or template.get("instance_name", section_type),
                    "items": merged_items,
                }
            )

    return merged


def _validation_message(
    *,
    code: str,
    message: str,
    result_file: str = "",
    section: str = "",
    severity: str = "error",
) -> dict[str, Any]:
    payload = {
        "code": code,
        "message": message,
        "severity": severity,
    }
    if result_file:
        payload["result_file"] = result_file
    if section:
        payload["section"] = section
    return payload


def _build_contract_context(scan_bundle: dict[str, Any]) -> dict[str, Any]:
    contract_summary = scan_bundle.get("contract_summary") or {}
    expected_result_files = contract_summary.get("expected_result_files") or []
    section_result_contract = contract_summary.get("section_result_contract") or {}
    required_keys = [
        str(item).strip()
        for item in (section_result_contract.get("required_keys") or [])
        if str(item).strip()
    ]
    fail_item_keys = [
        str(item).strip()
        for item in (section_result_contract.get("fail_item_keys") or [])
        if str(item).strip()
    ]
    expected_by_result_file = {
        str(item.get("result_file") or "").strip(): item
        for item in expected_result_files
        if str(item.get("result_file") or "").strip()
    }
    batch_by_file = {
        str(item.get("batch_file") or "").strip(): item
        for item in (scan_bundle.get("batch_files") or [])
        if isinstance(item, dict) and str(item.get("batch_file") or "").strip()
    }
    return {
        "required_keys": required_keys,
        "fail_item_keys": fail_item_keys,
        "evidence_max_chars": int(section_result_contract.get("evidence_max_chars") or 0),
        "detail_max_chars": int(section_result_contract.get("detail_max_chars") or 0),
        "expected_by_result_file": expected_by_result_file,
        "batch_by_file": batch_by_file,
    }


def _validate_single_result_against_expected(
    *,
    result_file: str,
    expected: dict[str, Any],
    result_payload: dict[str, Any],
    context: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Section-level validation of one result file against its expected spec.

    Shared by validate_document_result_contract (run-end sweep) and
    validate_single_document_result_file (write-time early failure).

    Returns ``(errors, warnings)``. The ``warnings`` list surfaces soft
    signals like ``section_instance_name_normalized`` — the name matched
    only after NFKC + smart-quote normalization, so the match passed but
    the caller may want to know we relaxed the comparison.
    """
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    batch = context["batch_by_file"].get(str(expected.get("batch_file") or "").strip()) or {}
    expected_category = str(expected.get("checklist_category") or "").strip()
    required_keys = context["required_keys"]
    fail_item_keys = context["fail_item_keys"]
    evidence_max_chars = context["evidence_max_chars"]
    detail_max_chars = context["detail_max_chars"]

    expected_sections: dict[int, dict[str, Any]] = {}
    for item in batch.get("sections") or []:
        if not isinstance(item, dict) or item.get("section_index") is None:
            continue
        try:
            expected_sections[int(item.get("section_index"))] = item
        except (TypeError, ValueError):
            continue
    checklist_items = [
        str(item.get("id") or "").strip()
        for item in ((batch.get("checklist") or {}).get("items") or [])
        if isinstance(item, dict) and str(item.get("id") or "").strip()
    ]
    allowed_item_ids = set(checklist_items)

    section_results = result_payload.get("section_results")
    if not isinstance(section_results, list):
        errors.append(
            _validation_message(
                code="section_results_missing",
                result_file=result_file,
                message=f"`{result_file}` 缺少 `section_results` 数组。",
            )
        )
        return errors, warnings

    actual_category = str(result_payload.get("checklist_category") or "").strip()
    if expected_category and actual_category != expected_category:
        errors.append(
            _validation_message(
                code="checklist_category_mismatch",
                result_file=result_file,
                message=f"`{result_file}` 的 checklist_category=`{actual_category or '空'}`，期望 `{expected_category}`。",
            )
        )

    if len(section_results) != len(expected_sections):
        errors.append(
            _validation_message(
                code="section_count_mismatch",
                result_file=result_file,
                message=(
                    f"`{result_file}` 包含 {len(section_results)} 个 section_result，"
                    f"期望 {len(expected_sections)} 个。该 result 文件必须覆盖对应 batch 的全部文书，不能只写一部分。"
                ),
            )
        )

    seen_section_indexes: set[int] = set()
    for section_result in section_results:
        if not isinstance(section_result, dict):
            errors.append(
                _validation_message(
                    code="section_result_not_object",
                    result_file=result_file,
                    message=f"`{result_file}` 中存在非对象类型的 section_result。",
                )
            )
            continue

        raw_section_index = section_result.get("section_index")
        section_name = str(section_result.get("instance_name") or "未命名文书")
        try:
            section_index = int(raw_section_index)
        except (TypeError, ValueError):
            errors.append(
                _validation_message(
                    code="section_index_invalid",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 缺少合法的 section_index。",
                )
            )
            continue
        if not section_name or section_name == "未命名文书":
            section_name = f"section_{section_index}"
        missing_required = [key for key in required_keys if key not in section_result]
        if missing_required:
            errors.append(
                _validation_message(
                    code="section_result_required_keys_missing",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 缺少必填键：{', '.join(missing_required)}。",
                )
            )

        if section_index in seen_section_indexes:
            errors.append(
                _validation_message(
                    code="duplicate_section_index",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` 中 section_index={section_index} 重复。",
                )
            )
        seen_section_indexes.add(section_index)

        expected_section = expected_sections.get(section_index)
        if expected_section is None:
            errors.append(
                _validation_message(
                    code="unexpected_section_index",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` 中出现未预期的 section_index={section_index}。",
                )
            )
            continue

        expected_name = str(expected_section.get("instance_name") or "").strip()
        if expected_name and section_name != expected_name:
            # Narrow normalization: NFKC + smart quotes + zero-width + whitespace fold.
            # Used only for equality; the raw section_name is kept as-is in the
            # result file and in any error/warning messages we emit.
            if _normalize_instance_name_for_compare(section_name) == _normalize_instance_name_for_compare(expected_name):
                warnings.append(
                    _validation_message(
                        code="section_instance_name_normalized",
                        result_file=result_file,
                        section=section_name,
                        message=(
                            f"`{result_file}` / section_index={section_index} 的 instance_name 与 batch 完全字节级不一致，"
                            "但 NFKC + smart quote + 空白归一化后一致，按宽松匹配通过。"
                        ),
                        severity="warning",
                    )
                )
            else:
                display_actual = section_name if len(section_name) <= 40 else section_name[:40] + "…"
                errors.append(
                    _validation_message(
                        code="section_instance_mismatch",
                        result_file=result_file,
                        section=section_name,
                        message=(
                            f"`{result_file}` / section_index={section_index} 的 instance_name=`{display_actual}`，"
                            f"必须严格逐字复制 batch 中 sections[{section_index}].instance_name=`{expected_name}`。"
                            "不要自行概括、归一化标点或改写该字段；validator 做逐字比对。"
                        ),
                    )
                )

        pass_ids = section_result.get("pass_ids")
        na_ids = section_result.get("na_ids")
        fails = section_result.get("fails")
        if not isinstance(pass_ids, list) or not isinstance(na_ids, list) or not isinstance(fails, list):
            errors.append(
                _validation_message(
                    code="section_result_list_shape_invalid",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 的 pass_ids、na_ids、fails 必须都是数组。",
                )
            )
            continue

        pass_id_list = [str(item or "").strip() for item in pass_ids if str(item or "").strip()]
        na_id_list = [str(item or "").strip() for item in na_ids if str(item or "").strip()]
        fail_id_list: list[str] = []
        for fail_item in fails:
            if not isinstance(fail_item, dict):
                errors.append(
                    _validation_message(
                        code="fail_item_not_object",
                        result_file=result_file,
                        section=section_name,
                        message=f"`{result_file}` / `{section_name}` 中存在非对象类型的 fail 项。",
                    )
                )
                continue
            missing_fail_keys = [key for key in fail_item_keys if key not in fail_item]
            if missing_fail_keys:
                errors.append(
                    _validation_message(
                        code="fail_item_required_keys_missing",
                        result_file=result_file,
                        section=section_name,
                        message=f"`{result_file}` / `{section_name}` 的 fail 项缺少必填键：{', '.join(missing_fail_keys)}。",
                    )
                )
            fail_id = str(fail_item.get("id") or "").strip()
            if fail_id:
                fail_id_list.append(fail_id)
            evidence = str(fail_item.get("evidence") or "")
            detail = str(fail_item.get("detail") or "")
            if evidence_max_chars > 0 and len(evidence) > evidence_max_chars:
                errors.append(
                    _validation_message(
                        code="fail_item_evidence_too_long",
                        result_file=result_file,
                        section=section_name,
                        message=f"`{result_file}` / `{section_name}` 的 evidence 超过 {evidence_max_chars} 字符。",
                    )
                )
            if detail_max_chars > 0 and len(detail) > detail_max_chars:
                errors.append(
                    _validation_message(
                        code="fail_item_detail_too_long",
                        result_file=result_file,
                        section=section_name,
                        message=f"`{result_file}` / `{section_name}` 的 detail 超过 {detail_max_chars} 字符。",
                    )
                )

        covered_ids = pass_id_list + na_id_list + fail_id_list
        covered_set = set(covered_ids)
        if len(covered_ids) != len(covered_set):
            errors.append(
                _validation_message(
                    code="duplicate_item_ids",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 中同一个 checklist id 被重复填写。每个 id 只能出现在 pass_ids / na_ids / fails 中的一处。",
                )
            )

        unknown_ids = sorted(item_id for item_id in covered_set if item_id not in allowed_item_ids)
        if unknown_ids:
            errors.append(
                _validation_message(
                    code="unknown_checklist_ids",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 包含未定义的 checklist id：{', '.join(unknown_ids)}。",
                )
            )

        missing_ids = [item_id for item_id in checklist_items if item_id not in covered_set]
        if missing_ids:
            errors.append(
                _validation_message(
                    code="missing_checklist_ids",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 缺少 checklist id：{', '.join(missing_ids)}。",
                )
            )

        declared_total = int(section_result.get("total") or 0)
        expected_total = len(checklist_items)
        if declared_total != expected_total:
            errors.append(
                _validation_message(
                    code="total_declared_mismatch",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 的 total={declared_total}，期望 {expected_total}。",
                )
            )

        actual_total = len(pass_id_list) + len(na_id_list) + len(fail_id_list)
        if actual_total != declared_total:
            errors.append(
                _validation_message(
                    code="total_actual_mismatch",
                    result_file=result_file,
                    section=section_name,
                    message=f"`{result_file}` / `{section_name}` 的 total={declared_total}，但 pass+na+fail={actual_total}。",
                )
            )

    missing_sections = [
        str(section.get("instance_name") or f"section_{index}")
        for index, section in expected_sections.items()
        if index not in seen_section_indexes
    ]
    for section_name in missing_sections:
        errors.append(
            _validation_message(
                code="missing_section_result",
                result_file=result_file,
                section=section_name,
                message=f"`{result_file}` 缺少 `{section_name}` 的 section_result。",
            )
        )
    return errors, warnings


def validate_single_document_result_file(
    *,
    scan_bundle: dict[str, Any],
    result_file_name: str,
    result_payload: dict[str, Any],
) -> dict[str, Any]:
    """Validate one result_*.json payload against its expected spec in the scan bundle.

    Returns ``{"errors": [...], "warnings": []}``. Does NOT cover cross-file
    completeness (missing / duplicate result files across the whole run) —
    that is validate_document_result_contract's job. Write-time callers use
    this to surface structural mistakes in the same turn the LLM wrote them.
    """
    context = _build_contract_context(scan_bundle)
    expected = context["expected_by_result_file"].get(result_file_name)
    if not context["expected_by_result_file"]:
        return {"errors": [], "warnings": []}
    if expected is None:
        return {
            "errors": [
                _validation_message(
                    code="unexpected_result_file",
                    result_file=result_file_name,
                    message=(
                        f"结果文件 `{result_file_name}` 不在契约期望清单中。"
                        "请按 /work/facts_contract_summary.json 中声明的 result_file 名写入。"
                    ),
                )
            ],
            "warnings": [],
        }
    errors, warnings = _validate_single_result_against_expected(
        result_file=result_file_name,
        expected=expected,
        result_payload=result_payload,
        context=context,
    )
    return {"errors": errors, "warnings": warnings}


def validate_document_result_contract(
    *,
    scan_bundle: dict[str, Any],
    result_files: list[dict[str, Any]],
) -> dict[str, Any]:
    context = _build_contract_context(scan_bundle)
    expected_by_result_file = context["expected_by_result_file"]

    if not expected_by_result_file:
        return {
            "errors": [],
            "warnings": [],
            "expected_result_file_count": 0,
            "actual_result_file_count": len(result_files),
        }

    actual_by_result_file: dict[str, list[dict[str, Any]]] = {}
    for item in result_files:
        source_file = Path(str(item.get("_source_file") or "")).name.strip()
        key = source_file
        if not key:
            checklist_category = str(item.get("checklist_category") or "").strip()
            for result_file, expected in expected_by_result_file.items():
                if checklist_category and checklist_category == str(expected.get("checklist_category") or "").strip():
                    key = result_file
                    break
        if not key:
            key = "__unknown__"
        actual_by_result_file.setdefault(key, []).append(item)

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for result_file, expected in expected_by_result_file.items():
        matches = actual_by_result_file.get(result_file) or []
        if not matches:
            errors.append(
                _validation_message(
                    code="missing_result_file",
                    result_file=result_file,
                    message=f"缺少必需结果文件 `{result_file}`。请补写对应 result 文件，覆盖该 batch 的全部文书。",
                )
            )
            continue
        if len(matches) > 1:
            errors.append(
                _validation_message(
                    code="duplicate_result_file",
                    result_file=result_file,
                    message=f"结果文件 `{result_file}` 出现了 {len(matches)} 份重复内容。",
                )
            )
            continue

        per_file_errors, per_file_warnings = _validate_single_result_against_expected(
            result_file=result_file,
            expected=expected,
            result_payload=matches[0],
            context=context,
        )
        errors.extend(per_file_errors)
        warnings.extend(per_file_warnings)

    for actual_file in actual_by_result_file:
        if actual_file in expected_by_result_file or actual_file == "__unknown__":
            continue
        warnings.append(
            _validation_message(
                code="unexpected_result_file",
                result_file=actual_file,
                message=f"发现未在契约中声明的结果文件 `{actual_file}`。",
                severity="warning",
            )
        )

    if "__unknown__" in actual_by_result_file:
        warnings.append(
            _validation_message(
                code="result_file_source_unknown",
                message="存在无法映射回预期文件名的 result_*.json，契约校验已按弱匹配处理。",
                severity="warning",
            )
        )

    return {
        "errors": errors,
        "warnings": warnings,
        "expected_result_file_count": len(expected_by_result_file),
        "actual_result_file_count": sum(len(items) for items in actual_by_result_file.values()),
    }


def validate_document_report_completeness(
    merged: list[dict[str, Any]],
    *,
    result_files: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for result in merged:
        section = result.get("section_instance", result.get("section_type", "未知"))
        for item in result.get("items", []):
            if item.get("result") is None:
                warnings.append(
                    {
                        "section": section,
                        "item_id": item.get("id", "?"),
                        "field": item.get("field", "?"),
                        "warning": "LLM 未填写此项",
                    }
                )

    for result in result_files or []:
        candidates = result.get("section_results") or [result]
        for section_result in candidates:
            if not isinstance(section_result, dict):
                continue
            if "total" not in section_result or "pass_ids" not in section_result or "fails" not in section_result:
                continue
            declared_total = int(section_result.get("total") or 0)
            actual_count = (
                len(section_result.get("pass_ids") or [])
                + len(section_result.get("na_ids") or [])
                + len(section_result.get("fails") or [])
            )
            if actual_count != declared_total:
                section = section_result.get("instance_name", section_result.get("section_type", "未知"))
                warnings.append(
                    {
                        "section": section,
                        "item_id": "—",
                        "field": "—",
                        "warning": f"total={declared_total} 但实际 pass+na+fail={actual_count}，可能有遗漏",
                    }
                )
    return warnings


def validate_document_field_hint_alignment(
    *,
    scan_bundle: dict[str, Any],
    merged: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    section_hint_map: dict[tuple[str, str], list[dict[str, Any]]] = {}
    fallback_hint_map: dict[str, list[dict[str, Any]]] = {}
    for section in scan_bundle.get("section_files") or []:
        if not isinstance(section, dict):
            continue
        section_type = str(section.get("section_type") or "").strip()
        instance_name = str(section.get("instance_name") or "").strip()
        field_hints = [item for item in (section.get("field_hints") or []) if isinstance(item, dict)]
        if not field_hints:
            continue
        section_hint_map[(section_type, instance_name)] = field_hints
        if instance_name and instance_name not in fallback_hint_map:
            fallback_hint_map[instance_name] = field_hints

    warnings: list[dict[str, Any]] = []
    for result in merged:
        section_type = str(result.get("section_type") or "").strip()
        section_name = str(result.get("section_instance") or result.get("section_type") or "未知").strip()
        field_hints = section_hint_map.get((section_type, section_name)) or fallback_hint_map.get(section_name) or []
        if not field_hints:
            continue
        merged_items = {
            str(item.get("id") or "").strip(): item
            for item in (result.get("items") or [])
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        }
        for hint in field_hints:
            item_id = str(hint.get("item_id") or "").strip()
            if not item_id:
                continue
            if hint.get("suggested_result") != "fail" or hint.get("confidence") != "high":
                continue
            merged_item = merged_items.get(item_id)
            if isinstance(merged_item, dict) and merged_item.get("result") == "fail":
                continue
            warnings.append(
                {
                    "section": section_name,
                    "item_id": item_id,
                    "field": hint.get("field", "?"),
                    "warning": f"字段级确定性提示建议 fail（{hint.get('reason', 'unknown')}），但结果未标 fail",
                    "hint_reason": hint.get("reason"),
                    "hint_evidence": hint.get("evidence"),
                }
            )
    return warnings


def _classify_report_severity(item: dict[str, Any], report_template: dict[str, Any]) -> str:
    field = str(item.get("field", ""))
    detail = str(item.get("detail", ""))
    for rule in report_template.get("severity_rules") or []:
        if not isinstance(rule, dict):
            continue
        field_contains = rule.get("field_contains") or []
        detail_any = rule.get("detail_any") or []
        if field_contains and not any(token in field for token in field_contains):
            continue
        if detail_any and not any(token in detail for token in detail_any):
            continue
        severity = str(rule.get("severity") or "").strip()
        if severity:
            return severity
    return "一般缺陷"


def _escape_markdown_cell(value: Any) -> str:
    return (str(value) if value else "—").replace("|", "\\|").replace("\n", " ")


def _infer_rule_source_label(rule_ref: str, item: dict[str, Any], citation_entry: dict[str, Any] | None = None) -> str:
    explicit_source = str(item.get("rule_source") or "").strip()
    if explicit_source:
        return explicit_source
    if isinstance(citation_entry, dict):
        citation_title = str(citation_entry.get("doc_title") or "").strip()
        if citation_title:
            return citation_title
    ref = str(rule_ref or "").strip()
    if ref.startswith("规则"):
        return "病历内涵质控规则"
    if ref.startswith("指标"):
        return "病历质控评价指标"
    return ""


def _format_rule_citation(
    item: dict[str, Any],
    *,
    citation_registry: dict[str, list[dict[str, Any]]] | None = None,
) -> str:
    rule_ref = normalize_rule_ref(item.get("rule_ref"))
    check = str(item.get("check") or "").strip()
    citation_entry = resolve_rule_citation(rule_ref, citation_registry)
    source = _infer_rule_source_label(rule_ref, item, citation_entry)

    prefix_parts: list[str] = []
    if source:
        prefix_parts.append(f"《{source}》")
    if rule_ref:
        prefix_parts.append(rule_ref)
    prefix = " ".join(prefix_parts).strip()
    if isinstance(citation_entry, dict):
        heading = str(citation_entry.get("heading") or "").strip()
        heading = heading.lstrip("#").strip()
        line_no = int(citation_entry.get("line_no") or 0)
        quote_text = str(citation_entry.get("quote_text") or "").strip()
        if heading and heading != rule_ref and heading != source:
            prefix = f"{prefix}（{heading}）".strip()
        elif line_no > 0:
            prefix = f"{prefix}（L{line_no}）".strip()
        if quote_text:
            quote_text = quote_text[:140].strip()
            if check:
                return f"{prefix}：{quote_text}；检查要求：{check}" if prefix else f"{quote_text}；检查要求：{check}"
            return f"{prefix}：{quote_text}" if prefix else quote_text
    if check:
        return f"{prefix}：{check}" if prefix else check
    return prefix


def build_document_report(
    *,
    scan_summary: dict[str, Any],
    merged_results: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    contract_validation: dict[str, Any] | None,
    citation_registry: dict[str, list[dict[str, Any]]] | None,
    report_template: dict[str, Any],
    patient_name: str = "",
) -> str:
    severity_order = {
        key: index
        for index, key in enumerate(report_template.get("severity_order") or ["严重缺陷", "一般缺陷", "提示"])
    }
    lines: list[str] = []
    header = report_template.get("header") or {}
    lines.append(f"# {header.get('title') or '文书审核报告'}\n")
    if patient_name:
        lines.append(f"**患者**: {patient_name}")
    lines.append(f"**源文件**: {scan_summary.get('source_file', '未知')}")
    lines.append(f"**审核时间**: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"**文书总数**: 识别到 {scan_summary.get('sections_found', 0)} 份文书\n")

    total = 0
    pass_count = 0
    na_count = 0
    fail_items: list[dict[str, Any]] = []
    for result in merged_results:
        for item in result.get("items", []):
            total += 1
            status = item.get("result")
            if status == "fail":
                candidate = dict(item)
                candidate["_section"] = result.get("section_instance", result.get("section_type", ""))
                candidate["_severity"] = _classify_report_severity(item, report_template)
                fail_items.append(candidate)
            elif status == "pass":
                pass_count += 1
            elif status == "na":
                na_count += 1

    missing = scan_summary.get("not_identified_in_file", []) or []
    severe = len([item for item in fail_items if item["_severity"] == "严重缺陷"]) + len(missing)
    general = len([item for item in fail_items if item["_severity"] == "一般缺陷"])
    metrics = {
        "total_items": total,
        "pass_count": pass_count,
        "fail_count": len(fail_items),
        "na_count": na_count,
        "missing_required_count": len(missing),
        "issue_total": f"**{len(fail_items) + len(missing)}** (严重 {severe} / 一般 {general})",
    }
    contract_validation = contract_validation or {}
    contract_errors = [item for item in (contract_validation.get("errors") or []) if isinstance(item, dict)]
    contract_warnings = [item for item in (contract_validation.get("warnings") or []) if isinstance(item, dict)]

    for section in report_template.get("sections") or []:
        if not isinstance(section, dict):
            continue
        key = section.get("key")
        title = str(section.get("title") or "").strip()
        if key == "overview":
            lines.append(f"## {title}\n")
            lines.append("| 指标 | 数值 |")
            lines.append("|------|------|")
            for metric in report_template.get("metrics") or []:
                metric_key = metric.get("key")
                label = metric.get("label")
                if metric_key not in metrics or not label:
                    continue
                lines.append(f"| {label} | {metrics[metric_key]} |")
            lines.append("")
        elif key == "missing_required_documents" and missing:
            lines.append(f"## {title}\n")
            lines.append("| 序号 | 文书类型 | 说明 |")
            lines.append("|------|---------|------|")
            for index, item in enumerate(missing, 1):
                lines.append(
                    f"| {index} | {item['section_type']} | 当前上传文件中未识别到「{item['section_type']}」。如本文件为完整归档病历，则构成文书缺失缺陷 |"
                )
            lines.append("")
        elif key == "finding_details" and fail_items:
            lines.append(f"## {title}\n")
            grouped: dict[str, list[dict[str, Any]]] = {}
            for item in fail_items:
                grouped.setdefault(item["_section"], []).append(item)
            row_index = 1
            for section_name, items in grouped.items():
                lines.append(f"### {section_name}\n")
                lines.append("| 序号 | 检查项 | 字段 | 严重程度 | 问题描述 | 原文证据 | 规则依据 |")
                lines.append("|------|--------|------|---------|---------|---------|---------|")
                items.sort(key=lambda item: severity_order.get(item["_severity"], 99))
                for item in items:
                    lines.append(
                        f"| {row_index} | {item.get('id', '')} | {_escape_markdown_cell(item.get('field'))} "
                        f"| {item['_severity']} | {_escape_markdown_cell(item.get('detail'))} "
                        f"| {_escape_markdown_cell(item.get('evidence'))} | {_escape_markdown_cell(_format_rule_citation(item, citation_registry=citation_registry))} |"
                    )
                    row_index += 1
                lines.append("")
        elif key == "completeness_warnings" and (warnings or contract_errors or contract_warnings):
            lines.append(f"## {title}\n")
            if contract_errors:
                lines.append("> 以下结果契约校验失败，当前报告可能不完整或存在遗漏：\n")
                for item in contract_errors:
                    lines.append(f"- [契约错误] {item.get('message', '未知错误')}")
                lines.append("")
            if contract_warnings:
                lines.append("> 以下结果契约存在提醒项，请结合原始 result 文件复核：\n")
                for item in contract_warnings:
                    lines.append(f"- [契约提醒] {item.get('message', '未知提醒')}")
                lines.append("")
            if warnings:
                lines.append("> 以下检查项未返回结果，可能存在遗漏：\n")
                for warning in warnings:
                    lines.append(f"- [{warning['item_id']}] {warning['section']} / {warning['field']}")
            lines.append("")
        elif key == "detected_documents":
            lines.append(f"## {title}\n")
            lines.append("| 序号 | 文书类型 | 具体名称 | 字符数 | 已检查 |")
            lines.append("|------|---------|---------|--------|--------|")
            for index, item in enumerate(scan_summary.get("sections", []), 1):
                checked = "✅" if item.get("has_checklist") else "—"
                lines.append(
                    f"| {index} | {item.get('section_type', '')} | {item.get('instance_name', '')} | {item.get('char_count', '')} | {checked} |"
                )
            lines.append("")

    lines.append("---\n")
    lines.append(f"**审核说明**：{report_template.get('footer_note') or '本报告由系统自动生成。'}\n")
    return "\n".join(lines)


def assemble_document_report(
    *,
    scan_bundle: dict[str, Any],
    result_files: list[dict[str, Any]],
    report_template: dict[str, Any],
    citation_registry: dict[str, list[dict[str, Any]]] | None = None,
    patient_name: str = "",
) -> dict[str, Any]:
    merged_results = merge_document_results(
        section_files=scan_bundle.get("section_files") or [],
        batch_files=scan_bundle.get("batch_files") or [],
        result_files=result_files,
    )
    warnings = validate_document_report_completeness(merged_results, result_files=result_files)
    warnings.extend(
        validate_document_field_hint_alignment(
            scan_bundle=scan_bundle,
            merged=merged_results,
        )
    )
    contract_validation = validate_document_result_contract(
        scan_bundle=scan_bundle,
        result_files=result_files,
    )
    report_markdown = build_document_report(
        scan_summary=scan_bundle.get("scan_summary") or {},
        merged_results=merged_results,
        warnings=warnings,
        contract_validation=contract_validation,
        citation_registry=citation_registry,
        report_template=report_template,
        patient_name=patient_name,
    )
    # ``publishable`` / ``fatal_errors`` surface contract-validation failures
    # to runtime callers without altering ``report_markdown``'s basic contract.
    # A non-empty ``fatal_errors`` means the runtime MUST NOT publish the
    # assembled Markdown — the run should fail with actionable detail so the
    # LLM (or operator) can re-process the missing sections instead of silently
    # shipping a 80% empty report.
    fatal_errors = list(contract_validation.get("errors") or [])
    publishable = not fatal_errors
    return {
        "merged_results": merged_results,
        "warnings": warnings,
        "contract_validation": contract_validation,
        "report_markdown": report_markdown,
        "publishable": publishable,
        "fatal_errors": fatal_errors,
    }
