# Chart QC V2 Phase C Catalog + Verifier Shadow Tasklist v3.2

Date: 2026-04-24
Branch: `refactor/chart-qc-v2-phase-c`
Planning source: `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` v3.1

## 0. Scope

This is the dispatch-level tasklist for Phase C.

Phase C introduces the YAML-backed catalog/subtype path and catalog shadow evaluator while preserving live output when `CHART_QC_NEW_CATALOG=false`.

Phase C owns:

- YAML-backed subtype vocabulary and router behind a flag-gated adapter.
- `qc_rules/catalog/` assets and `qc_rules/loader.py`.
- `qc_rules/shadow_evaluator.py` plus a shadow-only graph node.
- Catalog shadow output sidecar or `derived_views_json.chart_qc_review.catalog_shadow`.
- A/B diff script for live findings vs catalog shadow findings.
- Catalog schema fields needed by Phase C.2 verifier and Phase D compiler, especially `qc_type`, applicability fields, and `na_is_suppressed`.

Phase C does not implement the full formal §5.1 8-step verifier rewrite. That is Phase C.2.

Phase C does not build `qc_report/compiler.py`, `qc_report/projection.py`, `ReportInputs`, or any Phase D shadow projection writer.

## 1. Upstream Constraints

Canonical planning anchors:

- `tasks/chart-qc-v2-post-p1-a3-execution-roadmap-2026-04-24.md` §3 Phase C: add `qc_rules/catalog/`, `qc_rules/loader.py`, `qc_rules/shadow_evaluator.py`, shadow-only graph node, and A/B diff tool.
- `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` §2 D7: gated adapter mode for subtype routing.
- `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` §2 D8: full verifier rewrite is Phase C.2, but Phase C must publish the catalog/verifier interface.
- `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` §3.1 and §3.2b: subtype/applicability and verdict mapping contracts.

Current code anchors:

- `backend/app/services/chart_document_subtype_classifier.py` contains legacy `_RULES`, first-match-wins behavior, and `classify_chart_document_subtype(document)`.
- `backend/app/services/chart_asset_populator.py::build_chart_asset_payloads(state)` calls `classify_chart_document_subtype`.
- `backend/app/graph/nodes/load_skill_version.py` produces `skill_dsl_bundle` and `skill_meta_bundle`; Phase C active catalog augmentation must hook after the existing bundle load.
- `backend/app/graph/nodes/populate_chart_assets.py` runs before reasoning and populates `state["qc_verifier_context"]`.
- `backend/app/core/config.py` already exposes `chart_qc_new_catalog` and `chart_qc_catalog_shadow_eval`.
- No `backend/app/chart_parser/` or `backend/app/qc_rules/` package currently exists.

Inherited hard rules:

- `CHART_QC_NEW_CATALOG=false` must leave live output unchanged, including legacy first-match-wins classifier behavior.
- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` must produce shadow data only.
- Phase C catalog shadow does not write `qc_finding`, `qc_evidence`, `qc_finding_targets`, `findings`, or `evidence_links`.
- Do not change default values for Chart QC flags.
- Do not modify `_call_llm_raw_messages`.
- Do not add any `from app.graph.nodes.*` import inside `qc_verifier/`.
- Do not edit the inherited architecture documents.

## 2. Implementation Targets

Primary files to add:

- `backend/app/chart_parser/__init__.py`
- `backend/app/chart_parser/subtype_router.py`
- `backend/app/chart_parser/vocab/subtypes.yaml`
- `backend/app/qc_rules/__init__.py`
- `backend/app/qc_rules/loader.py`
- `backend/app/qc_rules/shadow_evaluator.py`
- `backend/app/graph/nodes/evaluate_catalog_shadow.py`
- `backend/scripts/qc_catalog_ab.py`
- `backend/tests/unit/test_chart_subtype_router.py`
- `backend/tests/unit/test_qc_rules_loader.py`
- `backend/tests/unit/test_qc_catalog_shadow_evaluator.py`
- `backend/tests/unit/test_qc_new_catalog_live_hook.py`
- `backend/tests/unit/test_qc_catalog_shadow_workflow_wiring.py`
- `backend/tests/unit/test_qc_catalog_ab_script.py`

Primary files to modify:

- `backend/app/services/chart_document_subtype_classifier.py`
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/graph/workflow.py`
- `backend/app/graph/state.py`
- `backend/app/qc_verifier/er34_evaluator.py` to add a pure ER-34 helper for the shadow path; existing live behavior must remain unchanged.

