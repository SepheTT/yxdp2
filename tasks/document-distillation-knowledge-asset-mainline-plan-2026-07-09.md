# Document Distillation Knowledge Asset Mainline Plan

- Date: 2026-07-09
- Status: draft for review
- Scope: generic document distillation, knowledge asset storage, governance, and use by chat/RAG/skills
- Current code baseline: `main` at `268ec1cd docs: add knowledge asset v3a1b3 decision packs`

## 0. Mainline Guard

This plan resets the center of gravity.

The product goal is not "finish the PPI staging repair chain". The product goal is:

```text
medical documents
  -> evidence-grounded distillation
  -> reviewed knowledge assets
  -> different usage outlets
  -> chat, RAG, skills, and eventually validator rules
```

PPI remains useful, but only as a validation sample:

- It proved that source manifests, stable item identity, evidence capsules, knowledge items, reviewer packs, and decision packs can work.
- It proved that not every distilled item should become a rule.
- It should not keep pulling the roadmap into PPI-only source repair unless that repair is explicitly needed to validate a generic mechanism.

Every following phase must answer three questions before work starts:

1. Which part of the generic document asset pipeline does this validate?
2. Why is PPI being used, if it is being used?
3. What is the stop condition that returns us to the generic mainline?

If an activity only improves PPI data quality and does not validate a reusable document-asset mechanism, it is not the default next step.

## 1. Problem Statement

The system needs a way to handle many kinds of source documents:

- drug labels
- clinical guidelines
- expert consensus documents
- hospital/local policies
- insurance/payment rules
- studies, systematic reviews, and evidence summaries
- narrative reviews, textbooks, and background documents

The output cannot be a single thing called "rules".

Some source content is closed enough to become deterministic validator assets. Much more content is useful but not deterministic: it should help chat answer questions, help RAG find reviewed claims, help a skill create a checklist, or tell the user what information is missing.

The mainline therefore is not:

```text
document -> chunk -> RAG
document -> LLM -> rule
```

It is:

```text
document
  -> document profile
  -> source evidence records
  -> evidence capsules
  -> knowledge items
  -> review and governance
  -> usage routing
  -> one or more projections:
       source RAG
       structured knowledge RAG
       checklist/candidate findings
       reasoning context
       validator/rule asset
       gap report
```

## 2. What v3a Already Built

v3a should be treated as a platform proof, not as a PPI-only product.

Reusable mechanisms already exist in code:

- `knowledge_item_collections` in `backend/app/core/database_pg.py`: versioned staging collection with status, scope, hash, and stale fields.
- `evidence_capsules` in `backend/app/core/database_pg.py`: source quote, quote hash, provenance fields, extraction status, review status, and review audit fields.
- `knowledge_items` in `backend/app/core/database_pg.py`: item type, subject, claim, normalized payload, conditions, required facts, usage tags, routing/projection fields, review status, stable identity, and source hashes.
- `backend/app/services/knowledge_item_source_adapters.py`: source manifest hashing, source authority, stable identity, source audit, and the first structured source adapter.
- `backend/app/services/knowledge_item_service.py`: staging import, provenance gates, reviewer pack export, review decision apply, evidence repair pack, stale propagation, and fail-closed checks.

Validated v3a/PPI facts:

- v3a-1b1 imported `95` PPI structured records into staging and skipped `91` records with missing source references.
- v3a-1b2 reviewed a pilot batch: `14` approved, `6` needs_revision, `75` pending, all still `support_only`.
- v3a-1b3 produced decision packs only. It did not patch source JSON, did not write DB rows, did not re-import, and did not implement carryover.

These are valuable because they prove the governance and evidence machinery. They are not a reason to keep polishing PPI before proving the generic document path.

## 3. Product Model

### 3.1 Three Layers

The system should expose three concepts internally. It does not need to expose all three to ordinary users at first.

| Layer | What It Stores | Why It Exists |
|---|---|---|
| Source layer | original document, chunks, tables, page anchors, quotes | preserves audit and lets RAG return the original source |
| Knowledge layer | reviewed claims/items with source refs, subject, conditions, evidence grade, usage tags | turns raw text into reusable medical knowledge |
| Projection layer | generated forms for specific consumers | lets chat/RAG/skills/engines use the same knowledge differently |

### 3.2 Usage Outlets

The same knowledge item can feed different outlets. The outlet is determined by item shape, evidence state, and consumer capability.

