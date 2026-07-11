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
8. Read `CHART_QC_AUTHORING.md` for inpatient medical-record quality skills.
9. Read `ECL_RETIREMENT_MATRIX.md` before claiming Evidence Token or
   required-check coverage replaces ECL.
10. Treat the PPI walkthrough as an observed working pattern, not a blanket
   recommendation.
11. If the skill can bind platform KB documents, target `search_skill_kb +
   Evidence Token` as the architecture-preferred path. A local synthetic
   real-KB/LLM smoke has proven the mechanical path; still run skill-specific
   smoke before deployment.
12. If the skill must ship frozen/offline bundle assets, use the PPI-style
   bundle-local path and mark the caveat.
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

Use `storage/skill-templates/search-kb-evidence-token-demo-v1/` as the minimal
worked example. Its tests mock the KB payload, and Stage 1 additionally proved
the same path with a local synthetic KB document, real platform binding/search,
real LLM run, token minting, and finalizer expansion. Treat that as an observed
local worked example, not as production-default maturity for every skill.

## Today’s Proven PPI Fallback

The only production-backed PPI KB path today is still the PPI-style
bundle-local pattern. Use it when a skill must carry frozen/offline assets or
when you need a proven PPI-like working path before the platform-KB path has a
real smoke for that skill.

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

## Chart-QC Is A Separate Family

For inpatient medical-record quality skills, do not start from the PPI
`deep_agent_bundle` pattern. Read `CHART_QC_AUTHORING.md` and use the
clinical-method-bundle path: `section_schema + facts_contract +
report_template + clinical_case` runtime adapter.

## Bundle-Local Pattern

PPI v2 remains the observed working example for frozen/offline bundle-local
assets:

```text
bundle_assets
  -> /skill/scripts/*
  -> execute_command
  -> bundle-local references, rules, or SQLite
```

That path is still valid when the skill must ship its own KB/rules, but it does
not mint Evidence Tokens or use platform `search_skill_kb`.

## What This First Checkpoint Does Not Improve

The static weak-readiness checker improves authoring discipline, but it is not
a model benchmark. Real weak-model execution still requires runtime smokes and
model-specific evaluation before deployment.

Evidence Token and required-check coverage do not globally retire ECL. Use the
decision matrix in `ECL_RETIREMENT_MATRIX.md` to decide which risks are
structurally covered and which still need ECL or another verifier.