Files intentionally not modified:

- `backend/app/services/chart_asset_populator.py`: it calls the stable `classify_chart_document_subtype(document)` compatibility API, so Phase C verifies compatibility through tests instead of changing this file.

Optional if the implementation stores shadow output in `derived_views_json`:

- `backend/app/graph/nodes/finalize_run.py`

Prefer JSONL sidecar for the first Phase C implementation unless the existing finalize merge path can be kept obviously zero-risk.

## 3. Interface and Schema Contracts

### 3.1 Subtype Router Contract

Public compatibility API remains:

```python
classify_chart_document_subtype(document: dict[str, Any]) -> dict[str, Any]
```

Flag behavior:

- `CHART_QC_NEW_CATALOG=false`: use legacy `_RULES` path exactly.
- `CHART_QC_NEW_CATALOG=true`: delegate to YAML router.
- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`: may run YAML router for shadow/audit, but must not change live `final_subtype` while `CHART_QC_NEW_CATALOG=false`.

Output fields remain compatible with `document_subtype_audit`:

- `rule_based_subtype`
- `llm_subtype`
- `final_subtype`
- `decision_source`
- `audit_payload`

YAML-router audit payload must be a superset of the legacy payload shape because both paths write to
`document_subtype_audit.audit_payload` and Phase D readers consume historical rows. The YAML path must keep these
legacy-compatible keys:

- `classifier_version`: stable alias such as `yaml:<router_version>`
- `title_field`
- `matched_fields`
- `matched_rule`: the primary matched YAML rule/pattern identifier when there is one, or a conflict marker when the
  router returns `unknown_report` due to distinct subtype conflict
- `unknown_reason`

Conflict marker format is deterministic:

```text
conflict:<subtype_code_1>,<subtype_code_2>[,<subtype_code_n>]
```

Subtype codes in the marker are sorted lexicographically.

The YAML path must also include:

- `router_version`
- `catalog_hash`
- `matched_patterns`
- `matched_subtypes`
- `conflict_reason` when applicable
- `unknown_reason` when applicable

Phase D readers may branch on `router_version`, but they can rely on the legacy keys existing under both legacy and YAML
paths.

Phase C v1 live subtype range:

- `pathology_report`
- `ecg_report`
- `imaging_report`
- `lab_report`
- `unknown_report`

`microbiology_report` may be included only with `is_active=false` unless reviewer sign-off and fixtures are included in this same PR.

LLM subtype assist remains stubbed:

- Do not call an LLM for subtype routing in Phase C.
- If a stub function is introduced, it returns no decision and routes to normal unknown fallback.

### 3.2 `subtypes.yaml` Contract

Minimum YAML shape:

```yaml
version: chart_subtypes_v1
subtypes:
  - code: pathology_report
    title_patterns:
      - "病理"
      - "patholog"
    field_patterns:
      - "病理诊断"
      - "镜下所见"
    specificity_rank: 90
    is_active: true
    clinical_reviewer: "legacy_p1_a3"
    notes: "Migrated from P1-A3 classifier."