| Outlet | Use Case | Current Maturity | Hard Finding Allowed |
|---|---|---|---|
| Source RAG | answer from original source passages | existing KB/retrieval stack exists, knowledge-asset projection not built | no |
| Structured Knowledge RAG | retrieve reviewed knowledge items and explanations | target for v3b-1 | no |
| Checklist/Candidate | tell a skill what to ask or inspect | target for v3b-2; current PPI deterministic engine cannot display this surface | no, unless separately validated |
| Reasoning Context | provide structured context for LLM assessment | target for v3b-2+ | no by itself |
| Validator Asset | deterministic rule/dictionary consumed by engine | v1a/v3a supports asset-mode for closed subsets; generic projection still target | yes, only after publish gate |
| Gap Report | tell builders what facts/capabilities are missing | artifact-level only | no |

RAG is therefore not only "related chunks". It can retrieve original text, reviewed structured claims, and published rule explanations. Those are different projections with different trust levels.

### 3.3 Skill Usage Model

A skill should not have to know every adapter or compiler. A skill should declare what it needs:

```json
{
  "knowledge_needs": [
    {
      "purpose": "ppi_medication_review",
      "subjects": ["ppi", "interacting_drug", "gastroprotection"],
      "allowed_outlets": ["validator", "structured_rag", "source_rag", "checklist"],
      "available_facts": ["medications", "dose", "route", "frequency"],
      "hard_finding_requires": ["validator"]
    }
  ]
}
```

The platform then resolves:

- published validator assets for hard findings
- reviewed support knowledge for structured RAG
- original evidence passages for source RAG
- checklist or insufficient-info prompts when the skill lacks required facts

This is a target contract, not current runtime behavior. The existing PPI deterministic engine mostly emits hard `issue` findings; checklist, candidate, and explicit `insufficient_info` result surfaces are a known connection gap that v3b-2 must implement before a skill can present those lanes cleanly.

The skill author should decide the clinical task and acceptable outputs. The platform should decide how reviewed assets are loaded and routed.

### 3.4 Build Phase vs Hospital Runtime

The word "system" must not hide who is doing the work.

| Phase | Actor | Allowed |
|---|---|---|
| Build/development phase | Codex, Claude, strong models, developer, clinical reviewer | distill documents, draft schemas, classify items, create review packs, propose projections |
| yxdp2 platform | deterministic services | store assets, validate source refs, enforce review gates; outlet routing and projection are phased targets |
| Hospital runtime | deployed app, small models, deterministic engines | consume reviewed assets, retrieve evidence, explain, fail closed |

Hospital runtime must not be expected to invent new validators, distill new documents, or decide schema evolution.

## 4. Document-Type Routing

The first decision is document type, because document type changes what should be extracted.

| Document Type | Default Extraction | Default Outlet | Validator Candidate |
|---|---|---|---|
| Drug label | dose, route, contraindication, DDI, special population, administration | validator + structured RAG | high |
| Local/hospital policy | local restrictions, approval criteria, department-specific process | validator + checklist | high if facts are available |
| Insurance/payment rule | reimbursement conditions, line of therapy, failure criteria | policy validator + checklist | medium/high depending on facts |
| Guideline/consensus | recommendation, indication condition, risk factor, evidence grade, exceptions | structured RAG + checklist + reasoning context | selective |
| Study/systematic review | evidence claim, population, intervention, outcome, effect, limitation | evidence summary RAG | low |
| Narrative review/textbook | definition, mechanism, background | source RAG + definition RAG | low |

This is the main reason "split every document into rules" is wrong. The right operation is "split each document into assets whose usage depends on the document and item type".

## 5. Document Ingestion Quality Is A Separate Load-Bearing Axis

The mainline begins with documents, not with already-clean JSON. v3a mostly validated the world after extraction, because the first adapter consumed structured PPI `clinical_dictionaries/*.json`.

That is useful but incomplete.

For real guidelines and labels, the hard part is often:

- PDF parsing quality
- page and section preservation
- table extraction
- multi-column layout handling
- footnote and abbreviation capture
- stable locator generation
- quote reconstruction with hashable text
- separating bibliography from body evidence

Therefore v3b must treat ingestion quality as an explicit validation axis, separate from knowledge storage and routing.

Important boundary:

- A fixture-based v3b-0 can validate distillation, item shape, routing, and usage contracts.
- A fixture-based v3b-0 does **not** prove that the platform can ingest real PDF/table documents.
- Any claim that "the system can process documents" must state whether it includes raw PDF/table ingestion or only post-extraction artifacts.

Planned validation:

- v3b-0 may use fixtures or pre-extracted text/JSON, but must label the ingestion coverage as `not_proven` unless a real PDF/table source is included.
- v3b-1 or a parallel `ingestion-0` spike must run at least one real PDF/table source through the existing PDF/MinerU/retrieval ingestion path and produce a measured extraction-quality report.
- Before bulk document work, the roadmap must have an ingestion-quality gate covering page anchors, table row fidelity, quote reconstruction, and source locator stability.

This is not a request to build a new parser now. It is a refusal to let clean fixtures create a fake green light for "document processing".

## 6. Knowledge Item Contract

The current `knowledge_items` table is a useful starting point. The mainline should standardize the following item contract.

```json
{
  "item_id": "versioned id",
  "stable_item_key": "source-stable identity",
  "source_doc_type": "drug_label | guideline | local_policy | study | review_consensus | other",
  "item_type": "ddi | dose | admin | conditional_indication | recommendation | evidence_summary | definition | policy_constraint | other",
  "subject": {
    "drug_ids": [],
    "condition_ids": [],
    "population_ids": [],
    "free_text_terms": []
  },
  "claim_text": "human-readable claim",
  "normalized_payload": {},
  "condition_expression": {},
  "required_facts": [],
  "source_refs": [],
  "max_execution_class": "executable | support_only | conflict_pending | archival_only",
  "usage_tags": ["validator_candidate", "structured_rag", "source_rag", "checklist"],
  "review_status": "pending | approved | rejected | needs_revision"
}
```

Important distinctions:

- `max_execution_class` is the best possible execution class if the right consumer facts exist.
- Actual execution is a function of `item × consumer capabilities × runtime facts`.
- `support_only` is still useful. It can feed RAG, checklist, and explanation.
- `approved` means the evidence and item are acceptable for the approved usage level. It does not automatically mean clinically signed for hard-rule runtime.

## 7. Evidence Rules

Evidence is the non-negotiable invariant.

Minimum source ref fields for reviewed knowledge:

- `doc_id`
- `doc_title`
- `source_chunk_id` or equivalent source locator
- `page_no` or section/paragraph locator where available
- `quote_text`
- `quote_hash`
- `owner_type`
- `owner_id`
- `paragraph_id` where available
- `source_type` where available

Rules:

- A knowledge item without complete source refs cannot become approved validator material.
- A support-only item may exist as pending or needs_revision, but must not be presented as verified fact if evidence is missing.
- RAG can cite original source passages, but RAG output alone cannot create hard findings.
- LLM distillation can draft source refs, but the platform must verify quote hashes and provenance fields.
- If a quote changes, dependent items become stale and must be re-reviewed before use.

## 8. Why PPI Work Pauses Here

v3a proved enough for the generic mainline:

- source manifest and stable identity
- provenance-complete import
- evidence capsule and knowledge item storage
- reviewer pack
- review decision apply
- repair decision pack
- fail-closed behavior around stale evidence and rejected capsules

Continuing immediately into v3a-1b4 source patching would mainly improve one PPI source package. That can be useful later, but it is not the shortest path to the main product question:

```text
Can the platform process different document types into reviewed knowledge assets and let skills/RAG use them correctly?
```

Therefore:

- v3a-1b4 and v3a-1b5 are deferred.
- They may be resumed only as bounded validation of generic source patching and cross-version carryover.
- The default next step is a cross-document mainline pilot.

## 9. Proposed Roadmap

### Phase A: Mainline Plan Review

Goal: review this plan before new development.

Questions for review:

- Does this correctly separate source RAG, structured knowledge RAG, checklist, reasoning context, and validator assets?
- Does it keep hospital runtime small-model safe?
- Does it avoid forcing guidelines into hard rules?
- Does it explain what PPI v3a contributed without letting PPI dominate the roadmap?
- Is the next slice small enough?

Exit:

- This plan is accepted or revised.
- v3b-0 writing plan can start.

### Phase B: v3b-0 Multi-Document Distillation Pilot

Goal: prove the generic document pipeline with a very small, mixed document set.

Input set:

- one drug label or structured label-like source
- one guideline/consensus source
- one local policy or insurance-rule-like source

