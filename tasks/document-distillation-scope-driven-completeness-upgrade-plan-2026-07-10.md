# Document Distillation: Scope-Driven Completeness Upgrade Plan

- Date: 2026-07-10
- Status: writing plan, ready for review
- Branch: `codex/document-distillation-scope-driven-plan`
- Mainline: user intent -> document structure map -> scope contract -> complete evidence-grounded distillation -> coverage audit -> human content review
- Primary audience: build-phase administrators, pharmacy knowledge maintainers, and reviewers

## 0. Executive Decision

The next implementation cycle must replace the current sampling-oriented distillation behavior with a scope-driven and coverage-audited workflow.

The user, not a hidden prompt limit, decides what the system should distill:

1. **Full valuable knowledge**: process every eligible document structure node and account for every omission.
2. **Selected sections/topics**: process only user-selected document structures and account for that selected scope completely.
3. **Custom objective**: compile a natural-language request into an explicit scope contract that the user confirms before model execution.

The configured strong build model then performs the selected work. The system proves coverage through a structure ledger and exact evidence checks. An independent reviewer model may suggest decisions, but only the human reviewer can make content decisions.

This is one consolidated implementation cycle. It must include the scope UI, structure-aware pipeline, completeness ledger, evidence hardening, regression tests, and a new real run of the current anti-seizure guideline. Do not split it into cosmetic micro-phases.

### 0.1 Why this is the shortest correct path

The current v3c real pilot exposed a structural defect, not an isolated bad candidate:

- the source contains 13 numbered clinical questions and 16 numbered recommendations;
- the prompt limits each distillation unit to at most 4 items;
- pages 1-5 produced 4 items and pages 6-9 produced 4 items, both hitting that limit;
- pages 10-12 were mostly bibliography material and produced 1, 0, and 0 items;
- the one bibliography-derived item survived both extraction and second-model suggestion;
- source evidence was bound to a whole page-sized block rather than a precise supporting span.

Increasing `4` to a larger number would not fix structure loss, bibliography leakage, or unverifiable completeness. The correct unit of work is a user-confirmed document structure node, not an arbitrary character window.

### 0.2 Mainline guardrail

This plan remains on the generic document-distillation mainline:

```text
authorized document
  -> structure discovery
  -> user-confirmed distillation scope
  -> strong-model extraction
  -> exact evidence verification
  -> completeness ledger
  -> independent suggestion
  -> human content review
  -> later knowledge staging and reuse
```

The anti-seizure guideline is a real regression source, not the product goal. PPI is not part of this cycle.

### 0.3 Non-goals

This cycle does not:

- write approved knowledge to PostgreSQL;
- publish `rule_assets` or hard validators;
- bind knowledge to a Skill;
- create a RAG index or runtime retrieval surface;
- repair PPI staging data;
- build bulk processing for hundreds of documents;
- replace the existing PDF/OCR engine;
- claim parser-proven table structure when only flat text exists;
- treat model review as clinical signoff;
- ask the hospital runtime model to distill documents.

## 1. Verified Current Failure

### 1.1 Sampling is encoded in the prompt

`backend/app/llm/prompts/tasks/document_distillation_extract.md` currently says:

```text
Return one JSON object with an items array containing at most 4 items for this unit.
Prioritize the highest-value ... claims.
```

The pipeline also groups blocks by character budget (`document_distillation_unit_target_chars=12000`) instead of semantic document structure. The model therefore samples a few items from large page groups rather than accounting for every recommendation or useful section.

### 1.2 Bibliography is not a deterministic source role

`build_source_packet(...)` currently emits page-derived `text_segment` blocks. In the real pilot, PDF extraction did not preserve blank-paragraph boundaries, so each page became one large block. Bibliography pages were not classified as bibliography and remained eligible model input.

The prompt says not to use bibliography entries, but the real distiller explicitly recognized a bibliography title and still emitted a candidate. The server accepted it because the block ID was valid and the claim was non-empty. The second model then accepted the lexical match without recognizing the source role.

Prompt instructions alone are therefore not an enforceable bibliography gate.

### 1.3 Evidence is too coarse

`_source_ref_for_candidate(...)` currently copies the complete selected block into `quote_text`. When a block is a whole page, the review UI displays author metadata and a long reference list even when the matching phrase is near the end of the page.

The UI is showing an associated source block, not a precise supporting quote. That is insufficient for efficient human review and can hide bibliography-only support.

### 1.4 The current run is a negative regression fixture

The local-only run `v3c-anti-seizure-adr-20260710` must be preserved unchanged as a negative fixture. It must not be submitted, imported, or overwritten.

The new pipeline must prove that it:

