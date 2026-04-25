# Chart QC v2 Phase C.2 Verifier Rewrite Tasklist

> Date: 2026-04-25
> Branch: `refactor/chart-qc-v2-phase-c2`
> Status: Draft v2.1 for dispatch
> Upstream: Phase C merged in PR #161 (`b084c3d8` on `origin/main`)

## 0. Scope

Phase C.2 implements the formal/content/cross verifier contract required before Phase D can implement compiler shadow materialization.

The phase owns:

- A pure, importable 8-step verifier under `backend/app/qc_verifier/`.
- The canonical verdict mapping artifact at `backend/app/qc_verifier/verdict_mapping.py`.
- Deterministic bundle/finding fingerprint helpers used by Phase D for synthetic `qc_finding_id` generation.
- Shadow-only verifier output attached to the existing Phase C catalog shadow payload.
- Tests proving the new verifier is graph-independent, deterministic, and compatible with Phase D column contracts.

The phase does not make the verifier live, does not write `qc_finding`, and does not change doctor-visible output.

Phase D imports `backend/app/qc_verifier/catalog_verifier.py` and runs the same 8-step pipeline when building Phase D
shadow `ReportInputs`/projection data. Phase C.2 `catalog_shadow.verifier_findings` is diagnostic output for Phase E
A/B review; it is not the only way Phase D receives verifier rows.

## 1. Upstream Contracts

This tasklist depends on:

- `tasks/chart-qc-v2-phase-cd-joint-contract-2026-04-24.md` v3.1
- `tasks/chart-qc-v2-phase-c-catalog-verifier-shadow-tasklist-2026-04-24.md` v3.2
- `tasks/formal-vs-content-qc-execution-2026-04-22.md`
- `tasks/chart-qc-v2-foundation-redesign-2026-04-22.md` §8
- Phase C implementation from PR #161

Conflict rule:

- If this tasklist conflicts with the joint contract, the joint contract wins.
- If older foundation docs say content/cross pass rows are not emitted, the joint contract §3.2b wins for Phase D-facing materialization: applicable content/cross pairs with no candidate finding become synthetic `pass/confirmed` verifier rows.
- Phase C.2 models the rows Phase D will later persist. It must not persist them itself.

## 2. Files

### 2.1 Primary Files To Add

- `backend/app/qc_verifier/verdict_mapping.py`
- `backend/app/qc_verifier/models.py`
- `backend/app/qc_verifier/fingerprint.py`
- `backend/app/qc_verifier/quote_matcher.py`
- `backend/app/qc_verifier/catalog_verifier.py`
- `backend/tests/unit/test_qc_verifier_verdict_mapping.py`
- `backend/tests/unit/test_qc_verifier_fingerprint.py`
- `backend/tests/unit/test_qc_verifier_quote_matcher.py`
- `backend/tests/unit/test_qc_verifier_catalog_verifier.py`
- `backend/tests/unit/test_qc_catalog_shadow_verifier_output.py`
- `backend/tests/unit/test_qc_verifier_import_boundaries.py`

### 2.2 Primary Files To Modify

- `backend/app/qc_rules/shadow_evaluator.py`
- `backend/app/qc_rules/loader.py`
- `backend/app/qc_verifier/er34_evaluator.py` only if the existing pure helper needs minor signature support
- `backend/app/graph/nodes/evaluate_catalog_shadow.py` only if sidecar payload write/read behavior must stay compatible after adding verifier output
- `backend/app/graph/state.py` only if typing for `catalog_shadow` needs refinement
- `backend/pyproject.toml` only if new package data is required

### 2.3 Files Not To Modify

- `backend/app/qc_report/`
- `backend/app/services/chart_asset_populator.py`
- `backend/app/graph/nodes/populate_chart_assets.py`
- `backend/app/graph/nodes/generate_report.py`
- `backend/app/graph/nodes/finalize_run.py`
- `backend/app/graph/workflow.py` except test-only import checks if absolutely necessary
- `backend/app/services/chart_document_subtype_classifier.py`
- `backend/app/chart_parser/`
- Any DB schema file or migration

## 3. Contracts

### 3.1 Runtime Mode

Phase C.2 does not introduce a new feature flag.

It extends the existing Phase C shadow lane:

```text
CHART_QC_CATALOG_SHADOW_EVAL=off
  -> evaluate_catalog_shadow is a no-op

CHART_QC_CATALOG_SHADOW_EVAL=shadow_run
  -> Phase C catalog shadow payload is produced
  -> Phase C.2 verifier output is appended to that same payload
```

No Phase C.2 code may make `catalog_rules` live. The key remains inert for existing downstream consumers.

