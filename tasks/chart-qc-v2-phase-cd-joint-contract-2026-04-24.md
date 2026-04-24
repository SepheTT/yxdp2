# Chart QC V2 Phase C/D Joint Contract v3.1

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-phase-cd-joint`
Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-cd-joint/`

## 0. Purpose

This document is the contract-planning output before Phase C and Phase D tasklists.

It exists to prevent circular dependencies between:

- Phase C: new catalog + catalog shadow evaluator + verifier ownership.
- Phase D: compiler shadow + projection shadow + full `qc_finding` materialization.

Phase C and Phase D may have separate PRs, but their interfaces must be decided together before either dispatch-level tasklist is sent for implementation.

This document does not implement code and does not edit the inherited architecture documents.

## 1. Source Scan Summary

### 1.1 Roadmap Constraints

`tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` establishes:

- Phase C must decide whether `chart_parser/vocab/subtypes.yaml` becomes the subtype truth source.
- Phase C must decide whether formal §5.1 verifier 8-step rewrite lands in the same PR or a Phase C.2 PR.
- Phase D must build `ReportInputs`, `build_report_inputs`, `qc_report/compiler.py`, `qc_report/projection.py`, `compile_report_from_state`, and `compile_report_from_run`.
- Phase D shadow writes `qc_projection_manifest(kind='shadow')`.
- Phase D must decide how `build_report_inputs` integrates with P1-A3 `build_chart_asset_payloads(state)`.
- Phase F cannot start before combined C+D shadow acceptance.

### 1.2 Current Code Facts

Subtype and chart asset facts:

- `backend/app/services/chart_document_subtype_classifier.py` is the current hardcoded subtype classifier.
- It has `CLASSIFIER_VERSION = "v1"` and hardcoded regex groups for `pathology_report`, `ecg_report`, `imaging_report`, and `lab_report`; `unknown_report` is the legal fallback terminal state.
- It ignores `subtype_hint` intentionally.
- `backend/app/services/chart_asset_populator.py::build_chart_asset_payloads(state)` builds source file and chart document payloads from `files`, `parsed_pages`, and `document_sections_bundle`.
- `build_chart_asset_payloads(state)` calls the classifier and returns `{"source_files": ..., "chart_documents": ...}`.
- `populate_chart_assets(conn, state)` persists those payloads and then writes only `state["qc_verifier_context"]`; it does not currently keep the chart asset payload bundle on `GraphState`.
- `backend/app/graph/state.py` has `qc_verifier_context`, but has no `chart_assets`, `report_inputs`, or `chart_qc_projection_status` field.

Verifier facts:

- `backend/app/qc_verifier/rule_gate.py` is an action-based utility package, not yet the formal/content 8-step verifier described by `tasks/formal-vs-content-qc-execution-2026-04-22.md` §5.1.
- Existing utilities cover evidence integrity degradation, label rewrite policy, legacy rule applicability heuristics, info-check policy, severity/confidence clamps, risk merge, subtype context resolution, and ER-34 hard gate.
- Missing or incomplete versus formal §5.1: quote exact-match, offset/page resolver, catalog-backed `rule_exists`, catalog-backed applicability gate, YAML negative signals, formal/content confidence bucket split, and fingerprint dedup.
- `qc_verifier/` must continue to avoid importing `app.graph.nodes.*`.

Compiler/projection facts:

- Current workflow edge is `aggregate_findings -> generate_report -> finalize`.
- `_persist_findings(state)` writes legacy `findings`, `evidence_links`, `review_runs.aggregated_findings_json`, and `review_runs.missing_facts_raw_json`.
- P1-A3 `_persist_rule_gate_qc_rows` is a bridge that writes only suppressed rule-gate rows to `qc_finding` when `CHART_QC_RULE_GATE_V2` is enabled.
- `qc_projection_manifest` now exists with composite PK `(review_run_id, kind)`, `kind IN ('primary','shadow')`, and no server default for `kind`.
- `qc_run` currently has `UniqueConstraint("review_run_id", name="uq_qc_run_review_run_id")`; `qc_finding` itself has no `kind` column. Phase D shadow isolation must therefore be explicit.

## 2. Decisions

### D7. Subtype Truth Source and Flag Gating

Decision: choose gated adapter mode. Phase C introduces YAML as the new catalog path truth source, while `CHART_QC_NEW_CATALOG=false` keeps the legacy hardcoded classifier path for live zero-diff.

Implementation lock:

- Add `backend/app/chart_parser/vocab/subtypes.yaml`.
- Add a small loader/router module, preferably `backend/app/chart_parser/subtype_router.py`.
- Keep `backend/app/services/chart_document_subtype_classifier.py::classify_chart_document_subtype(document)` as the public compatibility API.
- When `CHART_QC_NEW_CATALOG=false`, that API must use the legacy `_RULES` behavior exactly, including first-match-wins order. This is the Phase C live zero-diff guarantee.
- When `CHART_QC_NEW_CATALOG=true`, that API delegates to the YAML-backed router.
- During Phase C shadow, the YAML router may run in parallel and report conflicts, but those conflicts must not alter live `final_subtype` while `CHART_QC_NEW_CATALOG=false`.
- Do not keep `_RULES` as a second long-term truth source after catalog activation. It is allowed only as the explicit flag-off legacy compatibility path.
- `unknown_report` remains a legal terminal fallback, not a YAML rule that can be activated.
- `subtype_hint` remains ignored in classifier input.

YAML contract:

```yaml
version: chart_subtypes_v1
subtypes:
  - code: pathology_report
    title_patterns: ["病理诊断报告", "病理检查报告", "活检报告", "细胞学报告"]
    field_patterns: ["标本名称", "镜下所见", "病理诊断", "病理号"]
    specificity_rank: 90
    is_active: true
    clinical_reviewer: "legacy_p1_a3"
    notes: "Migrated from P1-A3 classifier; reviewer sign-off required before expanding."
```

Matching contract:

- Active entries (`is_active=true`) participate in the live `final_subtype`.
- Inactive entries may be reported in audit or shadow outputs, but must not route live applicability.
- YAML path: if one subtype matches, return that subtype.
- YAML path: if two or more distinct subtypes match the same title/document, return `unknown_report` with a conflict reason. Do not choose pathology over imaging just because it has a higher rank.
- Legacy path: keep current first-match-wins behavior until `CHART_QC_NEW_CATALOG=true`.
- `specificity_rank` resolves only same-subtype pattern conflicts in the YAML path.
- Audit payload must include YAML version/hash, matched fields/patterns, and conflict/unknown reason when applicable.
- Phase C v1 active YAML range is the four P1-A3 live subtypes: `pathology_report`, `ecg_report`, `imaging_report`, and `lab_report`.
- `microbiology_report` may be included only as `is_active=false` shadow vocabulary unless reviewer sign-off and fixtures are present.
- Foundation's layer-3 LLM subtype assist remains a stub in Phase C: no live LLM call is introduced for subtype routing. The cascade is title/metadata patterns plus field-pattern signals, then `unknown_report`.

Rejected options:

- Keep the hardcoded classifier as the only truth source through Phase D. This blocks doctor-editable subtype vocabulary, audit-mode inactive entries, and sign-off gates.
- Run YAML and hardcoded classifiers indefinitely in parallel. This creates exactly the dual-source problem the roadmap forbids.
- Make YAML conflict-to-unknown live immediately under `CHART_QC_NEW_CATALOG=false`. This breaks Phase C zero-diff because the current classifier is first-match-wins.

Measurable lifecycle:

- Phase C v1 may retain `_RULES` only for the flag-off legacy branch.
- Tests must prove `CHART_QC_NEW_CATALOG=false` uses legacy behavior and `CHART_QC_NEW_CATALOG=true` uses YAML behavior.
- The activation or follow-up cleanup task must delete `_RULES` or make it unreachable once YAML becomes the only live subtype path.

### D8. Formal §5.1 Verifier 8-Step Rewrite Scope

Decision: split the full 8-step rewrite into Phase C.2, but Phase C must define the interface and shadow contract it will use.

Implementation lock:

- Phase C PR owns catalog loader, catalog schema, YAML subtype migration, and shadow evaluator plumbing.
- Phase C PR must define the verifier input/output contract used by catalog shadow and compiler, but does not need to fully replace all existing verifier behavior.
- Phase C.2 PR owns the full formal §5.1 rewrite before Phase E combined shadow review.
- Phase D tasklist may be drafted against the Phase C verifier contract, but Phase D implementation should wait for Phase C.2 unless the team accepts that pre-C.2 shadow data is disposable.

Why split:

- Existing Phase C roadmap estimate was already a medium/large PR for catalog and shadow evaluator.
- The 8-step verifier is not just an extraction of current utilities; it adds quote matching, page resolution, catalog-backed rule existence/applicability, negative signals, formal/content confidence behavior, and dedup semantics.
- Combining all of that with catalog creation increases review risk and makes it harder to preserve `CHART_QC_NEW_CATALOG=false` live-output parity.

