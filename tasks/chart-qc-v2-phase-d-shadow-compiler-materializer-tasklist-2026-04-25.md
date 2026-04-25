# Chart QC v2 Phase D Shadow Compiler + Materializer Tasklist v2.1

> Date: 2026-04-25
> Branch: `refactor/chart-qc-v2-phase-d`
> Status: Draft v2.1 for strict review
> Upstream: Phase C PR #161, Phase C.2 PR #162, joint contract v3.1

## 0. Scope

Phase D implements the shadow compiler/projection lane required before Phase E combined shadow review.

This phase owns:

- `backend/app/qc_report/` with `ReportInputs`, `ReportPayload`, a pure assembler, and state/run compiler entrances.
- A `build_report_inputs` graph node that converts the current chart QC state into the canonical compiler input shape.
- A minimal `populate_chart_assets` change that preserves the post-persistence chart asset bundle on `state["chart_assets"]`.
- A shadow projection node that writes full canonical `qc_finding`, `qc_evidence`, `qc_finding_targets`, `qc_run`, and `qc_projection_manifest(kind='shadow')` rows.
- State/run parity: `compile_report_from_state(state)` and `compile_report_from_run(qc_run_id, conn)` must produce equivalent `ReportPayload` for the same logical run.
- Shadow artifacts for Phase E diff, without changing reviewer-visible legacy output.

This phase does not make the compiler primary, does not change detail/read APIs, does not bypass `_persist_findings`, and does not write legacy `findings` / `evidence_links` / `review_runs.aggregated_findings_json` from the new projection path.

## 1. Upstream Contracts

Canonical planning anchors:

- `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` v3.1, especially D-new, D-CD-4, D-CD-5, §3.2, §3.2b, §3.3, and §6.
- `tasks/chart-qc-v2-phase-c2-verifier-rewrite-tasklist-2026-04-25.md` v3 and implementation from PR #162.
- `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §2.10 for the compiler/projection lineage.
- `tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` Phase D.
- Phase B `qc_projection_manifest` DDL from `tasks/chart-qc-v2-phase-b-qc-projection-manifest-tasklist-2026-04-24.md`.

Conflict rule:

- If this tasklist conflicts with the joint contract, the joint contract wins.
- If older migration docs say Phase D is "read-only", the joint contract v3.1 wins: Phase D shadow writes canonical `qc_*` rows and `qc_projection_manifest(kind='shadow')`, but it must not change doctor-visible legacy output.
- If older docs imply `compile_report_from_state` may rebuild inputs, the joint contract wins: it reads only `state["report_inputs"]` and fails when the builder did not run.
- If Phase C.2 sidecar enumeration is document-grained, Phase D must not blindly inherit that limitation for production shadow materialization. Phase D builds its own compiler applicability rows from `state["chart_assets"]` and the active catalog.

Current code anchors:

- `backend/app/graph/workflow.py` currently wires `evaluate_catalog_shadow -> aggregate_findings -> generate_report -> finalize`.
- `workflow.py::_persist_findings(state)` writes legacy `findings`, `evidence_links`, `review_runs.aggregated_findings_json`, and `review_runs.missing_facts_raw_json`.
- `workflow.py::_persist_rule_gate_qc_rows(...)` writes suppressed-only bridge rows to `qc_finding` when `CHART_QC_RULE_GATE_V2=true`.
- `backend/app/services/chart_asset_populator.py::populate_chart_assets(conn, state)` persists source files/documents and currently writes only `state["qc_verifier_context"]`.
- `backend/app/qc_verifier/catalog_verifier.py::evaluate_catalog_verifier(...)` is available after Phase C.2 and produces `verifier_findings`.
- `backend/app/qc_verifier/fingerprint.py::compute_synth_qc_finding_id(...)` is the deterministic synthetic ID artifact.
- `backend/app/qc_verifier/verdict_mapping.py` is the canonical verdict mapping artifact.
- `backend/app/core/config.py` already exposes `chart_qc_compiler` with `legacy | new_shadow | new_primary`.

## 2. Files

### 2.1 Primary Files To Add

- `backend/app/qc_report/__init__.py`
- `backend/app/qc_report/models.py`
- `backend/app/qc_report/inputs.py`
- `backend/app/qc_report/compiler.py`
- `backend/app/qc_report/projection.py`
- `backend/app/graph/nodes/build_report_inputs.py`
- `backend/app/graph/nodes/compile_chart_qc_report.py`
- `backend/app/graph/nodes/project_compiler_shadow.py`
- `backend/tests/unit/test_qc_report_inputs_builder.py`
- `backend/tests/unit/test_qc_report_compiler.py`
- `backend/tests/unit/test_qc_report_projection_shadow.py`
- `backend/tests/unit/test_qc_report_state_run_parity.py`
- `backend/tests/unit/test_qc_report_workflow_wiring.py`
- `backend/tests/unit/test_qc_report_bridge_skip.py`

### 2.2 Primary Files To Modify

- `backend/app/graph/state.py`
- `backend/app/graph/workflow.py`
- `backend/app/services/chart_asset_populator.py`
- `backend/app/graph/nodes/populate_chart_assets.py` only if typing or no-op behavior must be refined after `state["chart_assets"]` is introduced.
- `backend/app/graph/nodes/finalize_run.py` only if the implementation chooses `derived_views_json` for shadow artifacts. The preferred v1 path is a JSON sidecar, so no finalize edit should be needed.
- `backend/app/graph/nodes/evaluate_catalog_shadow.py` only for tests asserting Phase C shadow remains independent. Do not feed catalog shadow into the compiler.
- Existing tests listed in §6.2 when they need new assertions.

### 2.3 Files Not To Modify

- `backend/app/core/database_pg.py` or migrations. Phase D does not change schema.
- `backend/app/qc_verifier/verdict_mapping.py`
- `backend/app/qc_verifier/fingerprint.py`
- `backend/app/qc_verifier/catalog_verifier.py`. If a Phase C.2 bug is suspected during Phase D implementation, file a
  separate Phase C.2.1 hotfix PR; do not modify this file in the Phase D PR.
- `backend/app/services/chart_document_subtype_classifier.py`
- `backend/app/chart_parser/`
- Frontend detail/read paths.
- `_RULES` cleanup. That remains Phase F or whichever PR flips YAML live by default.

## 3. Runtime Mode

`CHART_QC_COMPILER=legacy` remains the default.

Behavior by mode:

```text
CHART_QC_COMPILER=legacy
  -> build_report_inputs node returns state unchanged
  -> compile_chart_qc_report node returns state unchanged
  -> project_compiler_shadow node returns state unchanged
  -> legacy _persist_findings and P1-A3 bridge behavior remains unchanged