`CHART_QC_NEW_CATALOG=true` may still augment chart QC skill DSL bundles with `catalog_rules`, but existing live reasoning nodes must not consume those rules until a later phase explicitly wires them.

### 3.2 Verifier 8-Step Pipeline

Add a pure verifier pipeline with these steps, in this order:

1. `quote_exact_match`
2. `offset_page_resolver`
3. `rule_exists`
4. `applicability_gate`
5. `hard_gate`
6. `negative_signal`
7. `confidence_threshold`
8. `dedup_fingerprint`

The implementation may split these into helper functions, but the emitted audit trail must preserve the step names above exactly.

Minimum step output shape:

```python
{
    "step": "quote_exact_match",
    "outcome": "pass" | "fail" | "skip",
    "reason": str | None,
    "details": dict,
}
```

Pipeline behavior:

- The verifier is pure: it accepts state/catalog/candidate inputs and returns structured rows.
- It must not import `app.graph.nodes.*`.
- It must not call an LLM.
- It must not mutate `state["findings"]`, `state["aggregated_findings"]`, `state["report"]`, `state["catalog_shadow"]["shadow_findings"]`, or `state["qc_verifier_context"]`.
- It may read `state["findings"]`, `state["document_sections_bundle"]`, and `state["qc_verifier_context"]`.
- Its only rule source is the `CatalogBundle` passed by the caller. Do not read `state["skill_dsl_bundle"][review_type]["catalog_rules"]` inside the verifier.
- `verifier_findings` are emitted only for `catalog.active_rules`. `catalog.inactive_rules` may contribute counts/warnings, but must not create Phase D-facing verifier rows.
- It must use Phase C YAML subtype results from the shadow evaluator when evaluating catalog-shadow rows. It must not call the flag-aware live classifier branch when `CHART_QC_NEW_CATALOG=false`.

### 3.3 Loader Schema Extensions

Phase C.2 extends loader validation for catalog rule fields used by the verifier:

- `applicability.scope` must be one of `listed_subtypes`, `all_subtypes`, `section_only`, or `unscoped`.
- `listed_subtypes` requires non-empty `applicability.subtypes`.
- `all_subtypes`, `section_only`, and `unscoped` must not require `applicability.subtypes`.
- `evidence_policy`, when present, must be one of `required` or `optional`.
- `confidence_threshold`, when present, must be numeric and within `[0.0, 1.0]`.
- `negative_signals`, when present, must be a list of non-empty strings.
- `required_documents`, when present, must be a list of non-empty subtype strings.

### 3.4 Data Models

Add typed structures in `backend/app/qc_verifier/models.py`.

Minimum `VerifierCandidate` shape:

```python
{
    "candidate_id": str,
    "rule_code": str,
    "qc_type": "form_qc" | "content_qc" | "cross_document_qc",
    "subject_type": "document" | "section" | "bundle" | "case",
    "subject_ref": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_file_id": str | None,
    "bundle_fingerprint": str | None,
    "candidate_title": str | None,
    "candidate_detail": str | None,
    "reasoning_path": str | None,
    "recommendation": str | None,
    "confidence": float | None,
    "checker_outcome": "pass" | "fail" | "na" | "blocked" | None,
    "evidence_quotes": list[dict],
    "source_finding": dict | None,
}
```

Minimum `VerifierFinding` shape:

```python
{
    "verifier_row_id": str,
    "source_candidate_id": str | None,
    "source_finding_id": str | None,
    "rule_code": str,
    "rule_name": str | None,
    "rule_summary": str | None,
    "severity": "critical" | "major" | "minor" | str | None,
    "qc_type": "form_qc" | "content_qc" | "cross_document_qc",
    "subject_type": "document" | "section" | "bundle" | "case",
    "subject_ref": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_file_id": str | None,
    "bundle_fingerprint": str | None,
    "status": "pass" | "fail" | "na" | "blocked",
    "verifier_status": "confirmed" | "needs_review" | "suppressed",
    "suppressed_reason": str | None,
    "finding_title": str | None,
    "finding_detail": str | None,
    "recommended_action": str | None,
    "confidence": float | None,
    "evidence_anchors": list[dict],
    "step_results": list[dict],
    "finding_fingerprint": str,
    "created_at": str | None,
    "warnings": list[dict],
}
```

`verifier_row_id` is an ephemeral shadow row identifier. It is not the persisted `qc_finding_id`. Phase D computes
persisted synthetic IDs with `compute_synth_qc_finding_id(...)` and uses legacy `review_run_id::raw_finding_id`
namespacing for rows derived from existing runtime findings.

Minimum `evidence_anchors[]` item shape:

```python
{
    "source_file_id": str | None,
    "chart_document_id": str | None,
    "chart_section_id": str | None,
    "source_kind": str | None,
    "source_id": str | None,
    "page_number": int | None,
    "quote_text": str | None,
    "start_offset": int | None,
    "end_offset": int | None,
}
```

Extra fields are allowed only if they are deterministic and JSON-serializable.

### 3.5 Verdict Mapping Artifact

Add `backend/app/qc_verifier/verdict_mapping.py`.

Phase D imports this module and must not duplicate the mapping.

Required public API:

```python
STATUS_VALUES = ("pass", "fail", "na", "blocked")
VERIFIER_STATUS_VALUES = ("confirmed", "needs_review", "suppressed")

def map_formal_checker_outcome(
    outcome: str,
    *,
    na_is_suppressed: bool = False,
    na_suppressed_reason: str | None = None,
    suppressed_reason: str | None = None,
) -> dict[str, str | None]:
    ...

def map_content_verifier_outcome(outcome: str, *, suppressed_reason: str | None = None) -> dict[str, str | None]:
    ...

def map_cross_verifier_outcome(outcome: str, *, suppressed_reason: str | None = None) -> dict[str, str | None]:
    ...
```

Mapping must match joint contract §3.2b:

| Pipeline | Outcome | `status` | `verifier_status` | `suppressed_reason` |
|---|---|---|---|---|
| `form_qc` | checker `pass` | `pass` | `confirmed` | `None` |
| `form_qc` | checker `fail` | `fail` | `confirmed` | `None` |
| `form_qc` | explicit `na` default | `na` | `confirmed` | `None` |
| `form_qc` | explicit `na` with `na_is_suppressed=true` | `na` | `suppressed` | required |
| `form_qc` | ER-34 hard gate fail | `na` | `suppressed` | required; implemented as formal `na` with `na_is_suppressed=True` and `na_suppressed_reason='er34_subtype_not_applicable'` |
| `form_qc` | checker blocked / OCR or quote failure | `blocked` | `suppressed` | required |
| `content_qc` | applicable pair has no candidate finding | `pass` | `confirmed` | `None` |
| `content_qc` | verifier `confirmed` | `fail` | `confirmed` | `None` |
| `content_qc` | verifier `needs_review` | `fail` | `needs_review` | `None` |
| `content_qc` | verifier `suppressed` | `na` | `suppressed` | required |
| `cross_document_qc` | applicable bundle has no candidate finding | `pass` | `confirmed` | `None` |
| `cross_document_qc` | verifier `confirmed` | `fail` | `confirmed` | `None` |
| `cross_document_qc` | verifier `needs_review` | `fail` | `needs_review` | `None` |
| `cross_document_qc` | verifier `suppressed` | `na` | `suppressed` | required |
| `cross_document_qc` | missing required document | `blocked` | `suppressed` | `missing_required_doc:<type>` |

Validation rules:

- A suppressed output without `suppressed_reason` raises `ValueError`.
- Unknown pipeline or outcome raises `ValueError`.
- The module must not import database, graph, loader, or settings modules.

### 3.6 Fingerprint Contract

Add `backend/app/qc_verifier/fingerprint.py`.

Required public API:

```python
def compute_bundle_fingerprint(
    *,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    chart_document_ids: list[str] | None = None,
    chart_section_ids: list[str] | None = None,
    source_file_ids: list[str] | None = None,
) -> str:
    ...

def compute_finding_fingerprint(
    *,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    bundle_fingerprint: str | None,
    evidence_quotes: list[str] | None = None,
) -> str:
    ...

def compute_synth_qc_finding_id(
    *,
    review_run_id: str,
    qc_type: str,
    rule_code: str,
    subject_type: str | None,
    subject_ref: str | None,
    bundle_fingerprint: str | None,
) -> str:
    ...
```

`compute_synth_qc_finding_id` must implement the joint contract formula exactly:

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

`bundle_fingerprint` rules:

- Inputs are stripped, sorted, and deduplicated before hashing.
- Hash input must include `qc_type`, `rule_code`, `subject_type`, and `subject_ref`.
- Hash input must include the selected document/section/source IDs so a bundle payload and its fingerprint are one-to-one.
- Output length is 24 lowercase hex chars.
- Phase D reads `bundle_fingerprint` verbatim. It must not recompute it differently.

### 3.7 Quote Matching

Add `backend/app/qc_verifier/quote_matcher.py`.

Required behavior:

- Normalize Unicode with `unicodedata.normalize("NFKC", text)`.
- Collapse whitespace for comparison.
- Preserve raw offsets against the original text where possible.
- Do not use fuzzy matching, edit distance, or semantic matching.
- Empty quotes are ignored, not treated as matches.
- Duplicate quotes are deduplicated by normalized text.