- does not return the bibliography-derived candidate;
- does not silently cap content-rich structures at four items;
- does not display a whole page as one evidence quote;
- accounts for all 13 clinical questions and 16 recommendations in full mode.

## 2. Product Contract: User Chooses the Scope

### 2.1 Two independent choices

The UI must separate:

1. **Content scope**: what parts and knowledge types to distill.
2. **Intended outlets**: how accepted knowledge may later be used.

Selecting an outlet does not change evidence requirements and does not directly publish anything.

### 2.2 Scope modes

#### Mode A: Full valuable knowledge

User-facing label: `全文有价值知识`

Operational definition:

- every eligible structure node is processed;
- every numbered recommendation and clinical question is accounted for;
- every eligible node ends in one terminal ledger state;
- duplicates may be merged only with an explicit mapping;
- excluded material has a deterministic or reviewed reason;
- there is no hidden per-unit item cap that can produce a successful but incomplete run.

For numbered recommendations, "accounted" is stricter than a model-provided empty result: each recommendation must produce at least one evidence-grounded candidate, or enter `blocked_needs_human`. A model cannot make a full run pass merely by returning `no_eligible_knowledge` for an explicit recommendation.

"Full" does not mean storing every sentence. It means complete accounting of all reusable clinical knowledge in the declared ontology.

Default eligible knowledge types:

- recommendation;
- contraindication;
- conditional indication;
- dose;
- administration;
- monitoring recommendation;
- risk factor;
- adverse-effect evidence;
- special-population condition;
- definition;
- policy constraint;
- useful quantitative evidence summary.

Default excluded source roles:

- bibliography;
- author and affiliation metadata;
- publication metadata;
- conflict-of-interest declaration;
- editorial footer/header;
- duplicate rendering noise.

#### Mode B: Selected structures

User-facing label: `按章节选择`

The user selects one or more nodes from the discovered document map. Completeness is measured only inside the selected structures, but every selected node must still reach a terminal ledger state.

Example:

```text
Select:
- 妊娠期风险
- 剂量相关风险
- 血药浓度监测
```

#### Mode C: Custom objective

User-facing label: `自定义目标`

The user writes a natural-language objective, for example:

```text
只蒸馏妊娠期用药风险、剂量、禁忌和监测要求，用于药学点评和 RAG。
```

A strong build model may compile this request into a proposed explicit scope contract, but it cannot start distillation immediately. The UI must show the compiled sections, knowledge types, exclusions, and outlets for user confirmation.

### 2.3 Intended outlets

The user may select one or more future outlets:

- Source-grounded RAG;
- Structured RAG;
- Pharmacy review checklist;
- Validator candidate;
- Human-review-only knowledge.

These values remain target metadata. In this cycle:

- every candidate remains a draft;
- no candidate becomes a published validator;
- no candidate emits a hard finding;
- actual execution depth remains consumer-dependent in later phases.

### 2.4 Scope contract

Persist a file-backed contract under the ignored run directory:

```json
{
  "schema_version": "document_distillation_scope/v1",
  "mode": "full | selected | custom",
  "objective_text": "",
  "selected_structure_node_ids": [],
  "selected_knowledge_types": [],
  "excluded_source_roles": [],
  "desired_outlets": [],
  "completeness_policy": "full_accounting | selected_accounting",
  "compiled_by_model": false,
  "confirmed_by_user": true,
  "confirmed_at": "...",
  "structure_map_hash": "sha256:...",
  "scope_hash": "sha256:..."
}
```

Rules:

- the server computes both hashes;
- a custom scope cannot execute before explicit confirmation;
- changing scope after model execution creates a new attempt and invalidates prior output;
- a scope cannot include bibliography or publication metadata as executable evidence sources;
- full mode cannot silently downgrade to selected mode.

## 3. Structure Discovery Before Distillation

### 3.1 New pre-distillation sequence

```text
upload
  -> parse PDF
  -> immutable raw page blocks
  -> deterministic structural re-segmentation
  -> structure discovery
  -> show document map
  -> user confirms scope
  -> estimate work and model cost
  -> distill
```

The current UI starts from upload/model selection. Extend preflight so that parsing, structural re-segmentation, and structure discovery happen before extraction calls.

### 3.2 Role-homogeneous structural blocks

The current page blocks remain immutable parser evidence. Structure discovery must add a second deterministic segmentation layer; it must not classify a mixed whole page as one semantic role.

For each raw page block:

1. detect normalized heading boundaries for numbered clinical questions, numbered recommendations, top-level sections, and bibliography starts;
2. map every detected normalized boundary back to the original raw character offsets;
3. split the page into non-overlapping structural blocks without rewriting source text;
4. store `parent_page_block_id`, `raw_start_offset`, `raw_end_offset`, `raw_text_hash`, and `source_role`;
5. derive the structural block ID from the parent block hash, raw offsets, and role;
6. attach adjacent explanatory body to its owning recommendation/question node until the next peer heading, including safe cross-page continuation.

