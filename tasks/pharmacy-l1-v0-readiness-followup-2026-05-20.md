# Pharmacy L1 v0 Readiness Follow-up - 2026-05-20

This is a narrow post-merge readiness follow-up for PR #332.

## Purpose

Make the merged Pharmacy L1 v0 substrate observable and guarded before building more pharmacy agents.

This is not a field-expansion plan.

## Scope

Already closed on `main`:
- Surface a compact `pharmacy_core_summary` in the case-processing structured-facts inspector.
- Add a runtime warning when final `patient_facts.pharmacy_core` drifts from top-level medication or lab facts.
- Keep the warning non-blocking; this is an observability guard, not a clinical validation gate.

Add now:
- Provide a repeatable proxy measurement script for existing `case_structured_facts.patient_facts_json`.
- Provide a synthetic no-PHI smoke script for the first Medication Order Safety v0 pilot package/runtime contract.

Do not do:
- Do not add new Pharmacy L1 fields.
- Do not add canonical facts, HIS/LIS/PACS, MPI, raw payload storage, or a `clinical_fact` table.
- Do not implement PPI five-dimensional judgment in L1.
- Do not add `evidence_status`.
- Do not change the existing `pharmacy_l1_core_v0_contract` shape.

## Follow-up Backlog

Keep these as later activation items:
- Studio/frontend contract selection or backend inference for pharmacy contract ids.
- Full multi-contract authoring/persistence once draft/version metadata can carry multiple contract ids.
- Stable deterministic ids for medication/lab items if cross-run diffs become a product need.
- Representative deidentified PDF extractability measurement when samples are available.
- The first real pharmacy-agent intake using `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`.

## Repeatable Local Checks

Proxy coverage measurement from existing structured facts:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/measure_pharmacy_l1_v0_proxy.py \
  --limit 250 \
  --output-prefix tasks/pharmacy-l1-v0-proxy-measurement-$(date +%F)
```

The measurement is aggregate-only. It intentionally omits case ids, drug names, lab names, quotes, filenames, and raw fact payloads.
It reports both overall launch-fact coverage and `coverage_by_source` so current `pharmacy_core` rows are not conflated with legacy proxy rows.

Medication Order Safety v0 synthetic smoke:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_smoke.py \
  --output tasks/medication-order-safety-pilot-smoke-$(date +%F).json
```

The smoke uses synthetic no-PHI facts and patches the LLM call. It verifies the package/runtime contract for missing context, disallowed `pass`, missing renal context, and source-backed `issue` behavior.

Medication Order Safety v0 closure smoke:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_run_closure.py \
  --output-prefix tasks/medication-order-safety-run-closure-smoke-$(date +%F)
```

The closure smoke validates product registration, canonical package shape, contract-aware compile behavior, and synthetic fail-closed runtime behavior. Use `--execute-db` only when intentionally testing local draft skill creation; it deletes the created draft by default unless `--keep-created` is set.

Local real-case readiness preflight:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_real_case_readiness.py \
  --patient-facts-json /absolute/path/to/local-patient-facts.json \
  --output-prefix tasks/medication-order-safety-real-case-readiness-$(date +%F)
```

This preflight is for local pilot validation when a real extracted `patient_facts` JSON export is available. It does not run a clinical review or certify correctness. It emits only sanitized checkpoint readiness, launch-fact coverage, missingness reason counts, and per-case numeric indexes; it intentionally omits input filenames, patient identifiers, drug names, lab names, quotes, and raw values. Do not commit outputs generated from PHI-bearing local inputs unless the output has been reviewed as aggregate/sanitized. For local pilot preflight only, `--manual-weight-kg` or `--manual-context-json` may provide explicit weight input through an in-memory effective facts copy; the numeric value is omitted from artifacts, is not persisted, and does not change the extracted `patient_facts`. The sidecar JSON is intentionally narrow and may contain only `manual_weight_kg`.

Local real-case PDF closure preflight:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_real_case_closure.py \
  --case-pdf /absolute/path/to/local-case.pdf \
  --upload-filename medication-order-safety-simulated-case.pdf \
  --output-prefix tasks/medication-order-safety-real-case-closure-$(date +%F)
