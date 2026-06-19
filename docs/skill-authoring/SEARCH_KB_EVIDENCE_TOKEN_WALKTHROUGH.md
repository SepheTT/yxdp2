# Search KB + Evidence Token Walkthrough

This walkthrough points to the minimal real bundle example:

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

## Real Files

- `storage/skill-templates/search-kb-evidence-token-demo-v1/skill.pkg.json`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/SKILL.md`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/references/output_contract.md`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/tests/fixtures/token_only_result.json`

## Authoring Rule

For new platform-KB skills, prefer this pattern once the skill can bind platform
KB documents:

```text
search_skill_kb
  -> evidence_token_id
  -> final evidence item contains token only
  -> platform finalizer expands canonical source fields
```

If platform KB binding is not available or the skill must ship fully offline
assets, use the PPI bundle-local path and mark the caveat.