```

Rules:

- `version` is required.
- Every subtype entry requires `code`, `specificity_rank`, `is_active`, and `clinical_reviewer`.
- Active entries must have at least one title or field pattern.
- `title_patterns` and `field_patterns` are Python `re` search patterns compiled with `re.IGNORECASE`, matching legacy
  classifier semantics. They are not equality checks.
- Legacy-style regex lookarounds are allowed, for example `(?<![A-Za-z])ct(?![A-Za-z])`.
- Phase C v1 does not add literal-match fields. If literal semantics are needed later, add separate fields such as
  `title_literals` or `field_literals`.
- Inactive entries may be used only in shadow/audit output.
- Distinct subtype conflicts in YAML path resolve to `unknown_report`.
- `specificity_rank` resolves only same-subtype pattern conflicts.
- `subtype_hint` remains ignored by both legacy and YAML paths.

### 3.3 Rule Catalog Contract

Catalog path:

```text
backend/app/qc_rules/catalog/
```

Phase C should add a minimal seed catalog, not the full hospital ruleset. The seed must be enough to exercise loader, shadow evaluator, and ER-34/applicability wiring.

Recommended files:

- `formal_examination.yaml`
- `content_seed.yaml`
- `cross_seed.yaml`

The `content_seed.yaml` and `cross_seed.yaml` files exist to exercise loader schema validation for future rule types;
Phase C v1 does not run live content or cross-document evaluation from these seeds.

Minimum rule shape:

```yaml
version: chart_qc_rules_v1
rules:
  - rule_code: ER-34
    qc_type: form_qc
    rule_name: 病理诊断报告单完整性
    rule_summary: 病理号、标本、镜下所见、病理诊断、病理医师签名五要素齐备
    severity: major
    applicability:
      scope: listed_subtypes
      subtypes: [pathology_report]
      unknown_behavior: na
    na_is_suppressed: true
    na_suppressed_reason: er34_subtype_not_applicable
    is_active: false
    clinical_reviewer: "pending"
