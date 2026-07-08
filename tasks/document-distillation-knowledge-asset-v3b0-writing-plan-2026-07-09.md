# Document Distillation Knowledge Asset v3b-0 Writing Plan

- Date: 2026-07-09
- Status: draft for review
- Parent plan: `tasks/document-distillation-knowledge-asset-mainline-plan-2026-07-09.md`
- Baseline commit: `0bc04486 docs: add document distillation mainline plan`
- Scope: multi-document, artifact-first pilot for document distillation -> knowledge item drafts -> usage routing -> skill usage contract

## 0. Mainline Fit

v3b-0 exists to prove the next mainline question:

```text
Can different document types be distilled into comparable knowledge assets,
then routed to the right use outlet for chat/RAG/skills/validator candidates?
```

It is not a PPI data repair round.

v3a already proved that a structured PPI source can enter staging and review. v3b-0 must prove that the model is not PPI-only:

- at least three source shapes
- PPI at most one sample
- every output is a draft artifact
- no DB writes
- no rule publishing
- no source JSON patching
- no runtime skill integration

If v3b-0 produces a clean artifact set, the next decision is whether to:

1. build `v3b-1` structured knowledge RAG projection,
2. build parallel `ingestion-0` for real PDF/table extraction quality,
3. or DB-stage the v3b-0 drafts after review.

## 1. Current Code Reality

This plan is grounded in the current codebase:

- Existing knowledge DB tables:
  - `knowledge_item_collections`
  - `evidence_capsules`
  - `knowledge_items`
- Existing v3a services:
  - `knowledge_item_source_adapters.py`
  - `knowledge_item_service.py`
- Existing structured source adapter:
  - `adapt_clinical_dictionaries_json_dir(...)`
  - currently PPI clinical dictionaries only
- Existing KB/RAG path:
  - `kb_documents`
  - `kb_chunks`
  - `retrieval_chunks`
  - `search_skill_kb`
  - Evidence Token pattern in `storage/skill-templates/search-kb-evidence-token-demo-v1`
- Existing PDF ingestion path:
  - `parse_pdf_routed(...)`
  - `parse_pdf_with_vlm(...)`
  - `kb_worker.index_kb_document(...)`
- Current gap:
  - no generic multi-document adapter
  - no structured knowledge RAG projection
  - no `knowledge_needs` resolver
  - current PPI deterministic engine does not present checklist/candidate/insufficient_info result surfaces cleanly

Therefore v3b-0 must not claim runtime support that does not exist. It should create reviewable artifacts and deterministic tests for the contracts.

## 2. Product Decision for v3b-0

v3b-0 is **artifact-first**.

It will not write PostgreSQL, change permanent schema, bind skills, publish assets, or index new RAG documents.

Why:

- Source samples and schemas are still being proven.
- Current generic adapters do not exist.
- DB staging already has a proven PPI path from v3a; v3b-0's new risk is cross-document shape and usage routing.
- Keeping this round artifact-only prevents clean fixture success from being mistaken for runtime readiness.

Second boundary:

- v3b-0 may hand-author distillation drafts.
- Therefore v3b-0 proves the **contract shape and routing behavior**, not real end-to-end LLM/document distillation quality.
- The plan must label distillation coverage as `hand_authored_contract_only` and `not_proven_pipeline`.
- A later `distillation-0` spike must test real narrative/source text -> claim/subject/condition/source_ref extraction.

This mirrors the ingestion rule: fixture success is useful, but it cannot be reported as proof of the real upstream pipeline.

## 3. Source Samples

v3b-0 uses three controlled samples. They are deliberately small.

These samples prove contract and routing generality, not full real-document generality. S1 and S3 are synthetic fixtures; S2 is pre-structured PPI JSON. The closeout must say this explicitly.

### S1 Drug Label-Like Fixture

Type: `drug_label`

Default path to create during implementation:

```text
tasks/document-distillation-v3b0-fixtures/drug_label_synthetic_v1.md
```

Purpose:

- prove label-like facts can produce `dose`, `ddi`, `admin`, and `definition` item drafts
- include at least one validator candidate
- include at least one support-only explanation item

Rules:

- synthetic/public/no-PHI only
- do not use a copyrighted real drug label unless licensing is explicitly cleared
- table-like content is allowed, but it remains fixture text unless the ingestion report says real PDF/table tested

### S2 Guideline/Consensus-Like Fixture

Type: `review_consensus` or `guideline`

Default source:

```text
backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/
```

Use only a tiny sampled subset from existing PPI structured source.