```

This closure preflight parses a local PDF, chunks it, extracts `patient_facts`, runs the same sanitized readiness assessment, and runs a patched no-PHI runtime smoke against the extracted `patient_facts`. By default it forces `LLM_MOCK_MODE=true`, so it is a deterministic local extraction/readiness check rather than an external-LLM clinical review. Use `--allow-external-llm` only when intentionally testing configured model extraction. The output intentionally omits the input path, input filename, patient identifiers, drug names, lab names, quotes, raw text, and raw values.
The current pilot gate allows order issue checks only on complete source-backed orders; incomplete or unsupported orders stay excluded or `insufficient_info`. Renal-dose checks remain fail-closed when weight or renal evidence is missing. The PDF closure path uses the same `--manual-weight-kg` / `--manual-context-json` semantics as the exported JSON readiness path: local pilot preflight only, in-memory only, value omitted from artifacts, and no change to extracted `patient_facts`.

Local batch PDF preflight:

```bash
cat > /tmp/medication-order-safety-batch-manifest.json <<'JSON'
{
  "schema_version": "medication_order_safety_batch_preflight_manifest/v1",
  "cases": [
    {
      "case_pdf": "/absolute/path/to/local-case.pdf",
      "manual_context_json": "/absolute/path/to/manual-context.json"
    }
  ]
}
JSON

cat > /tmp/manual-context.json <<'JSON'
{"manual_weight_kg": 68}
JSON

PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_batch_preflight.py \
  --manifest /tmp/medication-order-safety-batch-manifest.json \
  --output-prefix tasks/medication-order-safety-batch-preflight-$(date +%F)
```

The batch runner reuses the single-PDF closure preflight and emits an aggregate readiness matrix only: case indexes, strict/subset/renal readiness booleans, manual-context usage booleans, runtime-smoke pass counts, strict-order gap counts, renal-context gap counts, and fail-closed blocking reasons. It intentionally omits manifest paths, PDF filenames, sidecar filenames, patient identifiers, drug names, lab names, quotes, raw text, and raw values. It is a pilot operations preflight, not a clinical validation result.
Use `--source-backed-only` when the same local manifest should be evaluated without consuming any manual-context sidecar. In that mode sidecars are ignored, `manual_context_mode=source_backed_only` is recorded in sanitized runtime metadata, and only source-backed PDF facts can close renal readiness.

Pilot acceptance summary from sanitized batch output:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_acceptance.py \
  --batch-preflight-json tasks/medication-order-safety-batch-preflight-$(date +%F).json \
  --output-prefix tasks/medication-order-safety-pilot-acceptance-$(date +%F)
```

The acceptance summary reads only the sanitized batch preflight artifact. It does not read PDFs, patient facts, DB rows, or LLM outputs. It emits only the batch-level decision, aggregate counters, case indexes, predefined blocking reasons, and sanitization sentinel checks.

Pilot outcome matrix from sanitized batch output:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_outcome_matrix.py \
  --batch-preflight-json tasks/medication-order-safety-batch-preflight-$(date +%F).json \
  --output-prefix tasks/medication-order-safety-pilot-outcome-matrix-$(date +%F)
```

The outcome matrix reads only the sanitized batch preflight artifact. It reports case-indexed checkpoint status, accepted pilot-smoke candidates, manual-context usage booleans, and fail-closed reasons. It intentionally omits paths, filenames, patient identifiers, drug names, lab names, quotes, raw text, and raw values.

Pilot operations pack from sanitized acceptance and outcome artifacts:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_operations_pack.py \
  --pilot-acceptance-json tasks/medication-order-safety-pilot-acceptance-$(date +%F).json \
  --pilot-outcome-matrix-json tasks/medication-order-safety-pilot-outcome-matrix-$(date +%F).json \
  --output-prefix tasks/medication-order-safety-pilot-operations-pack-$(date +%F)
```

The operations pack is a downstream pilot decision artifact. It reads only sanitized acceptance/outcome artifacts, reports whether the full batch can enter pilot smoke, whether accepted case indexes can be smoked while the batch remains on hold, which fail-closed indexes need gap closure, whether order-subset policy is still declared, and whether manual renal context is still part of the current readiness tier. It does not read PDFs, patient facts, DB rows, LLM outputs, filenames, quotes, raw text, or raw values.