Pipeline effects:

- `form_qc`: required quote mismatch for a fail/pass checker result becomes `blocked/suppressed` with a required reason such as `quote_exact_match_failed`.
- `content_qc` and `cross_document_qc`: quote mismatch becomes `fail/needs_review`, not `blocked`.
- Rules may declare `evidence_policy: optional`; optional evidence mismatch records a warning but does not change the verdict.
- If `evidence_policy` is absent, default to `required` for fail/confirmed findings and `optional` for pass/na rows.
- Because quote matching runs before final verdict mapping, implementations may first evaluate missing `evidence_policy` strictly
  as required and later downgrade quote-mismatch effects to warnings if the eventual row is `pass` or `na`. Pass/na rows
  must not become `blocked` solely because evidence was absent and `evidence_policy` was omitted.

### 3.8 Offset and Page Resolver

The resolver is the second verifier step. It consumes quote matches and document section metadata.

Input sources:

- `state["document_sections_bundle"][review_type]["section_files"]`
- `state["qc_verifier_context"]` maps such as `chart_document_id_by_section_id` and `source_file_id_by_section_id`
- Any page hints already present on source findings or evidence spans

Required behavior:

- If a quote match has a page hint, preserve it after validating it is an integer.
- If section metadata has `page_number`, `start_page`, or `page`, use it as the fallback page.
- If no page can be resolved for required evidence, the step outcome is `fail`.
- A resolver failure changes verdicts the same way quote mismatch does: `form_qc` becomes `blocked/suppressed`; content/cross becomes `fail/needs_review`.
- Do not query the database. Phase C.2 works from state snapshots only.

### 3.9 Applicability Gate

Applicability reads the Phase C `RuleEntry["applicability"]` shape.

Supported `applicability.scope` values in Phase C.2:

- `listed_subtypes`
- `all_subtypes`
- `section_only`
- `unscoped`

`listed_subtypes`:

- Requires a non-empty `applicability.subtypes` list.
- `unknown_report` is not applicable.
- For `form_qc`, non-applicable rows become explicit `na` rows, using the NA override policy from the rule.
- For `content_qc` and `cross_document_qc`, non-applicable candidates become `suppressed`.

`all_subtypes`:

- Applies to any known subtype.
- `unknown_report` defaults to `na/suppressed` for `form_qc` and `suppressed` for content/cross unless `applicability.unknown_behavior == "run"`.

`section_only`:

- Requires a section identifier or section type on the candidate.
- Does not require a known subtype.

`unscoped`:

- Applies at case or bundle level.
- Does not require a known subtype.

### 3.10 Hard Gate

ER-34 behavior remains shared with Phase C:

- Reuse `backend/app/qc_verifier/er34_evaluator.py::evaluate_er34_with_subtype`.
- Do not duplicate ER-34 logic in `catalog_verifier.py`.
- Do not mutate `state["qc_verifier_context"]`.
- Non-pathology or unknown subtypes for ER-34 become `na/suppressed` with `suppressed_reason='er34_subtype_not_applicable'` unless a later signed catalog rule explicitly changes the reason.

Other hard gates may be represented as structured `step_results`, but Phase C.2 does not add a hard-gate plugin registry beyond ER-34.

### 3.11 Negative Signals

Phase C.2 supports `negative_signals` in catalog rules as deterministic literal checks.

Rules:

- Each item is a plain string literal.
- Matching is case-insensitive after NFKC normalization and whitespace collapse.
- Regex semantics are not supported in C.2. If future rules need regex, they must use a new explicit field such as `negative_signal_patterns`.
- For `form_qc`, a negative signal may only lower confidence or block if the checker declared that behavior. Default behavior is a warning.
- For `content_qc` and `cross_document_qc`, a negative signal changes `confirmed` to `needs_review`.

### 3.12 Confidence Threshold

Defaults:

- `confirmed_threshold = rule["confidence_threshold"] or 0.6`
- `needs_review_floor = 0.4`

Behavior:

- `confidence >= confirmed_threshold` maps to `confirmed` for content/cross candidates.
- `needs_review_floor <= confidence < confirmed_threshold` maps to `needs_review`.
- `confidence < needs_review_floor` maps to `suppressed` with `suppressed_reason='low_confidence'`.
- Missing content/cross confidence is treated as `0.0` unless the source candidate is a synthetic no-candidate pass row.
- Formal deterministic checker results default to confidence `1.0` unless the checker result supplies a lower confidence.
- For `form_qc`, candidate confidence is informational in C.2 and does not gate verdicts; the formal verdict mapping table
  determines `status` and `verifier_status`.

