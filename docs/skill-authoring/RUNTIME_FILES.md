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

## What This Is Not

Runtime uploaded files are not platform KB evidence by themselves. If the final
`result.json` needs citable KB evidence, use `search_skill_kb + Evidence Token`
or a bundle-local evidence mechanism documented in the skill.

Runtime uploaded files also do not expose arbitrary database views, arbitrary
SQL, or real PHI case context. Those are separate data-source families.

## Code Anchors

- `backend/app/services/general_task_service.py`:
  `_resolve_runtime_files_with_warnings`
- `backend/app/services/general_agent_runtime_service.py`:
  `stage_input_files`, `_stage_file_list`, `_export_parsed_text_for_pdfs`
- `backend/app/services/deep_agent_tool_runtime_service.py`:
  `_build_tool_runtime_prompt`, `_dispatch_sandbox_tool`
