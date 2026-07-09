# Document Distillation Knowledge Asset distillation-0 Plan

- Date: 2026-07-09
- Status: draft for review
- Parent plans:
  - `tasks/document-distillation-knowledge-asset-mainline-plan-2026-07-09.md`
  - `tasks/document-distillation-knowledge-asset-v3b0-writing-plan-2026-07-09.md`
- Baseline commit: `e29882a8 feat: add document distillation v3b0 artifacts`
- Scope: real clean-text distillation spike for document text -> knowledge item drafts -> routing and quality report

## 0. Mainline Fit

distillation-0 exists to answer the next mainline question left open by v3b-0:

```text
Given clean source text or table excerpts from real medical documents,
can a build-phase strong model extract evidence-grounded knowledge item drafts
that are useful for chat/RAG/skills/validator candidates?
```

v3b-0 proved the artifact contracts and routing lanes on hand-authored drafts.
It explicitly did **not** prove that a real distillation pipeline can read source
text and produce correct items.

distillation-0 must therefore validate the distillation step itself:

```text
clean source excerpt
  -> prompt/input packet
  -> raw model distillation output
  -> parsed distillation draft
  -> evidence/source_ref validation
  -> knowledge item draft
  -> usage routing
  -> reviewer quality report
```

This is not a PPI repair round.

This is not a PDF/OCR/table extraction round. The input is clean text/table
excerpt packets prepared by the developer. Raw PDF ingestion quality remains the
separate `ingestion-0` axis.

This is not DB staging. No PostgreSQL writes, DDL, rule publishing, source JSON
patching, skill binding, or runtime integration.

## 1. Why This Comes Before v3b-1 DB Staging

Putting v3b-0 artifacts into DB now would mostly persist hand-authored examples.
That is technically feasible but does not reduce the highest uncertainty:

```text
Can Codex/Claude/strong build-phase models reliably turn real medical text into
useful, evidence-grounded, reviewed knowledge item drafts?
```

If the answer is "no", DB staging only stores bad or mostly manual artifacts.
If the answer is "yes enough for a small pilot", v3b-1 can stage real
distillation outputs with a much stronger reason.

Therefore distillation-0 is a thin evidence-gathering spike before storage.

## 2. Actor Boundary

Do not hide the actor behind the word "system".

| Phase | Actor | distillation-0 role |
|---|---|---|
| Build phase | Codex, Claude, developer, clinical reviewer | prepare source packets, run/model the distillation, review outputs |
| yxdp2 deterministic code | scripts/tests only | validate artifacts, quote hashes, schemas, lanes, quality reports |
| Hospital runtime | deployed app/small models | no role in distillation-0 |

Hospital runtime is not expected to create schemas, decide new item types, or
distill new documents.

## 3. Source Inputs

distillation-0 should use 2-3 real source excerpts. "Real" means source text is
from an actual document, not a synthetic hand-authored fixture. It does **not**
mean the raw PDF parser must be tested.

The excerpts must not be cherry-picked only from the easiest prose. This spike
is allowed to start from clean text, but at least one source packet should
include a realistic hard shape such as a table row, a multi-condition sentence,
an exception, a footnote-like constraint, or a cross-reference. Otherwise the
run measures only an easy mode and must report `excerpt_representativeness:
weak`.

Recommended shape:

| Source | Desired type | Why |
|---|---|---|
| S1 | drug label / instructions excerpt | closed fields such as dose, route, DDI, contraindication |
| S2 | guideline / consensus excerpt | conditional recommendation, risk factor, evidence support |
| S3 | policy / insurance / local rule excerpt | checklist/gap behavior for facts not always available |

PPI may be used as at most one source. If PPI is used, it must be used to
validate the generic distillation flow, not to repair PPI staging data.

### 3.1 Licensing and PHI Gate

Before any real source text is committed, the source must pass:

```json
{
  "source_id": "...",
  "source_doc_type": "drug_label | guideline | consensus | local_policy | insurance_rule | other",
  "source_path": "...",
  "input_mode": "clean_text_excerpt",
  "contains_phi": false,
  "license_status": "public_ok | internal_ok | user_provided_local_only | unknown_blocked",
  "commit_policy": "commit_allowed | local_only_do_not_commit",
  "notes": "..."
}
```

Hard rules:

- `contains_phi=true` blocks the source.
- `license_status=unknown_blocked` blocks the source.
- `commit_policy=local_only_do_not_commit` means source text and raw model
  outputs must not be committed. Only a redacted quality summary may be
  committed.
- Bibliography-only references do not count as evidence anchors.

## 4. Non-Goals

distillation-0 must not:

- write PostgreSQL
- change `database_pg.py`
- import into `knowledge_items`
- publish `rule_assets` or `rule_collections`
- patch `clinical_dictionaries/*.json`
- patch source documents
- bind skills
- implement structured knowledge RAG
- implement checklist/candidate runtime UI
- run PDF/OCR/MinerU quality validation
- claim bulk document readiness
- claim hospital runtime can distill documents

## 5. Pipeline Shape

Use a file-system state machine. This keeps the expensive/non-deterministic
model output inspectable and repeatable.

Default artifact root:

```text
tasks/document-distillation-distillation0-pilot/
```

Recommended layout:

```text
tasks/document-distillation-distillation0-pilot/
  source_manifest.json
  source_packets/
    <source_id>.md
  prompts/
    <source_id>.prompt.md
  raw_model_outputs/
    <source_id>.raw.md
  parsed_outputs/
    <source_id>.parsed.json
  distillation_drafts.json
  evidence_capsule_drafts.json
  knowledge_item_drafts.json
  usage_routing_report.json
  reviewer_pack.json
  reviewer_decisions.json
  distillation_quality_report.md
  gap_report.md
  closeout.md
```

If licensing requires local-only handling, use:

```text
tasks/document-distillation-distillation0-local-only/
```

and do not commit that directory. The committed plan/closeout must explicitly
say which source artifacts were local-only.

## 6. Distillation Contract

The raw model output must be structured enough to parse, but the parser should
be tolerant. Do not rely on perfect model formatting.

Each extracted item must include:

```json
{
  "source_id": "...",
  "source_record_id": "...",
  "item_type": "dose | ddi | admin | contraindication | conditional_indication | recommendation | policy_constraint | evidence_summary | definition | other",
  "claim_text": "...",
  "subject": {},
  "normalized_payload": {},
  "condition_expression": {},
  "required_facts": [],
  "source_refs": [
    {
      "section": "...",
      "paragraph_id": "...",
      "quote_text": "...",
      "quote_hash": "sha256:...",
      "locator": "page/section/table row if known"
    }
  ],
  "proposed_outlets": ["structured_rag", "checklist_candidate"],
  "confidence": "high | medium | low",
  "extraction_notes": "..."
}
```

Rules:

- The model may propose validator candidates.
- The model may not mark anything as published or approved.
- A validator candidate with incomplete fields remains a candidate or gap, not
  a hard rule.
- Every non-archival item must cite at least one source quote.
- Quote hashes are computed by deterministic code, not trusted from model text.
- Unsupported claims are routed to `needs_human_review` or rejected in the
  quality report.

## 7. Quality Measurement

distillation-0 must measure quality, not merely generate files.

Reviewer rubric per item:

| Dimension | Values | Meaning |
|---|---|---|
| evidence_support | direct / partial / wrong / missing | Does quote_text support claim_text? |
| medical_usefulness | high / medium / low / discard | Would this help chat/RAG/skill/rule building? |
| outlet_correctness | correct / too_strong / too_weak / wrong | Did routing choose the right usage lane? |
| field_quality | closed / usable / vague / wrong | Are subject/payload/conditions specific enough? |
| action | accept / revise / reject / merge | Next action for this item |

Minimum measured report:

```text
source_count
source_doc_types
input_mode
excerpt_representativeness=adequate|weak
model_or_agent_used
prompt_version
raw_output_captured=true/false
parsed_item_count
accepted_count
revise_count
reject_count
unsupported_claim_count
bibliography_quote_count
missing_source_ref_count
validator_candidate_count
structured_rag_candidate_count
checklist_candidate_count
gap_required_facts_count
accepted_rate
unsupported_claim_rate
missing_source_ref_rate
bibliography_quote_rate
wrong_evidence_accepted_count
support_only_hard_finding_violation_count
document_types_with_repeatable_structure
top_failure_modes
```

Per-item fail-closed rules:

- `evidence_support=wrong` must result in `action=reject` or `revise`, never
  `accept`.
- `evidence_support=missing` must result in `action=reject` or `revise`, never
  `accept`.