### 3.13 Subject and Bundle Enumeration

Phase C.2 must enumerate rule-subject pairs deterministically from the same document snapshot used by Phase C shadow.

Formal rules:

- For `scope=listed_subtypes` or `scope=all_subtypes`, enumerate one pair per matching chart document.
- For `scope=section_only`, enumerate one pair per matching section when a section id/type exists.
- For `scope=unscoped`, enumerate one case-level pair.
- If a formal pair is applicable and an explicit `VerifierCandidate.checker_outcome` is available, map that outcome through `verdict_mapping.py`.
- If a formal pair is applicable but no explicit checker result is available, emit `blocked/suppressed` with `suppressed_reason='checker_result_missing'`.
- If a formal pair is not applicable, emit explicit `na` according to the NA override policy.

Content rules:

- Default bundle type is `single_doc`.
- For `single_doc`, enumerate one pair per matching chart document.
- If a candidate finding maps to the pair, verify the candidate.
- If no candidate finding maps to the pair, emit synthetic `pass/confirmed`.
- Phase C.2 does not run an LLM semantic scout to create new content candidates.

Cross-document rules:

- Read `required_documents` from the rule.
- Build one deterministic bundle per rule from all chart documents whose YAML shadow subtype is in `required_documents`.
- If any required subtype is absent, emit one `blocked/suppressed` row with `suppressed_reason='missing_required_doc:<type>'`; if multiple types are missing, emit one row per missing type.
- If all required documents are present and no candidate maps to the bundle, emit synthetic `pass/confirmed`.
- Bundle subject refs must be deterministic: `subject_ref = "bundle:" + bundle_fingerprint`.
- When computing `bundle_fingerprint` for cross-document bundles, pass `subject_ref=None` to
  `compute_bundle_fingerprint(...)`; construct `subject_ref = "bundle:" + bundle_fingerprint` after the fingerprint is
  computed.

Inactive rules:

- Do not emit verifier rows for inactive rules.
- Keep inactive counts in `shadow_summary` from Phase C and optionally add verifier warnings if inactive rules would otherwise be selected.

Known limitation for Phase C.2 shadow output:

- The Phase C shallow `shadow_findings` source is document-grained. Therefore C.2 verifier rows are correct for
  `listed_subtypes` and `all_subtypes` seed rules, but `section_only` and `unscoped` rules are diagnostic-only until a
  later phase adds native scope-aware subject enumeration independent of Phase C shallow rows.
- Do not use Phase C.2 sidecar row counts for Phase E sign-off on `section_only` or `unscoped` rules.
- Phase D may import `catalog_verifier.py`, but if Phase D needs production-grade `section_only` or `unscoped` counts, it
  must either add scope-aware enumeration there or wait for a follow-up verifier task.

### 3.14 Formal Checker Boundary

Phase C.2 implements the verifier, not a live formal checker engine.

Rules:

- Do not add `backend/app/qc_formal/`.
- Do not make `catalog_rules` executable by live reasoning nodes.
- A formal checker result may be supplied through a normalized `VerifierCandidate`.
- Supported checker outcomes are `pass`, `fail`, `na`, and `blocked`.
- C.2 shadow mode does not derive `checker_outcome` from `state["findings"]`. A live finding is not automatically a formal checker fail.
- Applicable formal pairs without checker results are represented as `blocked/suppressed` with `checker_result_missing` so the missing producer is visible in shadow data.
- `checker_result_missing` stays a fixed suppressed reason; the affected rule is already carried in `VerifierFinding.rule_code`.
- This blocked placeholder is a Phase C.2 shadow diagnostic. A future formal checker producer, scope TBD after Phase D shadow, may replace it by supplying real checker results before primary cutover.

### 3.15 Catalog Shadow Payload Extension

Phase C.2 extends the existing Phase C catalog shadow payload.

Existing keys must remain backward-compatible:

```python
{
    "catalog_version": str,
    "catalog_hash": str,
    "review_run_id": str,
    "shadow_findings": list[dict],
    "shadow_summary": dict,
    "warnings": list[dict],
}
```

Add these keys:

```python
{
    "verifier_version": "catalog_verifier_v1",
    "verifier_findings": list[VerifierFinding],
    "verifier_summary": {
        "total_rows": int,
        "form_qc": {"pass": int, "fail": int, "na": int, "blocked": int, "confirmed": int, "suppressed": int},
        "content_qc": {"pass": int, "fail": int, "na": int, "blocked": int, "confirmed": int, "needs_review": int, "suppressed": int},
        "cross_document_qc": {"pass": int, "fail": int, "na": int, "blocked": int, "confirmed": int, "needs_review": int, "suppressed": int},
        "deduped_count": int,
        "quote_mismatch_count": int,
        "missing_required_doc_count": int,
    },
}
```

