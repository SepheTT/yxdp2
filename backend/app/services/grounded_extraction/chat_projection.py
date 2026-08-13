from __future__ import annotations

from typing import Any, Iterable

from app.services.document_distillation_scope import canonical_hash
from app.services.grounded_extraction.schemas import GroundedFactSet


GROUNDED_CHAT_CONTRACT_VERSION = "grounded_fact_set/v1"


def _fact_set(value: Any) -> GroundedFactSet | None:
    try:
        return GroundedFactSet.model_validate(value)
    except (TypeError, ValueError):
        return None


def grounded_fact_sets_from_run_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    values: list[Any] = []
    direct = result.get("grounded_fact_sets")
    if isinstance(direct, list):
        values.extend(direct)
    trace = result.get("trace")
    if isinstance(trace, dict):
        for child in trace.get("child_runs") or []:
            if isinstance(child, dict) and isinstance(child.get("grounded_fact_sets"), list):
                values.extend(child["grounded_fact_sets"])
        terminal = trace.get("terminal_result")
        if isinstance(terminal, dict) and isinstance(terminal.get("grounded_fact_sets"), list):
            values.extend(terminal["grounded_fact_sets"])
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for value in values:
        parsed = _fact_set(value)
        if parsed is None:
            continue
        # The schema hash identifies the contract, not one extraction result.
        # Deduplicate only byte-equivalent fact sets repeated through nested run
        # projections; distinct nodes in the same run must all reach Chat.
        identity = canonical_hash(parsed.model_dump(mode="json"))
        if identity in seen:
            continue
        seen.add(identity)
        output.append(parsed.model_dump(mode="json"))
    return output


def project_grounded_fact_sets_to_chat_answer(values: Iterable[Any]) -> dict[str, Any] | None:
    sets = [parsed for parsed in (_fact_set(value) for value in values) if parsed is not None]
    if not sets:
        return None
    facts: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    eligible_units = processed_units = failed_units = eligible_chars = processed_chars = 0
    complete = True
    for fact_set in sets:
        coverage = fact_set.coverage
        eligible_units += coverage.eligible_units
        processed_units += coverage.processed_units
        failed_units += coverage.failed_units
        eligible_chars += coverage.eligible_chars
        processed_chars += coverage.processed_chars
        complete = complete and coverage.complete
        for fact in fact_set.facts:
            value = dict(fact.value)
            entry = {
                "fact_id": fact.fact_id,
                "fact_type": fact.fact_type,
                "value": value,
                "status": fact.status,
                "alignment_status": fact.alignment_status,
                "reason_codes": list(fact.reason_codes),
                "source_count": len(fact.source_refs),
            }
            facts.append(entry)
            if fact.status != "verified" or not fact.source_refs:
                continue
            source_refs: list[dict[str, Any]] = []
            for ref in fact.source_refs:
                locator = ref.locator
                if not locator.runtime_source_key:
                    continue
                source_refs.append(
                    {
                        "source_key": locator.runtime_source_key,
                        "run_id": locator.run_id,
                        "file_id": locator.file_id,
                        "file_sha256": locator.file_sha256,
                        "unit_id": locator.unit_id,
                        "unit_hash": locator.source_text_hash,
                        "parser_version": locator.parser_version,
                        "locator_space": locator.locator_space,
                        "page_no": locator.page_no,
                        "page_semantics": locator.page_semantics,
                        "section": locator.structural_path,
                        "quote_text": ref.quote_text,
                        "quote_hash": ref.quote_hash,
                        "matched_excerpt": ref.quote_text,
                        "raw_start_offset": ref.raw_start_offset,
                        "raw_end_offset": ref.raw_end_offset,
                    }
                )
            if source_refs:
                citations.append(
                    {
                        "item_id": fact.fact_id,
                        "claim_text": str(value.get("text") or value),
                        "review_status": "verified",
                        "source_refs": source_refs,
                    }
                )
    verified = sum(1 for item in facts if item["status"] == "verified")
    pending = len(facts) - verified
    answer_status = "answered" if complete and pending == 0 else "partial"
    return {
        "contract_version": GROUNDED_CHAT_CONTRACT_VERSION,
        "answer_status": answer_status,
        "answerability": "direct" if answer_status == "answered" else "partial",
        "decision_status": "ok",
        "answer_text": (
            f"已抽取 {len(facts)} 条结构化事实，其中 {verified} 条已通过原文校验"
            + (f"，{pending} 条待复核" if pending else "")
            + ("。" if complete else "；本次覆盖不完整。")
        ),
        "evidence_tier": "source_document",
        "knowledge_citations": citations,
        "raw_block_matches": [],
        "grounded_facts": facts,
        "coverage": {
            "eligible_units": eligible_units,
            "processed_units": processed_units,
            "failed_units": failed_units,
            "eligible_chars": eligible_chars,
            "processed_chars": processed_chars,
            "complete": complete,
        },
        "limitations": [] if complete else ["部分原文单元未完成处理，结果不代表全文穷举完成。"],
    }
