# Search KB Evidence Token Demo Output Contract

The skill writes `/output/result.json`.

## Top Level

```json
{
  "schema_version": "search_kb_evidence_token_demo_v1",
  "answer": "short answer",
  "findings": []
}
```

## Finding

Each finding has:

- `finding_id`
- `status`: `answered` or `insufficient_info`
- `conclusion`
- `reasoning`
- `evidence`

## Evidence

When `status` is `answered`, each evidence item must be token-only:

```json
{
  "evidence_token_id": "evtk_...",
  "evidence_role": "primary",
  "note": "why this evidence was used"
}
```

The agent must not write source fields such as:

- `content`
- `quote_text`
- `doc_title`
- `page_no`
- `source_chunk_id`
- `retrieval_score`

The platform Evidence Token finalizer owns those fields.

