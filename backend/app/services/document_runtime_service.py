from __future__ import annotations

import copy
from typing import Any

from app.services.document_field_hint_service import build_document_field_check_summary
from app.services.document_section_service import scan_document_sections


def _build_checklists_by_category(facts_contract: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(facts_contract, dict):
        return {}
    registry: dict[str, dict[str, Any]] = {}
    for output in facts_contract.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        category = str(output.get("checklist_category") or "").strip()
        checklist = output.get("checklist")
        if not category or not isinstance(checklist, dict):
            continue
        registry[category] = copy.deepcopy(checklist)
    return registry


def _derive_result_file_name(batch_file: str) -> str:
    name = str(batch_file or "").strip()
    if name.startswith("batch_") and name.endswith(".json"):
        return f"result_{name[len('batch_'):]}"
    stem = name[:-5] if name.endswith(".json") else name
    return f"result_{stem}.json"


def _derive_result_template_file_name(result_file: str) -> str:
    name = str(result_file or "").strip()
    if name.startswith("result_"):
        return f"result_template_{name[len('result_'):]}"
    return f"result_template_{name}"


def build_document_scan_bundle(
    *,
    parsed_text: str = "",
    parsed_pages: list[dict[str, Any]] | None = None,
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    source_file: str = "",
    classifier: str = "regex",
) -> dict[str, Any]:
    """Build the document scan bundle consumed by skill runtime prewarm.

    ``classifier`` is an opt-in switch forwarded to ``scan_document_sections``:
      - ``"regex"`` (default): existing keyword-based section detection
      - ``"llm"``: LLM-driven classification with automatic fallback to
        regex on failure (see ``scan_document_sections`` docstring).

    Existing callers that do not pass ``classifier`` keep their current
    behaviour. Only the chat deep-agent prewarm path opts into ``"llm"``;
    the LangGraph review workflow stays on ``"regex"``.
    """
    checklists_by_category = _build_checklists_by_category(facts_contract)
    scan_result = scan_document_sections(
        parsed_text=parsed_text,
        parsed_pages=parsed_pages,
        section_schema=section_schema,
        checklists_by_category=checklists_by_category,
        classifier=classifier,
    )

    section_files: list[dict[str, Any]] = []
    summary_sections: list[dict[str, Any]] = []
    for index, section in enumerate(scan_result.get("sections") or []):
        checklist = copy.deepcopy(section.get("checklist")) if isinstance(section.get("checklist"), dict) else None
        section_file = {
            "index": index,
            "section_type": section.get("section_type"),
            "instance_name": section.get("instance_name"),
            "pages": list(section.get("pages") or []),
            "char_count": int(section.get("char_count") or 0),
            "text": str(section.get("text") or ""),
            "checklist": checklist,
        }
        section_files.append(section_file)
        summary_sections.append(
            {
                "index": index,
                "file": f"section_{index}.json",
                "section_type": section.get("section_type"),
                "instance_name": section.get("instance_name"),
                "pages": list(section.get("pages") or []),
                "char_count": int(section.get("char_count") or 0),
                "has_checklist": checklist is not None,
                "checklist_items": len((checklist or {}).get("items", [])),
                "evidence": str(section.get("evidence") or ""),
            }
        )

    batch_files: list[dict[str, Any]] = []
    batches_summary: list[dict[str, Any]] = []
    result_template_files: list[dict[str, Any]] = []
    section_result_contract = copy.deepcopy(
        facts_contract.get("section_result_contract") or {}
    ) if isinstance(facts_contract, dict) else {}
    for batch in scan_result.get("batches") or []:
        batch_file = {
            "checklist_category": batch.get("checklist_category"),
            "batch_file": batch.get("batch_file"),
            "checklist": copy.deepcopy(batch.get("checklist")) if isinstance(batch.get("checklist"), dict) else None,
            "sections": copy.deepcopy(batch.get("sections") or []),
        }
        batch_files.append(batch_file)
        batches_summary.append(
            {
                "file": batch.get("batch_file"),
                "checklist_category": batch.get("checklist_category"),
                "section_count": int(batch.get("section_count") or 0),
                "total_chars": int(batch.get("total_chars") or 0),
                "checklist_items": int(batch.get("checklist_items") or 0),
            }
        )
        result_file = _derive_result_file_name(str(batch.get("batch_file") or ""))
        template_file = _derive_result_template_file_name(result_file)
        result_template_files.append(
            {
                "template_file": template_file,
                "result_file": result_file,
                "batch_file": str(batch.get("batch_file") or ""),
                "checklist_category": batch.get("checklist_category"),
                "payload": {
                    "checklist_category": batch.get("checklist_category"),
                    "section_results": [
                        {
                            "section_index": section.get("section_index"),
                            "instance_name": section.get("instance_name"),
                            "total": len((batch.get("checklist") or {}).get("items", [])),
                            "pass_ids": [],
                            "na_ids": [],
                            "fails": [],
                        }
                        for section in batch.get("sections") or []
                        if isinstance(section, dict)
                    ],
                    "_contract": {
                        "required_keys": copy.deepcopy(section_result_contract.get("required_keys") or []),
                        "fail_item_keys": copy.deepcopy(section_result_contract.get("fail_item_keys") or []),
                        "evidence_max_chars": int(section_result_contract.get("evidence_max_chars") or 0),
                        "detail_max_chars": int(section_result_contract.get("detail_max_chars") or 0),
                        "checklist_items": len((batch.get("checklist") or {}).get("items", [])),
                    },
                },
            }
        )

    field_check_summary = build_document_field_check_summary(section_files=section_files)
    field_hints_by_index = {
        int(section.get("section_index") or 0): copy.deepcopy(section.get("field_hints") or [])
        for section in (field_check_summary.get("sections") or [])
        if isinstance(section, dict)
    }
    field_hint_fail_counts = {
        int(section.get("section_index") or 0): len(section.get("high_confidence_fail_ids") or [])
        for section in (field_check_summary.get("sections") or [])
        if isinstance(section, dict)
    }
    for section_file in section_files:
        section_index = int(section_file.get("index") or 0)
        section_file["field_hints"] = copy.deepcopy(field_hints_by_index.get(section_index) or [])
    for summary in summary_sections:
        section_index = int(summary.get("index") or 0)
        summary["field_hint_fail_suggestions"] = int(field_hint_fail_counts.get(section_index) or 0)

    contract_summary = {
        "contract_id": str(facts_contract.get("contract_id") or "").strip() if isinstance(facts_contract, dict) else None,
        "required_facts": copy.deepcopy(facts_contract.get("required_facts") or []) if isinstance(facts_contract, dict) else [],
        "fact_groups": copy.deepcopy(facts_contract.get("fact_groups") or []) if isinstance(facts_contract, dict) else [],
        "section_result_contract": section_result_contract,
        "expected_result_files": [
            {
                "template_file": item.get("template_file"),
                "result_file": item.get("result_file"),
                "batch_file": item.get("batch_file"),
                "checklist_category": item.get("checklist_category"),
                "section_count": len((item.get("payload") or {}).get("section_results") or []),
                "checklist_items": int(((item.get("payload") or {}).get("_contract") or {}).get("checklist_items") or 0),
            }
            for item in result_template_files
        ],
    }

    return {
        "schema_id": scan_result.get("schema_id"),
        "facts_contract_id": str(facts_contract.get("contract_id") or "").strip() if isinstance(facts_contract, dict) else None,
        "scan_summary": {
            "source_file": source_file,
            "total_chars": int(scan_result.get("total_chars") or 0),
            "total_pages": int(scan_result.get("total_pages") or 0),
            "sections_found": len(section_files),
            "sections": summary_sections,
            "batches": batches_summary,
            "not_identified_in_file": copy.deepcopy(scan_result.get("not_identified_in_file") or []),
            "summary": copy.deepcopy(scan_result.get("summary") or {}),
        },
        "section_files": section_files,
        "batch_files": batch_files,
        "contract_summary": contract_summary,
        "result_template_files": result_template_files,
        "field_check_summary": field_check_summary,
        # ``classifier_backend_used`` reflects what actually ran (may be
        # ``"llm_fallback_to_regex"`` when the LLM underreported); surfacing
        # it lets runtime prewarm traces distinguish "asked for LLM but
        # recall floor triggered fallback" from "LLM succeeded cleanly".
        "classifier_backend_used": scan_result.get("classifier_backend_used") or "regex",
    }
