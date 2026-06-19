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
4. Treat the PPI walkthrough as an observed working pattern, not a blanket
   recommendation.
5. If you need KB evidence today, the executable default is the PPI-style
   bundle-local path. Mark it as `current_default_with_caveat`.
6. Treat `search_skill_kb + Evidence Token` as the architecture-preferred
   direction, but do not use it as the default production pattern until a real
   worked example exists.
7. Do not assume `future_needed` capabilities exist.

## Today’s Executable Default

For a new `deep_agent_bundle + tool_runtime_v1` skill that needs KB evidence
right now, the only real bundle path demonstrated end to end is:

```text
bundle_assets
  -> /skill/scripts/*
  -> execute_command
  -> bundle-local references, rules, or SQLite
```

This is how PPI v2 works. It is useful and executable, but it is also a
bundle-local workaround/offline-asset pattern. It does not mint Evidence Tokens
and does not use platform `search_skill_kb`.

## Preferred Direction, Not Yet the Default

The platform evidence direction is:

```text
search_skill_kb
  -> Evidence Token
  -> platform-authored final evidence fields
```

Runtime support exists, but this directory intentionally does not pretend PPI
v2 demonstrates that path. A future checkpoint must add a real worked example
before this becomes the default authoring path.

## What This First Checkpoint Does Not Improve

This checkpoint improves the strong-LLM authoring map. It does not yet improve
weak-LLM execution stability. That requires real worked examples, runtime
smokes, prompt/contract iteration, and model-specific evaluation in later
checkpoints.