Source-backed closeout validator from sanitized pilot artifacts:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_source_backed_closeout.py \
  --batch-preflight-json tasks/medication-order-safety-batch-preflight-$(date +%F).json \
  --pilot-acceptance-json tasks/medication-order-safety-pilot-acceptance-$(date +%F).json \
  --pilot-outcome-matrix-json tasks/medication-order-safety-pilot-outcome-matrix-$(date +%F).json \
  --pilot-operations-pack-json tasks/medication-order-safety-pilot-operations-pack-$(date +%F).json \
  --pilot-candidate-smoke-json tasks/medication-order-safety-pilot-candidate-smoke-$(date +%F).json \
  --pilot-smoke-json tasks/medication-order-safety-pilot-smoke-$(date +%F).json \
  --pilot-current-status-json tasks/medication-order-safety-pilot-current-status-$(date +%F).json \
  --artifact-guard-json tasks/medication-order-safety-pilot-artifact-guard-$(date +%F).json \
  --output-prefix tasks/medication-order-safety-source-backed-closeout-$(date +%F)
```

The source-backed closeout validator reads only sanitized downstream artifacts and separates pilot-smoke readiness from stricter source-backed closeout. It can report `pilot_smoke_ready_with_disclosed_dependencies` when the batch is smoke-ready but still depends on manual renal context, subset order-core policy, or unavailable gap totals.
Use `--require-source-backed-closeout` when this script should act as a strict gate and return non-zero until manual-context dependency is absent, `manual_context_mode=source_backed_only` is declared by the upstream preflight runtime, strict all-order readiness is claimed, subset policy is absent, and gap totals are available.

Pilot candidate smoke from a local manifest and sanitized operations pack:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_candidate_smoke.py \
  --manifest /absolute/path/to/local-batch-manifest.json \
  --pilot-operations-pack-json tasks/medication-order-safety-pilot-operations-pack-$(date +%F).json \
  --output-prefix tasks/medication-order-safety-pilot-candidate-smoke-$(date +%F)
```

The candidate smoke runner uses the sanitized operations pack as the allow-list and runs only accepted case indexes from the local manifest. It skips fail-closed cases, keeps the batch-level acceptance decision unchanged, and writes only case indexes, counters, predefined statuses, and omitted sentinels. It intentionally omits manifest paths, filenames, patient identifiers, drug names, lab names, quotes, raw text, and raw values.
Use `--source-backed-only` here as well when candidate smoke should ignore manual-context sidecars consistently with a source-backed-only preflight run.

Current PDF parser compatibility note: these medication safety preflight scripts now default to `--parse-strategy fast`, matching the current PDF router's supported strategy set (`fast` / `vlm_ocr`). Removed strategies such as `legacy` and `docling` fail closed in the current parser.

