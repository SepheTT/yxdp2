# Search KB + Evidence Token Walkthrough

This walkthrough points to the minimal bundle-shaped plumbing example:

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

Its tests mock the KB search payload. This walkthrough proves the declaration,
dispatch, token, and finalizer contract, not a full real-KB/LLM skill run.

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

Before treating it as the production default for a skill, run a real-KB smoke.
If platform KB binding is not available or the skill must ship fully offline
assets, use the PPI bundle-local path and mark the caveat.