A page containing both body text and bibliography must be split at the bibliography boundary. It is forbidden to classify the entire mixed page as either body or bibliography.

Heading detection must tolerate PDF line breaks, Unicode/full-width numbering, and whitespace between heading characters, while preserving raw offsets. If a numbered heading is detected but its boundary cannot be mapped unambiguously, mark the affected range `needs_structure_review`; do not silently fall back to one whole-page node.

Bibliography handling:

- recognize explicit headings such as whitespace-variant Chinese reference headings and `References`;
- after an explicit bibliography start, citation-dense continuation blocks remain bibliography through EOF unless a later deterministic top-level non-bibliography heading is found;
- if the end boundary is ambiguous, mark the range `needs_structure_review` rather than returning it to body eligibility;
- bibliography splitting and classification happen before any extraction-model input is assembled.

### 3.3 Structure map

Write `structure_map.json` with nodes such as:

```json
{
  "schema_version": "document_structure_map/v1",
  "nodes": [
    {
      "structure_node_id": "...",
      "parent_id": null,
      "role": "clinical_question | recommendation | explanatory_body | table_candidate | definition | bibliography | metadata | other",
      "label": "...",
      "ordinal": "14",
      "page_numbers": [8],
      "structural_block_ids": ["sblock_..."],
      "candidate_boundary_ids": [],
      "source_role_confidence": "deterministic | heuristic | model_suggested",
      "eligible_for_distillation": true
    }
  ]
}
```

Each structure node references role-homogeneous structural blocks, not unsplit raw page blocks. The immutable parent page-block IDs and raw offsets remain available for audit and PDF-page reconstruction.

### 3.4 Deterministic source-role gates

At minimum, implement deterministic classifiers for:

- numbered clinical-question headings;
- numbered recommendation headings;
- bibliography section boundaries and citation-dense continuation pages;
- publication/author metadata;
- repeated headers and footers;
- table-like text candidates.

Bibliography classification is fail closed:

- a block classified as bibliography is not sent to the extraction prompt;
- a model cannot override bibliography into an eligible body role;
- bibliography may remain available as document provenance, but not as direct claim evidence;
- a candidate referencing a bibliography block fails validation before review.

### 3.5 Generic-document fallback

Not all labels or local policies contain numbered recommendations. For generic documents:

- preserve headings when available;
- otherwise create page/paragraph body nodes;
- classify source roles conservatively;
- mark ambiguous nodes `needs_structure_review` rather than claiming full completeness;
- do not make the anti-seizure heading vocabulary a global requirement.

### 3.6 Table honesty

The existing parser exposes flat text. Therefore:

- `table_candidate` means only that the text appears tabular;
- table rows may produce support-only candidates after human verification;
- no output may claim parser-proven row/cell fidelity without measured evidence;
- full mode ledger may mark a table `blocked_needs_human` when safe extraction is not possible.

## 4. Structure-Aligned Distillation

### 4.1 Unit construction

Replace character-first grouping with structure-first units:

- one numbered recommendation and its explanatory body should remain together when within the token budget;
- one clinical question may own several recommendation nodes;
- split a structure node only when it exceeds the hard token limit;
- never merge bibliography with body content;
- preserve the owning `structure_node_id` in every unit.

Character and token limits remain safety controls, not completeness controls.

### 4.2 Remove successful truncation

Remove the semantic contract `at most 4 items for this unit`.

The replacement model response must include:

```json
{
  "structure_node_id": "...",
  "items": [],
  "node_complete": true,
  "continuation_required": false,
  "accounted_structural_block_ids": [],
  "no_item_reason": ""
}
```

If output size requires multiple calls:

- continuation is explicit;
- each call has its own receipt and audit row;
- the server merges by stable item identity;
- the node is incomplete until one response declares `node_complete=true`;
- hitting a configured continuation or output cap produces `coverage_blocked`, never a successful partial run.

Defaults for this cycle:

- `document_distillation_unit_output_tokens=2500` per extraction call;
- at most 4 total extraction calls per structure node (initial call plus up to 3 continuations);
- no successful per-response or per-node item-count cap;
- if four calls cannot produce `node_complete=true`, the node becomes `coverage_blocked` and the run is not review-ready.

These are bounded safety defaults, not permission to truncate. Overlarge explanatory sections should first be split into stable child structure nodes rather than solved by unbounded continuation.

For an explicit numbered recommendation, an empty `items` array always produces `blocked_needs_human` until a human confirms a documented exclusion. Model-generated `no_item_reason` alone is not sufficient for the full-mode Go gate.