Current local snapshots:
- `tasks/pharmacy-l1-v0-proxy-measurement-2026-05-20.{json,md}`
- `tasks/medication-order-safety-pilot-smoke-2026-05-20.json`
- `tasks/medication-order-safety-run-closure-smoke-2026-05-21.{json,md}` — product/package/runtime smoke, now including the order subset scenario.
- `tasks/medication-order-safety-real-case-closure-2026-05-22.{json,md}` — simulated local PDF closure; parse succeeded with `0` parse errors, order subset is ready on complete source-backed orders, real-case runtime smoke passes with raw findings omitted, and default output remains fail-closed because no explicit source weight value or manual weight input was provided.
- `tasks/medication-order-safety-batch-preflight-2026-05-22.{json,md}` — simulated two-case batch preflight using the same local PDF once without manual context and once with a local sidecar; output is aggregate/index-only, shows default renal blocking for case `1`, and shows pilot ready for case `2` when manual renal weight is provided in-memory.
- `tasks/medication-order-safety-pilot-acceptance-2026-05-23.{json,md}` — sanitized acceptance summary from the batch preflight artifact; currently remains blocked because the batch has one renal-context-blocked case.
- `tasks/medication-order-safety-pilot-outcome-matrix-2026-05-23.{json,md}` — sanitized case-indexed outcome matrix from the same batch artifact; it shows one accepted pilot-smoke candidate and one fail-closed renal-context case.
- `tasks/medication-order-safety-pilot-operations-pack-2026-05-23.{json,md}` — sanitized operations decision pack from the acceptance and outcome artifacts; it keeps the full batch on hold, allows smoke only for accepted case index `2`, and keeps fail-closed case index `1` on hold until the renal-context gap is closed.
- `tasks/medication-order-safety-pilot-candidate-smoke-2026-05-23.{json,md}` — sanitized accepted-candidate smoke artifact; it runs only accepted case index `2`, skips fail-closed case index `1`, and keeps raw closure reports omitted.
- `tasks/medication-order-safety-full-batch-preflight-2026-05-23.{json,md}` — sanitized two-case rerun with manual renal context for both cases under `parse_strategy=fast`; renal readiness is closed for both cases, but the batch remains fail-closed because both cases now block on `order_core_checkpoint_not_ready`.
- `tasks/medication-order-safety-full-batch-acceptance-2026-05-23.{json,md}` — sanitized acceptance summary from the full-batch rerun; `can_enter_pilot_smoke=false` with `case_blocking_reason_counts.order_core_checkpoint_not_ready=2`.
- `tasks/medication-order-safety-full-batch-outcome-matrix-2026-05-23.{json,md}` — sanitized full-batch outcome matrix; accepted pilot-smoke candidate count is `0`, and both case indexes remain fail-closed.
- `tasks/medication-order-safety-full-batch-operations-pack-2026-05-23.{json,md}` — sanitized operations decision pack for the full-batch rerun; decision is `blocked_no_pilot_smoke_candidates`.
- `tasks/medication-order-safety-full-batch-candidate-smoke-2026-05-23.{json,md}` — sanitized candidate-smoke attempt for the full-batch rerun; operations pack does not allow candidate smoke, so both cases are skipped and no closure rerun is invoked.
- `tasks/medication-order-safety-order-core-batch-preflight-2026-05-23.{json,md}` — sanitized two-case rerun after the frequency-token boundary fix, with manual renal context for both cases under `parse_strategy=vlm_ocr`; order subset readiness and renal readiness are both closed for both cases, while strict all-order readiness remains false because incomplete orders are still held to subset policy.
- `tasks/medication-order-safety-order-core-acceptance-2026-05-23.{json,md}` — sanitized acceptance summary from the order-core rerun; `can_enter_pilot_smoke=true`, `pilot_ready_cases=2`, and no blocking reasons are emitted.
- `tasks/medication-order-safety-order-core-outcome-matrix-2026-05-23.{json,md}` — sanitized outcome matrix from the order-core rerun; accepted pilot-smoke candidate count is `2`, fail-closed case count is `0`, and both checkpoints are ready.
- `tasks/medication-order-safety-order-core-operations-pack-2026-05-23.{json,md}` — sanitized operations decision pack from the order-core rerun; decision is `batch_ready_for_pilot_smoke` with accepted case indexes `1` and `2`.
- `tasks/medication-order-safety-order-core-candidate-smoke-2026-05-23.{json,md}` — sanitized candidate-smoke artifact from the order-core rerun; both selected case indexes pass and raw closure reports remain omitted.
- `tasks/medication-order-safety-order-core-pilot-smoke-2026-05-23.json` — synthetic no-PHI package/runtime smoke rerun; all scenarios pass.
- `tasks/medication-order-safety-pilot-artifact-guard-2026-05-23.{json,md}` — sanitized artifact guard over the order-core closeout artifact set; 11 artifacts checked, zero forbidden-content hits, zero raw-marker hits, and paths/filenames/matched values remain omitted.
- `tasks/medication-order-safety-pilot-current-status-2026-05-23.{json,md}` — sanitized current-status index for the pilot closeout line; canonical artifact set is `medication-order-safety-order-core`, the older `medication-order-safety-full-batch` artifacts are retained as historical fail-closed snapshots, and the current decision is `current_pilot_closeout_ready`.
- `tasks/medication-order-safety-deadline-pack-operations-pack-2026-05-24.{json,md}` — sanitized operations refresh derived from the existing order-core acceptance/outcome artifacts; it keeps `batch_ready_for_pilot_smoke=true` while explicitly surfacing `manual_context_used_cases=2` and `order_subset_declared_cases=2`.
- `tasks/medication-order-safety-deadline-pack-artifact-guard-2026-05-24.{json,md}` — sanitized guard over the refreshed deadline-pack artifact set; 11 artifacts checked, zero forbidden-content hits, zero raw-marker hits.
- `tasks/medication-order-safety-deadline-pack-current-status-2026-05-24.{json,md}` — sanitized current-status refresh with `readiness_tier=pilot_smoke_ready_with_manual_context`; it remains ready for pilot smoke, but explicitly states that renal readiness still depends on manual context and strict all-order readiness is not claimed.
- `tasks/medication-order-safety-source-backed-closeout-2026-05-24.{json,md}` — sanitized source-backed closeout validator over the current order-core/deadline-pack artifact set; the pilot smoke chain is ready, but the stricter source-backed closeout is not claimed because manual-context dependency, subset order-core policy, and unavailable full-chain gap totals remain disclosed dependencies.
- `tasks/medication-order-safety-source-backed-closeout-artifact-guard-2026-05-24.{json,md}` — sanitized guard over the expanded source-backed closeout artifact set, including the new source-backed closeout report; forbidden-content and raw-marker hits remain zero.
- `tasks/medication-order-safety-source-backed-completion-current-status-2026-05-24.{json,md}` — sanitized current-status refresh after adding source-backed-only runtime metadata support. It is derived from the existing committed order-core/deadline-pack artifacts, so `manual_context_mode` remains `unknown`, `manual_context_declared_cases=2`, `manual_context_used_cases=2`, and gap totals are still unavailable until a real source-backed-only batch rerun is executed from the local manifest.
- `tasks/medication-order-safety-source-backed-completion-closeout-2026-05-24.{json,md}` — sanitized stricter closeout refresh over the same committed artifact set. It keeps `can_run_pilot_smoke=true` but leaves `source_backed_closeout_ready=false` because `source_backed_only_runtime_not_declared`, manual-context dependency, subset policy, strict all-order gap, and unavailable gap totals remain disclosed dependencies.
- `tasks/medication-order-safety-source-backed-completion-artifact-guard-2026-05-24.{json,md}` — sanitized guard over the source-backed completion artifact set; 17 artifacts checked, zero forbidden-content hits, zero raw-marker hits.
- `tasks/medication-order-safety-source-backed-only-fast-2026-05-24-*.{json,md}` — sanitized full closeout rerun from the local manifest with `--source-backed-only` and `parse_strategy=fast`. Manual context is absent (`manual_context_used_cases=0`) and gap totals are now available, but pilot/source-backed closeout remains blocked because the source-backed PDF facts do not provide an explicit weight value and strict all-order readiness is still blocked by missing frequency fields. The source-backed closeout artifact emits predefined `source_blocker_reasons=["order_frequency_missing_for_strict_all_order_readiness","source_weight_value_not_detected"]` while keeping source text, values, filenames, and paths omitted.
- `tasks/medication-order-safety-source-backed-only-fast-2026-05-24-full-artifact-guard.{json,md}` — sanitized guard over the complete source-backed-only fast artifact set, including current-status and source-backed-closeout outputs; forbidden-content and raw-marker hits remain zero.

