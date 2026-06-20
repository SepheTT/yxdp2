# skill.pkg.json Field Fate Reference

This reference explains what the current local skill-package path does with
`skill.pkg.json` fields. It is intentionally narrower than a full manifest
schema. Its job is to help a strong LLM author avoid copying fields from an
example bundle and assuming every field is a runtime knob.

Scope:

- Applies to local `deep_agent_bundle` packages with `SKILL.md` plus
  `skill.pkg.json`, especially `tool_runtime_v1` skills that use
  `search_skill_kb`.
- Describes the path through `materialize_local_skill_package`,
  `create_skill_from_markdown`, `_create_general_version`, `publish_version`,
  and `infer_launch_contract`.
- Does not define portable clinical-method package semantics, Chart-QC
  authoring, upload/file authoring, or a production deployment guarantee.

## Reading Rule

Treat each field as one of these fates:

- **Runtime control:** materialize or runtime consumes the value and it changes
  the created skill/version.
- **Server-owned:** the server computes or locks the value; author input is
  ignored or clamped.
- **Publish-inferred:** publish writes a fresh value from stored skill/version
  facts, not from this package field.
- **Static authoring metadata:** useful for humans, examples, or static
  validators, but not a runtime guarantee.

## Minimal Platform-KB Package

For the current platform-KB path, the load-bearing fields are:

```json
{
  "pack_format": "deep_agent_bundle",
  "entry": "SKILL.md",
  "suggested_runtime_mode": "deep_agent",
  "suggested_execution_protocol": "tool_runtime_v1",
  "tool_runtime_tools": ["search_skill_kb"],
  "agent_policy": {
    "max_steps": 12,
    "timeout_seconds": 300
  }
}
```

The skill still needs an explicit `SKILL.md` and
`references/output_contract.md`. When `search_skill_kb` is enabled, the final
`evidence[]` contract should be token-only: write
`provenance.evidence_token_id`, not hand-written quote/source fields.

## Field Fate Map

| Field | Fate | Consumed By | Author Guidance |
| --- | --- | --- | --- |
| `schema_version` | Static authoring metadata | Authoring docs/examples | Keep it for readability, but do not assume local materialize currently gates on it for generic deep-agent bundles. |
| `pack_format` | Package-classification control | Local package import/materialize helpers | Use `deep_agent_bundle` for this family. It helps the package layer classify the bundle; it is not a per-run execution knob. |
| `entry` | Static authoring metadata in this path | Static validators and examples | Keep `entry: "SKILL.md"`. The local materialize path still requires an actual `SKILL.md`; do not rely on arbitrary entry names. |
| `skill.skill_name` | Mostly static for local package materialize | Humans/examples; DB name comes from `SKILL.md` parsing and overrides | Keep it in sync with `SKILL.md`, but treat `SKILL.md` frontmatter/title as the source that matters for created skill name. |
| `skill.skill_code` | Static/validator fact for local package materialize | Static validator facts | Do not rely on it as the DB `skill_code` for the local materialize path unless a supported entrypoint explicitly maps it into creation overrides. Verify the DB row if exact code matters. |
| `suggested_runtime_mode` | Runtime control | `materialize_local_skill_package` -> `validate_runtime_override` | Set `deep_agent` for tool-runtime skills. If wrong, host tools will not be available. |
| `suggested_execution_protocol` | Runtime control | `materialize_local_skill_package` | Set `tool_runtime_v1` when using host tools. It is honored only with `runtime_mode=deep_agent`; otherwise the path falls back to `code_block_v1`. |
| `tool_runtime_tools` | Runtime control | `normalize_tool_runtime_tools` -> `_create_general_version` -> `tool_runtime_tools_json` | Declare tool names only, e.g. `["search_skill_kb"]`. Realm, access, and handlers are server-defined. Unsupported names fail closed. |
| `agent_policy.max_steps` | Runtime control, clamped | `_build_agent_policy` | This is a real author knob. Values are clamped to the server range. Keep weak-model workflows tight. |
| `agent_policy.timeout_seconds` | Runtime control, clamped | `_build_agent_policy` | This is a real author knob. Values are clamped to the server range. |
| `agent_policy.sandbox_image` | Server-owned | `_build_agent_policy` defaults | Do not treat this as author-controlled in local materialize. The server default is `skill-runtime:latest`. |
| `agent_policy.allowed_paths` | Server-owned | `_build_agent_policy` defaults | Do not widen paths in `skill.pkg.json`; local materialize uses server defaults. |
| `agent_policy.allow_code_execution` | Server-owned | `_build_agent_policy` | Computed from runtime mode and scripts; not an author override in this path. |
| `agent_policy.network_enabled` | Static/decorative in current local path | Not a whitelisted `_build_agent_policy` override | Do not rely on this field to grant or deny runtime network access. |
| `authoring_contract` | Static authoring metadata | Humans, docs, optional static tooling | Useful to explain data sources and output-contract files. It does not enforce runtime behavior by itself. |
| `launch_contract` | Runtime launch/input control for file skills | `materialize_local_skill_package` -> `_create_general_version` -> `launch_contract_json`; `publish_version` then calls `infer_launch_contract` and honors the explicit version contract | For runtime-file skills, declare upload requirements here. Use `runner_scope: "general"`, `requires_upload: true`, `accepts_file_types`, and size/count limits. This is the single author-controlled source for ordinary bundle file requirements. |
| `output_artifact_contract` | Runtime success control | `materialize_local_skill_package` -> `_create_general_version` -> `output_schema_json.output_artifact_contract`; `run_skill_sync` checks produced artifacts before writing success | Declare only required artifact paths such as `result.json`. This checks presence, not JSON schema or clinical correctness. |
| `evidence_convergence` | Runtime control if intentionally present | `materialize_local_skill_package` reparses `skill.pkg.json` and passes overrides | This is the ECL config. New platform-KB skills normally should not enable it casually; Evidence Token and ECL have separate scopes. |

