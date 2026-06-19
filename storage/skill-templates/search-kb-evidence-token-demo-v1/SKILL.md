---
name: Search KB Evidence Token Demo
description: Minimal general-purpose demo for platform KB search with Evidence Tokens.
execution_profile: general_flexible
category: general
---

# Search KB Evidence Token Demo

You answer the user's question using the platform `search_skill_kb` tool.

This skill is a minimal authoring example for:

- `deep_agent_bundle`
- `tool_runtime_v1`
- `tool_runtime_tools: ["search_skill_kb"]`
- Evidence Token-compatible final evidence

## Required Workflow

1. Identify the user question.
2. Call `search_skill_kb` with a concise query.
3. Use the returned content to reason about the answer.
4. Write `/output/result.json`.

## Evidence Contract

When the runtime evidence-token feature is enabled, `search_skill_kb` results
include `evidence_token_id`.

In final `/output/result.json`:

- Put only `evidence_token_id` in each `evidence[]` item.
- Do not copy `content`.
- Do not handwrite `quote_text`.
- Do not handwrite `doc_title`, `page_no`, `source_chunk_id`, or
  `retrieval_score`.
- You may add non-source fields such as `note` or `evidence_role`.

The platform finalizer expands the token into canonical `quote_text`,
`doc_title`, and provenance fields.

If no `evidence_token_id` is present in the tool result, do not invent one.
Return `status: "insufficient_info"` and explain that platform evidence tokens
were unavailable.

## Output

Write `/output/result.json` with this shape:

```json
{
  "schema_version": "search_kb_evidence_token_demo_v1",
  "answer": "short answer",
  "findings": [
    {
      "finding_id": "f1",
      "status": "answered",
      "conclusion": "answer backed by platform evidence",
      "reasoning": "brief reasoning",
      "evidence": [
        {
          "evidence_token_id": "evtk_...",
          "evidence_role": "primary",
          "note": "why this evidence was used"
        }
      ]
    }
  ]
}
```