Closeout automation:

- `scripts/medication_order_safety_pilot_closeout.py` chains batch preflight, acceptance, outcome matrix, operations pack, candidate smoke, synthetic pilot smoke, artifact guard, current-status index, and source-backed closeout behind one command. `--source-backed-only` propagates to batch preflight and candidate smoke so manual-context sidecars are ignored consistently.
- `scripts/medication_order_safety_pilot_source_backed_closeout.py` validates sanitized pilot artifacts as a stricter source-backed closeout gate, while preserving the distinction between pilot-smoke readiness and source-backed/strict-all-order readiness. The strict closeout now also requires upstream `manual_context_mode=source_backed_only` and reports sanitized `source_blocker_reasons` when source-backed-only inputs still lack the data needed to close renal weight or strict all-order frequency requirements.
- `scripts/medication_order_safety_pilot_artifact_guard.py` provides the reusable sanitized PHI/raw marker guard for committed pilot artifacts.
- `scripts/medication_order_safety_pilot_current_status.py` provides the reusable artifact-only status index so the current canonical snapshot is explicit even while historical fail-closed snapshots remain in `tasks/`.
- Deadline-pack extraction hardening now covers `体质量（kg）...` style body-weight headers and source-visible renal-function terms such as eGFR/肾小球滤过率/内生肌酐清除率/胱抑素 without adding new L1 fields or clinical rule logic.