- Bibliography-only quotes must not support `accept`.
- Any accepted non-archival item must have at least one validated source quote.
- Any item routed to `hard_finding_allowed=true` must be a validator candidate
  with closed fields and evidence; support-only items must never set it.

Default quantitative thresholds for a Go decision:

```text
missing_source_ref_rate_for_accepted_non_archival = 0
wrong_evidence_accepted_count = 0
support_only_hard_finding_violation_count = 0
unsupported_claim_rate <= 0.20
accepted_rate >= 0.40
document_types_with_repeatable_structure >= 2
excerpt_representativeness = adequate
```

These thresholds are intentionally modest for a first spike, but they must be
declared before running the measurement. If the reviewer changes a threshold
after seeing outputs, the closeout must label the result exploratory rather than
Go-qualified.

This is not a clinical sign-off. "Accepted" in distillation-0 means the item is
good enough as a draft knowledge artifact for the next engineering step, not
that it is clinically certified or publishable.

## 8. Implementation Tasks

### T0 Baseline and Scope Guard

Verify:

- current branch starts from `e29882a8`
- worktree is clean except the new distillation-0 plan/artifacts
- v3b-0 artifacts exist and still validate
- no task in this plan writes DB or rule assets

Commands:

```bash
git status -sb
PYTHONPATH=backend python3 scripts/document_distillation_v3b0_generate_artifacts.py --validate-only
```

Stop if the working tree contains unrelated changes.

### T1 Select Sources and Build Source Manifest

Choose 2-3 sources with explicit licensing/PHI status.

Output:

```text
tasks/document-distillation-distillation0-pilot/source_manifest.json
```

Acceptance:

- at least two real source excerpts
- at least two document types
- PPI source count <= 1
- no PHI
- every source has `license_status` and `commit_policy`
- no source text is committed if `commit_policy=local_only_do_not_commit`

### T2 Prepare Clean Source Packets

Prepare excerpt packets from clean text/table snippets.

Output:

```text
tasks/document-distillation-distillation0-pilot/source_packets/<source_id>.md
```

Each packet must include:

- source metadata
- exact excerpt text
- section/table locator if known
- statement that PDF/OCR quality is not being tested
- a short `representativeness_note` explaining whether the excerpt includes
  table-like, multi-condition, exception, footnote, or cross-reference content

Acceptance:

- no PHI
- no raw PDF dependency
- no copyrighted text committed unless license permits
- each packet is short enough for one model call or clearly split into chunks
- at least one committed or local-only packet includes a realistic hard shape
  beyond simple prose, or the closeout reports `excerpt_representativeness:
  weak` and cannot claim Go-qualified distillation quality

### T3 Generate Distillation Prompts

Generate one prompt per source packet.

Output:

```text
tasks/document-distillation-distillation0-pilot/prompts/<source_id>.prompt.md
```

Prompt requirements:

- tell the model the output is parsed programmatically
- require source quotes for every claim
- forbid invented claims
- forbid bibliography-only evidence
- ask for item type, claim, subject, payload, conditions, required facts, outlets
- require `insufficient_evidence` when the text does not support a claim

Acceptance:

- prompt version is recorded
- prompt is document-type aware but uses the same core schema
- no prompt asks the model to publish rules or approve items

### T4 Run Build-Phase Distillation

Run Codex/Claude/strong model on each prompt. Manual copy-paste is acceptable
for distillation-0; the raw output must be saved.

Output:

```text
tasks/document-distillation-distillation0-pilot/raw_model_outputs/<source_id>.raw.md
```

Acceptance:

- `distillation_pipeline_run=true`
- raw model output is preserved
- the actor/model is recorded
- if a source is local-only, raw output is not committed

Stop if model output repeatedly invents source facts or cannot follow the
evidence quote requirement.

### T5 Parse and Normalize Drafts

Parse raw outputs into draft artifacts.

Outputs:

```text
parsed_outputs/<source_id>.parsed.json
distillation_drafts.json
evidence_capsule_drafts.json
knowledge_item_drafts.json
usage_routing_report.json
```

Acceptance:

- every parsed item has source refs or is explicitly rejected/needs review
- quote hashes are recomputed from quote text
- stable item keys include source authority + source record id + item type
- support-only items cannot produce hard findings
- validator candidates are candidates only, not published rules

### T6 Build Reviewer Pack and Apply Manual Review

Create a reviewer pack and manually classify each item.