Purpose:

- carry over one PPI sample as proof that v3a mechanisms still fit the mainline
- prove guideline/consensus-like content defaults to structured RAG/checklist/gap unless closed enough for validator

Rules:

- PPI must be only one of the three samples
- no source JSON patching
- no full 186/491/497 import
- no claim that PPI is representative of all guidelines, because it is already structured

### S3 Local Policy / Insurance Rule-Like Fixture

Type: `local_policy`

Default path to create during implementation:

```text
tasks/document-distillation-v3b0-fixtures/local_policy_synthetic_v1.md
```

Purpose:

- test policy constraints such as "only after second-line treatment failure"
- prove that policy-like knowledge can become checklist/gap rather than hard validator when facts are unavailable
- test the `policy_constraint` item type

Rules:

- synthetic/public/no-PHI only
- may be inspired by existing yibao audit fixtures, but must not import patient data or operational DB rows
- if the policy requires facts the sample skill cannot provide, routing must become `gap_required_facts` or `checklist_candidate`, not validator

## 4. Licensing and PHI Gate

Before implementation uses any real source, it must produce:

```json
{
  "source_id": "...",
  "source_path": "...",
  "is_fixture": true,
  "contains_phi": false,
  "license_status": "synthetic_fixture | public_ok | internal_ok | unknown_blocked",
  "allowed_for_local_dev": true,
  "notes": "..."
}
```

Hard rules:

- `contains_phi=true` blocks v3b-0.
- `license_status=unknown_blocked` blocks real-source use.
- If all sources are fixtures or pre-extracted JSON, `ingestion_quality_report` must say `fixture_only_not_proven`.

## 5. Artifacts

Implementation should create a single artifact directory:

```text
tasks/document-distillation-v3b0-pilot/
```

Expected files:

```text
source_manifest.json
document_profiles.json
distillation_drafts.json
evidence_capsule_drafts.json
knowledge_item_drafts.json
usage_routing_report.json
skill_usage_contract.md
gap_report.md
ingestion_quality_report.md
closeout.md
```

No artifact may claim production readiness.

## 6. Artifact Contracts

### 6.1 `source_manifest.json`

```json
{
  "schema_version": "document_distillation_v3b0_source_manifest/v1",
  "sources": [
    {
      "source_id": "drug_label_synthetic_v1",
      "source_doc_type": "drug_label",
      "source_kind": "fixture_markdown",
      "source_path": "tasks/document-distillation-v3b0-fixtures/drug_label_synthetic_v1.md",
      "source_authority": "v3b0_fixture_drug_label",
      "is_fixture": true,
      "contains_phi": false,
      "license_status": "synthetic_fixture",
      "ingestion_coverage": "fixture_only_not_proven"
    }
  ]
}
```

Acceptance:

- exactly three source families
- PPI source count <= 1
- every real source has explicit licensing/PHI status

### 6.2 `document_profiles.json`

```json
{
  "schema_version": "document_profile/v1",
  "profiles": [
    {
      "source_id": "...",
      "source_doc_type": "drug_label",
      "structure": {
        "has_tables": true,
        "has_sections": true,
        "has_page_anchors": false,
        "has_stable_entry_ids": true
      },
      "expected_item_types": ["dose", "ddi", "admin", "definition"],
      "default_outlets": ["validator_candidate", "structured_rag"],
      "validator_candidate_policy": "allowed",
      "ingestion_quality_status": "fixture_only_not_proven",
      "distillation_status": "hand_authored_contract_only",
      "distillation_quality": "not_proven_pipeline"
    }
  ]
}
```

Acceptance:

- every profile names expected item types
- every profile states whether raw document ingestion was tested
- no profile claims real PDF/table extraction quality unless measured
- every profile states whether distillation was hand-authored or produced by a tested pipeline
- no profile claims real distillation quality unless a real distillation pipeline was run and measured

### 6.3 `distillation_drafts.json`

This is the build-phase distillation output. It may be hand-authored fixtures for v3b-0, but that must be explicit in the artifact metadata.

```json
{
  "schema_version": "document_distillation_draft/v1",
  "distillation_status": "hand_authored_contract_only",
  "distillation_quality": "not_proven_pipeline",
  "distillation_pipeline_run": false,
  "drafts": [
    {
      "source_id": "...",
      "record_id": "...",
      "item_type": "ddi",
      "claim_text": "...",
      "subject": {},
      "normalized_payload": {},
      "condition_expression": {},
      "required_facts": [],
      "source_refs": [],
      "proposed_outlets": []
    }
  ]
}
```