### 4.3 Extraction requirements by source role

- `recommendation`: preserve modality, population, condition, exceptions, evidence level, and recommendation strength when present.
- `clinical_question`: use as scope/context; do not manufacture a recommendation from the question alone.
- `explanatory_body`: may yield risk factors, definitions, quantitative evidence, or rationale.
- `table_candidate`: preserve table warning and require human PDF spot check.
- `bibliography` and `metadata`: always zero candidates.

### 4.4 Candidate ontology

Keep the existing item types for compatibility. Add no new DB enum in this cycle.

Every model candidate must include:

- `structure_node_id`;
- `source_record_id`;
- `item_type`;
- `subject`;
- `claim_text`;
- `condition_expression`;
- `required_facts`;
- `normalized_payload`;
- `evidence_spans`;
- `proposed_outlets`;
- `confidence`;
- `extraction_notes`.

In `scope_driven_v1`, every evidence `source_block_id` refers to a role-homogeneous structural block. Raw page-block IDs are audit parents only and are rejected as direct candidate evidence IDs.

## 5. Exact Evidence Contract

### 5.1 Model proposes, server verifies

For each evidence span, the model returns:

```json
{
  "source_block_id": "sblock_...",
  "verbatim_text": "exact substring from the supplied block"
}
```

The server must:

1. resolve the block ID inside the current structure node;
2. verify `verbatim_text` through the single normalization-and-raw-span algorithm below;
3. reject bibliography/metadata blocks;
4. copy the verified substring itself;
5. calculate `quote_hash` itself;
6. retain bounded local-only context around the quote for review;
7. preserve page, paragraph, structure-node, and block locators.

The model-provided text is never trusted without exact matching.

Use exactly one matching normalization for both the candidate span and source block:

```text
match_normalize(value):
  Unicode NFKC
  -> convert every Unicode whitespace run to one ASCII space
  -> strip leading/trailing whitespace
```

Do not apply punctuation substitution, case folding, OCR edit distance, synonym matching, or semantic/fuzzy matching.

The server must maintain an index from normalized characters back to original raw offsets. A normalized candidate span must match exactly one range inside the declared structural block. Zero matches fail as `evidence_span_not_exact`; multiple matches fail as `evidence_span_ambiguous` and require a longer/more specific proposed span.

After a unique normalized match, the server copies the original raw substring by mapped offsets. `quote_text` and `quote_hash` are based on that original raw substring, not the NFKC/whitespace-normalized matching text. This preserves the existing evidence snapshot/hash semantics while tolerating OCR line wrapping and full-width compatibility characters.

Add a configurable maximum verified-quote length suitable for one recommendation or supporting paragraph. A model cannot evade precise evidence by returning an entire page as `verbatim_text`; overlong spans fail and must be split into precise evidence spans.

### 5.2 Multiple evidence spans

A candidate may use multiple source spans when the claim genuinely combines a recommendation with an exception or condition. Every material clause must be supported. Combining unrelated blocks into a broader claim is invalid.

### 5.3 Review presentation

The protected review detail should show:

- precise verified quote;
- a short bounded context before/after it;
- page and structure label;
- source-role badge;
- table/structure warnings;
- link or action to inspect the original PDF page.

Do not display an entire page as the default quote.

### 5.4 Evidence validation gates

A candidate cannot enter human review when:

- its source role is bibliography or metadata;
- exact substring verification fails;
- its evidence block is outside the confirmed scope;
- its material conditions are unsupported;
- its quote hash does not match server-copied text;
- it claims table fidelity that has not been proven.

## 6. Completeness Ledger

### 6.1 Ledger artifact

Write `coverage_ledger.json`:

```json
{
  "schema_version": "document_distillation_coverage/v1",
  "scope_hash": "sha256:...",
  "structure_map_hash": "sha256:...",
  "nodes": [
    {
      "structure_node_id": "...",
      "role": "recommendation",
      "in_scope": true,
      "terminal_status": "extracted | no_eligible_knowledge | excluded_with_reason | needs_structure_review | coverage_blocked | blocked_needs_human",
      "candidate_item_ids": [],
      "exclusion_reason": "",
      "model_call_ids": [],
      "continuation_count": 0
    }
  ],
  "metrics": {}
}
```

### 6.2 Required metrics

At minimum:

- total structure nodes;
- in-scope eligible nodes;
- terminally accounted nodes;
- unaccounted nodes;
- numbered clinical questions detected/accounted;
- numbered recommendations detected/accounted;
- bibliography nodes excluded;
- bibliography-derived candidate count;
- exact-evidence pass/fail count;
- table candidates and table-blocked count;
- candidates by item type and source role;
- continuation-limit failures;
- duplicate/merge mappings.