```

Required fields:

- `rule_code`
- `qc_type`: one of `form_qc`, `content_qc`, `cross_document_qc`
- `rule_name`
- `rule_summary`
- `severity`
- `applicability.scope`
- `is_active`
- `clinical_reviewer`

Optional but schema-validated fields:

- `applicability.subtypes`
- `applicability.unknown_behavior`
- `na_is_suppressed`
- `na_suppressed_reason`
- `negative_signals`
- `confidence_threshold`
- `bundle_type`
- `required_documents`
- `shadow_only_reason`

Validation locks:

- `na_is_suppressed: true` requires non-empty `na_suppressed_reason`.
- `qc_type` must use the DB values exactly: `form_qc`, `content_qc`, `cross_document_qc`.
- `listed_subtypes` requires a non-empty `subtypes` list.
- Active rules require `clinical_reviewer != "pending"`.
- Duplicate `rule_code` across active files is an error.
- Duplicate `rule_code` across inactive files is allowed only if file-level namespace is included in the loader output; otherwise fail closed.

### 3.4 Loader Contract

Add:

```python
load_active_catalog(*, include_inactive: bool = False) -> CatalogBundle
augment_skill_bundle(review_type_dsl: dict, catalog: CatalogBundle) -> dict
```

Requirements:

- `CatalogBundle` must be a typed loader-owned structure, either a `TypedDict`, dataclass, or Pydantic model, with a
  stable shape documented in `loader.py`.
- Minimum `CatalogBundle` shape: `version: str`, `catalog_hash: str`, `active_rules: list[RuleEntry]`,
  `inactive_rules: list[RuleEntry]`.
- `load_active_catalog(include_inactive=False)` returns active rules only.
- `load_active_catalog(include_inactive=True)` returns active + inactive rules and marks inactive rows.
- `augment_skill_bundle(...)` is scoped to one review-type DSL bundle. It must be a pure function and must not mutate the
  input bundle in place.
- `CHART_QC_NEW_CATALOG=false` means `augment_skill_bundle` is not called by the live path.
- `CHART_QC_NEW_CATALOG=true` means `load_skill_version.py` calls `augment_skill_bundle` once per chart QC review-type
  DSL bundle after the existing skill bundle has been loaded.
- Chart QC review types are identified by
  `skill_meta_bundle[review_type]["capability_type"] == "chart_qc"`.
- Non-chart-QC review types in the same run must be untouched.
- The caller owns the `review_type` loop and capability filter; `augment_skill_bundle` receives only the selected
  `review_type_dsl` dict.
- `augment_skill_bundle` must preserve existing review-type bundle keys and merge active catalog rules only into
  `review_type_dsl["catalog_rules"]`, a new top-level key inside the returned review-type bundle.
- `augment_skill_bundle` must not modify the existing `review_type_dsl["rules"]` list.
- Live downstream consumers of `catalog_rules` are Phase C.2/Phase D work. Phase C v1 leaves `catalog_rules` inert, and
  this key placement is stable across phases.
- If the seed catalog has no active signed-off rules, `CHART_QC_NEW_CATALOG=true` is allowed to produce no live rule delta while still exercising the YAML router and loader tests.
- Conflict or invalid YAML must fail validation in loader tests, not at runtime.
- Catalog files are discovered relative to `loader.py`, not the process working directory:

```python
_CATALOG_DIR = Path(__file__).parent / "catalog"
sorted_catalog_paths = sorted(_CATALOG_DIR.glob("*.yaml"), key=lambda p: p.name)
```

Do not use recursive globbing, a cwd-relative repo path, or a runtime DB registry in Phase C.
- `catalog_hash` is deterministic:

```python
catalog_hash = sha256(
    b"".join(
        path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0"
        for path in sorted_catalog_paths
    )
).hexdigest()[:16]
```

`catalog_hash` is paired with YAML `version`; it is not a replacement for the human-readable catalog version.

### 3.5 Shadow Evaluator Contract

Add:

```python
evaluate_shadow_catalog(state: GraphState, catalog: CatalogBundle) -> dict[str, Any]
```

Minimum output:

```python
{
    "catalog_version": str,
    "catalog_hash": str,
    "review_run_id": str,
    "shadow_findings": list[dict],
    "shadow_summary": {
        "total_rules": int,
        "active_rules": int,
        "inactive_rules": int,
        "candidate_count": int,
        "suppressed_count": int,
        "blocked_count": int,
        "unknown_subtype_count": int,
    },
    "warnings": list[dict],
}
```

`review_run_id` is sourced from `state["run_id"]`; Phase C must not introduce or infer a `qc_run_id`.

Each `shadow_findings` item has this minimum shape:

```python
{
    "rule_code": str,
    "qc_type": "form_qc" | "content_qc" | "cross_document_qc",
    "subject_type": str,
    "subject_ref": str | None,
    "chart_document_id": str | None,
    "source_file_id": str | None,
    "shadow_subtype": str | None,
    "shadow_verdict": "applicable" | "na" | "suppressed" | "hard_gate_fail" | "blocked",
    "suppressed_reason": str | None,
    "notes": str | None,
}
```

Phase C may add extra fields, but the fields above are required and stable for Phase E diff tooling.

Phase C `shadow_verdict` is an applicability-axis enum. It is deliberately not equivalent to Phase D
`qc_finding.status` or `qc_finding.verifier_status`. `qc_catalog_ab.py` compares rule-subject membership for Jaccard and
reports the `shadow_verdict` distribution; it must not treat applicability verdicts as status verdicts. Phase E owns any
future axis-translation semantics.

Input source:

- `evaluate_shadow_catalog` reads `state["document_sections_bundle"]` for chart document section/file metadata and
  `state["qc_verifier_context"]` for persisted `chart_document`/`source_file` identifiers and existing live subtype
  context when available.
- It must not re-read `state["parsed_pages"]`, build `state["chart_assets"]`, or rerun `populate_chart_assets`.
- When `CHART_QC_NEW_CATALOG=false` and `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`, the evaluator calls the YAML subtype
  router directly to compute shadow subtype/audit/conflict data. It must not call the live
  `classify_chart_document_subtype` path if that path would follow the legacy flag-off branch.
- ER-34 shadow applicability uses the YAML `shadow_subtype`, not the live `final_subtype`.
- ER-34 shadow evaluation must not mutate `state["qc_verifier_context"]`.
- Shadow ER-34 must reuse a pure helper in `backend/app/qc_verifier/er34_evaluator.py`, for example
  `evaluate_er34_with_subtype(finding: dict, subtype: str, *, enabled: bool = True, context: dict | None = None) -> RuleGateVerdict`.
- Duplicating ER-34 hard-gate logic inside `shadow_evaluator.py` is forbidden, and
  `evaluate_chart_qc_rule_gate_v2(...)` behavior must remain byte-compatible.

Failure isolation:

- `backend/app/graph/nodes/evaluate_catalog_shadow.py` must wrap loader, evaluator, and shadow persistence work in
  `try/except Exception`.
- Catastrophic shadow failure must not propagate to `workflow._wrap`, must not set `state["errors"]`, and must not alter
  live routing fields such as `flags`, `status`, `final_outcome`, `findings`, `aggregated_findings`, or `report`.
- On failure, return the incoming state with only one permitted mutation: append a warning entry to `state["warnings"]`.
  Do not set `state["catalog_shadow"]` on catastrophic failure.
- Shadow failure warning shape:

```python
{
    "kind": "catalog_shadow_failure",
    "message": str,
    "exception_type": str,
    "traceback": str,
}
```

Phase C shadow evaluator may be conservative and shallow:

- It may evaluate only catalog applicability and ER-34 subtype hard gate.
- It must not call LLM.
- It must not run the full Phase C.2 verifier.
- It must not write `qc_finding`.
- It must not alter `state["findings"]`, `state["aggregated_findings"]`, or `state["report"]`.
- For Phase C v1, `shadow_summary.candidate_count == len(shadow_findings)`. If a future evaluator needs skipped
  candidates, add a separate explicit field instead of overloading `candidate_count`.
- `shadow_summary.blocked_count` is required even if Phase C v1 always reports `0`.

Allowed persistence:

- Preferred: `storage/qc_catalog_shadow/<review_run_id>.json`.
- Alternative: `state["derived_views"]["chart_qc_review"]["catalog_shadow"]` if finalize merge behavior is explicitly tested.

Allowed `GraphState` addition:

```python
catalog_shadow: dict[str, Any]
```

No Phase C code may add `report_inputs`, `compiled_report`, or `chart_assets`.

### 3.6 A/B Diff Script Contract

Add:

```bash
python backend/scripts/qc_catalog_ab.py --review-run-id <review_run_id> [--output <path>]
python backend/scripts/qc_catalog_ab.py --since <YYYY-MM-DD> [--until <YYYY-MM-DD>] [--output-dir <path>]
```

Input sources:

- The script is read-only.
- Shadow input is loaded from `storage/qc_catalog_shadow/<review_run_id>.json` first.
- If the sidecar is absent and database access is available, fallback to
  `review_runs.derived_views_json["chart_qc_review"]["catalog_shadow"]`.
- Live input is loaded from existing persisted live output for the same `review_run_id`: prefer
  `review_runs.aggregated_findings_json`, fallback to the legacy `findings` table, then fallback to
  `review_runs.analysis_result_json["findings"]`.
- The chosen live source is recorded as `live_source_tier`, with values `aggregated_findings_json`, `findings_table`,
  `analysis_result_json`, or `missing`.
- Batch mode selects `review_runs.created_at >= --since` and `< --until` when `--until` is provided.

Output:

- Write one JSON report per reviewed run. With `--output`, write the single-run report to that path. With `--output-dir`,
  write `<review_run_id>.json` files there. If no output path is supplied, write under
  `storage/qc_catalog_shadow/ab_diff/`.
- Print a concise stdout summary with review run count, row-count drift, Jaccard, suppressed count, unknown subtype count,
  and blocked count.
- Phase C reports metrics only; it does not enforce Phase E pass/fail thresholds.

Minimum JSON report shape:

```python
{
    "review_run_id": str,
    "catalog_version": str | None,
    "catalog_hash": str | None,
    "live_count": int,
    "shadow_count": int,
    "row_count_delta": int,
    "jaccard_rule_subject": float,
    "shadow_verdict_distribution": dict[str, int],
    "field_drift": list[dict],
    "suppressed_count": int,
    "unknown_subtype_count": int,
    "blocked_count": int,
    "live_source_tier": str,
    "missing_shadow": bool,
    "warnings": list[dict],
}
```

`jaccard_rule_subject` compares sets keyed by `(rule_code, qc_type, subject_type, subject_ref or chart_document_id or
source_file_id)`. Missing or unmappable live keys are reported in `field_drift`; they must not crash the script.
`shadow_verdict_distribution` is counted directly from Phase C applicability-axis `shadow_verdict` values; it is not a
translation to Phase D status/verifier status.

## 4. Graph Wiring

Add the graph node exactly between `postprocess_findings` and `aggregate_findings`, with no mutation of live findings.

Required edge:

```text
postprocess_findings
-> evaluate_catalog_shadow
-> aggregate_findings
```

Behavior:

- If `CHART_QC_CATALOG_SHADOW_EVAL=off`, the node is a no-op and must return state unchanged, including no
  `state["catalog_shadow"]` initialization.
- If `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`, the node runs the shadow evaluator, sets `state["catalog_shadow"]` to the
  shadow output, and writes only shadow sidecar/derived output.
- The live `findings` list entering `aggregate_findings` must be byte-wise equal to the list exiting `postprocess_findings` when shadow is enabled.

## 5. Non-Goals

Do not:

- Implement formal §5.1 8-step verifier rewrite.
- Add `backend/app/qc_report/`.
- Add `ReportInputs`, `compiled_report`, or `chart_assets` state fields.
- Write `qc_finding`, `qc_evidence`, `qc_finding_targets`, or `qc_projection_manifest`.
- Modify `qc_run` or any DB schema.
- Change default Chart QC flags.
- Make YAML router the live path when `CHART_QC_NEW_CATALOG=false`.
- Delete `_RULES` in Phase C; it remains the flag-off compatibility path.
- Call LLM for subtype routing or catalog shadow evaluation.
- Modify visible legacy outputs under shadow flags.
- Change existing live behavior in `backend/app/qc_verifier/rule_gate.py`,
  `backend/app/qc_verifier/er34_evaluator.py`, or `backend/app/graph/nodes/finding_postprocess.py`. Adding the pure
  ER-34 helper required by §3.5 is allowed only if the existing live function outputs remain byte-compatible.

## 6. Tests

Required new tests:

- `tests.unit.test_chart_subtype_router`
  - legacy flag-off path preserves first-match-wins behavior;
  - YAML flag-on path returns conflict `unknown_report`;
  - YAML audit payload preserves legacy-compatible keys: `classifier_version`, `title_field`, `matched_fields`,
    `matched_rule`, and `unknown_reason`;
  - YAML `title_patterns` and `field_patterns` are regex `re.IGNORECASE` search patterns, including lookaround support;
  - four active v1 subtypes classify P1-A3 micro fixtures correctly;
  - `microbiology_report` is ignored for live routing when inactive;
  - `subtype_hint` is ignored.

- `tests.unit.test_qc_rules_loader`
  - valid seed catalog loads;
  - catalog files are discovered by package-anchored sorted non-recursive `*.yaml` glob;
  - `catalog_hash` is deterministic and changes when file bytes change;
  - active-only vs include-inactive behavior;
  - `na_is_suppressed=true` without reason fails;
  - invalid `qc_type` fails;
  - duplicate active `rule_code` fails;
  - active rule with `clinical_reviewer: pending` fails.
  - `augment_skill_bundle` is pure and does not mutate its input.
  - `augment_skill_bundle` writes active catalog rules only to `catalog_rules` and leaves existing `rules` unchanged.

- `tests.unit.test_qc_catalog_shadow_evaluator`
  - evaluator returns deterministic shadow payload;
  - every `shadow_findings` item includes the required minimum fields;
  - no mutation of `state["findings"]`;
  - `candidate_count == len(shadow_findings)`;
  - `blocked_count` is present, even when zero;
  - in flag-off shadow mode, evaluator independently computes YAML shadow subtype and ER-34 uses that subtype;
  - ER-34 shadow path reuses `evaluate_er34_with_subtype` and does not mutate `state["qc_verifier_context"]`;
  - ER-34 non-pathology produces shadow suppressed/NA signal only in shadow output;
  - no LLM calls.

- `tests.unit.test_qc_new_catalog_live_hook`
  - `CHART_QC_NEW_CATALOG=false` does not call `augment_skill_bundle`;
  - `CHART_QC_NEW_CATALOG=true` calls `augment_skill_bundle` only when
    `skill_meta_bundle[review_type]["capability_type"] == "chart_qc"`;
  - non-chart-QC review types are unchanged.

- `tests.unit.test_qc_catalog_shadow_workflow_wiring`
  - workflow source includes `evaluate_catalog_shadow` exactly between `postprocess_findings` and `aggregate_findings`;
  - `off` mode returns state unchanged and does not set `state["catalog_shadow"]`;
  - `shadow_run` mode sets `state["catalog_shadow"]` and writes sidecar/derived shadow output only.
  - catastrophic shadow failure appends one warning, does not set `state["errors"]`, and does not propagate through
    `workflow._wrap`.

- `tests.unit.test_qc_catalog_ab_script`
  - single-run mode reads JSONL sidecar shadow output and live persisted findings;
  - derived-views fallback works when sidecar is absent;
  - output JSON includes row-count drift, `jaccard_rule_subject`, `field_drift`, `suppressed_count`,
    `unknown_subtype_count`, `blocked_count`, `shadow_verdict_distribution`, and `live_source_tier`;
  - `shadow_verdict_distribution` is reported without translating Phase C applicability-axis verdicts to Phase D status;
  - missing or unmappable live keys are reported in `field_drift` instead of crashing;
  - script is read-only and does not write live DB tables.

Required regression tests:

- Existing `tests.unit.test_chart_document_subtype_classifier`
- Existing `tests.unit.test_chart_asset_populator`
- Existing `tests.unit.test_chart_qc_flag_defaults`
- Existing `tests.unit.test_chart_qc_p1a3_e2e_acceptance`
- Existing `tests.unit.test_chart_qc_rule_gate_runtime_hook`
- Existing `tests.unit.test_qc_verifier_er34`

## 7. Acceptance

Phase C is acceptable when:

- With `CHART_QC_NEW_CATALOG=false`, all existing classifier and Chart QC runtime tests are zero-diff.
- With `CHART_QC_NEW_CATALOG=true`, YAML router tests prove conflict-to-`unknown_report` and active/inactive behavior.
- With `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`, shadow output is produced but `state["findings"]`, `state["aggregated_findings"]`, `state["report"]`, legacy `findings`, and legacy `evidence_links` remain unchanged.
- Loader validates `na_is_suppressed` and Phase D-facing catalog fields.
- Catalog shadow does not write canonical QC tables.
- If derived-view storage is used, existing `derived_views_json` subfields must be preserved byte-for-byte outside
  `chart_qc_review.catalog_shadow`. If JSONL sidecar storage is used, `derived_views_json` must remain unchanged.
- Catastrophic shadow evaluator failure cannot block or alter the live workflow and must not set `state["errors"]`.
- `qc_catalog_ab.py` produces the contracted JSON report and stdout summary from persisted live output plus shadow output.
- No full 8-step verifier code is introduced in Phase C.

Manual commands:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-cd-joint/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_subtype_router \
  tests.unit.test_qc_rules_loader \
  tests.unit.test_qc_catalog_shadow_evaluator \
  tests.unit.test_qc_new_catalog_live_hook \
  tests.unit.test_qc_catalog_shadow_workflow_wiring \
  tests.unit.test_qc_catalog_ab_script -v
```

