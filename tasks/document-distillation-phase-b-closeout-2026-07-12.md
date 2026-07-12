# Phase B Version Lifecycle Closeout

Phase B adds immutable document versions around the existing distillation, review, repair, and approved-source-grounding path.

## Proven

- Expand-only lifecycle tables initialize idempotently.
- Registration is deterministic and one document can have only one current version.
- Activation and rollback are transactionally guarded.
- A real PostgreSQL integration path activates two consumable versions and rolls back to the prior version without mocks.
- Content-hash drift, source-manifest drift, missing consumable knowledge, and forged session context fail closed in executable tests.
- New Chat sessions resolve the current version on the server and remain pinned.
- Superseded sessions fail closed instead of silently rebinding.
- Remediation and repair rows bind to a version; superseded versions cannot mutate repairs.
- Lexical not-found responses state that absence is not proven and offer rephrase/omission actions.
- The existing non-PPI pilot migrated with dry-run, apply, and byte-stable repeated apply behavior.
- Rules, retrieval indexes, and skill bindings were not written.

## Not Proven

- Semantic or cross-document retrieval.
- Native-table evidence generality.
- Clinical signoff or production readiness.

The current lexical path may miss paraphrased questions. The doctor-facing UI discloses that limitation and never presents a retrieval miss as proof that the document lacks the topic.
