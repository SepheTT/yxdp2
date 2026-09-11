from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Iterable

from app.core.config import get_settings
from app.services.document_distillation_scope import canonical_hash
from app.services.grounded_extraction.langextract_adapter import PlatformLangExtractModel
from app.services.grounded_extraction.current_engine import extract_current_candidates
from app.services.grounded_extraction.schemas import (
    CoverageSummary,
    ExtractionCandidate,
    ExtractorDescriptor,
    GroundedFact,
    GroundedFactSet,
    SourceUnit,
)
from app.services.grounded_extraction.verifier import verify_candidate


LANGEXTRACT_VERSION = "1.6.0"
PROMPT_VERSION = "grounded-clinical-facts/v1"
_PROMPT_DESCRIPTION = """Extract only facts stated verbatim in the source text.
Use exactly one class from medication, lab, diagnosis, recommendation, condition, exception, custom.
The extraction text must be the shortest complete verbatim source span that supports the fact.
Put only explicitly stated fields in attributes. Never infer missing dose, frequency, route, time, negation, or status.
Do not join text across separate source units.
Return exactly one JSON object with an "extractions" array; do not return prose
or Markdown fences."""


class GroundedExtractionError(RuntimeError):
    pass


def _normalize_extraction_attributes(raw: Any) -> dict[str, str | list[str]]:
    """Keep provider scalar types from invalidating an otherwise exact span.

    LangExtract preserves JSON scalar types from the model.  The platform
    contract intentionally stores display-safe strings, so an explicit number
    such as ``42`` must be normalized at this adapter boundary instead of
    causing Pydantic to discard the whole source unit.  Evidence eligibility
    still comes solely from the verbatim extraction span.
    """
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, str | list[str]] = {}
    for key, value in raw.items():
        if value is None:
            continue
        name = str(key)
        if isinstance(value, str):
            normalized[name] = value
            continue
        if isinstance(value, list):
            normalized[name] = [
                item
                if isinstance(item, str)
                else json.dumps(item, ensure_ascii=False, sort_keys=True)
                for item in value
                if item is not None
            ]
            continue
        normalized[name] = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return normalized


def _examples() -> list[Any]:
    import langextract as lx

    text = "患者口服阿司匹林 100 mg，每日一次。\n血肌酐 88 umol/L。\n诊断为高血压。"
    return [
        lx.data.ExampleData(
            text=text,
            extractions=[
                lx.data.Extraction(
                    extraction_class="medication",
                    extraction_text="患者口服阿司匹林 100 mg，每日一次。",
                    attributes={"name": "阿司匹林", "dose": "100 mg", "frequency": "每日一次", "route": "口服"},
                ),
                lx.data.Extraction(
                    extraction_class="lab",
                    extraction_text="血肌酐 88 umol/L。",
                    attributes={"item": "血肌酐", "value": "88", "unit": "umol/L"},
                ),
                lx.data.Extraction(
                    extraction_class="diagnosis",
                    extraction_text="诊断为高血压。",
                    attributes={"name": "高血压"},
                ),
            ],
        )
    ]


def _langextract_candidates(
    unit: SourceUnit,
    *,
    model: Any,
    max_char_buffer: int,
    prompt_description: str = _PROMPT_DESCRIPTION,
) -> list[ExtractionCandidate]:
    import langextract as lx
    from langextract import prompt_validation

    annotated = lx.extract(
        unit.text,
        prompt_description=prompt_description,
        examples=_examples(),
        model=model,
        fetch_urls=False,
        max_char_buffer=max_char_buffer,
        batch_length=1,
        max_workers=1,
        extraction_passes=1,
        show_progress=False,
        fence_output=False,
        resolver_params={"suppress_parse_errors": False},
        use_schema_constraints=False,
        prompt_validation_level=prompt_validation.PromptValidationLevel.OFF,
    )
    candidates: list[ExtractionCandidate] = []
    for extraction in list(getattr(annotated, "extractions", None) or []):
        fact_type = str(getattr(extraction, "extraction_class", "custom") or "custom")
        if fact_type not in {"medication", "lab", "diagnosis", "recommendation", "condition", "exception", "custom"}:
            fact_type = "custom"
        interval = getattr(extraction, "char_interval", None)
        alignment_value = getattr(getattr(extraction, "alignment_status", None), "value", None)
        candidates.append(
            ExtractionCandidate(
                fact_type=fact_type,
                extraction_text=str(getattr(extraction, "extraction_text", "") or ""),
                attributes=_normalize_extraction_attributes(
                    getattr(extraction, "attributes", None)
                ),
                alignment_status=str(alignment_value or "unaligned"),
                char_start=getattr(interval, "start_pos", None),
                char_end=getattr(interval, "end_pos", None),
            )
        )
    return candidates


