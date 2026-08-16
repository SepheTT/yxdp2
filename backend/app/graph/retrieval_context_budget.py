"""Shared model-facing budget for semantic-parent retrieval context."""
from __future__ import annotations

from typing import Any, Iterable

from app.services.document_ingest_contract import unicode_tokenizer_v1


MAX_MODEL_PARENT_CONTEXTS = 4
MAX_MODEL_PARENT_CONTEXT_TOKENS = 3200
MAX_RETRIEVAL_CANDIDATES = 36
MAX_MODEL_CHILD_EVIDENCE = 12


def bound_parent_contexts(
    contexts: Iterable[dict[str, Any]],
    *,
    max_parents: int = MAX_MODEL_PARENT_CONTEXTS,
    max_tokens: int = MAX_MODEL_PARENT_CONTEXT_TOKENS,
) -> list[dict[str, Any]]:
    """Deduplicate and globally bound context-only semantic parents.

    The gateway applies the same limits per retrieval call. Review workflows
    issue one call per rule, so the consumer must re-apply the budget after
    merging those responses. Parent text is context only and can never become
    evidence.
    """
    parent_limit = max(0, min(int(max_parents), MAX_MODEL_PARENT_CONTEXTS))
    token_limit = max(0, min(int(max_tokens), MAX_MODEL_PARENT_CONTEXT_TOKENS))
    if parent_limit == 0 or token_limit == 0:
        return []

    output: list[dict[str, Any]] = []
    seen_parent_ids: set[str] = set()
    remaining_tokens = token_limit
    for raw in contexts:
        if len(output) >= parent_limit or remaining_tokens <= 0:
            break
        if not isinstance(raw, dict):
            continue
        parent_id = str(raw.get("semantic_parent_id") or "").strip()
        text = str(raw.get("context_text") or "")
        if not parent_id or not text.strip() or parent_id in seen_parent_ids:
            continue
        tokens = unicode_tokenizer_v1(text)
        if not tokens:
            continue
        take = min(len(tokens), remaining_tokens)
        bounded_text = text[: tokens[take - 1].char_end]
        output.append(
            {
                "semantic_parent_id": parent_id,
                "context_text": bounded_text,
                "hit_child_ids": list(
                    dict.fromkeys(
                        str(value).strip()
                        for value in (raw.get("hit_child_ids") or [])
                        if str(value or "").strip()
                    )
                )[:12],
                "context_is_evidence": False,
            }
        )
        seen_parent_ids.add(parent_id)
        remaining_tokens -= take
    return output