Phase C minimum verifier contract:

- A stable verdict shape mapping to `qc_finding.status`, `qc_finding.verifier_status`, and `suppressed_reason`.
- Formal/content/cross pipeline tags must be explicit.
- Verifier outputs must preserve enough detail for compiler audit view and shadow diff.
- Existing `RuleGateVerdict` can remain for active legacy nodes, but the new 8-step verifier should not be forced into that action-only shape if it needs richer row-level outputs.

Rejected options:

- Put the full 8-step rewrite into the Phase C PR. This is viable only if Phase C is intentionally split into multiple commits and reviewed as a larger delivery; it is not the recommended default.
- Defer the 8-step rewrite until after Phase D/F. This violates the roadmap rule that verifier semantics cannot hang past cutover planning.

### D-new. `build_report_inputs` and `build_chart_asset_payloads` Integration

Decision: do not let `build_report_inputs` re-normalize chart assets. Introduce a shared chart asset bundle boundary and have `build_report_inputs` consume that boundary.

Implementation lock:

- `build_chart_asset_payloads(state)` remains the single normalization path for source files, chart documents, and subtype audit inputs.
- Phase D owns the minimal change to `populate_chart_assets`: after DB persistence/reconciliation, it must set `state["chart_assets"]`.
- Phase C may change the classifier/router that feeds chart asset subtype decisions, but it does not own `state["chart_assets"]` hydration unless the Phase C tasklist explicitly pulls that boundary forward.
- No separate `hydrate_chart_assets` graph node is planned for Phase D v1. If later needed, it must be pure DB hydration and must not call subtype classification.
- `build_report_inputs` consumes `state["chart_assets"]`, `state["qc_verifier_context"]`, `state["findings"]`, `state["aggregated_findings"]`, `state["missing_facts_raw"]`, and run metadata.
- `build_report_inputs` must not call `classify_chart_document_subtype` and must not rebuild source-file/chart-document IDs independently.
- If a chart QC run reaches `build_report_inputs` without chart assets, it should fail closed in the new shadow path with a clear error rather than silently inventing partial assets.

Recommended `GraphState` additions:

```python
chart_assets: dict[str, Any]
report_inputs: dict[str, Any]
compiled_report: dict[str, Any]
```

`chart_qc_projection_status` is a Phase F field. Phase D shadow must not add bypass semantics or rely on this field.

`chart_assets` shape:

```json
{
  "source_files": [],
  "chart_documents": [],
  "subtype_audit_by_chart_document_id": {},
  "context": {
    "document_subtype_by_section_id": {},
    "document_subtype_by_chart_document_id": {},
    "document_subtype_by_source_file_id": {},
    "chart_document_id_by_section_id": {},
    "source_file_id_by_section_id": {}
  }
}
```

Rejected options:

- Let `build_report_inputs` call `build_chart_asset_payloads(state)` again. This repeats classifier/routing work and can drift from persisted IDs if DB conflict handling returns existing rows.
- Create a separate compiler-only chart asset builder. This creates two normalization paths for the same document assets.

### D-CD-4. Phase D Shadow `qc_finding` Ownership

Decision: Phase D shadow writes full materialized rows to `qc_finding`, but when `CHART_QC_COMPILER=new_shadow` the compiler shadow writer owns `qc_finding` for that `review_run_id` and the P1-A3 suppressed-row bridge must not also write.

Implementation lock:

- `CHART_QC_COMPILER=legacy` remains the default.
- `CHART_QC_COMPILER=legacy` + `CHART_QC_RULE_GATE_V2=true`: P1-A3 `_persist_rule_gate_qc_rows` remains the owner for suppressed-only `qc_finding` rows.
- `CHART_QC_COMPILER=new_shadow`: compiler shadow owns all `qc_finding`, `qc_evidence`, and `qc_finding_targets` rows for the run and must materialize `pass/fail/na/blocked`.
- Under `new_shadow`, `_persist_rule_gate_qc_rows` must no-op or be skipped to avoid duplicate/conflicting writes. This is a Phase D implementation requirement, not a future Phase F decision.
- Phase D does not change `qc_run` DDL. Keep one `qc_run` per `review_run_id` under the existing `uq_qc_run_review_run_id`.
- Phase D does not introduce per-`kind` `qc_finding` rows. The `kind` distinction lives in `qc_projection_manifest`; `qc_finding` contains the active shadow materialization while `CHART_QC_COMPILER=new_shadow`.
- If future simultaneous primary and shadow canonical rows are required, that is a new DDL decision and not part of Phase D.
- Phase D shadow must not insert/delete visible rows in legacy `findings` or `evidence_links` for the real `review_run_id`.
- Phase D shadow must not overwrite `review_runs.aggregated_findings_json`, `missing_facts_raw_json`, `analysis_result_json`, or `platform_context_json`.
- If `derived_views_json` is used for shadow artifacts, it must write only a namespaced child such as `chart_qc_review.compiler_shadow` and must prove existing detail/export output is unchanged. A JSONL sidecar under `storage/qc_compiler_shadow/` is acceptable for diff payloads.
- `qc_projection_manifest(kind='shadow')` must be written with explicit `kind='shadow'` and upserted with `ON CONFLICT (review_run_id, kind)`.
- Any primary writer in Phase F must read/upsert with `kind='primary'`; exact lookup must include `WHERE review_run_id = %s AND kind = 'primary'`.
- `qc_projection_manifest(kind='shadow').projected_finding_ids` records the `qc_finding_id` values written by the shadow materializer. It does not imply legacy `findings` rows were written in Phase D.
- `qc_projection_manifest(kind='shadow').projected_evidence_ids` records the `qc_evidence_id` values written by the shadow materializer. It is `NOT NULL`; write `[]` when there is no evidence.

Important schema note:

- `qc_projection_manifest.kind` distinguishes primary vs shadow manifests.
- `qc_finding` does not currently have a `kind` column, and `qc_run.review_run_id` is unique.
- The `qc_run` row is upserted for the `review_run_id`: insert if absent, update audit/version fields if present. `uq_qc_run_review_run_id` guarantees one `qc_run` per `review_run_id`.
- Therefore Phase D tasklist must implement deterministic cleanup before shadow insert: delete `qc_evidence` and `qc_finding_targets` children for that run's `qc_finding` rows, then delete `qc_finding` rows for `review_run_id`, then insert the new full materialization.
- Phase C catalog shadow evaluator does not write `qc_finding`. It writes only a sidecar or `derived_views_json.chart_qc_review.catalog_shadow` payload gated by `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`.

## 3. Shared Interface Contract

### 3.1 Subtype and Applicability

Subtype source:

- YAML is the source of truth for the flag-on catalog path from Phase C onward.
- Existing classifier API is a gated adapter: legacy `_RULES` for `CHART_QC_NEW_CATALOG=false`, YAML router for `CHART_QC_NEW_CATALOG=true`.
- `document_subtype_audit.final_subtype` is the persisted subtype decision used by verifier applicability and compiler subject maps.

Unknown behavior:

- `unknown_report` is a valid outcome, not an exception.
- For ER-34 and other subtype-specific formal rules, `unknown_report` must not be treated as applicable unless the catalog explicitly defines an `unknown` behavior.
- For formal rules, applicability failure means the pair is absent or `na/suppressed` depending on the rule/verifier path defined in Phase C.2.

### 3.2 ReportInputs

Recommended minimal shape:

```python
ReportInputs = {
    "review_run_id": str,
    "case_id": str | None,
    "review_types": list[str],
    "findings": list[dict],
    "aggregated_findings": list[dict],
    "missing_facts_raw": dict,
    "chart_assets": {
        "source_files": list[dict],
        "chart_documents": list[dict],
        "subtype_audit_by_chart_document_id": dict[str, dict],
        "context": dict,
    },
    "findings_subject": dict[str, dict],
    "evidence_anchors": dict[str, dict],
    "findings_index": dict[str, dict],
    "coverage": dict,
    "unknown_documents": list[dict],
    "catalog_shadow": dict | None,
    "compiler_version": str,
}
```

Required rules:

- `source_files` appears only under `chart_assets.source_files`; do not duplicate a top-level `source_files` view in `ReportInputs`.
- `findings_subject[finding_id]` shape:

```python
{
    "subject_type": "document" | "section" | "bundle" | "case",
    "subject_ref": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_file_id": str | None,
    "bundle_fingerprint": str | None,
    "targets": list[dict],
}
```

- `evidence_anchors[evidence_id]` shape:

```python
{
    "finding_id": str,
    "source_file_id": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_kind": str | None,
    "source_id": str | None,
    "source_chunk_id": str | None,
    "page_number": int | None,
    "quote_text": str | None,
}
```

