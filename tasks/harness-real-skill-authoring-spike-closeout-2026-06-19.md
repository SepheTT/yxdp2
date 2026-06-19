# Harness Real Skill Authoring Spike Closeout

Date: 2026-06-19
Branch: `main`

## 1. Summary

The runtime-file authoring spike succeeded.

A new spike bundle authored from the repo-native authoring docs was imported,
materialized, published, and run locally with a synthetic uploaded CSV through
the existing programmatic `input_files` path. The run staged the CSV under
`/input`, executed the bundle parser script, and produced `/output/result.json`.

This proves only the runtime-file authoring and execution chain for a small
general `deep_agent + tool_runtime_v1` skill. It does not prove clinical
correctness, weak-model readiness, Chart-QC authoring, PHI/case-context support,
or product UI upload behavior.

## 2. Bundle

Bundle path:

`storage/skill-templates/medication-table-file-check-spike-v1/`

Files:

- `skill.pkg.json`
- `SKILL.md`
- `references/output_contract.md`
- `scripts/parse_medication_table.py`
- `examples/synthetic-medication-table.csv`

Data:

- synthetic CSV only;
- no patient identifiers;
- no PHI.

Static checks:

```text
validate_skill_package.py: ok=true, errors=0, warnings=0
parser script smoke: ok=true, overall_status=needs_review
```

Initial authoring bug fixed:

- `scripts/parse_medication_table.py` originally used
  `from __future__ import annotations`; compatibility scanner rejected it as
  `disallowed_import:__future__`.
- This was a scanner allowlist bug, not an authoring rule. `__future__` is a
  Python compiler directive, so the scanner now allows it and the spike parser
  keeps the import.
- The full lifecycle run below happened before this scanner fix, when the
  parser import had been temporarily removed. After the fix, the current bundle
  was re-validated with the static package validator and parser smoke test, but
  the full lifecycle was not re-run.

## 3. Lifecycle Evidence

Local dev stack:

- `doctor-local-stack.sh`: ready
- backend, frontend, PostgreSQL, Redis, Qdrant, review worker, KB worker,
  scheduler, sandbox build worker: running
- DB sentinel: `病历质控0603` published

Package/import:

```text
package_id: c55504ce-da10-4275-97f7-a58161a72792
skill_id: 915bdd35-c488-41e9-b5fe-a50e036f60d0
version_id: 6387e29a-32ec-4134-b0be-beca93232996
skill_status: published
runtime_mode: deep_agent
execution_protocol: tool_runtime_v1
runtime_status: ready
bundle_status: ready
tool_runtime_tools_json: null
```

Publish warning:

```text
该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持
```

This warning is not relevant for this file-only spike, but it is a product
messaging gap: file-only `deep_agent` skills should not be told they are missing
KB evidence by default.

Launch contract observed after publish:

```json
{
  "mode": "chat",
  "result_surface": "chat_session",
  "runner_scope": "general",
  "accepts_file_types": [],
  "requires_upload": false
}
```

Attribution:

- Programmatic runtime files work through `input_files`.
- Product UI upload exposure is not proven here. The inferred
  `launch_contract` is chat/general and does not advertise upload.
- This is a UI/authoring declaration gap, not proof that the runtime cannot
  process files.

## 4. Run Evidence

Runtime file:

```text
runtime_file_id: 0e5d6683-7eef-4514-ac6f-ec1f15a665a9
file name: synthetic-medication-table.csv
```

Run:

```text
run_id: d6c7fd2d-d3a1-4aff-8f0e-78ac7a967438
run_status: success
error_stage: null
error_text: null
warnings: []
artifact: /Users/ryan/.yxdp2/storage/artifacts/d6c7fd2d-d3a1-4aff-8f0e-78ac7a967438/result.json
```

Trace steps:

1. `list_files(path="/input")`
   - result included `synthetic-medication-table.csv`
2. `execute_command`
   - command:
     `python3 /skill/scripts/parse_medication_table.py --input /input/synthetic-medication-table.csv --output /output/result.json`
   - exit code: `0`
   - stdout reported `overall_status=needs_review`
3. `read_file(path="/output/result.json")`
   - result file was readable by the agent

Result shape:

```text
schema_version: medication_table_file_check_spike_v1
input_file_summary.row_count: 3
recognized_columns: dose_strength, drug_name, frequency, route, start_or_duration
row_issues: 1
overall_status: needs_review
row_reference.source_type: runtime_file_row
```

No platform Evidence Tokens were created or expected. Row references are input
file row references only.

## 5. Source Reads / Authoring Doc Gaps

The spike required backend source reads for lifecycle execution details not yet
fully covered by authoring docs:

1. Local package import/materialize API/service path
   - Need: how to programmatically import a local bundle and materialize it.
   - Source read: `backend/app/api/v1/skills.py`,
     `backend/app/services/local_skill_package_service.py`.
   - Gap: authoring docs explain package fields, not the local lifecycle
     operation path.

2. Runtime-file run path
   - Need: how to run a general skill with `input_files`.
   - Source read: `backend/app/services/skill_run_router_service.py`,
     `backend/app/services/general_task_service.py`.
   - Gap: `RUNTIME_FILES.md` describes runtime behavior but not the concrete
     programmatic run entrypoint.

3. Upload/file row creation
   - Need: how to create a visible local file record for a synthetic CSV.
   - Source read: `backend/app/api/v1/files.py`,
     `backend/app/services/upload_service.py`.
   - Gap: authoring docs do not describe how spike/test files are uploaded or
     referenced by `input_files`.

4. Compatibility scanner script allowlist
   - Need: why a valid-looking Python script made the package incompatible.
   - Source/read evidence: compatibility report showed
     `disallowed_import:__future__`.
   - Fix: allow `__future__` in the scanner instead of telling authors to
     avoid standard Python future imports.

## 6. Conclusions

What worked:

- `deep_agent_bundle + tool_runtime_v1` can run with synthetic uploaded CSV
  files via programmatic `input_files`.
- `/input` staging works.
- Bundle scripts can parse `/input` files and write `/output/result.json`.
- The current static validator accepts this no-host-tool runtime-file bundle.
- This is one local run (`N=1`); the deterministic parser lowers risk, but this
  should not be read as broad runtime-file authoring coverage.

What remains a gap:

- Product UI upload affordance is not driven by this bundle's
  `skill.pkg.json`; publish inferred a chat/general launch contract.
- Authoring docs do not yet provide a concise lifecycle recipe for
  import/materialize/publish/run with `input_files`.
- Publish warning copy still assumes missing KB docs are a problem, even for a
  file-only skill.

Decision:

- Keep the spike bundle for now as an observed runtime-file authoring example,
  with `spike` in its name.
- Do not promote it to a product skill.
- The next narrow follow-up should be documentation, not a broad platform
  framework:
  - add a runtime-file lifecycle mini-walkthrough, or
  - patch `RUNTIME_FILES.md` with a "programmatic input_files smoke" section,
    including the launch-contract/UI attribution boundary.
