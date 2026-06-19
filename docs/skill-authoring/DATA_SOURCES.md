# Skill Authoring Data Sources

This file separates data sources that have actually worked in a real PPI v2
bundle from data sources that runtime code supports but PPI v2 does not
demonstrate.

## Observed Working In PPI v2

### `bundle_assets.local_sqlite`

PPI v2 ships a bundle-local SQLite database:

```text
storage/skill-templates/ppi-single-agentic-v2/references/ppi_distilled_kb.sqlite
```

The agent does not query this database directly. It calls:

```text
python /skill/scripts/ppi_review_tools.py ...
```

The script implements `search-kb`, `resolve-lead`, and deterministic PPI query
subcommands. This is executable today.

### `bundle_assets.scripts`

Bundle scripts live under `/skill/scripts` in the sandbox. PPI v2 uses
`ppi_review_tools.py` as its primary deterministic tool surface.

### `sandbox_files.work_output`

`tool_runtime_v1` exposes sandbox files through `read_file`, `write_file`,
`list_files`, and `execute_command`.

## Platform KB Path

### `platform_references.search_skill_kb`

Runtime supports a host `search_skill_kb` tool when a skill declares it through
`tool_runtime_tools`. PPI v2 does not declare that host tool, but
`search-kb-evidence-token-demo-v1` now demonstrates the minimal authoring
pattern. Unit tests cover mocked payload plumbing, and Stage 1 proved a local
synthetic real-KB/LLM run with platform binding/search, token minting, and
finalizer expansion. This is the architecture-preferred platform-KB direction
when the target environment can enable Evidence Tokens and bind searchable KB
documents, but it still needs a production-backed or skill-specific smoke
before being treated as that skill's default.

### `case_context.synthetic_snapshot`

Runtime supports a flag-gated `read_case_context` tool over a supplied
`case_context_snapshot`. This first authoring checkpoint does not make it a
real PHI/bound-case data source.

### `runtime_files.pdf_excel_csv_sqlite`

Runtime uploaded files are supported for `tool_runtime_v1` and are staged
read-only under `/input`. They are conditional because a run must actually
provide `input_files` / `runtime_file_ids`, and binary formats usually need
bundle scripts to parse them. See `RUNTIME_FILES.md`.

## Future Needed

### `tables.views`

Database tables or views are not exposed as a `tool_runtime_v1` authoring
contract in this checkpoint.

### `chart_qc_documents`

Chart-QC belongs to a different skill family. Use the platform-native
`clinical_method_bundle` path with `section_schema`, `facts_contract`,
`report_template`, and `clinical_case` runtime adapter. See
`CHART_QC_AUTHORING.md`.

### `case_facts_as_evidence`

Case facts cannot yet be used as platform-authored `evidence[]` entries. That
requires Case Evidence Token or a similar future mechanism.

## Practical Default

If you need platform-governed KB evidence, target
`platform_references.search_skill_kb` with token-only final evidence and verify
it with a real-KB smoke for that skill.

If you need the proven PPI path today, use `bundle_assets.local_sqlite` /
bundle scripts and document that it is a bundle-local workaround rather than the
centralized evidence-governed path.