- `findings_index[finding_id]` shape:

```python
{
    "qc_type": "form_qc" | "content_qc" | "cross_document_qc",
    "rule_code": str,
    "rule_name": str | None,
    "rule_summary": str | None,
    "severity": "critical" | "major" | "minor" | str | None,
    "status": "pass" | "fail" | "na" | "blocked",
    "verifier_status": "confirmed" | "needs_review" | "suppressed",
    "suppressed_reason": str | None,
    "finding_title": str | None,
    "finding_detail": str | None,
    "recommended_action": str | None,
    "confidence": float | None,
    "created_at": str | None,
}
```

- `coverage` shape:

```python
{
    "formal": {"total_pairs": int, "pass": int, "fail": int, "na": int, "blocked": int},
    "content": {"total_pairs": int, "confirmed": int, "needs_review": int, "suppressed": int, "pass": int},
    "cross": {"total_pairs": int, "confirmed": int, "needs_review": int, "suppressed": int, "pass": int, "missing_required_docs": list[dict]},
    "rule_families_checked": list[str],
    "docs_covered": list[str],
    "bundles_covered": list[str],
}
```

- `unknown_documents[]` minimum shape is `{"chart_document_id": str, "source_file_id": str | None, "normalized_title": str | None, "reason": str}`.
- `compile_report_from_state(state)` reads only `state["report_inputs"]`; it must not rebuild inputs silently.
- `compile_report_from_run(qc_run_id, conn)` builds an equivalent `ReportInputs` from persisted `review_runs`, `qc_run`, `qc_finding`, `qc_evidence`, `qc_finding_targets`, `source_file`, `chart_document`, and subtype audit rows.
- Both entrances call the same pure assembler, for example `_assemble_report(inputs) -> ReportPayload`.
- LangGraph nodes must call only `compile_report_from_state`.
- Backfill/replay/diff tools must call only `compile_report_from_run`.

### 3.2b Verdict Mapping

Phase C.2 must publish this mapping as an importable artifact before Phase D implementation starts. The artifact location is `backend/app/qc_verifier/verdict_mapping.py`; Phase D imports it and must not duplicate the mapping.

| Pipeline | Verifier/checker outcome | `qc_finding.status` | `qc_finding.verifier_status` | `suppressed_reason` |
|---|---|---|---|---|
| `form_qc` | checker `pass` | `pass` | `confirmed` | `NULL` |
| `form_qc` | checker `fail` | `fail` | `confirmed` | `NULL` |
| `form_qc` | explicit non-applicable / `na` row | `na` | default `confirmed` | default `NULL` |
| `form_qc` | hard gate fail, including ER-34 non-pathology | `na` | `suppressed` | required |
| `form_qc` | checker blocked / OCR or quote failure | `blocked` | `suppressed` | required |
| `content_qc` | applicable pair has no candidate finding | `pass` | `confirmed` | `NULL` |
| `content_qc` | verifier `confirmed` | `fail` | `confirmed` | `NULL` |
| `content_qc` | verifier `needs_review` | `fail` | `needs_review` | `NULL` |
| `content_qc` | verifier `suppressed` | `na` | `suppressed` | required |
| `cross_document_qc` | applicable bundle has no candidate finding | `pass` | `confirmed` | `NULL` |
| `cross_document_qc` | verifier `confirmed` | `fail` | `confirmed` | `NULL` |
| `cross_document_qc` | verifier `needs_review` | `fail` | `needs_review` | `NULL` |
| `cross_document_qc` | verifier `suppressed` | `na` | `suppressed` | required |
| `cross_document_qc` | missing required document | `blocked` | `suppressed` | `missing_required_doc:<type>` |

NA override policy:

- For explicit formal `na` rows, Phase D defaults to `status='na'`, `verifier_status='confirmed'`, `suppressed_reason=NULL`.
- A catalog rule may override that default only through an explicit field such as `na_is_suppressed: true` plus `na_suppressed_reason`.
- If `na_is_suppressed: true` is present without a reason, Phase C `qc_rules/loader.py` must fail validation before Phase D can run.
- If no override is present, Phase D uses the default. It must not invent per-rule NA behavior.

Suppression provenance columns:

- When `verifier_status != 'suppressed'`, Phase D writes:
  - `pre_suppress_finding_type = NULL`
  - `suppressed_original_reasoning_path = NULL`
  - `suppressed_original_conclusion = NULL`
  - `suppressed_original_recommendation = NULL`
  - `suppressed_by_rule_gate = false`
