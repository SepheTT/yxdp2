# Medical RAG evidence-first mode

`DOCUMENT_RAG_PROSE_RESPONSE_MODE` controls only the ordinary prose response
stage. Its accepted values are `legacy` and `evidence_only`; missing, empty, or
unknown values resolve to `legacy`.

The default remains:

```dotenv
DOCUMENT_RAG_PROSE_RESPONSE_MODE=legacy
```

For a local evidence-review run, use:

```dotenv
DOCUMENT_RAG_PROSE_RESPONSE_MODE=evidence_only
DOCUMENT_RAG_STRUCTURAL_QA_MODE=off
DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_ENABLED=true
DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_ITEMS=3
DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_CHARS=600
```

In `evidence_only`, ACL, lifecycle, Retrieval Gateway, candidate validation,
Receipt, and reranking still run. Ordinary prose Answerability and Target
Rescue do not run. The public result is `evidence_review_required` with no
formal answer, selected evidence, or citation. Related Evidence Preview remains
an extractive locator for user review and is never promoted to a citation.

This setting does not activate Structural QA, change Model Registry routes, or
alter the default `legacy` behavior.