### 6.3 Full-mode Go gate

`review_ready=true` only when:

- scope is confirmed;
- every in-scope eligible node has a terminal status;
- unaccounted numbered recommendations = 0;
- numbered recommendations with zero candidates and no human-confirmed exclusion = 0;
- `needs_structure_review` count = 0;
- `coverage_blocked` count = 0;
- `blocked_needs_human` count = 0;
- bibliography-derived candidate count = 0;
- every candidate has exact verified evidence;
- no continuation cap was silently hit;
- every exclusion has a reason;
- table uncertainty is explicitly represented;
- source/model audit receipts are complete.

Candidate count is not a completeness metric. A document may legitimately produce many or few items; the ledger proves that all selected structures were considered.

`blocked_needs_human` is a terminal accounting state, so it is not an unexplained omission, but it never satisfies `review_ready`. Resolving it requires an explicit structure/exclusion decision followed by ledger recomputation.

### 6.4 Selected/custom Go gate

The same gates apply inside the confirmed selected scope. The closeout must say `selected_scope_complete`, not `full_document_complete`.

For generic labels, policies, or consensus documents with no numbered recommendations, full completeness means:

- every in-scope eligible heading/body/table structure node is terminally accounted;
- `needs_structure_review`, `coverage_blocked`, and `blocked_needs_human` counts are zero before review;
- all exact-evidence, bibliography, exclusion-reason, continuation, and audit gates still pass;
- numbered-question/recommendation metrics are reported as `not_applicable`, never fabricated as zero-success evidence.

### 6.5 No premature human review

If coverage is incomplete, the UI shows the coverage blockers and a remediation action. It must not invite the user to spend time reviewing an incomplete candidate set.

### 6.6 Minimal structure/coverage remediation

The remediation action must be real, but this cycle does not build a free-form document editor.

Persist ignored, file-backed `structure_resolution.json` and `coverage_resolution.json` artifacts. Every decision includes:

- expected `structure_map_hash` and `scope_hash`;
- target structure node ID;
- action;
- server-proposed boundary/role ID when applicable;
- required reason;
- reviewer ID and timestamp;
- PDF spot-check attestation when source interpretation is involved.

Allowed structure actions are limited to:

- confirm one server-proposed heading/bibliography boundary;
- confirm one server-proposed source role;
- mark an ambiguous node `excluded_with_reason` while retaining it visibly in the coverage ledger.

Allowed coverage actions are limited to:

- retry after a corrected structure decision;
- human-confirm a documented exclusion for a zero-candidate node;
- keep the node blocked.

Rules:

- the API never accepts arbitrary replacement source text or arbitrary raw offsets;
- boundary selection uses stable candidate-boundary IDs generated from immutable raw blocks;
- applying a structure resolution recomputes the structure map, invalidates the old scope hash, and requires scope reconfirmation before extraction;
- applying a coverage exclusion recomputes the ledger and records `human_confirmed_exclusion_count` and node IDs in closeout;
- excluding a numbered recommendation is visible and auditable and cannot be represented as model-derived completeness;
- remediation cannot accept a candidate, publish knowledge, weaken evidence gates, or change source text;
- unresolved or stale decisions remain fail closed.

## 7. Independent Suggestions and Human Decisions

### 7.1 Reviewer model

The independent reviewer receives:

- candidate claim and type;
- precise verified evidence;
- source role;
- structure label;
- scope contract summary;
- coverage warnings relevant to that item.

Its rubric must explicitly reject:

- bibliography-only support;
- metadata-only support;
- lexical title matches that are not body evidence;
- claims broader than their verified spans;
- missing populations, conditions, exceptions, units, or modality.

The reviewer remains suggestion-only and must be a different resolved model identity from the distiller.

### 7.2 Human review actions

Retain:

- accept;
- revise;
- reject.

Rules:

- accept requires PDF spot-check attestation;
- revise does not enter v3c-style staging;
- reject remains excluded;
- accepted means content/evidence review passed, not clinical signoff;
- all new candidates remain draft and support-only in later staging until separate governance.

### 7.3 Preserve the old run

The existing `v3c-anti-seizure-adr-20260710` remains loadable in read-only legacy mode with a visible warning:

```text
Legacy sampling run: coverage not proven. Do not submit or import.
```

## 8. API and UI Changes

### 8.1 Backend service changes

Primary files:

- `backend/app/services/document_distillation_pipeline.py`
- `backend/app/api/v1/document_distillation.py`
- `backend/app/llm/prompts/tasks/document_distillation_extract.md`
- new narrowly scoped structure/coverage helper module if the pipeline file would become harder to review
- existing tests plus a new structure/completeness test module