Acceptance:

- at least 8 total draft items
- at least 2 items from each source family
- at least one `policy_constraint`
- at least one `conditional_indication` or recommendation-like item that cannot be hard judged
- at least one `ddi` or `dose` validator candidate
- top-level metadata must say whether drafts were hand-authored or generated by a tested distillation pipeline
- if `distillation_pipeline_run=false`, closeout must not claim document distillation quality is proven

### 6.4 `evidence_capsule_drafts.json`

```json
{
  "schema_version": "evidence_capsule_draft/v1",
  "capsules": [
    {
      "capsule_id": "...",
      "source_id": "...",
      "source_doc_type": "...",
      "source_title": "...",
      "section": "...",
      "page_no": null,
      "paragraph_id": "...",
      "quote_text": "...",
      "quote_hash": "sha256:...",
      "owner_type": "ddi",
      "owner_id": "record id",
      "evidence_grade": "..."
    }
  ]
}
```

Acceptance:

- every non-archival draft has at least one capsule or is routed to `needs_human_review`
- quote hashes are computed by code, not handwritten in tests
- bibliography-only quotes must be rejected or routed to `needs_human_review`

### 6.5 `knowledge_item_drafts.json`

This mirrors the existing `knowledge_items` shape without DB writes.

```json
{
  "schema_version": "knowledge_item_draft/v1",
  "items": [
    {
      "item_id": "...",
      "stable_item_key": "...",
      "source_doc_type": "...",
      "item_type": "...",
      "subject": {},
      "claim_text": "...",
      "normalized_payload": {},
      "condition_expression": {},
      "required_facts": [],
      "source_refs": [],
      "max_execution_class": "executable | support_only | conflict_pending | archival_only",
      "usage_tags": [],
      "artifact_status": "draft",
      "review_status": "pending"
    }
  ]
}
```

Acceptance:

- stable keys include source authority and source record id
- `max_execution_class=executable` is allowed only for validator candidates, never for source RAG alone
- `artifact_status` remains `draft`
- `review_status` must use the existing DB-compatible vocabulary and remains `pending`; no approved statuses in v3b-0 artifacts

### 6.6 `usage_routing_report.json`

```json
{
  "schema_version": "knowledge_usage_routing_report/v1",
  "routes": [
    {
      "item_id": "...",
      "source_id": "...",
      "item_type": "...",
      "selected_lanes": ["structured_rag", "checklist_candidate"],
      "blocked_lanes": [
        {
          "lane": "validator_candidate",
          "reason": "missing_runtime_fact",
          "missing_facts": ["prior_treatment_failure"]
        }
      ],
      "hard_finding_allowed": false
    }
  ]
}
```

Required lanes:

- `validator_candidate`
- `structured_rag`
- `source_rag_only`
- `checklist_candidate`
- `gap_required_facts`
- `gap_capability`
- `needs_human_review`
- `reject_or_ignore`

Acceptance:

- every item has a route
- at least one item routes to `validator_candidate`
- at least one item routes to `structured_rag`
- at least one item routes to `checklist_candidate`
- at least one item routes to `gap_required_facts`
- no item with `hard_finding_allowed=true` unless it is a validator candidate and has closed fields

### 6.7 `skill_usage_contract.md`

This is not runtime implementation. It is the contract that later v3b-2 code must implement.

It must include:

- sample `knowledge_needs` declaration
- what the skill receives from validator assets
- what the skill receives from structured knowledge RAG
- what the skill receives from source RAG
- how checklist/candidate/gap lanes are displayed
- explicit statement that current runtime cannot yet display all lanes without v3b-2 work

### 6.8 `gap_report.md`

Must list:

- missing source rights
- missing ingestion coverage
- missing distillation coverage
- missing source refs
- missing runtime facts
- missing capability/projection
- missing result surface support

### 6.9 `ingestion_quality_report.md`

For v3b-0 default artifact-only mode:

```text
status: fixture_only_not_proven
raw_pdf_tested: false
table_extraction_tested: false
page_anchor_quality: not_tested
quote_reconstruction_quality: not_tested
source_locator_stability: not_tested
next_gate: ingestion-0 or v3b-1 real PDF/table spike
```

If a real source is used, the report must include measured results:

- page count
- parser strategy
- parse status
- table row count expected vs observed
- quote reconstruction pass/fail
- locator stability sample

### 6.10 Distillation Coverage Statement

Do not add a separate artifact unless implementation needs it. The following fields must appear in `document_profiles.json`, `distillation_drafts.json`, `gap_report.md`, and `closeout.md`:

```text
distillation_status: hand_authored_contract_only
distillation_quality: not_proven_pipeline
distillation_pipeline_run: false
next_gate: distillation-0 real narrative-to-item extraction spike
```

If implementation runs a real LLM/manual-assisted distillation pipeline, it must produce measured evidence:

- source text input
- prompt or extraction procedure
- extracted claims
- extracted source refs
- quote hash verification
- reviewer corrections
- item precision/recall sample or equivalent reviewer error report

Without that, v3b-0 can say only:

```text
The asset contracts and routing lanes were validated on hand-authored drafts.
The distillation pipeline itself is not proven.
```

## 7. Implementation Tasks

### T0 Baseline and Scope Guard

Read:

- `tasks/document-distillation-knowledge-asset-mainline-plan-2026-07-09.md`
- `backend/app/core/database_pg.py`
- `backend/app/services/knowledge_item_service.py`
- `backend/app/services/knowledge_item_source_adapters.py`
- `backend/app/parsing/pdf_router.py`
- `backend/app/kb_worker.py`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/`
- `storage/skill-templates/authoring-trial-drug-label-kb-qa-v1/`

Verify:

- current branch is clean
- this round starts from the committed mainline plan
- no source JSON patching task is present
- no PostgreSQL write path is invoked

Stop if:

- another branch already changed the same plan/artifact paths
- v3b-0 begins depending on v3a-1b4 source patching

### T1 Fixture and Source Manifest

Create:

- three tiny fixture/source inputs
- `source_manifest.json`

Default fixture paths:

```text
tasks/document-distillation-v3b0-fixtures/drug_label_synthetic_v1.md
tasks/document-distillation-v3b0-fixtures/local_policy_synthetic_v1.md
tasks/document-distillation-v3b0-fixtures/ppi_consensus_structured_sample_v1.json
```

Rules:

- no PHI
- no real licensed document unless explicitly cleared
- PPI sample must be sampled, not full import

Tests:

- exactly 3 source families
- PPI source count <= 1
- all source entries have licensing/PHI status

### T2 Document Profiles

Create `document_profiles.json`.

Rules:

- profile every source
- expected item types must differ by source type
- ingestion status must be explicit

Tests:

- no profile can say `real_pdf_tested` unless a real parser run exists
- every profile has default outlets

### T3 Distillation Drafts

Create `distillation_drafts.json`.

Implementation may hand-author the fixture drafts. Do not require live LLM calls.

Required item mix:

- at least one DDI or dose validator candidate from drug-label-like source
- at least one guideline/consensus support item
- at least one policy constraint that requires a missing fact
- at least one definition/source-RAG-only item
- at least one rejected/ignored or human-review item due to weak evidence shape

Tests:

- draft count >= 8
- every draft has source id, record id, item type, claim, and source refs or explicit reason for missing source refs
- no item is marked approved
- top-level distillation metadata says `hand_authored_contract_only`
- no report claims real document distillation quality is proven when drafts are hand-authored

### T4 Evidence Capsule Drafts

Create `evidence_capsule_drafts.json`.

Rules:

- compute quote hashes with existing `quote_hash` helper if possible
- preserve owner type/id
- mark fixture locator fields honestly
- do not invent page numbers for markdown fixtures

Tests:

- quote hash truth check
- bibliography-only source refs are rejected or flagged
- every non-archival item has at least one evidence capsule unless routed to human review

### T5 Knowledge Item Drafts

Create `knowledge_item_drafts.json`.

Rules:

- mirror existing `knowledge_items` field names where possible
- generate stable keys deterministically
- keep `artifact_status=draft`
- keep `review_status=pending`
- keep DB ids clearly draft-only

Tests:

- stable key uniqueness
- no executable item without validator candidate lane
- no support-only item can leak hard finding

### T6 Usage Routing

Create `usage_routing_report.json`.

Routing policy v0:

- closed DDI/dose/admin/policy with available facts -> `validator_candidate` plus `structured_rag`
- guideline/consensus recommendation with conditions -> `structured_rag` plus `checklist_candidate`
- missing runtime fact -> `gap_required_facts`
- no known projection/capability -> `gap_capability`
- background/definition -> `source_rag_only` or `structured_rag`
- weak/missing evidence -> `needs_human_review`

Tests:

- every item has at least one selected lane
- every blocked lane has a reason
- at least one item in each of: validator, structured_rag, checklist, gap
- `hard_finding_allowed=true` only for validator candidates

### T7 Skill Usage Contract

Create `skill_usage_contract.md`.

Use `authoring-trial-drug-label-kb-qa-v1` and `search-kb-evidence-token-demo-v1` as references for evidence-token style, but do not claim they already implement knowledge asset structured RAG.

Must include:

- example `knowledge_needs`
- payload shape from platform to skill
- how hard findings differ from candidate/checklist
- known current runtime gap for result surfaces

Tests:

- contract says hard findings require published validator assets
- contract says current implementation is target/future

### T8 Ingestion Quality Report

Create `ingestion_quality_report.md`.

Default for this round:

```text
status: fixture_only_not_proven
```

This is acceptable. It is better than pretending PDF ingestion was proven.

If implementation chooses to include a real PDF/table source, it must create a separate measured section. That choice should be reviewed before implementation because it changes risk and runtime dependencies.

Tests:

- fixture-only mode cannot report raw PDF success
- any real-source mode must have licensing/PHI status and parser metrics

### T9 Closeout

Create `closeout.md`.

Must state:

- source families used
- item counts by source/type/lane
- PPI sample count
- ingestion status
- no DB writes
- no rule_assets/rule_collections writes
- no source JSON patching
- distillation status
- explicit statement that the three-sample run proves contract/routing shape, not real multi-document distillation quality
- next recommended phase

## 8. Verification Commands

Expected new tests:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_v3b0_artifacts \
  -v
```