## Common Copying Traps

- Do not invent a second input manifest for runtime files. Use
  `skill.pkg.json.launch_contract`; materialize normalizes it into the version
  `launch_contract_json`, and runtime preflight reads the same contract.
- Do not put invalid upload limits such as `max_files_per_run: 0` or
  `max_file_size_mb: 0`. Invalid contracts fail materialization instead of
  falling back silently.
- Do not copy `agent_policy.sandbox_image` or `network_enabled` as if they are
  author permissions. The current local path only lets authors tune the
  whitelisted budget fields (`max_steps`, `timeout_seconds`).
- Do not copy `skill.skill_code` as a guaranteed database identifier. Keep it
  useful for humans and static checks, but verify the materialized DB row if the
  exact code matters.
- Do not treat `authoring_contract` as enforcement. It is a map for authors,
  not a substitute for runtime gates or smoke tests.
- Do not assume `references/output_contract.md` makes a run fail when output is
  missing. If a deterministic skill must produce `/output/result.json`, also
  declare `output_artifact_contract.required_artifacts` in `skill.pkg.json`.

## Runtime Files And Upload Skills

For runtime-file skills, `skill.pkg.json.launch_contract` is the authoring
contract that tells the platform an upload is required before launch. Runtime
preflight fails before queueing/LLM when `requires_upload: true` and the run has
no `input_files`, or when the uploaded file violates the declared extension,
count, or size limits.

For upload/file skills, read `RUNTIME_FILES.md` and run a separate smoke before
promoting any package pattern to "default".

## Required Output Artifacts

For deterministic parser skills, `output_artifact_contract` is the minimal
runtime success gate. It answers only: did the run produce the required file?

```json
{
  "output_artifact_contract": {
    "schema_version": "output_artifact_contract_v1",
    "required_artifacts": [
      {"path": "result.json"}
    ]
  }
}
```

This is intentionally narrower than `references/output_contract.md`:

- `references/output_contract.md` documents the expected JSON/content shape for
  authors and reviewers;
- `output_artifact_contract` is executable and fail-closes a run that claims
  success without producing the declared artifact.

It does not validate medical correctness, count required checks, parse JSON
schema, or replace skill-specific validators.

## Static Tooling Boundary

`docs/skill-authoring/validator/validate_skill_package.py` and
`evaluate_weak_llm_readiness.py` read some `skill.pkg.json` fields for static
checks. That does not mean every field is consumed by runtime.

Use this reference to keep the distinction clear:

- validator/evaluator reads a field -> static authoring signal;
- materialize/publish/runtime reads a field -> runtime or lifecycle behavior.

## Code Anchors

Stable code anchors for this reference:

- `backend/app/services/local_skill_package_service.py`:
  `materialize_local_skill_package`
- `backend/app/services/github_import_service.py`: `_build_agent_policy`
- `backend/app/services/skill_service.py`: `_create_general_version`,
  `publish_version`
- `backend/app/services/launch_input_validator.py`:
  `validate_launch_input_files`
- `backend/app/services/launch_contract_service.py`:
  `infer_launch_contract`, `_normalise`
- `backend/app/services/output_artifact_contract_service.py`:
  `normalize_output_artifact_contract`, `missing_required_artifacts`
- `backend/app/services/general_task_service.py`:
  `_assert_required_output_artifacts`
- `backend/app/services/tool_runtime/tool_authority.py`:
  `normalize_tool_runtime_tools`, `SUPPORTED_TOOL_RUNTIME_HOST_TOOLS`
- `docs/skill-authoring/validator/validate_skill_package.py`:
  `validate_skill_package`
- `docs/skill-authoring/validator/evaluate_weak_llm_readiness.py`:
  `evaluate_weak_llm_readiness`