Do not duplicate model registry, audit, upload, worker, or knowledge staging logic.

### 8.2 API contract

Extend the existing admin-only API with server-resolved run IDs only. Suggested surface:

```text
POST /document-distillation/runs/{run_id}/preflight
GET  /document-distillation/runs/{run_id}/structure
PUT  /document-distillation/runs/{run_id}/scope
POST /document-distillation/runs/{run_id}/start
GET  /document-distillation/runs/{run_id}/coverage
PUT  /document-distillation/runs/{run_id}/structure-resolution
PUT  /document-distillation/runs/{run_id}/coverage-resolution
GET  /document-distillation/runs/{run_id}/review-items
```

The exact route count may be reduced if existing endpoints can be extended cleanly. Requirements matter more than route names:

- structure discovery before extraction;
- explicit user scope confirmation;
- coverage status available without source-text leakage;
- existing admin authentication and run-root traversal protections preserved;
- source text remains protected/local-only;
- committed or general status responses contain hashes/counts, not source excerpts.

### 8.3 UI flow

After upload and parsing, the Workbench shows:

1. document map and detected counts;
2. scope mode segmented control;
3. selectable outline for selected mode;
4. custom objective plus compiled scope confirmation for custom mode;
5. intended outlet checkboxes;
6. estimated units/tokens/model aliases;
7. one primary action: `确认范围并开始蒸馏`;
8. coverage view before review;
9. a compact blocker table with only server-proposed remediation choices;
10. candidate review only when `review_ready=true`.

### 8.4 UI density and control discipline

Keep the current operational-console style:

- exactly one primary action;
- no giant button wall;
- no marketing hero;
- outline uses a tree/list with checkboxes, not repeated cards;
- mode uses a segmented control;
- outlets use checkboxes;
- coverage uses compact metrics plus an exception table;
- tooltips explain unfamiliar icons;
- no source text in committed screenshots or reports.

## 9. Compatibility and Migration

### 9.1 Artifact mode

Introduce an explicit file-artifact mode, for example:

```text
scope_driven_v1
```

Do not reinterpret legacy v3c artifacts as complete. The old mode remains readable but cannot claim scope completeness.

### 9.2 No new DB schema

This cycle is file-artifact and review-flow work. It adds no PostgreSQL table or enum. Existing staging import is not executed by the real pilot.

Real model calls must continue writing their required `llm_call_audit` rows. "No DB write" in this plan means no `knowledge_item_collections`, `knowledge_items`, `evidence_capsules`, `rule_collections`, `rule_assets`, skill binding, or retrieval-index mutation; it never means bypassing mandatory model-call audit persistence.

### 9.3 Import compatibility

Existing `multi_unit_v1` behavior, including accepted-only staging and revise/reject skipping, must not regress.

Any later import of `scope_driven_v1` must require:

- coverage Go gate;
- human decisions complete;
- accepted-only candidates;
- pending/support-only staging;
- zero rule publication.

Implement only the validation compatibility needed to prove that no unsafe path is introduced; do not perform a real DB import in this cycle.

## 10. Consolidated Implementation Tasks

### T0. Freeze evidence and baseline

- Record the current prompt cap, unit grouping, candidate counts, and invalid bibliography path without committing verbatim source text.
- Preserve the local-only legacy run unchanged.
- Add a redacted negative-regression fixture that proves a bibliography-title candidate must fail.
- Record current backend/frontend test baselines.

Acceptance:

- no source PDF or verbatim source block enters Git;
- the negative fixture reproduces the source-role failure without copyrighted text;
- no human decisions are submitted for the legacy run.

### T1. Build deterministic structure discovery

- Add immutable-page-to-structural-block re-segmentation, source-role classification, and structure-map generation.
- Detect numbered questions/recommendations generically enough for common Chinese guideline forms.
- Detect bibliography boundaries and continuation pages.
- Preserve flat-text/table honesty.
- Produce deterministic hashes and stable node IDs.

Acceptance:

- the anti-seizure source detects 13 questions and 16 recommendations in the real local run;
- mixed body/bibliography pages are split into role-homogeneous structural blocks with raw offset provenance;
- pages/blocks classified as bibliography cannot be eligible extraction sources;
- an ambiguous heading or bibliography boundary produces `needs_structure_review`, not a whole-page fallback;
- generic non-numbered fixtures still produce conservative body nodes;
- rerunning discovery is hash-stable.

### T2. Add scope contract and user confirmation

- Implement full, selected, and custom modes.
- Keep content scope separate from intended outlets.
- Compile custom objectives into a proposed contract, then require user confirmation.
- Invalidate output when scope changes after execution.

Acceptance:

- full mode includes all eligible nodes;
- selected mode includes exactly selected descendants;
- custom mode cannot start unconfirmed;
- the server computes scope hashes;
- bibliography cannot be selected as an executable evidence source.

### T3. Replace sampling with structure-aligned extraction

- Update the extraction prompt and response schema.
- Remove the `at most 4` successful-truncation contract.
- Build units around structure nodes.
- Add explicit continuation and node-complete handling.
- Fail closed on continuation/output caps.

Acceptance:

- a fixture with more than four valid items in one structure is fully extracted or explicitly blocked, never silently truncated;
- every in-scope node receives a terminal ledger status;
- recommendation/question ownership survives splitting;
- model raw output and receipts remain auditable per call.

### T4. Implement exact evidence spans

- Accept model-proposed block ID plus verbatim span.
- Verify exact substring and source role server-side.
- Compute quote hash server-side.
- Provide bounded protected review context.
- Support multiple spans only when all material clauses require them.

Acceptance:

- paraphrased/non-exact evidence fails;
- OCR/newline and full-width variants match only through the declared NFKC/whitespace algorithm and return the original raw substring/hash;
- punctuation changes, semantic paraphrases, and ambiguous duplicate spans fail;
- bibliography and metadata evidence fail;
- a correct exact span passes and displays concise context;
- whole-page evidence is not the default review quote;
- bad quote-hash injection fails.

### T5. Add completeness ledger and Go gates

- Write the ledger and required metrics.
- Expose coverage status to the API/UI without source leakage.
- Block review on incomplete coverage.
- Distinguish full-document completeness from selected-scope completeness.
- Add hash-guarded file-backed structure/coverage resolutions and ledger recomputation.

Acceptance:

- one missing recommendation makes full mode not review-ready;
- any `blocked_needs_human` node keeps `review_ready=false` even though the node is terminally accounted;
- stale resolutions fail closed, structure changes invalidate scope confirmation, and explicit exclusions remain visible in metrics;
- one unexplained exclusion makes the run not review-ready;
- candidate count alone cannot satisfy the gate;
- bibliography-derived count must equal zero;
- all Go calculations are deterministic and test-locked.

### T6. Harden independent review and human review

- Update the reviewer rubric with source-role and span checks.
- Preserve independent model identity enforcement.
- Add coverage/source-role warnings to the review surface.
- Preserve accept/revise/reject and PDF spot-check behavior.
- Mark the legacy run as coverage-unproven and non-submittable.

Acceptance:

- bibliography-only candidates cannot receive a review-ready item;
- model suggestion cannot approve knowledge;
- accept without PDF spot check fails;
- revise/reject semantics remain unchanged;
- old v3c run remains readable but cannot be submitted/imported.

### T7. Update the Workbench UI

- Add document map, scope modes, outline selection, custom-scope confirmation, outlets, and coverage view.
- Add a compact remediation table for blocked nodes using only server-proposed role/boundary/exclusion actions.
- Keep exactly one primary action.
- Do not expose protected source text outside admin review detail.
- Add a clear original-PDF page inspection action for evidence checking.

Acceptance:

- full/selected/custom flows are understandable without JSON editing;
- incomplete coverage cannot lead to candidate review;
- a user can resolve a supported structure ambiguity or record a documented exclusion without editing source text;
- review-ready state opens the candidate console;
- the primary action count is exactly one;
- desktop/tablet/mobile have no overlap or horizontal overflow;
- screenshots contain no source excerpts.

### T8. Regression and integration tests

Backend test matrix:

- source-role classification;
- 13/16 numbered-structure fixture;
- bibliography continuation pages;
- metadata/header/footer exclusion;
- more-than-four-item continuation;
- exact evidence matching and failure injection;
- full/selected/custom scope behavior;
- coverage gate failures;
- structure/coverage resolution hash guards, invalidation, allowed-action validation, and ledger recomputation;
- legacy v3c read-only compatibility;
- model registry/audit receipt preservation;
- required LLM audit writes succeed, while knowledge/rule/skill/index rows remain unchanged.

Frontend test matrix:

- three scope modes;
- custom confirmation gate;
- exactly one primary action;
- selected-outline behavior;
- coverage blockers;
- remediation choices are server-proposed and never expose arbitrary raw-offset/source-text editing;
- review hidden until coverage Go;
- source-role warnings;
- no source leakage in safe JSON/report surfaces.

Keep the existing contract test at `frontend/src/lib/document-distillation-workbench.test.ts` and add the new scope/coverage contract test at `frontend/src/lib/document-distillation-scope.test.ts`.

Run the existing v3c and v3b regression suites unchanged.

### T9. Real rerun of the anti-seizure guideline

Create a new run ID. Do not overwrite `v3c-anti-seizure-adr-20260710`.

