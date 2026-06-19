# Search KB + Evidence Token Walkthrough

This walkthrough points to the minimal bundle-shaped worked example:

```text
storage/skill-templates/search-kb-evidence-token-demo-v1/
```

## What It Demonstrates

- `deep_agent_bundle`
- `tool_runtime_v1`
- `tool_runtime_tools: ["search_skill_kb"]`
- token-only final `evidence[]`
- platform Evidence Token finalizer owns `quote_text`, `doc_title`, page, and
  provenance fields

Its unit tests still mock the KB search payload, but Stage 1 also ran the same
bundle through a local real-KB/LLM smoke:

- imported/materialized/published the bundle as a real skill;
- bound a synthetic searchable KB document to the skill;
- called `search_skill_kb` in a real `tool_runtime_v1` run;
- minted one Evidence Token;
- referenced that token from `/output/result.json`;
- let the platform finalizer expand canonical source fields.

This proves the platform-KB evidence path mechanically. It does not prove
medical correctness, weak-model execution quality, real-PHI handling, or ECL
retirement, and it should not be read as production-default maturity for every
skill.

## Real Files

- `storage/skill-templates/search-kb-evidence-token-demo-v1/skill.pkg.json`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/SKILL.md`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/references/output_contract.md`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/tests/fixtures/token_only_result.json`

## Authoring Rule

For new platform-KB skills, target this architecture once the skill can bind
platform KB documents:

```text
search_skill_kb
  -> evidence_token_id
  -> final evidence item contains token only
  -> platform finalizer expands canonical source fields
```

If platform KB binding is not available, the token flag is off, or the skill
must ship fully offline assets, use the PPI bundle-local path and mark the
caveat.