Outputs:

```text
reviewer_pack.json
reviewer_decisions.json
distillation_quality_report.md
```

Acceptance:

- every item receives `accept`, `revise`, `reject`, or `merge`
- every accepted item has direct or partial evidence support
- every unsupported item is rejected or marked revise
- top failure modes are summarized
- no item is marked clinically signed

### T7 Gap Report and Closeout

Render:

```text
gap_report.md
closeout.md
```

Closeout must say:

- ingestion status: clean_text_input, raw_pdf_not_tested
- distillation status: measured_pilot
- whether raw model outputs are committed or local-only
- accepted/revise/reject counts
- next recommended phase

Acceptance:

- no claim that PDF ingestion is proven
- no claim that clinical signing is complete
- no claim that runtime skill integration is complete
- no rule asset or DB write side effect

### T8 Tests

Add or update a unit test module for distillation-0 artifacts.

Required test assertions:

- generator/parser source does not import DB helpers or call `get_conn`
- no artifact claims DB writes, rule asset writes, source JSON patching, or runtime binding
- closeout must not contain phrases equivalent to "PDF ingestion proven"
- closeout must not contain phrases equivalent to "clinical approval complete"
- if `distillation_pipeline_run=true`, raw output metadata must exist
- bad quote hash injection fails validation
- accepted non-archival items must have non-empty source refs and quote hashes
  that recompute from `quote_text`
- accepted items must not have reviewer `evidence_support` in `wrong` or
  `missing`
- a closeout may label the run Go-qualified only when the quality report's
  hard gates are zero, soft thresholds pass, `excerpt_representativeness` is
  `adequate`, and thresholds were declared before measurement; otherwise it
  must label the result exploratory or no-go
- support-only item cannot have `hard_finding_allowed=true`
- PPI source count <= 1
- local-only source text is not committed

## 9. Red Lines

Stop immediately if:

- the work starts patching PPI source JSON again
- the work writes to PostgreSQL
- the work adds DDL
- the work publishes or modifies rule assets
- the work treats model output as clinically approved
- the work uses PHI-bearing inputs
- the work commits local-only copyrighted source text
- the work reports PDF/OCR ingestion quality as proven
- the work reports distillation quality without raw model outputs and review decisions
- the work silently converts support-only content into hard findings

## 10. Exit Criteria

distillation-0 is complete only if all are true:

- 2-3 real source excerpts processed
- at least two document types represented
- PPI count <= 1
- raw model outputs captured or explicitly local-only
- parsed knowledge item drafts generated
- quote hashes validated
- usage routes generated
- reviewer decisions produced
- quality report lists accepted/revise/reject counts and failure modes
- no DB/rule/source patch side effects
- tests pass

## 11. Go / No-Go Decision After distillation-0

Go to `v3b-1` structured knowledge RAG or DB staging only if:

- `missing_source_ref_rate_for_accepted_non_archival = 0`
- `wrong_evidence_accepted_count = 0`
- `support_only_hard_finding_violation_count = 0`
- `unsupported_claim_rate <= 0.20`
- `accepted_rate >= 0.40`
- `document_types_with_repeatable_structure >= 2`
- `excerpt_representativeness = adequate`
- evidence support failures are understood and fixable
- the prompt/parser produces repeatable structure across at least two document
  types

Choose `distillation-0b` instead if:

- model output quality is promising but prompt/parser needs another iteration
- source quote anchoring is weak but fixable
- one or more Go thresholds fail narrowly and the failure mode is specific

Choose `ingestion-0` instead if:

- clean-text distillation quality is acceptable, and the biggest remaining risk
  is raw PDF/table extraction.

Stop and rethink if:

- the model repeatedly invents claims
- the model cannot preserve source quotes
- useful items require mostly manual rewriting
- outputs are too document-specific to share one knowledge item contract

## 12. Review Questions

Before development, review should answer:

1. Is this still on the mainline, or is it secretly DB staging / PPI repair?
2. Is the source licensing/PHI gate strong enough?
3. Does the plan measure actual distillation quality rather than generating pretty artifacts?
4. Are raw model outputs preserved enough for debugging?
5. Are support-only, checklist, RAG, and validator-candidate lanes separated correctly?
6. Are the pass/fail thresholds too weak or too ambitious for a first spike?
7. Does anything in this plan require hospital-runtime small models to do build-phase work?