Use:

- full valuable knowledge mode;
- pharmacy review, RAG, checklist, and validator-candidate outlets as target metadata;
- configured strong distiller;
- independent reviewer model;
- local-only source handling;
- no candidate accept/revise/reject decisions or DB import until engineering review passes. A structure ambiguity may require an explicit structure correction, but the final engineering run must have zero structure-review and blocked nodes before candidate review.

Required real-run evidence:

- detected clinical questions = 13;
- detected numbered recommendations = 16;
- accounted numbered recommendations = 16;
- unaccounted eligible nodes = 0;
- bibliography-derived candidates = 0;
- exact-evidence failures = 0 in the final candidate set;
- every exclusion has a reason;
- structure/coverage resolution counts and any human-confirmed exclusions are reported;
- table uncertainty remains explicit;
- candidate count is reported but is not a predeclared success threshold;
- receipts and DB audit rows match every model call;
- knowledge staging, rule, skill-binding, and retrieval-index writes = 0;
- old invalid candidate is absent or represented only by a body-grounded, correctly scoped replacement.

### T10. Closeout

Write redacted JSON/Markdown closeout artifacts containing only:

- source/run hashes and IDs;
- scope mode and scope hash;
- model aliases and audit counts;
- structure and coverage metrics;
- candidate counts by type/source role;
- failure/blocked counts;
- zero knowledge/rule/skill/index write assertions, plus expected LLM audit-write counts;
- does/does-not-prove statements;
- next human-review action.

Do not commit:

- PDF bytes;
- source excerpts;
- claims copied from the source;
- raw model output;
- local filesystem paths;
- provider URLs or secrets.

## 11. Test Commands and Verification

The writing plan must be converted into exact commands during implementation based on the final module names. The minimum verification set is:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_structure \
  backend.tests.unit.test_document_distillation_scope_coverage \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_distillation_worker \
  backend.tests.unit.test_knowledge_item_import_service \
  -v

cd frontend
./node_modules/.bin/tsx src/lib/document-distillation-workbench.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-scope.test.ts
./node_modules/.bin/tsc --noEmit
npm run build

git diff --check
```

The implementation review must also independently inspect:

- the final extraction prompt;
- the structure map and coverage ledger for the real run;
- per-unit receipts/audit joins;
- the bibliography classifier and negative fixture;
- exact evidence spans;
- the local-only Git ignore state;
- responsive screenshots.

## 12. Exit Criteria

This cycle is complete only when all are true:

1. The user can choose full, selected, or custom scope in the UI.
2. Scope is an explicit confirmed contract, not hidden prompt behavior.
3. The current guideline detects 13 clinical questions and 16 recommendations.
4. Full mode accounts for all eligible structures and all 16 recommendations.
5. Bibliography blocks cannot generate or support candidates.
6. Evidence is an exact server-verified span, not a whole-page default.
7. More than four valid items in one structure cannot be silently truncated.
8. Coverage incomplete means review is blocked.
9. Independent suggestions remain non-authoritative.
10. Human acceptance still requires original-PDF spot checking.
11. The legacy failed run remains preserved and non-submittable.
12. The new real run produces review-ready candidates with required LLM audit rows but zero knowledge-staging/rule/skill/index writes.
13. Backend, frontend, build, regression, and redaction checks pass.
14. Closeout states honestly that this proves one real guideline full-scope engineering run, not broad clinical generality or clinical signoff.

## 13. Stop Conditions

Stop and report a blocker instead of weakening gates when:

- the parser cannot recover stable recommendation/question anchors;
- bibliography boundaries cannot be identified safely;
- exact source spans cannot be verified;
- model output limits prevent complete node accounting;
- the selected model cannot return the required structured output after bounded retries;
- audit receipts cannot be joined to real DB audit rows;
- the local-only source would enter Git;
- completing the work would require silently treating flat table text as structured rows.

Do not respond to a stop condition by increasing candidate limits, accepting whole-page evidence, or asking the user to manually repair every omitted item.

## 14. What This Proves and What Comes Next

If complete, this cycle proves:

- users can control distillation scope;
- one real non-PPI guideline can be structurally mapped and fully accounted inside the chosen scope;
- strong-model output is evidence-bound and coverage-audited;
- bibliography leakage and sampling truncation are fail closed;
- the resulting candidate set is worth human review.

It does not prove:

- broad performance across all guideline/label/policy formats;
- parser-proven table fidelity;
- clinical correctness without expert review;
- rule publication safety;
- hospital runtime consumption;
- bulk throughput.

The immediate next action after this cycle is human review of the new candidate set. Only after accepted items exist should the project return to knowledge staging and generic RAG/chat/Skill consumption.