Regression command:

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-phase-cd-joint/backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_chart_document_subtype_classifier \
  tests.unit.test_chart_asset_populator \
  tests.unit.test_chart_qc_flag_defaults \
  tests.unit.test_chart_qc_p1a3_e2e_acceptance \
  tests.unit.test_chart_qc_rule_gate_runtime_hook \
  tests.unit.test_qc_verifier_er34 -v
```

## 8. Rollback

Rollback is limited to:

- Remove `backend/app/chart_parser/`.
- Remove `backend/app/qc_rules/`.
- Remove `backend/app/graph/nodes/evaluate_catalog_shadow.py`.
- Restore `chart_document_subtype_classifier.py` to legacy-only implementation.
- Remove workflow wiring for `evaluate_catalog_shadow`.
- Remove new tests and `backend/scripts/qc_catalog_ab.py`.
- Delete any JSONL sidecar files under `storage/qc_catalog_shadow/` if created locally.

No database repair is required because Phase C must not write DB schema or canonical QC tables.

## 9. Review Focus

Reviewers should check:

- `CHART_QC_NEW_CATALOG=false` really preserves legacy `_RULES` first-match-wins behavior.
- `CHART_QC_NEW_CATALOG=true` has an explicit live hook in `load_skill_version.py`, not just unused loader code.
- YAML conflict-to-unknown is gated to flag-on and/or shadow output.
- `subtype_hint` remains ignored.
- `na_is_suppressed` validation lives in `qc_rules/loader.py`.
- Catalog shadow output is isolated and cannot mutate live findings or visible reports.
- Catalog shadow failure is isolated and cannot turn a live run into an errored or blocked run.
- `qc_type` strings match DB values exactly.
- `shadow_findings` shape and `qc_catalog_ab.py` output shape match §3.5 and §3.6 exactly.
- `augment_skill_bundle` writes catalog rules to `catalog_rules` only and cannot feed Phase C live `rules` execution.
- No `qc_finding` writes slipped into Phase C.
- No Phase D `ReportInputs` or compiler code slipped into Phase C.
- Phase C.2 verifier rewrite is clearly deferred.

## 10. Decisions Ledger

| ID | Decision | Why | Implementation lock |
|---|---|---|---|
| D-C-1 | Use gated subtype adapter. | Preserves live zero-diff while introducing YAML path. | `CHART_QC_NEW_CATALOG=false` uses legacy `_RULES`; `true` uses YAML router. |
| D-C-2 | Phase C v1 active subtype range is P1-A3's four subtypes. | Avoids expanding clinical vocabulary without fixtures/sign-off. | `microbiology_report` may exist only inactive/shadow unless signed off. |
| D-C-3 | `qc_rules/loader.py` owns catalog schema validation, including `na_is_suppressed`. | Prevents Phase C/C.2 ownership gap. | Invalid YAML fails in loader tests before runtime. |
| D-C-4 | Catalog shadow writes only sidecar/derived shadow output. | Keeps Phase C safe and doctor-invisible. | No `qc_finding`, legacy `findings`, or `evidence_links` writes. Optional `state["catalog_shadow"]` only. |
| D-C-5 | Full 8-step verifier is Phase C.2. | Keeps Phase C reviewable. | Phase C publishes catalog/verifier-facing fields but not `verdict_mapping.py`. |
| D-C-6 | Active catalog live hook belongs in `load_skill_version.py`. | The current live rule path is `skill_dsl_bundle`; loader-only code would be inert. | Flag false skips augmentation; flag true augments only chart QC bundles by adding inert `catalog_rules`, never by modifying `rules`. |
| D-C-7 | Shadow failures are soft failures. | Shadow mode must never drag live routing into errors or blocked snapshots. | Graph node catches all exceptions, appends one warning, and leaves live fields unchanged. |
| D-C-8 | A/B diff script has a stable JSON contract. | Phase E needs reusable drift metrics without retrofitting Phase C outputs. | `qc_catalog_ab.py` is read-only and emits §3.6 JSON plus stdout summary. |
