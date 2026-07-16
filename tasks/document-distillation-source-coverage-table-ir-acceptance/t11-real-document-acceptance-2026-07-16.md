# Document Distillation T11 Real Acceptance

Date: 2026-07-16

## Verdict

T11 cloud-MinerU acceptance is complete for the target consensus PDF.

- Real `mineru_table_first` parse: PASS
- Tables 1-7 structured and reviewable: PASS
- Source coverage terminal before publish: PASS
- Human content review and atomic publish: PASS
- Current-version KB projection with paragraph and table assets: PASS
- Default Agent paragraph and table retrieval against current version: PASS

This does not validate the hospital self-hosted MinerU path. The accepted run used the configured MinerU cloud adapter with `model_version=vlm`.

## Code And Runtime Anchor

- Phase C: PR #392, merge `e0f9da5d7e09f95c17effd99b9d8681e6815d494`
- T11 publish/retrieval fixes: PRs #406-#411
- Acceptance runtime main: `8dcaa7e92c59dc83e6befa26e9222133fdb9dbdf`

## Source And Run Identity

- Document: `doc_9c35aec32cf5d0bf96f100c25b2f2f69`
- Distillation run: `distill-20260716-e8717f27de`
- Parse run: `parse_run_427dc4be12ac5fe171af0072bb8feca8`
- Parse strategy/backend: `mineru_table_first`
- Parse status: `success`
- Model: `llmm_c2fefeb2f739410798bdaad8a2aec69d` (`MiniMax-M2.7`)
- Source file SHA256: `f80c240a778137525dba1a3b7b8666d1bbcc7b3363ee86091c3cebbec861b7de`
- Scope hash: `sha256:15921cc965a22b1b8ec1f34e27f45dca11e6cfe60688705cbfb6b208e78f9e01`
- Document IR hash: `sha256:5ef20df4a210edb7a6105732e5b9304cc632e21259cc224b5f5c06a76c3b15c4`
- Raw artifact hash: `sha256:df693fe33504126e421a979fb5805af780548ad1221734bfaa2a629c3be45a11`
- Distillation output hash: `sha256:69903df21b2b8416366167203bfdf89d179149ed4f8356bd53351099500323d3`
- Unit-call-set hash: `sha256:3f26ca92f5c9db423a296fb7e291d6faa880320c292c5d740000f10f4f0f66f3`

## MinerU And Table Structure

The committed probe is structure-only. No source PDF, raw zip, extracted prose, token, or local source path is committed.

- Probe report: `mineru-bbox-probe-2026-07-16.json`
- Probe SHA256: `67c554fdf7bdf86106be0e146358cba7c1855b7bf86d9a6c601b8df3e8c9c6a7`
- Content-list items: 399
- Items with bbox: 161
- Tables: 7
- Tables with HTML: 7
- Tables with nested content: 7
- Tables with bbox: 7
- HTML rows (`tr`): 80
- HTML cells (`td`): 387
- Detected captions: Table 1-7 and 表1-表7
- Final Document IR: 10 pages, 147 blocks, 7 structured tables, 80 rows, 387 cells
- Placeholder/parse-failed tables: 0

## Source Coverage And Human Review

- Coverage units: 635
- `extracted`: 488
- `excluded_with_reason`: 36
- `no_eligible_knowledge`: 111
- Pending: 0
- Needs human review: 0
- Blocking: 0
- Coverage complete: true
- Coverage state hash: `sha256:9125a31efc232dc028dfa874533173b80379e64c7be5a0344d65114d97486987`
- Table asset hash: `sha256:859095d53539ccd3716da59ca8caf8b8a4fc297e894b816f2aab4a0d8850815b`
- Confirmed table parents: 7/7

Content review:

- Generated candidates: 411
- Accepted: 205
- Rejected: 206
- Accepted items with PDF spot check: 205/205
- Reviewed table coverage: 7/7
- Decisions hash: `sha256:321f7de1130752642d04a31471312c6a3b0c2b470cf18ff33a0ff8aff5aac4a7`

## Publish And Projection

- Current version: `version_59caf8f73ae9e3a3c0c9de1060215a2d`
- Version number: 1
- Lifecycle: `current`
- Activated at: `2026-07-16T19:07:00.504299+00:00`
- Collection: `knowledge-v3b1b-d33241092522652e6ebfd57b`
- Projected KB document: `distilled_kb_doc_3eab495f865850ee516b573846f26e52`
- Source channel/tier/visibility: `distillation` / `system` / `system`
- Index status/searchable: `success` / true
- Source manifest hash: `sha256:d33241092522652e6ebfd57b7b18dc6b81236f01f1bea18d6b63f3eaa9501f74`
- Collection content hash: `sha256:286abab7787820a1371a5b3053ebcdd71ece68323db695a640c8a7e4b2ba9e31`
- Published coverage hash: `sha256:64203816f0403373a88a322bc052ee9db19e9d4be5534171638399738d03f6e2`
- Projection hash: `sha256:b2b12840e3189963c723077a7ee6cb6d337e135890ebf0f138f93cf545feb101`
- Approved knowledge items: 205
- Active searchable retrieval chunks: 219
- Paragraph assets: 116
- Table-row assets: 96
- Table-index assets: 7
- Projected tables: 7/7

Semantic retrieval is not active for this projection because the embedding identity is incomplete (`EMBEDDING_MODEL_REVISION` is blank). The accepted retrieval mode is `lexical_only`; Qdrant vector count for this projection remains zero.

## Default Agent Acceptance

### Pregnancy Question

- Session: `ad0e945a-35b2-4598-9234-c0d7c7bd09cf`
- Run: `ac73b833-2888-4056-bc8a-596ad9857d00`
- Search count: 1
- Scope mode/doc count: `all_readable_formal_kb` / 49
- Returned current-version evidence: page 3 paragraph plus page 5 table rows
- Answered: alternate monotherapy after first ASM failure for pregnancy/planned pregnancy; avoid or use valproate cautiously according to seizure type
- Citation audit: `ok=true`, stripped citations: 0
- Retrieval mode: `lexical_only`

### Tables 1-7 Question

- Session: `bdaabb32-954c-407a-9d5d-a66be90e19bb`
- Run: `26996c39-6305-4476-b055-f4b058f14f3c`
- Search count: 1
- Returned table indexes: 7/7
- Pages: 4, 5, 6, 6, 7, 8, 8
- Citation audit: `ok=true`, stripped citations: 0
- Retrieval mode: `lexical_only`

The runtime now hard-caps real `search_skill_kb` executions at three per run. Explicit table-number queries use current searchable table-index assets matched by document title, so a table-range question does not depend on repeated free-text retries.

## Known Limits

1. The accepted MinerU result is cloud/VLM-specific and must not be represented as self-hosted MinerU acceptance.
2. Retrieval is currently lexical-only until a complete embedding model identity is configured and the projection is embedded.
3. The pregnancy answer retrieved and cited the correct current-version evidence, but the model appended generic clinical wording about teratogenic risk and specialist assessment that was not present in the returned fragments. This is a post-retrieval text-grounding residual, not a retrieval or citation-identity failure. It should be handled separately if strict sentence-level grounding is required.

## Final Decision

GO for the completed Phase A/B/C document-distillation flow and T11 cloud real-document acceptance. The original failure mode is closed: the published KB is no longer a few reviewed snippets, tables 1-7 are first-class projected assets, and Default Agent can retrieve both paragraph and table evidence from the exact current version.
