# Drug Label / Guideline KB Q&A (authoring trial draft)

This is an authoring-trial draft `tool_runtime_v1` deep-agent skill. It answers
questions about the **usage**, **contraindications**, or **precautions** stated
in a drug label or clinical guideline, using the platform-governed evidence
path:

```text
tool_runtime_tools: ["search_skill_kb"]
  -> search_skill_kb
  -> evidence_token_id
  -> token-only evidence in /output/result.json
  -> platform Evidence Token finalizer expands canonical source fields
```

It is modeled on `storage/skill-templates/search-kb-evidence-token-demo-v1/`,
the minimal worked example for the platform-KB + Evidence Token path.

- It needs platform KB documents (drug labels / guidelines) bound to the skill
  at runtime; it does **not** ship a local SQLite KB.
- It does not claim medical correctness — it reports what the bound source
  document states.
- All example content is synthetic / public / no-PHI.

## Files

- `skill.pkg.json` — package manifest (deep_agent_bundle, tool_runtime_v1,
  declares `search_skill_kb`).
- `SKILL.md` — entry instructions and evidence contract.
- `references/output_contract.md` — full `/output/result.json` contract.
- `tests/fixtures/token_only_result.json` — token-only result fixture
  (`__TOKEN__` placeholder).

## Status

Draft only. Per the authoring docs, `search_skill_kb + Evidence Token` is the
architecture-preferred platform-KB path but not a production default — run a
skill-specific real-KB smoke before deployment.