CHART_QC_COMPILER=new_shadow
  -> build_report_inputs builds state["report_inputs"] for chart QC review types
  -> compile_chart_qc_report writes state["compiled_report"]
  -> project_compiler_shadow writes qc_* shadow materialization and manifest kind='shadow'
  -> legacy _persist_findings still runs for visible output
  -> P1-A3 _persist_rule_gate_qc_rows is skipped to avoid qc_finding writer conflict

CHART_QC_COMPILER=new_primary
  -> out of scope for Phase D
  -> Phase D nodes must not write primary rows; no-op or append a warning, but visible legacy output must continue
```

Non-chart-QC runs:

- If no `review_type` has `skill_meta_bundle[review_type]["capability_type"] == "chart_qc"`, all Phase D nodes must no-op even when `CHART_QC_COMPILER=new_shadow`.
- Mixed runs may run chart-QC shadow materialization for the chart-QC subset, but `_persist_findings` must still write the complete legacy visible output for all review types.

Failure isolation:

- Graph nodes added by Phase D must not propagate shadow-only errors to `workflow._wrap`.
- Shadow failures append one warning with `kind="compiler_shadow_failure"` and return state without setting `state["errors"]`.
- Direct library functions may raise typed exceptions; graph nodes own conversion to warnings.
- A shadow failure must not alter `state["report"]`, `state["findings"]`, `state["aggregated_findings"]`, `analysis_result_json`, `platform_context_json`, legacy `findings`, or legacy `evidence_links`.

## 4. Data Models

Add model definitions in `backend/app/qc_report/models.py`. `TypedDict` is acceptable; dataclasses are also acceptable if serialization helpers are provided.

### 4.1 `ReportInputs`

Minimum shape:

```python
ReportInputs = {
    "review_run_id": str,
    "qc_run_id": str,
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

Rules:

- `source_files` appears only inside `chart_assets.source_files`; no duplicate top-level `source_files`.
- `catalog_shadow` is diagnostic context only. It must not feed verifier enumeration or compiler verdicts.
- `findings_subject`, `evidence_anchors`, and `findings_index` are derived from Phase C.2 `verifier_findings`, not from legacy `analysis_result_json`.
- `review_types` comes from `state["review_types"]` for state builds and `review_runs.review_types_json` for run builds.
- `qc_run_id` is supplied by the caller. The state path uses `f"{review_run_id}::qc"` before projection; the run path uses
  the persisted `qc_run.qc_run_id`. `_assemble_report` reads `inputs["qc_run_id"]` and must not invent another ID.

`findings_subject[finding_id]` shape:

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

`evidence_anchors[evidence_id]` shape:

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

`findings_index[finding_id]` shape:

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

`coverage` shape:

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

`unknown_documents[]` shape:

```python
{
    "chart_document_id": str,
    "source_file_id": str | None,
    "normalized_title": str | None,
    "reason": str,
}
```

### 4.2 `ReportPayload`

Minimum shape:

```python
ReportPayload = {
    "compiler_version": str,
    "review_run_id": str,
    "case_id": str | None,
    "review_types": list[str],
    "qc_run_id": str,
    "qc_findings": list[dict],
    "qc_evidence": list[dict],
    "qc_finding_targets": list[dict],
    "findings_subject": dict[str, dict],
    "evidence_anchors": dict[str, dict],
    "findings_index": dict[str, dict],
    "coverage": dict,
    "unknown_documents": list[dict],
    "summary": dict,
    "warnings": list[dict],
}
```

`ReportPayload` is a shadow compiler payload, not the legacy `state["report"]`.

Rules:

- `qc_findings` rows are shaped for the `qc_finding` table.
- `qc_evidence` rows are shaped for the `qc_evidence` table.
- `qc_finding_targets` rows are shaped for the `qc_finding_targets` table.
- `summary` may include counts used by Phase E drift tooling, but Phase D must not write it into `analysis_result_json`.
- The payload must be JSON-serializable and deterministic for stable diff.

## 5. Chart Asset Boundary

Phase D owns the minimal `populate_chart_assets` change from the joint contract.

`backend/app/services/chart_asset_populator.py::populate_chart_assets(conn, state)` must set:

```python
state["chart_assets"] = {
    "source_files": source_files_after_db_reconciliation,
    "chart_documents": chart_documents_after_db_reconciliation,
    "subtype_audit_by_chart_document_id": {
        chart_document_id: {
            "rule_based_subtype": str | None,
            "llm_subtype": str | None,
            "final_subtype": str | None,
            "decision_source": str | None,
            "audit_payload": dict,
        },
        ...
    },
    "context": copy.deepcopy(state["qc_verifier_context"]),
}
```

Rules:

- `state["chart_assets"]` is written only after source files, chart documents, and subtype audit rows have been persisted/reconciled.
- IDs in `state["chart_assets"]` must be the persisted IDs returned by upserts, not planned IDs that were replaced by `ON CONFLICT`.
- `state["chart_assets"]["context"]` must be a deep-copy snapshot of `state["qc_verifier_context"]`, not a shared
  mutable reference.
- `build_report_inputs` must not call `build_chart_asset_payloads` and must not call `classify_chart_document_subtype`.
- `build_report_inputs` must fail the shadow lane with `compiler_shadow_failure` if `CHART_QC_COMPILER=new_shadow` and chart assets are missing for a chart-QC run.
- Phase D does not add `state["chart_qc_projection_status"]`; that remains Phase F-owned.

## 6. Compiler Input Builder

Add `backend/app/graph/nodes/build_report_inputs.py`.

Public node:

```python
def build_report_inputs(state: GraphState) -> GraphState:
    ...
```

Recommended pure helper in `backend/app/qc_report/inputs.py`:

```python
def build_report_inputs_from_state(state: GraphState) -> ReportInputs:
    ...
```

Behavior:

- If `CHART_QC_COMPILER != "new_shadow"`, return state unchanged.
- If the state has no chart-QC review type, return state unchanged.
- Load the active catalog with `load_active_catalog(include_inactive=False)`.
- Build compiler applicability rows from `state["chart_assets"]["chart_documents"]` and the active catalog.
- Call `evaluate_catalog_verifier(state, catalog, compiler_applicability_rows)` from Phase C.2.
- Convert returned `verifier_findings` into `ReportInputs.findings_subject`, `evidence_anchors`, `findings_index`, `coverage`, and `unknown_documents`.
- Store the value in `state["report_inputs"]`.
- Append non-fatal verifier warnings to `ReportInputs`/payload warnings; do not copy ordinary unmapped-candidate warnings to `state["warnings"]` unless the entire shadow lane fails.

Compiler applicability rows:

- They are an internal Phase D row list with the same minimum fields consumed by `evaluate_catalog_verifier`.
- Minimum row shape:

```python
{
    "rule_code": str,
    "qc_type": "form_qc" | "content_qc" | "cross_document_qc",
    "subject_type": str,
    "subject_ref": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_file_id": str | None,
    "shadow_subtype": str | None,
    "shadow_verdict": "applicable" | "na" | "suppressed" | "hard_gate_fail" | "blocked",
    "suppressed_reason": str | None,
    "notes": str | None,
}
```

- Phase D writes live `final_subtype` into the field named `shadow_subtype` because `evaluate_catalog_verifier` is
  parameterized by Phase C's row shape. The field name is preserved for compatibility; Phase D is not consuming catalog
  shadow output.
- They must use the live-path subtype from `state["chart_assets"].subtype_audit_by_chart_document_id[chart_document_id].final_subtype`.
- They must not use `state["catalog_shadow"]["shadow_findings"]`.
- They must not call `qc_rules.shadow_evaluator.evaluate_shadow_catalog`.
- They must not call the flag-aware `classify_chart_document_subtype`.

Enumeration rules:

- `scope=listed_subtypes`: one pair per chart document whose final subtype is in `applicability.subtypes`.
- `scope=all_subtypes`: one pair per chart document with a known final subtype other than `unknown_report`, unless `applicability.unknown_behavior == "run"`.
- `scope=unscoped`: one case-level pair per active rule with `subject_type="case"` and `subject_ref=review_run_id`.
- `scope=section_only`: Phase D v1 may emit rows only when a persisted `chart_section_id` is available. If an active `section_only` rule is present but no persisted section id exists, fail the shadow lane with `unsupported_section_scope_without_persisted_chart_section` instead of writing invalid FK values.
- `unknown_report` documents must be included in `unknown_documents[]`; `reason` copies from
  `chart_assets.subtype_audit_by_chart_document_id[chart_document_id].audit_payload.unknown_reason` when available,
  otherwise use `"unknown_report"`.

Target construction:

- Document or section subjects get one primary target when a persisted `chart_document_id`, `chart_section_id`, or `source_file_id` is available.
- Bundle subjects get one target per included chart document.
- Case subjects may have an empty target list.
- Do not write `chart_section_id` into `ReportInputs` or projection rows unless it refers to a persisted `chart_section.chart_section_id`.

## 7. Compiler Contract

Add `backend/app/qc_report/compiler.py`.

Required public API:

```python
class MissingReportInputsError(RuntimeError):
    ...

def _assemble_report(inputs: ReportInputs) -> ReportPayload:
    ...

def compile_report_from_state(state: GraphState) -> ReportPayload:
    ...

def compile_report_from_run(qc_run_id: str, conn) -> ReportPayload:
    ...
```

`_assemble_report(inputs)`:

- Pure function: no DB access, no settings access, no GraphState mutation.
- Converts `ReportInputs` into `ReportPayload`.
- Uses deterministic ordering: sort findings by `(qc_type, rule_code, subject_type, subject_ref or "", source_candidate_id or "")` or an equivalent stable key.
- Produces `qc_findings`, `qc_evidence`, and `qc_finding_targets` rows ready for projection.
- Carries suppression provenance fields exactly as emitted by Phase C.2.

`compile_report_from_state(state)`:

- Reads only `state["report_inputs"]`.
- If `state["report_inputs"]` is missing or falsey, raise `MissingReportInputsError`.
- Must not rebuild report inputs.
- Must not read from DB.
- Must not write to state; the graph node owns storing `state["compiled_report"]`.

`compile_report_from_run(qc_run_id, conn)`:

- Reads persisted rows from `qc_run`, `qc_finding`, `qc_evidence`, `qc_finding_targets`, `review_runs`, `source_file`, `chart_document`, and `document_subtype_audit`.
- Reads `review_runs.review_types_json` for `review_types`.
- Does not read legacy `findings` or `evidence_links` as canonical compiler input.
- Reconstructs `ReportInputs` and calls `_assemble_report(inputs)`.
- Is for replay/backfill/diff tooling only. LangGraph nodes must not call it.

Import boundaries:

- `qc_report/compiler.py` may import `app.graph.state` for typing only if guarded by normal runtime-safe imports.
- `qc_report/compiler.py` must not import graph nodes.
- `qc_report/models.py` must not import database, graph nodes, settings, or verifier runtime modules.

## 8. Projection Contract

Add `backend/app/qc_report/projection.py`.

Required public API:

```python
def project_shadow_report(payload: ReportPayload, conn) -> dict[str, Any]:
    ...
```

Return value:

```python
{
    "review_run_id": str,
    "qc_run_id": str,
    "projected_finding_ids": list[str],
    "projected_evidence_ids": list[str],
    "projected_target_ids": list[str],
    "sidecar_path": str | None,
}
```

Hard rules:

- Only run when `CHART_QC_COMPILER=new_shadow`.
- Write `qc_projection_manifest.kind = 'shadow'` explicitly.
- Upsert manifest with `ON CONFLICT (review_run_id, kind)`.
- Do not rely on a server default for `kind`.
- Write `projected_finding_ids` and `projected_evidence_ids` as JSON arrays. `projected_evidence_ids` is NOT NULL; write `[]` if no evidence rows exist.
- Do not write legacy `findings`, legacy `evidence_links`, `review_runs.aggregated_findings_json`, `review_runs.missing_facts_raw_json`, `review_runs.analysis_result_json`, or `review_runs.platform_context_json`.
- Prefer a deterministic sidecar under `storage/qc_compiler_shadow/<review_run_id>.json` for the full shadow payload/diff metadata.
- If `derived_views_json` is used instead, it must write only a namespaced `chart_qc_review.compiler_shadow` child and must prove existing derived view children are preserved. Sidecar is the preferred v1 implementation.

### 8.1 `qc_run` Upsert

Use one `qc_run` row per `review_run_id`.

Rules:

- Proposed `qc_run_id = f"{review_run_id}::qc"`, but the implementation must use the returned primary key from the
  upsert.
- `run_type = 'full'`.
- `schema_version = 'chart_qc_v2_phase_d_shadow'` or a similarly stable constant.
- `source_file_id` is the first source file id from `ReportInputs.chart_assets.source_files`, or `NULL`.
- `rulebase_version` should include the catalog hash when available.
- Use `INSERT ... ON CONFLICT (review_run_id) DO UPDATE ... RETURNING qc_run_id`, and use the returned `qc_run_id` for
  all subsequent `qc_finding`, `qc_evidence`, and `qc_finding_targets` FK references. Do not assume the proposed
  `f"{review_run_id}::qc"` is the actual primary key after upsert.
- Phase D overwrites `qc_run.schema_version` to `chart_qc_v2_phase_d_shadow` on every successful shadow projection. Do
  not use the P1-A3 bridge's `COALESCE(qc_run.schema_version, EXCLUDED.schema_version)` pattern here. In Phase D,
  `schema_version` is the diagnostic marker for the last compiler stage that wrote shadow rows for this run.
- Do not alter `uq_qc_run_review_run_id`.

### 8.2 Cleanup and Insert Order

For idempotency, every shadow projection for a `review_run_id` must do deterministic cleanup before insert:

1. Delete `qc_evidence` rows whose `qc_finding_id` belongs to `qc_finding.review_run_id = review_run_id`.
2. Delete `qc_finding_targets` rows whose `qc_finding_id` belongs to `qc_finding.review_run_id = review_run_id`.
3. Delete `qc_finding` rows for `review_run_id`.
4. Upsert `qc_run`.
5. Insert all `qc_finding` rows from `ReportPayload.qc_findings`.
6. Insert all `qc_evidence` rows from `ReportPayload.qc_evidence`.
7. Insert all `qc_finding_targets` rows from `ReportPayload.qc_finding_targets`.
8. Upsert `qc_projection_manifest(kind='shadow')`.
9. Write the sidecar after DB projection succeeds.

Projection should use the current connection transaction. If the connection supports `conn.transaction()`, wrap the cleanup/insert/manifest block so failure rolls back partial shadow writes. Do not call `commit()` inside the projection helper.

### 8.3 `qc_finding` Column Mapping

For every Phase C.2 `VerifierFinding`, Phase D writes one `qc_finding` row.

Column contract:

| Column | Source |
|---|---|
| `qc_finding_id` | Existing source finding: `f"{review_run_id}::{source_finding_id}"`; synthetic row: `compute_synth_qc_finding_id(...)` |
| `qc_run_id` | Upserted `qc_run.qc_run_id` |
| `review_run_id` | `ReportInputs.review_run_id` |
| `qc_type` | `VerifierFinding.qc_type` |
| `rule_id` | `NULL` unless a persisted `qc_rule.rule_id` is available |
| `rule_code` | `VerifierFinding.rule_code` |
| `rule_name` | `VerifierFinding.rule_name` |
| `rule_summary` | `VerifierFinding.rule_summary` |
| `subject_type` | `VerifierFinding.subject_type` |
| `subject_ref` | `VerifierFinding.subject_ref` |
| `chart_document_id` | `VerifierFinding.chart_document_id` only if persisted |
| `chart_section_id` | `VerifierFinding.chart_section_id` only if persisted |
| `source_file_id` | `VerifierFinding.source_file_id` only if persisted |
| `bundle_fingerprint` | `VerifierFinding.bundle_fingerprint` |
| `severity` | `VerifierFinding.severity` |
| `status` | `VerifierFinding.status` |
| `verifier_status` | `VerifierFinding.verifier_status` |
| `suppressed_reason` | `VerifierFinding.suppressed_reason` |
| `finding_title` | `VerifierFinding.finding_title` |
| `finding_detail` | `VerifierFinding.finding_detail` |
| `recommended_action` | `VerifierFinding.recommended_action` |
| `confidence` | `VerifierFinding.confidence` |
| `pre_suppress_finding_type` | copied provenance or `NULL` |
| `suppressed_original_reasoning_path` | copied provenance or `NULL` |
| `suppressed_original_conclusion` | copied provenance or `NULL` |
| `suppressed_original_recommendation` | copied provenance or `NULL` |
| `suppressed_by_rule_gate` | copied provenance boolean; `false` for catalog/verifier suppressions |
| `finding_payload` | full deterministic JSON payload for the verifier row |
| `created_at` / `updated_at` | `utc_now_iso()` from projection time |

ID rules:

- Existing source rows use `review_run_id::raw_source_finding_id`.
- Synthetic rows use `compute_synth_qc_finding_id(...)`.
- Do not persist Phase C.2 `verifier_row_id` as `qc_finding_id` for source-backed rows.
- Do not use UUIDs or timestamps for synthetic IDs.

Suppression provenance rules:

- If `verifier_status != 'suppressed'`, write provenance columns as `NULL` and `suppressed_by_rule_gate=false`.
- If `verifier_status == 'suppressed'`, copy provenance fields from the verifier row when present.
- `suppressed_by_rule_gate=true` only when the verifier row says it is true. Missing provenance values are SQL `NULL`, not empty strings.

### 8.4 `qc_evidence` Mapping

For each evidence anchor in a finding:

- `qc_evidence_id = f"{qc_finding_id}::qcev::{idx}"` with 1-based `idx` after deterministic ordering.
- Preserve the order of `evidence_anchors` as emitted by `_assemble_report`; `_assemble_report` is responsible for
  deterministic finding ordering under §7.
- `qc_finding_id` references the projected `qc_finding_id`.
- Copy `source_file_id`, `chart_document_id`, `chart_section_id`, `source_kind`, `source_id`, `source_chunk_id`, `page_number`, and `quote_text` from `evidence_anchors`.
- `page_number` must be `int | None`.
- `evidence_payload` stores the full anchor JSON.
- If a finding has no evidence anchors, write no evidence rows for it; do not synthesize empty evidence.

### 8.5 `qc_finding_targets` Mapping

For each target in `findings_subject[finding_id]["targets"]`:

- `qc_finding_target_id = f"{qc_finding_id}::target::{idx}"` with 1-based `idx`.
- `qc_finding_id` references the projected `qc_finding_id`.
- Copy `chart_document_id`, `chart_section_id`, `source_file_id`, and `target_role`.
- Default `target_role` is `"primary"`.
- `target_payload` stores the full target JSON.
- Do not write a target row with all target FK fields empty.

## 9. Graph Wiring

Target graph:

```text
postprocess_findings
-> evaluate_catalog_shadow
-> aggregate_findings
-> generate_report
-> build_report_inputs
-> compile_chart_qc_report
-> project_compiler_shadow
-> finalize
```

Required workflow changes:

- Add `build_report_inputs`, `compile_chart_qc_report`, and `project_compiler_shadow` as wrapped nodes.
- Replace the direct `generate_report -> finalize` edge with the chain above.
- Preserve `generate_report` immediately after `aggregate_findings`; it still owns legacy `state["report"]`.
- `finalize_run` must continue to read legacy `state["report"]` and persist `analysis_result_json` / `platform_context_json`.
- `state["compiled_report"]` is shadow-only and must not feed `finalize_run` in Phase D.
- Do not add `_persist_findings(..., is_fallback=...)`; bypass semantics are Phase F.

`GraphState` additions:

```python
chart_assets: dict[str, Any]
report_inputs: dict[str, Any]
compiled_report: dict[str, Any]
compiler_shadow: dict[str, Any]
```

Do not add `chart_qc_projection_status` in Phase D.

Node behavior:

- `build_report_inputs`: no-op unless `CHART_QC_COMPILER=new_shadow`; on failure append `compiler_shadow_failure`.
- `compile_chart_qc_report`: no-op unless `CHART_QC_COMPILER=new_shadow` and `state["report_inputs"]` exists; on direct library missing-input failure append `compiler_shadow_failure`.
- `project_compiler_shadow`: no-op unless `CHART_QC_COMPILER=new_shadow` and `state["compiled_report"]` exists; on projection failure roll back shadow writes if possible, append `compiler_shadow_failure`, and leave legacy visible output untouched.

Warning shape:

```python
{
    "kind": "compiler_shadow_failure",
    "stage": "build_report_inputs" | "compile_report_from_state" | "project_compiler_shadow",
    "message": str,
    "exception_type": str,
    "traceback": str,
}
```

## 10. P1-A3 Bridge Interaction

Phase D must resolve writer ownership under `CHART_QC_COMPILER=new_shadow`.

Modify `ReviewWorkflow._persist_rule_gate_qc_rows(...)`:

- If `get_settings().chart_qc_compiler == "new_shadow"`, return immediately.
- Keep all current behavior for `CHART_QC_COMPILER=legacy`.
- Do not skip legacy `_persist_findings`; only skip the suppressed-only bridge writer.
- Do not delete `_persist_rule_gate_qc_rows`.
- Do not change `CHART_QC_RULE_GATE_V2` default or semantics.

Required tests:

- `legacy + CHART_QC_RULE_GATE_V2=true` still writes suppressed-only bridge rows.
- `new_shadow + CHART_QC_RULE_GATE_V2=true` does not delete or insert bridge-owned `qc_finding` rows inside `_persist_rule_gate_qc_rows`.
- `new_shadow` shadow projection writes full materialization through `qc_report/projection.py`.

## 11. `compile_report_from_run` Read Contract

`compile_report_from_run(qc_run_id, conn)` must reconstruct the same logical payload from persisted canonical rows.

Reads:

- `qc_run` for `qc_run_id`, `review_run_id`, versions, and run metadata.
- `review_runs` for `case_id` and `review_types_json`.
- `qc_finding` for all rows with that `qc_run_id`.
- `qc_evidence` for evidence anchors.
- `qc_finding_targets` for subject targets.
- `source_file`, `chart_document`, and `document_subtype_audit` for chart asset reconstruction.

Rules:

- Read rows in deterministic order.
- Reconstruct `ReportInputs.chart_assets.source_files` and `chart_assets.chart_documents` from persisted assets referenced by findings/evidence/targets and by the run's review case where practical.
- Reconstruct `subtype_audit_by_chart_document_id` from `document_subtype_audit`.
- Reconstruct `findings_subject`, `evidence_anchors`, and `findings_index` from `qc_*` rows.
- Call `_assemble_report(inputs)` and return its output.
- Do not call `build_report_inputs_from_state`.
- Do not call the subtype classifier or YAML router.

State/run parity requirement:

- For the same run, `compile_report_from_state(state)` before projection and `compile_report_from_run(qc_run_id, conn)`
  after projection must produce equal normalized payloads after ignoring only: timestamps (`created_at`, `updated_at`,
  manifest `projected_at`), sidecar path, Phase C.2 `verifier_row_id`, Phase C.2 `step_results`, and Phase C.2 warnings
  that are not persisted to canonical tables.

## 12. Shadow Diff Artifact

Phase D should write a deterministic sidecar:

```text
storage/qc_compiler_shadow/<review_run_id>.json
```

Minimum shape:

```python
{
    "compiler_version": str,
    "review_run_id": str,
    "qc_run_id": str,
    "projected_finding_ids": list[str],
    "projected_evidence_ids": list[str],
    "projected_target_ids": list[str],
    "summary": dict,
    "coverage": dict,
    "unknown_documents": list[dict],
    "warnings": list[dict],
}
```

Rules:

- `sort_keys=True` for deterministic JSON.
- Sidecar write happens after DB projection succeeds.
- Sidecar failure does not invalidate DB projection. Record a warning such as `compiler_shadow_sidecar_failure`, set
  `sidecar_path=None`, and keep `state["compiler_shadow"]` populated from the projection result.
- `state["compiler_shadow"]` is set only after DB projection succeeds.
- `state["compiler_shadow"]` stores the return value from `project_shadow_report(...)`, not the whole payload unless implementation needs it for tests.

## 13. Non-Goals

Do not:

- Enable `CHART_QC_COMPILER=new_primary`.
- Add or rely on `state["chart_qc_projection_status"]`.
- Add `_persist_findings` bypass or an `is_fallback` parameter.
- Change legacy `findings` or `evidence_links` writes.
- Change `review_runs.aggregated_findings_json`, `missing_facts_raw_json`, `analysis_result_json`, or `platform_context_json` from the new projection path.
- Change reviewer-visible detail/read APIs or frontend behavior.
- Change DB schema or constraints.
- Delete P1-A3 bridge code.
- Feed `CHART_QC_CATALOG_SHADOW_EVAL` output into compiler materialization.
- Run a second compiler pass over catalog-shadow findings.
- Call an LLM from `qc_report/`.

## 14. Tests

### 14.1 New Unit Tests

Add `test_qc_report_inputs_builder.py`:

- `populate_chart_assets` writes `state["chart_assets"]` with persisted IDs, subtype audit map, and context.
- `build_report_inputs` no-ops under `CHART_QC_COMPILER=legacy`.
- `build_report_inputs` fails the shadow lane with `compiler_shadow_failure` when chart assets are missing under `new_shadow`.
- `build_report_inputs` uses live final subtype from `state["chart_assets"]`, not `state["catalog_shadow"]`.
- Active catalog rules produce `ReportInputs.findings_index`, `findings_subject`, `evidence_anchors`, `coverage`, and `unknown_documents`.
- `section_only` active rule without persisted `chart_section_id` fails closed with `unsupported_section_scope_without_persisted_chart_section`.

Add `test_qc_report_compiler.py`:

- `_assemble_report(inputs)` is deterministic across input order.
- `compile_report_from_state` raises `MissingReportInputsError` when `state["report_inputs"]` is absent.
- `compile_report_from_state` returns the same payload as `_assemble_report(state["report_inputs"])`.
- Source-backed rows use `review_run_id::source_finding_id`.
- Synthetic rows use `compute_synth_qc_finding_id`.
- Evidence and target IDs use `::qcev::<idx>` and `::target::<idx>`.
- Suppression provenance columns map exactly.

Add `test_qc_report_projection_shadow.py`:

- Projection cleanup deletes `qc_evidence`, then `qc_finding_targets`, then `qc_finding` for the review run before insert.
- `qc_run` is upserted with one row per `review_run_id`.
- `qc_projection_manifest` upsert uses explicit `kind='shadow'` and `ON CONFLICT (review_run_id, kind)`.
- `projected_finding_ids` and `projected_evidence_ids` are JSON arrays; evidence writes `[]` when empty.
- Projection does not write legacy `findings`, `evidence_links`, `aggregated_findings_json`, `missing_facts_raw_json`, `analysis_result_json`, or `platform_context_json`.
- Sidecar write is deterministic and occurs after DB projection.

Add `test_qc_report_state_run_parity.py`:

- Build a small `ReportInputs` fixture, project it to mocked/fake DB rows, and assert `compile_report_from_run` produces the same normalized `ReportPayload` as `compile_report_from_state`.
- Parity ignores only timestamps and sidecar path.
- `compile_report_from_run` does not call subtype classifier, YAML router, or graph nodes.

Add `test_qc_report_workflow_wiring.py`:

- Workflow source contains `generate_report -> build_report_inputs -> compile_chart_qc_report -> project_compiler_shadow -> finalize`.
- Workflow source does not retain direct `generate_report -> finalize`.
- Default `CHART_QC_COMPILER=legacy` nodes no-op and leave `state["report_inputs"]`, `state["compiled_report"]`, and `state["compiler_shadow"]` absent.
- `new_shadow` node failure appends `compiler_shadow_failure` and does not set `state["errors"]`.
- `finalize_run` still reads legacy `state["report"]`; `state["compiled_report"]` is not referenced by `finalize_run`.

Add `test_qc_report_bridge_skip.py`:

- `CHART_QC_COMPILER=legacy` + `CHART_QC_RULE_GATE_V2=true` preserves existing suppressed bridge writes.
- `CHART_QC_COMPILER=new_shadow` + `CHART_QC_RULE_GATE_V2=true` skips `_persist_rule_gate_qc_rows` deletes/inserts.
- Legacy `_persist_findings` still writes `findings` and `evidence_links` under `new_shadow`.

### 14.2 Regression Tests

Run Phase D focused tests:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_report_inputs_builder \
  tests.unit.test_qc_report_compiler \
  tests.unit.test_qc_report_projection_shadow \
  tests.unit.test_qc_report_state_run_parity \
  tests.unit.test_qc_report_workflow_wiring \
  tests.unit.test_qc_report_bridge_skip \
  -v
```

Run Phase C/C.2 regression:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_subtype_router \
  tests.unit.test_qc_rules_loader \
  tests.unit.test_qc_catalog_shadow_evaluator \
  tests.unit.test_qc_new_catalog_live_hook \
  tests.unit.test_qc_catalog_shadow_workflow_wiring \
  tests.unit.test_qc_catalog_ab_script \
  tests.unit.test_chart_document_subtype_classifier \
  tests.unit.test_chart_asset_populator \
  tests.unit.test_chart_qc_flag_defaults \
  tests.unit.test_chart_qc_p1a3_e2e_acceptance \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_qc_verifier_er34 \
  tests.unit.test_qc_verifier_verdict_mapping \
  tests.unit.test_qc_verifier_fingerprint \
  tests.unit.test_qc_verifier_quote_matcher \
  tests.unit.test_qc_verifier_catalog_verifier \
  tests.unit.test_qc_catalog_shadow_verifier_output \
  tests.unit.test_qc_verifier_import_boundaries \
  -v
```

Run Phase B bridge regression:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_projection_manifest_schema \
  tests.unit.test_qc_finding_schema \
  tests.unit.test_qc_finding_persistence \
  tests.unit.test_chart_assets_schema_documents \
  tests.unit.test_chart_qc_p1a3_e2e_acceptance \
  tests.unit.test_chart_qc_flag_defaults \
  tests.unit.test_qc_verifier_er34 \
  tests.unit.test_qc_verifier_rule_identity \
  tests.unit.test_qc_verifier_subtype_context \
  tests.unit.test_chart_qc_er34_evaluator \
  tests.unit.test_apply_rule_gate_verdict \
  tests.unit.test_sync_surface_suppressed \
  tests.unit.test_chart_qc_micro_regression \
  tests.unit.test_chart_qc_rule_gate_ab_parity \
  tests.unit.test_chart_document_subtype_classifier \
  tests.unit.test_chart_asset_populator \
  tests.unit.test_aggregate_suppressed_filter \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_chart_qc_rule_gate_observability \
  -v
```

If a broader suite is run, unrelated pre-existing failures must be reported separately and must not be hidden.

## 15. Acceptance

Phase D is accepted when:

- `CHART_QC_COMPILER=legacy` leaves live output and bridge behavior unchanged.
- `CHART_QC_COMPILER=new_shadow` produces `state["report_inputs"]`, `state["compiled_report"]`, `state["compiler_shadow"]`, DB `qc_*` shadow rows, and `qc_projection_manifest(kind='shadow')`.
- `new_shadow` does not write legacy `findings`, `evidence_links`, `aggregated_findings_json`, `missing_facts_raw_json`, `analysis_result_json`, or `platform_context_json` from the new projection path.
- `_persist_findings` still writes legacy visible output under `new_shadow`.
- `_persist_rule_gate_qc_rows` is skipped under `new_shadow` and preserved under `legacy`.
- `qc_run` remains one row per `review_run_id`.
- Re-running shadow projection for the same review run does not duplicate `qc_finding`, `qc_evidence`, or `qc_finding_targets`.
- `qc_projection_manifest(kind='shadow')` records non-null `projected_finding_ids` and `projected_evidence_ids`.
- `compile_report_from_state` and `compile_report_from_run` produce equivalent normalized `ReportPayload`.
- `compile_report_from_state` raises when `state["report_inputs"]` is missing; graph nodes convert shadow failures into warnings.
- `finalize_run` persists legacy `state["report"]`; `state["compiled_report"]` remains shadow-only.
- No `chart_qc_projection_status` field or bypass semantics are added.
- No DB schema changes are introduced.

## 16. Rollback

Runtime rollback:

- Set `CHART_QC_COMPILER=legacy`.
- This disables Phase D graph nodes and restores P1-A3 bridge ownership for suppressed-only `qc_finding` rows.
- Legacy report/finding persistence remains available because Phase D never bypasses `_persist_findings`.

Data cleanup:

- Shadow rows can be cleaned by `review_run_id` using the manifest:
  - Read `qc_projection_manifest WHERE review_run_id = %s AND kind = 'shadow'`.
  - Delete `qc_evidence` / `qc_finding_targets` for the listed `projected_finding_ids`.
  - Delete `qc_finding` for those IDs or for `review_run_id`.
  - Delete `qc_projection_manifest WHERE review_run_id = %s AND kind = 'shadow'`.
- Do not delete legacy `findings` or `evidence_links` as part of Phase D rollback.
- Do not delete `qc_run` rows as part of Phase D rollback. Their `schema_version` may remain
  `chart_qc_v2_phase_d_shadow`; this is intentional diagnostic state for "last compiler stage that wrote shadow rows",
  not stale canonical finding data.

Code rollback:

- Revert the Phase D PR.
- Phase C and C.2 remain valid because Phase D only imports their artifacts and does not change them.

## 17. Review Focus

Reviewers should check:

- `ReportInputs` shape matches joint contract §3.2 and does not duplicate top-level `source_files`.
- `build_report_inputs` consumes `state["chart_assets"]` and never rebuilds chart assets or calls subtype classification.
- Compiler materialization uses live final subtype selected by `CHART_QC_NEW_CATALOG`; it does not consume catalog-shadow sidecar findings.
- `qc_finding_id` synthesis matches the joint contract for both source-backed and synthetic rows.
- `qc_projection_manifest` always includes explicit `kind='shadow'` and both projected ID arrays.
- Projection cleanup is deterministic and idempotent.
- `new_shadow` skips P1-A3 bridge rows but does not bypass legacy visible persistence.
- `analysis_result_json` and `platform_context_json` remain finalized from legacy `state["report"]`.
- `compile_report_from_run` does not use legacy `findings`/`evidence_links` as canonical compiler input.
- Shadow failures are warning-only and do not alter doctor-visible output.

## 18. Decisions Ledger

| ID | Decision | Why | Consequence / dispatch lock | Sign-off |
|---|---|---|---|---|
| D-1 | Phase D uses `CHART_QC_COMPILER=new_shadow` as the only active implementation mode. | Preserves default legacy behavior while enabling Phase E shadow review. | `legacy` nodes no-op; `new_primary` remains out of scope. | Pending review |
| D-2 | `build_report_inputs` consumes `state["chart_assets"]` and active catalog rows; it does not consume `state["catalog_shadow"]`. | Phase E flag composition says compiler follows the live path selected by `CHART_QC_NEW_CATALOG`, while catalog shadow is independent. | Phase D builds compiler applicability rows from live `final_subtype`. | Pending review |
| D-3 | Phase D writes full shadow materialization to `qc_finding`, `qc_evidence`, `qc_finding_targets`, `qc_run`, and `qc_projection_manifest(kind='shadow')`. | Joint D-CD-4 chooses DB shadow rows over a sidecar-only materialization. | Projection must cleanup/reinsert idempotently and skip the P1-A3 bridge under `new_shadow`. | Pending review |
| D-4 | `compile_report_from_state` reads only `state["report_inputs"]`; `compile_report_from_run` reads only canonical `qc_*` rows plus assets/review metadata. | Prevents dual input-build logic and proves state/run parity. | Missing report inputs raise; graph nodes convert shadow failures into warnings. | Pending review |
| D-5 | Phase D sidecar is `storage/qc_compiler_shadow/<review_run_id>.json`; `derived_views_json` is not modified in v1. | Avoids `finalize_run` merge risk and keeps visible output zero-diff. | Phase E diff reads DB shadow rows plus deterministic sidecar. | Pending review |
| D-6 | `chart_qc_projection_status` remains Phase F-owned. | Phase D does not bypass `_persist_findings` or make projection primary. | No bypass tests or GraphState field for projection status in Phase D. | Pending review |
| D-7 | `section_only` active rules without persisted `chart_section_id` fail the shadow lane instead of writing invalid FK values. | Current chart asset populator persists documents/subtype audit, not chart sections. | Section-level production materialization needs a later persisted-section task or explicit Phase D extension. | Pending review |
