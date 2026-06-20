# Runtime Files Contract

This is the authoring contract for user-uploaded files in
`deep_agent_bundle + tool_runtime_v1` skills.

It documents existing runtime behavior. It does not add a new manifest field or
new tool.

## What Works Today

When a run supplies `input_files` / `runtime_file_ids`, the backend resolves
those file ids with visibility checks and stages the reachable files into the
sandbox `/input` directory.

Inside the skill runtime:

- `/input` is read-only.
- Runtime files appear as `/input/<display-name>`.
- If a runtime file name collides with a bound KB file name, the staged runtime
  file gets a file-id suffix such as `data_bbbb2222.csv`.
- The prompt lists visible `/input/...` files and marks user-uploaded runtime
  files with `[用户上传]`.
- `read_file` can read `/input`, `/skill`, `/work`, `/output`, and `/tmp`.
- `execute_command` can run bundle scripts that read `/input/...`.
- `write_file` can write `/work`, `/output`, and `/tmp`; it must not write
  `/input` or `/skill`.

For uploaded PDFs, the runtime may also export a parsed text sidecar beside the
PDF as `/input/<stem>.parsed.txt` when the file has searchable parsed chunks.
This sidecar is opportunistic: authoring instructions may use it when present,
but must not assume every PDF has it.

## Practical Authoring Pattern

For CSV, Excel, SQLite, JSON, or PDF inputs, put deterministic parsing in
`/skill/scripts` and call it with explicit `/input/...` paths:

```text
python3 /skill/scripts/parse_input.py --input /input/upload.xlsx --out /work/normalized.json
```

Then use `/work` for intermediate normalized data and `/output` for final user
artifacts.

For large text files, use `read_file(path, offset, max_chars)` instead of
reading the entire file repeatedly. For binary formats, prefer a bundle script
through `execute_command`.

## Declaring Required Runtime Files

Runtime-file bundles should declare their file requirement in
`skill.pkg.json.launch_contract`. Do not create a parallel `input_contract`
field for uploaded runtime files.

`authoring_contract.data_sources` is descriptive authoring metadata. It can say
that a skill conceptually uses runtime files, but it does not by itself create
upload UI, accepted file types, or backend preflight. Put executable upload
requirements in `launch_contract`.

The checked-in `ppi-prescription-table-review-v1` bundle is the first real
runtime-file example that uses this executable `launch_contract` path.

Minimal Excel example:

```json
{
  "launch_contract": {
    "mode": "job",
    "result_surface": "artifact_preview",
    "runner_scope": "general",
    "requires_upload": true,
    "accepts_file_types": ["xlsx"],
    "max_files_per_run": 1,
    "max_file_size_mb": 50,
    "needs_case_pdf": false
  }
}
```

Local materialize normalizes this into `skill_versions.launch_contract_json`.
Runtime preflight uses the same contract before queueing or LLM execution:

- `requires_upload: true` with no `input_files` fails before the run starts.
- `accepts_file_types` rejects mismatched extensions.
- `max_files_per_run` and `max_file_size_mb` reject oversized runs/files.

## Programmatic input_files smoke

This is a local smoke path for authors and reviewers. It proves that a
runtime-file skill can be imported, published, and run with a synthetic uploaded
file. It is not product UI upload validation.

Use synthetic/no-PHI files for this smoke.

1. Create or reuse a `deep_agent_bundle + tool_runtime_v1` bundle.
2. Run the static validator:

   ```bash
   PYTHONPATH=backend python3 docs/skill-authoring/validator/validate_skill_package.py \
     storage/skill-templates/<bundle-dir>
   ```

3. Import the local package through the existing package endpoint or service:
   - API: `POST /api/v1/skills/packages/import-local`
   - service: `import_local_skill_package`
4. Materialize the package:
   - API: `POST /api/v1/skills/packages/{package_id}/materialize`
   - service: `materialize_local_skill_package`
5. Publish the materialized version through the existing skill publish path and
   confirm the published version has `runtime_status=ready`.
6. Create one synthetic upload file record:
   - API: `POST /api/v1/files`
   - service: `save_uploaded_files`
7. Run the skill with the file id through the programmatic `input_files` path:
   - API: `POST /api/v1/skill-runs`
   - route/service path: `skill_run_router_service` -> `run_skill_sync`
   - direct local smoke helper path, when used in tests or one-off spikes:
     `run_skill_sync(..., runtime_file_ids=[...])`
8. Inspect trace and artifact evidence:
   - trace includes `list_files(path="/input")`;
   - trace shows `execute_command` or `read_file` consuming `/input/<file>`;
   - `/output/result.json` exists as the final artifact.

For deterministic parser skills that must produce a final file, declare that
file in `skill.pkg.json.output_artifact_contract` as well as documenting its
shape in `references/output_contract.md`. For example:

```json
{
  "output_artifact_contract": {
    "schema_version": "output_artifact_contract_v1",
    "required_artifacts": [{"path": "result.json"}]
  }
}
```

Without this executable artifact contract, a model can return text without
writing the expected `/output/...` file and the platform may not know that the
deterministic parser path was skipped.

If the programmatic `input_files` path works but the product UI does not show an
upload button, classify that as a UI gap. If the run starts without required
files, classify that as a missing or invalid `launch_contract` declaration. It
is not proof that the runtime cannot process files.

Uploaded file rows are not platform Evidence Tokens. If a result needs
platform KB evidence, use the KB evidence path instead of treating file rows as
`evidence_token_id` values.

## What This Is Not

Runtime uploaded files are not platform KB evidence by themselves. If the final
`result.json` needs citable KB evidence, use `search_skill_kb + Evidence Token`
or a bundle-local evidence mechanism documented in the skill.

Runtime uploaded files also do not expose arbitrary database views, arbitrary
SQL, or real PHI case context. Those are separate data-source families.

## Code Anchors

- `backend/app/services/general_task_service.py`:
  `_resolve_runtime_files_with_warnings`, `run_skill_sync`
- `backend/app/services/launch_input_validator.py`:
  `validate_launch_input_files`
- `backend/app/services/general_agent_runtime_service.py`:
  `stage_input_files`, `_stage_file_list`, `_export_parsed_text_for_pdfs`
- `backend/app/services/deep_agent_tool_runtime_service.py`:
  `_build_tool_runtime_prompt`, `_dispatch_sandbox_tool`
- `backend/app/services/local_skill_package_service.py`:
  `import_local_skill_package`, `materialize_local_skill_package`
- `backend/app/services/upload_service.py`:
  `save_uploaded_files`
- `backend/app/api/v1/skills.py`:
  `import_local_package`, `materialize_skill_package_item`
- `backend/app/api/v1/files.py`:
  `upload_files`
