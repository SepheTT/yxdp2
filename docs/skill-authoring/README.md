# Skill Authoring Map

This directory is the first, deliberately small authoring map for strong LLMs
that create or modify yxdp2 skills.

It is not a full authoring platform, not a validator, and not a runtime
guarantee. It is a code-anchored map of what is real today, what is supported
but not demonstrated by a real bundle, and what is still future work.

## Start Here

If you are authoring a new `tool_runtime_v1` deep-agent skill:

1. Read `CAPABILITIES.md`.
2. Read `DATA_SOURCES.md`.
3. Read `PPI_V2_WALKTHROUGH.md`.
4. Read `SEARCH_KB_EVIDENCE_TOKEN_WALKTHROUGH.md`.
5. Read `RUNTIME_FILES.md` if the skill accepts uploaded files.
6. Treat the PPI walkthrough as an observed working pattern, not a blanket
   recommendation.
7. If the skill can bind platform KB documents, use `search_skill_kb +
   Evidence Token` as the preferred authoring path.
8. If the skill must ship frozen/offline bundle assets, use the PPI-style
   bundle-local path and mark the caveat.
9. Do not assume `future_needed` capabilities exist.

## Today’s Executable Default

For a new `deep_agent_bundle + tool_runtime_v1` skill that needs platform KB
evidence, the preferred path is now demonstrated by the minimal demo bundle:

```text
tool_runtime_tools: ["search_skill_kb"]
  -> search_skill_kb
  -> evidence_token_id
  -> token-only evidence[]
  -> platform Evidence Token finalizer
```

Use `storage/skill-templates/search-kb-evidence-token-demo-v1/` as the minimal
worked example.

## Uploaded Runtime Files

For skills that accept uploaded PDF, Excel, CSV, SQLite, JSON, or other files,
the current authoring contract is:

```text
input_files / runtime_file_ids
  -> runtime resolves visible files
  -> files are staged read-only under /input
  -> bundle scripts or read_file consume /input/<name>
  -> normalized intermediates go to /work
  -> final artifacts go to /output
```

See `RUNTIME_FILES.md` for exact boundaries.

## Bundle-Local Fallback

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

This checkpoint improves the strong-LLM authoring map. It does not yet improve
weak-LLM execution stability. That requires real worked examples, runtime
smokes, prompt/contract iteration, and model-specific evaluation in later
checkpoints.