- When `verifier_status == 'suppressed'`, Phase D writes:
  - `pre_suppress_finding_type`: copy from the source finding's `pre_suppress_finding_type`, else `NULL`
  - `suppressed_original_reasoning_path`: copy from source finding, else `NULL`
  - `suppressed_original_conclusion`: copy from source finding, else `NULL`
  - `suppressed_original_recommendation`: copy from source finding, else `NULL`
  - `suppressed_by_rule_gate`: `true` only for P1-A3/rule-gate suppression paths; `false` for catalog/verifier suppressions such as quote failure, negative signal, or missing required doc
- Missing provenance values are written as SQL `NULL`, not empty strings.

`qc_finding_id` synthesis:

- Rows derived from an existing runtime finding keep the legacy namespaced ID: `qc_finding_id = f"{review_run_id}::{raw_finding_id}"`.
- Synthetic rows, including `pass` rows and no-candidate content/cross rows, use a deterministic content-addressed ID:

```python
raw = "|".join([
    review_run_id,
    qc_type,
    rule_code,
    subject_type or "",
    subject_ref or "",
    bundle_fingerprint or "",
])
qc_finding_id = f"{review_run_id}::synth::{sha256(raw.encode('utf-8')).hexdigest()[:24]}"
```

- Phase D must not use random UUIDs for synthesized rows. State/run compiler parity depends on deterministic IDs.
- `bundle_fingerprint` is computed by the Phase C.2 verifier dedup/fingerprint step and carried verbatim by Phase D. Phase D reads the value; it does not recompute it differently in state vs run entrances.

### 3.3 Compiler and Projection Flow

Phase D shadow graph target:

```text
postprocess_findings
-> aggregate_findings
-> generate_report
-> build_report_inputs
-> compile_report_from_state
-> project_compiler_shadow
-> finalize
```

Live-output rule:

- `generate_report` stays in the chain because `finalize_run` still owns `analysis_result_json` and `platform_context_json`.
- `postprocess_findings` remains before `aggregate_findings`; `build_report_inputs` consumes postprocessed, rule-gate-applied `state["findings"]`.
- In shadow mode, `finalize_run` must continue to persist legacy `state["report"]` from `generate_report`.
- `state["compiled_report"]` is shadow-only in Phase D and must not feed `analysis_result_json`, `platform_context_json`, or legacy export paths.
- Phase D shadow does not bypass `_persist_findings`.
- Phase F is the first phase allowed to make `projection.py` the primary writer and add `_persist_findings(..., is_fallback=...)` bypass semantics.

### 3.4 Projection Manifest Semantics

Phase D shadow:

- Always specify `kind='shadow'`.
- Always upsert with `ON CONFLICT (review_run_id, kind)`.
- Do not rely on a server default for `kind`; none exists by design.
- Treat the formal §6.5.2b DDL sketch as outdated for table shape: the live schema uses `String` keys, references `qc_run.qc_run_id`, and has composite PK `(review_run_id, kind)`.

Phase F primary:

- Always specify `kind='primary'`.
- Reads prior manifest with `WHERE review_run_id = %s AND kind = 'primary'`.
- Upserts with `ON CONFLICT (review_run_id, kind)`.

## 4. Phase C Planning Boundary

Phase C owns:

- `backend/app/chart_parser/vocab/subtypes.yaml`.
- YAML-backed subtype router/loader.
- Compatibility adapter in `chart_document_subtype_classifier.py`.
- `backend/app/qc_rules/catalog/`.
- `backend/app/qc_rules/loader.py`.
- `backend/app/qc_rules/shadow_evaluator.py`.
- Shadow-only graph node, gated by `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`.
- A/B diff script for live findings vs catalog shadow findings.
- Verifier interface contract for Phase C.2 and Phase D.

Phase C does not own:

- `qc_report/compiler.py`.
- `qc_report/projection.py`.
- Primary writes to `findings` or `evidence_links`.
- `CHART_QC_COMPILER=new_primary`.
- Detail read-path cutover.

Phase C acceptance:

- `CHART_QC_NEW_CATALOG=false` leaves live output unchanged.
- `CHART_QC_NEW_CATALOG=false` must preserve legacy first-match-wins classifier behavior, including ambiguous titles that currently resolve by `_RULES` order.
- `CHART_QC_NEW_CATALOG=true` must exercise the YAML router in tests, including conflict-to-`unknown_report`.
- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` produces shadow data only.
- The P1-A3 classifier micro fixtures still pass through the adapter.
- New conflict fixtures such as "CT 引导下穿刺病理报告" resolve to `unknown_report` on the YAML path unless explicitly signed off; the flag-off legacy path preserves current behavior.
- Temporary dual source is allowed only because flag-off preserves legacy output. The activation/cleanup task must remove or make unreachable `_RULES` after YAML is the only live route.
- Phase F W1 owns the final `_RULES` cleanup/CI guard before `CHART_QC_NEW_CATALOG` can become the default live path. If a pre-F PR flips YAML live by default, that PR owns the cleanup instead.

## 5. Phase C.2 Planning Boundary

Phase C.2 owns:

- Formal §5.1 8-step verifier implementation:
  1. quote exact match
  2. offset/page resolver
  3. rule exists
  4. applicability gate
  5. hard gate
  6. negative signal
  7. confidence threshold
  8. dedup/fingerprint
- Formal/content/cross verdict mapping into `qc_finding.status` and `qc_finding.verifier_status`.
- Tests proving `qc_verifier/` stays free of `app.graph.nodes.*` imports.

Phase C.2 acceptance:

- Existing rule-gate tests still pass.
- New verifier tests cover formal and content differences for each of the 8 steps.
- Suppressed findings remain persisted to `qc_finding`; no `qc_suppressed_log` is introduced.
- ER-34 only fails for true pathology and is `na/suppressed` for non-pathology or unknown when catalog rules say so.

## 6. Phase D Planning Boundary

Phase D owns:

- `backend/app/qc_report/` package.
- `ReportInputs` / `ReportPayload` model definitions.
- `build_report_inputs` graph node.
- Minimal `populate_chart_assets` change to write `state["chart_assets"]` after persistence/reconciliation.
- `compile_report_from_state`.
- `compile_report_from_run`.
- Pure `_assemble_report(inputs)` shared by both entrances.
- Shadow projection writer and diff artifact writer.
- Full `qc_finding` materialization for `pass/fail/na/blocked` in shadow mode.
- `qc_projection_manifest(kind='shadow')` writer.
- Contract lineage: `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §2.10 remains the source for the existing compiler/projection canonical flow; this joint contract narrows the Phase C/D decisions on top of it.

Phase D does not own:

- `CHART_QC_COMPILER=new_primary` cutover.
- `_persist_findings` bypass.
- `chart_qc_projection_status` bypass semantics.
- Legacy detail read-path switch.
- Deleting P1-A3 bridge code, except where the shadow writer explicitly replaces its own shadow rows.

Phase D acceptance:

- `compile_report_from_state` and `compile_report_from_run` produce equivalent `ReportPayload` from the same logical inputs.
- Missing `state["report_inputs"]` causes an explicit failure in `compile_report_from_state`; no silent rebuild.
- Legacy output is zero-diff under `CHART_QC_COMPILER=legacy`.
- `CHART_QC_COMPILER=new_shadow` produces shadow artifacts and manifest rows without changing doctor-visible output.
- `CHART_QC_COMPILER=new_shadow` skips P1-A3 `_persist_rule_gate_qc_rows`; `CHART_QC_COMPILER=legacy` preserves the bridge behavior.
- `qc_run` uniqueness remains one row per `review_run_id`; Phase D does not alter `uq_qc_run_review_run_id`.
- Shadow diff is post-persist apples-to-apples: legacy persisted output vs shadow persisted/diff output, not in-memory pre-finalize output vs legacy DB output.

## 7. Combined C+D Acceptance Before Phase F

Phase E must run combined shadow review before any W1 cutover:

- Catalog live-vs-shadow diff.
- Compiler legacy-vs-shadow diff.
- Verifier 8-step shadow behavior included.
- 14-day observation window, not a local-only shortcut.
- Reviewer/doctor sign-off on catalog active rules.
- Drift report must include row-count drift, field drift, jaccard, suppressed count, blocked count, and unknown subtype count.
- Planning thresholds for Phase E tasklist: catalog jaccard target `>= 0.95`, stale canonical rows `0`, duplicate rows `0`, unexplained P1 semantic regressions `0`. Doctor/reviewer sign-off may tighten or explicitly waive a threshold with rationale.

Phase E flag composition:

- Compiler shadow consumes only the live-path `state["findings"]` selected by `CHART_QC_NEW_CATALOG` and postprocessed by `CHART_QC_RULE_GATE_V2`.
- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` produces an independent catalog-shadow sidecar. Its output does not feed `build_report_inputs` or `compile_report_from_state`.
- Do not run a second compiler pass over catalog-shadow findings during Phase E unless a later tasklist explicitly defines a separate experimental lane.

Phase F is blocked if:

- subtype truth source is still dual-source;
- Phase C.2 verifier rewrite is absent;
- Phase D shadow writes visible legacy rows;
- `qc_projection_manifest` reads/writes omit `kind`;
- state/run compiler parity is not proven;
- legacy ID rule compatibility is not explicitly tested against `backend/app/graph/workflow.py::_persist_findings` namespacing (`finding_id = f"{run_id}::{raw_finding_id}"`, `evidence_id = f"{finding_id}::{idx}"`).

## 8. Dispatch Order

Recommended order after this contract:

1. Review this joint contract.
2. Write Phase C tasklist using §4 and D7/D8 interface decisions.
3. Review Phase C tasklist until dispatch-ready.
4. Implement Phase C PR.
5. Write and implement Phase C.2 verifier tasklist before Phase D implementation starts.
6. Phase D tasklist drafting may proceed in parallel with Phase C.2 implementation once Phase C has merged and §3.2b in this document is stable. Phase D implementation additionally requires `backend/app/qc_verifier/verdict_mapping.py` from Phase C.2.
7. Implement Phase D PR on top of or rebased onto the Phase C/C.2 contract.
8. Run Phase E combined shadow review.

If Phase D implementation starts before Phase C.2 for scheduling reasons, all Phase D shadow data produced before Phase C.2 merge is invalid for Phase E sign-off. The 14-day Phase E clock restarts from the first combined C + C.2 + D shadow run.

## 9. Review Focus for This Contract

Reviewers should check:

- D7 really removes long-term subtype dual-source behavior.
- D8 does not let verifier semantics drift beyond Phase E.
- D-new prevents duplicate chart asset normalization.
- D-CD-4 prevents shadow projection from polluting reviewer-visible legacy output.
- Phase B `qc_projection_manifest` consequence note is carried forward exactly: explicit `kind`, composite conflict target, and no default reliance.
- The graph insertion point remains after `generate_report` and before `finalize`.
- `analysis_result_json` and `platform_context_json` remain owned by `finalize_run`.
- Phase D `new_shadow` bridge-skipping behavior is tested in both directions: bridge preserved under `legacy`, skipped under `new_shadow`.

## 10. Decisions Ledger

| ID | Decision | Why | Consequence / dispatch lock | Sign-off |
|---|---|---|---|---|
| D7 | Use gated adapter mode for subtype routing. `CHART_QC_NEW_CATALOG=false` keeps legacy `_RULES`; `true` uses YAML router. | Preserves Phase C zero-diff while still introducing doctor-editable YAML vocabulary and sign-off gates. | Phase C tasklist must test both flag branches. `_RULES` is temporary and must be removed or unreachable after YAML activation. | Pending review |
| D8 | Split formal §5.1 8-step verifier into Phase C.2, but require Phase C.2 to publish `backend/app/qc_verifier/verdict_mapping.py`. | Keeps Phase C catalog reviewable while preventing verifier semantics from drifting past Phase E. | Phase D tasklist may draft in parallel after Phase C merge and §3.2b finalization. Phase D implementation starts only after Phase C.2, or pre-C.2 shadow data is invalid and the 14-day Phase E clock restarts. | Pending review |
| D-new | `build_report_inputs` consumes `state["chart_assets"]`; it does not call subtype classification or rebuild chart assets. | Prevents duplicate asset normalization and persisted-ID drift. | Phase D owns adding `state["chart_assets"]` to `populate_chart_assets` after DB reconciliation. `chart_qc_projection_status` remains Phase F-owned. | Pending review |
| D-CD-4 | Phase D `new_shadow` writes full rows to `qc_finding`; compiler owns `qc_finding` and skips P1-A3 bridge under `new_shadow`. | Avoids sidecar/schema ambiguity while keeping doctor-visible legacy output unchanged. | No `qc_run` DDL change. Catalog shadow does not write `qc_finding`. Manifest uses explicit `kind='shadow'`. | Pending review |
| D-CD-5 | `finalize_run` keeps reading legacy `state["report"]` in Phase D shadow; `state["compiled_report"]` is shadow-only. | Prevents silent drift in `analysis_result_json`, `platform_context_json`, export, and legacy detail pages. | Phase D tests must assert legacy persisted JSON is unchanged in `new_shadow`. | Pending review |