Regression smoke:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_item_source_adapters \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_review_service \
  -v
```

The exact test module can change during implementation, but it must cover the acceptance gates above.

Additional test requirements:

- artifact generator source must not import `app.core.database` or call `get_conn`
- closeout must include `distillation_status` and `distillation_quality`
- closeout must include `db_writes=false`, `source_json_modified=false`, and `rule_assets_written=0`
- if distillation drafts are hand-authored, any phrase equivalent to "distillation pipeline proven" must fail the artifact validator

## 9. Red Lines

Stop immediately if any of these happen:

- v3b-0 writes to PostgreSQL.
- v3b-0 modifies `clinical_dictionaries/*.json`.
- v3b-0 imports the full PPI source.
- v3b-0 publishes or changes `rule_assets` / `rule_collections`.
- v3b-0 uses PHI.
- v3b-0 uses a real source with unknown license status.
- v3b-0 claims raw PDF/table ingestion is proven without a real measured parse.
- v3b-0 claims real document distillation quality is proven when drafts are hand-authored.
- v3b-0 makes RAG/checklist output a hard finding.
- v3b-0 hides the known result-surface gap for checklist/candidate/insufficient_info.
- v3b-0 adds permanent DDL.

## 10. Expected Decision After v3b-0

If v3b-0 passes, the next decision should be explicit:

| Option | When To Choose |
|---|---|
| `v3b-1 structured RAG projection` | if artifact routing is clear and the next value is chat/RAG use |
| `ingestion-0 real PDF/table spike` | if fixture-only ingestion remains the biggest uncertainty |
| `distillation-0 real extraction spike` | if hand-authored drafts remain the biggest uncertainty |
| `v3b-0b DB staging` | if artifact schemas are accepted and storage reuse should be proven across document types |
| `v3b-2 skill consumption contract implementation` | only after structured knowledge payload shape is accepted |
| resume `v3a-1b4` | only if source patching/carryover is now needed as a generic mechanism test |

Default recommendation:

```text
v3b-0 -> review -> ingestion-0 OR distillation-0 OR v3b-1
```

Do not default back to PPI repair.

## 11. Review Questions

1. Is artifact-only the right boundary, or should v3b-0 include DB staging?
2. Are the three source samples sufficient to prove non-PPI generality?
3. Is a synthetic drug-label fixture acceptable, or must the label-like source be a cleared real label?
4. Should `ingestion-0` be parallel to v3b-1 rather than bundled into it?
5. Are the routing lanes too many for v3b-0, or exactly the right shape?
6. Does the skill usage contract need to target an existing skill template, or remain platform-level?
7. Are the acceptance tests strong enough to prevent fixture false green?

## 12. Go / No-Go

Go if:

- reviewers accept artifact-first scope
- source samples are accepted as non-PHI and license-safe
- PPI is limited to one sample
- ingestion status is honest
- no DB writes or source patches are planned

No-go if:

- reviewers require real PDF/table ingestion in v3b-0 itself
- reviewers require DB staging before artifact shape is accepted
- the sample set cannot include at least one non-PPI label-like and one policy-like source
- licensing/PHI status cannot be cleared even for fixtures
