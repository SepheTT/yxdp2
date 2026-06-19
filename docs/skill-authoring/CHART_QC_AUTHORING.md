# Chart-QC Authoring Family

Chart-QC is not a PPI-style `deep_agent_bundle` family.

For new inpatient medical-record quality skills, prefer the platform-native
Chart-QC path:

```text
clinical_method_bundle
  -> review_type = chart_qc_case_review
  -> capability_type = chart_qc
  -> runtime_adapter = clinical_case
  -> section_schema
  -> facts_contract
  -> report_template
  -> authoring_meta
```

This separates the medical-record map, checklist/facts contract, and report
template from the LLM's free-form prompt.

## Current Platform-Native Anchors

- `backend/app/services/clinical_method_bundle_service.py`
  - `build_clinical_method_bundle`
  - `CLINICAL_CASE_RUNTIME_ADAPTER`
- `backend/scripts/create_bingli_zhikong_0508.py`
  - publishes a platform-native `chart_qc` skill path;
  - explicitly states it does not reuse the legacy `deep_agent/tool_runtime_v1`
    path.
- `backend/scripts/generate_shandong_chart_qc_skill.py`
  - generates section schema, facts contract, report template, and runtime
    bundle.
- `backend/scripts/eval_chart_qc_regression.py`
  - evaluates Chart-QC fixtures against the clinical method bundle path.

## Legacy Deep-Agent Anchor

`storage/skill-templates/bingli-zhikong-new/` is a historical deep-agent
Chart-QC bundle. It is useful as an observed workflow reference for:

- `/input/*.parsed.txt`;
- `/work/scan_summary.json`;
- `/work/batch_*.json`;
- `/work/result_*.json`;
- checklist JSON files under `/skill/scripts/checklists`.

It is not the recommended starting point for new Chart-QC authoring.

## What Strong LLM Authors Should Produce

For a new Chart-QC skill, a strong model should draft or update these platform
objects rather than inventing a PPI-style bundle:

- section schema: how the medical record is segmented;
- facts contract: what each section/checklist must produce;
- report template: how findings are assembled;
- authoring meta: source, intended scope, and explicit limitations;
- fixture manifest: synthetic parsed-text examples for regression.

The output of the authoring process should be a clinical method bundle or a
script that builds one through `build_clinical_method_bundle`.

## What Not To Do

- Do not start with `tool_runtime_tools: ["search_skill_kb"]`; Chart-QC is not
  primarily a KB Q&A skill.
- Do not claim PPI `required_checks_v1` command coverage is a generic
  Chart-QC checklist standard.
- Do not expose arbitrary SQL or real PHI case context in this authoring layer.
- Do not make ECL retirement decisions from Chart-QC authoring docs alone.

## Minimal Validation For This Family

A Chart-QC authoring artifact is minimally credible when:

- it names `chart_qc_case_review`;
- it names `chart_qc`;
- it names `clinical_case`;
- it contains or generates `section_schema`, `facts_contract`, and
  `report_template`;
- it has a synthetic fixture or regression manifest.

This document records the family boundary. It does not publish a new Chart-QC
skill and does not run real PHI.
