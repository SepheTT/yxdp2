# Drug Label / Guideline KB Q&A Output Contract

The skill writes `/output/result.json`.

## Top Level

```json
{
  "schema_version": "drug_label_kb_qa_v1",
  "answer": "short answer summarizing what the source document states",
  "findings": []
}
```

## Finding

Each finding has:

- `finding_id`
- `aspect`: one of `usage`, `contraindications`, `precautions`
- `status`: `answered` or `insufficient_info`
- `conclusion`: what the bound KB document states about this aspect
- `reasoning`: brief reasoning tying the conclusion to the retrieved passage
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

## Insufficient Info

When the bound KB documents do not contain an answer, or no `evidence_token_id`
was returned by `search_skill_kb`, the finding must use:

- `status`: `insufficient_info`
- an empty `evidence` array
- a `conclusion` / `reasoning` explaining that the question could not be
  grounded in a bound KB document

Do not invent an `evidence_token_id`. Do not answer from the model's own
medical knowledge.