Compatibility locks:

- Do not rename `shadow_findings`.
- Do not change Phase C `shadow_findings[].shadow_verdict` enum.
- `qc_catalog_ab.py` must keep working on Phase C fields without requiring `verifier_findings`.
- If verifier execution fails but Phase C shallow shadow succeeded, the node must keep the shallow payload and append a verifier warning. It must not fail the whole workflow.
- If the shallow catalog shadow fails catastrophically, existing Phase C failure isolation still applies: do not set `state["catalog_shadow"]`.

### 3.16 Candidate Sources

For shadow mode, the verifier builds candidates from three sources:

1. Existing live `state["findings"]` after `postprocess_findings`.
2. Phase C `shadow_findings` applicability rows for rule-subject enumeration.
3. Synthetic no-candidate pairs for content/cross pass rows and formal explicit `na` rows.

Candidate normalization rules:

- Read rule code from `rule_code`, `rule_ref`, `rule_id`, or `catalog_rule_code` in that priority order.
- Read confidence from `confidence`, `confidence_score`, or `model_confidence` in that priority order.
- Read quotes from `evidence_quotes`, `evidence_spans`, `evidence`, and `quote_text`, preserving source IDs when available.
- Existing live findings are candidate inputs for content/cross verifier checks only. They are not formal checker outputs unless an explicit `checker_outcome` field is present.
- If a live finding cannot be mapped to a catalog rule, emit a warning and exclude it from `verifier_findings`. Do not invent rule mappings.
- Synthetic rows must use `compute_synth_qc_finding_id`.
- Rows derived from an existing runtime finding must preserve the raw source finding id in `source_finding_id`; Phase D will later use legacy `review_run_id::raw_finding_id` namespacing for persisted rows.

### 3.17 Content/Cross Pair Policy

For `content_qc` and `cross_document_qc`, Phase C.2 emits Phase D-facing pair rows:

- Candidate exists and verifier confirms: `fail/confirmed`
- Candidate exists and verifier needs review: `fail/needs_review`
- Candidate exists and verifier suppresses: `na/suppressed`
- Applicable pair has no candidate: `pass/confirmed`
- Required cross document missing: `blocked/suppressed` with `missing_required_doc:<type>`

This is a Phase D materialization contract. It does not mean the legacy `findings` table or doctor-visible report receives pass rows in Phase C.2.

### 3.18 Suppression Provenance

Phase C.2 must carry source suppression fields through `VerifierFinding` when present:

```python
{
    "pre_suppress_finding_type": str | None,
    "suppressed_original_reasoning_path": str | None,
    "suppressed_original_conclusion": str | None,
    "suppressed_original_recommendation": str | None,
    "suppressed_by_rule_gate": bool,
}
```

Rules:

- If `source_finding` has these fields, copy them verbatim.
- If `source_finding["suppressed_by_rule_gate"]` exists, copy it verbatim.
- Else if `source_finding` has any non-empty `pre_suppress_finding_type`,
  `suppressed_original_reasoning_path`, `suppressed_original_conclusion`, or
  `suppressed_original_recommendation`, set `suppressed_by_rule_gate=True`.
- Else set `suppressed_by_rule_gate=False`.
- For catalog/verifier suppressions that have no source P1-A3 suppression provenance, set `suppressed_by_rule_gate=False`.
- Missing values stay `None`, not empty strings.

Phase D persists these columns. Phase C.2 only emits them.

## 4. Graph and Sidecar Wiring

Keep the existing graph:

```text
postprocess_findings
-> evaluate_catalog_shadow
-> aggregate_findings
```

Implementation target:

- `backend/app/qc_rules/shadow_evaluator.py::evaluate_shadow_catalog` may call the new verifier after producing shallow `shadow_findings`.
- The new verifier output is added to the same payload before `_write_sidecar(payload)`.
- Sidecar path remains `storage/qc_catalog_shadow/<review_run_id>.json`.
- The sidecar writer remains all-or-nothing for `state["catalog_shadow"]`: if writing fails, do not set `state["catalog_shadow"]`.

Mutation rules:

- `CHART_QC_CATALOG_SHADOW_EVAL=off`: return incoming state unchanged.
- `shadow_run` success: set `state["catalog_shadow"]` to payload containing both shallow and verifier outputs.
- Shallow shadow catastrophic failure: do not set `state["catalog_shadow"]`; append one `catalog_shadow_failure` warning.
- Verifier-only failure after shallow shadow success: keep shallow payload, omit or empty `verifier_findings`, and append one `catalog_verifier_failure` warning to `payload["warnings"]`.
- `evaluate_shadow_catalog(...)` remains a pure payload function. It must not mutate `state["warnings"]`.
- `backend/app/graph/nodes/evaluate_catalog_shadow.py` owns copying any `payload["warnings"]` entries with `kind == "catalog_verifier_failure"` into `state["warnings"]` after the sidecar write succeeds and before setting `state["catalog_shadow"]`.

Verifier failure warning shape:

```python
{
    "kind": "catalog_verifier_failure",
    "message": str,
    "exception_type": str,
    "traceback": str,
}
```

## 5. Non-Goals

Do not:

- Persist `qc_finding`, `qc_evidence`, `qc_finding_targets`, `qc_run`, or `qc_projection_manifest`.
- Add `backend/app/qc_report/`.
- Add `ReportInputs`, `compiled_report`, or `chart_assets` to `GraphState`.
- Change `analysis_result_json`, `platform_context_json`, exports, or reviewer-visible detail pages.
- Delete legacy `_RULES`.
- Change default values for `CHART_QC_NEW_CATALOG`, `CHART_QC_CATALOG_SHADOW_EVAL`, or `CHART_QC_RULE_GATE_V2`.
- Add a live formal checker registry under `qc_formal/`.
- Add an LLM semantic scout for content/cross candidates.
- Introduce `qc_suppressed_log` or any alternate suppressed-finding persistence path.

## 6. Tests

### 6.1 New Unit Tests

Add `test_qc_verifier_verdict_mapping.py`:

- Formal pass/fail/na/blocked mapping.
- Formal `na_is_suppressed=True` requires reason.
- Content/cross confirmed/needs_review/suppressed/no-candidate pass mapping.
- Missing required document maps to `blocked/suppressed`.
- Unknown outcome raises `ValueError`.

Add `test_qc_verifier_fingerprint.py`:

- `compute_synth_qc_finding_id` matches joint contract formula.
- Input order does not change `bundle_fingerprint`.
- Subject/rule/qc_type changes alter fingerprints.
- Output length and lowercase hex format are stable.

Add `test_qc_verifier_quote_matcher.py`:

- Exact match works with whitespace collapse and NFKC normalization.
- Empty quote ignored.
- Duplicate normalized quotes deduped.
- Fuzzy near-miss does not match.
- Raw offsets are returned when possible.

Add `test_qc_verifier_catalog_verifier.py`:

- Formal checker pass/fail/na/blocked rows map correctly.
- ER-34 non-pathology uses `evaluate_er34_with_subtype`.
- Content no-candidate pair emits `pass/confirmed`.
- Content quote mismatch emits `fail/needs_review`.
- Content low confidence emits `na/suppressed`.
- Cross missing required document emits `blocked/suppressed`.
- Negative signal changes content confirmed to needs_review.
- Duplicate candidates collapse deterministically and increment `deduped_count`.
- Source suppression provenance is copied.

Add `test_qc_catalog_shadow_verifier_output.py`:

- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` payload includes `verifier_findings` and `verifier_summary`.
- Existing `shadow_findings` shape and `shadow_verdict` enum are unchanged.
- `qc_catalog_ab.py` still reads old Phase C shadow fields.
- `verifier_summary.form_qc` contains `pass`, `fail`, `na`, `blocked`, `confirmed`, and `suppressed` keys.
- Verifier-only failure keeps shallow payload and appends warning.
- Sidecar write failure still does not leak `state["catalog_shadow"]`.

Add `test_qc_verifier_import_boundaries.py`:

- `backend/app/qc_verifier/*.py` does not import `app.graph.nodes`.
- `verdict_mapping.py` imports only stdlib.
- `fingerprint.py` imports only stdlib.

Extend `test_qc_rules_loader.py`:

- Validates `applicability.scope` enum and rejects typos such as `listed_subtype`.
- Validates `evidence_policy in {"required", "optional"}` when present.
- Validates `confidence_threshold` range when present.
- Validates `negative_signals` and `required_documents` list shapes when present.

### 6.2 Regression Tests

Run and keep green:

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

If a full suite is run, unrelated pre-existing failures must be reported separately and must not be hidden.

Additionally run the Phase B bridge full 91-test regression suite listed in `.cowork/bridge.md` under "关键验收命令"
to confirm no broader regression in the `qc_verifier` surface. If `.cowork/bridge.md` is unavailable in a clean checkout,
use this inline fallback:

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

## 7. Acceptance

Phase C.2 is accepted when:

- `backend/app/qc_verifier/verdict_mapping.py` exists, is importable, and exactly implements joint contract §3.2b.
- `compute_synth_qc_finding_id` matches the joint contract formula.
- `bundle_fingerprint` is deterministic and carried on every synthetic verifier row.
- The 8-step verifier emits step audit entries with stable step names.
- `CHART_QC_CATALOG_SHADOW_EVAL=off` leaves state unchanged.
- `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` writes only catalog shadow sidecar/state data.
- Existing `shadow_findings` output remains backward-compatible with Phase C and `qc_catalog_ab.py`.
- `verifier_findings` cover formal/content/cross mapping cases in tests.
- Verifier-only failure is soft and does not fail the workflow.
- No Phase C.2 code writes `qc_finding`, `qc_evidence`, `qc_finding_targets`, `qc_run`, or `qc_projection_manifest`.
- Existing P1-A3 rule-gate tests still pass.
- `qc_verifier/` remains free of `app.graph.nodes.*` imports.
- No doctor-visible persisted output changes under default flags.

## 8. Rollback

Rollback path:

- Set `CHART_QC_CATALOG_SHADOW_EVAL=off`.
- This disables both Phase C shallow catalog shadow and Phase C.2 verifier shadow.
- No database rollback is required because Phase C.2 performs no canonical table writes.
- Existing live classifier and legacy report paths remain available.

Code rollback:

- Revert the Phase C.2 PR.
- Phase C PR #161 remains valid because C.2 only extends the shadow payload and adds importable verifier modules.

## 9. Review Focus

Reviewers should check:

- The verdict mapping artifact is complete and not duplicated elsewhere.
- Suppressed outputs always carry required reasons.
- The content/cross no-candidate pass policy matches joint contract §3.2b.
- The verifier does not become live through `catalog_rules`.
- Shadow payload compatibility with Phase C and `qc_catalog_ab.py` is preserved.
- Fingerprints are deterministic and Phase D can import them without graph dependencies.
- Quote matching is exact, not fuzzy.
- ER-34 logic is shared with the existing pure helper.
- `qc_verifier/` import boundaries prevent graph-node coupling.
- Phase C.2 does not sneak in Phase D compiler/report/projection work.

## 10. Decisions Ledger

| ID | Decision | Why | Consequence / dispatch lock | Sign-off |
|---|---|---|---|---|
| C2-1 | Use the existing `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` lane; do not add a new flag. | C.2 is shadow-only and naturally extends Phase C catalog shadow. | Default behavior remains zero-diff. Shadow sidecar grows new verifier keys but old keys remain stable. | Pending review |
| C2-2 | Publish verdict mapping in `backend/app/qc_verifier/verdict_mapping.py`. | Phase D must import one canonical mapping. | Phase D implementation is blocked until this module exists and tests pass. | Pending review |
| C2-3 | Add Phase D-facing `verifier_findings` to catalog shadow payload, but do not persist canonical QC rows. | C.2 can prove semantics before Phase D owns materialization. | Phase D reads the same row shape conceptually, but owns DB writes. | Pending review |
| C2-4 | Use deterministic synthetic IDs and bundle fingerprints from `qc_verifier/fingerprint.py`. | State/run parity and Phase D `qc_finding_id` synthesis require stable IDs. | No UUIDs or timestamp-derived IDs for synthetic rows. | Pending review |
| C2-5 | Treat negative signals as literal strings only in C.2. | Avoids hidden regex semantics and review ambiguity. | Regex negative signals require a later explicit schema field. | Pending review |
| C2-6 | Verifier-only failure is soft if shallow catalog shadow succeeded. | Prevents C.2 from dragging live/shallow shadow runs down. | Sidecar includes warning and old Phase C shadow fields remain usable. | Pending review |
| C2-7 | Extend `qc_rules/loader.py` validation for C.2 fields (`applicability.scope`, `evidence_policy`, thresholds, signals, required documents). | Verifier behavior depends on these fields, so typos must fail before runtime. | Phase C.2 owns loader tests for these schema extensions. | Pending review |
| C2-8 | C.2 shadow does not infer formal checker outcomes from live findings. | Existing findings are not formal checker results and would create false fail rows. | Applicable formal pairs without explicit checker output emit `blocked/suppressed` with `checker_result_missing`. | Pending review |
| C2-9 | Phase C.2 sidecar subject enumeration remains document-grained because it inherits Phase C shallow `shadow_findings`. | Active v1 seed rules are subtype/document scoped; scope-aware enumeration would require bypassing the shallow shadow rows. | `section_only` and `unscoped` sidecar counts are diagnostic-only until a later scope-aware enumeration task. | Pending review |