def _dedupe_facts(facts: Iterable[GroundedFact]) -> list[GroundedFact]:
    merged: list[GroundedFact] = []
    seen: set[str] = set()
    for fact in facts:
        key = canonical_hash(
            {
                "fact_type": fact.fact_type,
                "value": fact.value,
                "source_refs": [ref.model_dump(mode="json") for ref in fact.source_refs],
                "status": fact.status,
            }
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(fact)
    return merged


def extract_grounded_fact_set(
    *,
    source_units: list[SourceUnit],
    source_scope: dict[str, Any],
    task_name: str,
    source_context: dict[str, Any],
    engine: str | None = None,
    mode: str = "batch",
    current_candidates: dict[str, list[ExtractionCandidate]] | None = None,
    max_model_calls_override: int | None = None,
    prompt_description_override: str | None = None,
) -> GroundedFactSet:
    settings = get_settings()
    selected_engine = str(engine or settings.grounded_extraction_engine)
    if selected_engine not in {"current", "langextract"}:
        raise GroundedExtractionError("grounded_extraction_unknown_engine")
    if mode not in {"interactive", "batch"}:
        raise GroundedExtractionError("grounded_extraction_unknown_mode")
    requested_scope = str(source_scope.get("scope") or "").strip()
    if selected_engine == "current" and requested_scope in {"guideline", "custom"}:
        # The current deterministic engine only implements the three clinical
        # regex scopes. Returning an empty, complete result for an unsupported
        # scope would falsely claim that the source contains no such facts.
        raise GroundedExtractionError("grounded_extraction_engine_scope_unsupported")
    max_chars = (
        settings.grounded_extraction_max_eligible_chars_interactive
        if mode == "interactive"
        else settings.grounded_extraction_max_eligible_chars_batch
    )
    max_calls = (
        settings.grounded_extraction_max_model_calls_interactive
        if mode == "interactive"
        else settings.grounded_extraction_max_model_calls_batch
    )
    if max_model_calls_override is not None:
        max_calls = min(max_calls, max(1, int(max_model_calls_override)))
    timeout_seconds = (
        settings.grounded_extraction_timeout_seconds_interactive
        if mode == "interactive"
        else settings.grounded_extraction_timeout_seconds_batch
    )
    eligible = [unit for unit in source_units if unit.eligible]
    eligible_chars = sum(len(unit.text) for unit in eligible)
    if eligible_chars > max_chars:
        raise GroundedExtractionError("grounded_extraction_eligible_char_budget_exceeded")
    if selected_engine == "langextract" and settings.model_registry_enabled != "true":
        raise GroundedExtractionError("grounded_extraction_registry_required")

    model = None
    if selected_engine == "langextract":
        model = PlatformLangExtractModel.create(
            task_name=task_name,
            source_context=source_context,
            max_model_calls=max_calls,
            timeout_seconds=timeout_seconds,
        )
    started = time.monotonic()
    prompt_description = str(prompt_description_override or _PROMPT_DESCRIPTION).strip()
    facts: list[GroundedFact] = []
    unresolved: list[dict[str, Any]] = []
    processed_units = 0
    failed_units = 0
    processed_chars = 0
    for unit in eligible:
        if time.monotonic() - started > timeout_seconds:
            unresolved.append({"unit_id": unit.unit_id, "reason_code": "grounded_extraction_timeout"})
            failed_units += 1
            continue
        try:
            if selected_engine == "langextract":
                receipt_start = len(getattr(model, "receipts", []) or [])
                model.set_source_unit(unit.unit_id)
                candidates = _langextract_candidates(
                    unit,
                    model=model,
                    max_char_buffer=settings.grounded_extraction_max_char_buffer,
                    prompt_description=prompt_description,
                )
                for receipt in list(getattr(model, "receipts", []) or [])[receipt_start:]:
                    if isinstance(receipt, dict):
                        receipt["unit_id"] = unit.unit_id
            else:
                candidates = (
                    list((current_candidates or {}).get(unit.unit_id) or [])
                    if current_candidates is not None
                    else extract_current_candidates(unit)
                )
            expected_source_version = None
            if unit.locator.locator_space in {"document_ir_block", "document_ir_cell"}:
                expected_source_version = str(source_scope.get("document_ir_hash") or "") or None
            elif unit.locator.locator_space == "runtime_file_unit":
                expected_source_version = str(source_scope.get("file_sha256") or "") or None
            facts.extend(
                verify_candidate(
                    candidate,
                    source_unit=unit,
                    expected_source_version=expected_source_version,
                )
                for candidate in candidates
            )
            processed_units += 1
            processed_chars += len(unit.text)
        except (TimeoutError, RuntimeError, ValueError, TypeError) as exc:
            failed_units += 1
            unresolved.append(
                {
                    "unit_id": unit.unit_id,
                    "reason_code": "grounded_extraction_unit_failed",
                    "error_type": type(exc).__name__,
                }
            )

    receipts = list(getattr(model, "receipts", []) or []) if model is not None else []
    prompt_hash = "sha256:" + hashlib.sha256(
        json.dumps({"version": PROMPT_VERSION, "description": prompt_description}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    schema_hash = "sha256:" + hashlib.sha256(
        json.dumps(GroundedFactSet.model_json_schema(), ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    complete = failed_units == 0 and processed_units == len(eligible)
    warnings = []
    if not complete:
        warnings.append({"code": "coverage_incomplete"})
    return GroundedFactSet(
        source_scope=source_scope,
        extractor=ExtractorDescriptor(
            engine=selected_engine,
            engine_version=LANGEXTRACT_VERSION if selected_engine == "langextract" else "platform-current/v1",
            model_registry_snapshot={"receipts": receipts, "model_call_count": len(receipts)},
            prompt_hash=prompt_hash,
            schema_hash=schema_hash,
            extraction_passes=1,
        ),
        coverage=CoverageSummary(
            eligible_units=len(eligible),
            processed_units=processed_units,
            failed_units=failed_units,
            eligible_chars=eligible_chars,
            processed_chars=processed_chars,
            complete=complete,
        ),
        facts=_dedupe_facts(facts),
        unresolved=unresolved,
        warnings=warnings,
    )


def grounded_fact_set_to_segment_facts(fact_set: GroundedFactSet) -> dict[str, Any]:
    result: dict[str, Any] = {
        "diagnoses": [],
        "medications": [],
        "medication_changes": [],
        "adverse_events": [],
        "lab_results": [],
        "vitals": [],
        "procedures": [],
        "course_events": [],
        "comorbidities": [],
        "discharge_medications": [],
    }
    for fact in fact_set.facts:
        if fact.status != "verified":
            continue
        value = dict(fact.value)
        text = str(value.pop("text", "") or "")
        if fact.fact_type == "medication":
            result["medications"].append(
                {
                    "name": str(value.get("name") or text),
                    "dose": value.get("dose"),
                    "frequency": value.get("frequency"),
                    "route": value.get("route"),
                    "start": value.get("start"),
                    "stop": value.get("stop"),
                    "source": text,
                }
            )
        elif fact.fact_type == "lab":
            result["lab_results"].append(
                {
                    "item": str(value.get("item") or text),
                    "value": value.get("value"),
                    "unit": value.get("unit"),
                    "time": value.get("time"),
                }
            )
        elif fact.fact_type == "diagnosis":
            result["diagnoses"].append(str(value.get("name") or text))
    return result