PPI may supply one of the samples, but cannot be all samples.

Deliverables:

- `document_profile.json` for each source
- `distillation_draft.json` for each source
- `evidence_capsule_draft.json`
- `knowledge_item_draft.json`
- `usage_routing_report.json`
- `skill_usage_contract.md`
- `gap_report.md`
- `ingestion_quality_report.md` with explicit status: `real_pdf_tested` or `fixture_only_not_proven`

Allowed:

- reuse existing knowledge tables if they fit
- create artifact-only drafts before DB writes
- add adapters only for the selected sample sources
- use Codex/Claude/strong models in build phase

Not allowed:

- full 491/497 import
- source JSON patching
- rule asset publishing
- new runtime patient-facts extraction
- UI
- production hard findings

Hard gates:

- Source licensing and PHI status must be checked before any real source is used.
- If v3b-0 uses fixtures or pre-extracted JSON/text, the exit report must say raw document ingestion is not proven.
- If v3b-0 uses a real PDF/table source, it must report extraction quality instead of assuming it.

Exit:

- At least three document types produce comparable knowledge items.
- Each item is routed to one or more outlets.
- At least one item becomes validator-candidate but remains unpublished.
- At least one guideline/consensus item becomes structured RAG/checklist instead of rule.
- At least one item becomes gap report because required facts or capability are missing.
- The ingestion-quality status is explicit and cannot be confused with distillation/routing success.

### Phase C: v3b-1 Structured RAG Projection + Ingestion Spike

Goal: make reviewed knowledge usable by chat/RAG without pretending it is a rule.

Deliverables:

- projection format for structured knowledge RAG
- source RAG plus structured RAG merged response contract
- evidence display contract: item claim + source quote + document locator
- tests proving unreviewed/stale/rejected items are excluded or labeled
- ingestion-quality report for at least one real PDF/table source if v3b-0 was fixture-only

Exit:

- Chat can answer from reviewed knowledge items and still cite original source refs.
- RAG can distinguish original source passages from reviewed distilled claims.
- No hard finding is produced from RAG alone.
- A real-document ingestion path has either been measured or explicitly remains a blocker.

### Phase D: v3b-2 Skill Consumption Contract

Goal: one skill consumes reviewed support knowledge safely.

Deliverables:

- skill declaration for `knowledge_needs`
- platform resolver that returns validator assets, structured knowledge, source refs, checklist, and gaps as separate payloads
- one sandbox skill flow using support-only knowledge as context
- result schema for `candidate`, `checklist`, `insufficient_info`, and `hard_finding`

Exit:

- The skill can use support knowledge to ask better questions or produce a candidate/checklist.
- Hard findings still require published validator assets.
- Missing facts produce explicit gaps, not hallucinated conclusions.

### Phase E: v3b-3 Validator Projection for Closed Subset

Goal: promote only closed, executable items into validator assets.

Candidate sources:

- drug label DDI
- drug label dose/admin
- local policy with clearly available input facts
- a small subset of consensus-derived constraints with closed fields

Deliverables:

- capability registry v0
- projection tests
- golden tests
- signed/published asset gate
- rollback/stale behavior

Exit:

- One non-PPI source can produce a validator-candidate asset.
- One candidate is rejected or downgraded because facts/capability are insufficient.
- No support-only item leaks into hard finding.

### Phase F: v3b-4 Scale and Operations

Goal: prepare for many documents after the shape is proven.

Deliverables:

- batch source audit
- document classifier
- bulk distillation queue
- reviewer worklist
- conflict report
- source priority and domain boundary rules
- cost and model-quality metrics

Exit:

- The system can triage many documents without demanding full manual review of every sentence.
- Heavy structure is applied only to high-value A-layer items.
- B-layer material goes through entity-tagged RAG at lower governance cost.

## 10. v3b-0 Detailed Slice

The next concrete plan should be v3b-0. It should be thin and evidence-producing.

### 10.1 Inputs

Pick three samples:

1. Label-like: a drug label or the closest existing structured source.
2. Guideline-like: a guideline/consensus document with recommendation text.
3. Policy-like: a local or insurance rule source, even if initially hand-curated.

If real source acquisition is not ready, use controlled fixtures that preserve the same shapes:

- table/label facts
- narrative recommendation
- local restriction

But the plan must mark fixtures as fixtures and not claim production coverage.

Licensing/PHI gate:

- Real sources must be cleared for local development use before extraction or distillation.
- PHI-bearing inputs are not allowed for this pilot.
- If source rights are unclear, use controlled fixtures and mark ingestion as not proven.

### 10.2 Document Profile

For each source, produce:

```json
{
  "source_doc_id": "...",
  "source_doc_type": "drug_label | guideline | local_policy | study | review_consensus | other",
  "source_authority": "...",
  "source_manifest_id": "...",
  "document_structure": {
    "has_tables": true,
    "has_pages": true,
    "has_sections": true,
    "has_entry_ids": false
  },
  "expected_item_types": ["ddi", "dose", "recommendation"],
  "default_outlets": ["source_rag", "structured_rag"],
  "validator_candidate_policy": "allowed | selective | forbidden"
}
```

### 10.3 Distillation Draft

For each source, draft items in a build-phase artifact:

```json
{
  "record_id": "...",
  "claim_text": "...",
  "item_type": "...",
  "subject": {},
  "normalized_payload": {},
  "condition_expression": {},
  "required_facts": [],
  "source_refs": [],
  "proposed_outlets": []
}
```

LLM output is allowed here, but it is only draft. It becomes platform knowledge only after deterministic validation and review gates.

### 10.4 Routing Report

Every draft item must be routed into one of these lanes:

- `validator_candidate`
- `structured_rag`
- `source_rag_only`
- `checklist_candidate`
- `gap_required_facts`
- `gap_capability`
- `needs_human_review`
- `reject_or_ignore`

The report must explain why. This is the most important v3b-0 artifact because it proves that the platform can decide how knowledge should be used, not only store it.

### 10.5 Skill Usage Contract

Write one simple contract showing how a skill consumes the outputs:

```json
{
  "skill_id": "sample_medication_review",
  "hard_finding_sources": ["published_validator_asset"],
  "context_sources": ["structured_knowledge_rag", "source_rag"],
  "candidate_sources": ["checklist_candidate"],
  "gap_behavior": "insufficient_info_or_manual_check"
}
```

This is not a full runtime integration yet. It is the contract that later code must implement.

## 11. Red Lines

These are stop conditions.

- Do not continue PPI-only repair work unless it validates a named generic mechanism.
- Do not publish hard rules from LLM distillation alone.
- Do not let RAG produce hard findings.
- Do not let unreviewed, stale, rejected, or evidence-incomplete items appear as verified knowledge.
- Do not require hospital runtime models to perform new document distillation.
- Do not build a new UI before the artifact and service contracts are proven.
- Do not bulk-import hundreds of documents before the multi-document pilot proves the schema and usage routing.
- Do not add new permanent DDL for every new idea. Reuse current tables until a concrete missing field is proven.
- Do not define a new validator capability without a golden test and a consumer.
- Do not treat fixture or pre-extracted JSON success as proof that raw PDF/table ingestion works.
- Do not use real medical documents in v3b-0 until licensing and PHI status are explicit.

## 12. Open Questions for Review

1. Should v3b-0 use real PDFs immediately, or first use controlled extracted text/JSON fixtures from three document types?
2. Which non-PPI source should be the first drug-label-like sample?
3. Which guideline or local policy sample is safe to use without PHI or licensing problems?
4. Should structured knowledge RAG be stored as a projection artifact first, or directly materialized into existing retrieval tables?
5. What is the minimal result schema change to implement the known checklist/candidate/insufficient_info display gap?
6. Do we need a separate `document_profiles` table now, or can profiles stay as artifacts until v3b-0 proves reuse?
7. What level of clinical review is required for `approved support_only` versus `approved validator_candidate`?
8. If v3b-0 is fixture-only, should the real PDF/table ingestion spike be v3b-1 or a parallel `ingestion-0` slice?

## 13. Recommended Immediate Next Step

Do not start v3a-1b4 by default.

Start:

```text
v3b-0 writing plan:
  Multi-document distillation pilot for generic knowledge asset use.
```

That writing plan should be reviewed adversarially before development. It should include:

- exact source samples
- source licensing/privacy constraints
- explicit ingestion coverage: real PDF/table tested vs fixture-only not proven
- artifact schemas
- adapter/probe scope
- whether DB staging is used or artifact-only
- routing rules
- acceptance tests
- explicit proof that PPI is no longer the only validation source

Only after v3b-0 proves the generic path should we decide whether PPI source patching, carryover, or full 497 handling is still the next highest-value step.
