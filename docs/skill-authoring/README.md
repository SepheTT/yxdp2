# Skill Authoring Map

This directory is the single documentation entry point for repo-development-time
skill authoring by strong LLMs (Codex / Claude) that create or modify yxdp2 skills.

It is not a full authoring platform, not a validator, and not a runtime
guarantee. It is a code-anchored map of what is real today, what is supported
but not demonstrated by a real bundle, and what is still future work.

## Start Here (all skill families)

For ANY task that creates, modifies, migrates, evaluates or wires a skill:

1. Read [SKILL_CREATION_PROTOCOL.md](SKILL_CREATION_PROTOCOL.md) — the
   family-agnostic creation discipline (intake → track routing → inventory →
   wiring plan → user confirmation → implement & verify).
2. Use [SKILL_CAPABILITY_SOURCES.md](SKILL_CAPABILITY_SOURCES.md) to navigate
   to the live fact sources (registries, APIs, directories). The index is
   navigation only; code, APIs and assets are the facts.
3. Only after the target family is selected, read the matching family-specific
   guide below (walkthroughs and family docs are samples or track guides — they
   do not define platform-default architecture).

Boundaries:

- `CAPABILITIES.md` is a historical authoring checkpoint snapshot covering part
  of the families (primarily the `tool_runtime_v1` harness track). Its `status`
  / `recommendation` values are candidate hints only — always re-verify against
  the live owners and the current environment before relying on them.
- Do not create a parallel `docs/skill-platform/` tree, and do not copy
  `CAPABILITIES.md` enumerations or status values into the source index.

## Start Here (tool_runtime_v1 family)

If you are authoring a new `tool_runtime_v1` deep-agent skill:

1. Read `CAPABILITIES.md`.
2. Read `DATA_SOURCES.md`.
3. Read `SKILL_PKG_REFERENCE.md` before copying `skill.pkg.json` fields from
   an example bundle.
4. Read `PPI_V2_WALKTHROUGH.md`.
5. Read `SEARCH_KB_EVIDENCE_TOKEN_WALKTHROUGH.md`.
6. Read `RUNTIME_FILES.md` if the skill accepts uploaded files; declare the
   requirement in `skill.pkg.json.launch_contract`, then use its
   `Programmatic input_files smoke` section to verify local `/input` staging.
7. Read `WEAK_LLM_EXECUTION.md` before claiming a skill is weak-model ready.
8. Read `PPI_V2_WALKTHROUGH.md` for current generic workflow/checker owners.
9. Read `ECL_RETIREMENT_MATRIX.md` before claiming Evidence Token or
   required-check coverage replaces ECL.
10. Use current general_skill and general_workflow_v2 families. Business methods live in user skills.
11. Verify platform KB access against the current tool owner and selected runtime.
12. Code execution and file generation use the current execution sandbox.
13. Do not assume `future_needed` capabilities exist.

## Architecture-Preferred KB Path

For a new `deep_agent_bundle + tool_runtime_v1` skill that needs platform KB
evidence, the platform direction is:

```text
tool_runtime_tools: ["search_skill_kb"]
  -> search_skill_kb
  -> evidence_token_id
  -> token-only evidence[]
  -> platform Evidence Token finalizer
```

The current host implementation is anchored in `tool_runtime/search_skill_kb_tool.py`
and `tool_runtime/evidence_tokens.py`. Verify bindings and source delivery in the selected environment.

## Uploaded Runtime Files

For skills that accept uploaded PDF, Excel, CSV, SQLite, JSON, or other files,
the current authoring contract is:

```text
input_files / runtime_file_ids
  <- required by skill.pkg.json.launch_contract when the skill needs uploads
  -> runtime resolves visible files
  -> files are staged read-only under /input
  -> bundle scripts or read_file consume /input/<name>
  -> normalized intermediates go to /work
  -> final artifacts go to /output
```

See `RUNTIME_FILES.md` for exact boundaries.
For local authoring verification, follow its `Programmatic input_files smoke`
section. That smoke validates programmatic `input_files` staging, not product
UI upload affordances.

## Workflow and Encounter Skills

Use generic workflow v2 and check_runner for batches. Encounter input, current trial approvals
and patient-record report owners remain independent of the retired clinical method packages.
The old package creator, sandbox trial, publishing allowlist and clinical-case runner are removed.

## What This First Checkpoint Does Not Improve

The static weak-readiness checker improves authoring discipline, but it is not
a model benchmark. Real weak-model execution still requires runtime smokes and
model-specific evaluation before deployment.

Evidence Token and required-check coverage do not globally retire ECL. Use the
decision matrix in `ECL_RETIREMENT_MATRIX.md` to decide which risks are
structurally covered and which still need ECL or another verifier.
