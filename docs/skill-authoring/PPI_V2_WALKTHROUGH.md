# PPI v2 Walkthrough

This walkthrough points to the real PPI v2 bundle. It does not copy the bundle
into a new example directory, because copied examples drift.

## Real Files

- `storage/skill-templates/ppi-single-agentic-v2/skill.pkg.json`
- `storage/skill-templates/ppi-single-agentic-v2/SKILL.md`
- `storage/skill-templates/ppi-single-agentic-v2/references/output_contract.md`
- `storage/skill-templates/ppi-single-agentic-v2/references/required_checks.json`
- `storage/skill-templates/ppi-single-agentic-v2/scripts/ppi_review_tools.py`
- `storage/skill-templates/ppi-single-agentic-v2/references/ppi_distilled_kb.sqlite`

## What PPI v2 Actually Uses

PPI v2 is a `deep_agent_bundle` with:

```json
{
  "suggested_runtime_mode": "deep_agent",
  "suggested_execution_protocol": "tool_runtime_v1"
}
```

It does not declare `tool_runtime_tools`.

The KB evidence path is:

```text
execute_command
  -> python /skill/scripts/ppi_review_tools.py search-kb
  -> local SQLite in /skill/references/ppi_distilled_kb.sqlite
  -> lead
  -> resolve-lead
  -> source-backed evidence fields
```

`search-kb` returns a lead. A lead is not citeable evidence. `resolve-lead`
turns the lead into evidence that the finding can cite.

## What PPI v2 Does Not Demonstrate

PPI v2 does not demonstrate:

- `search_skill_kb` host tool
- Evidence Token
- `read_case_context`
- runtime uploaded PDF/Excel/CSV/SQLite files
- Chart-QC authoring

Do not rewrite PPI v2 into a fake example that claims those capabilities.

## Essential Patterns

These patterns are worth copying into similar bundle-local skills:

- Keep deterministic domain logic in `/skill/scripts`.
- Keep bundle-local reference assets under `/skill/references`.
- Tell the agent exactly which script commands exist.
- Distinguish discovery leads from citeable evidence.
- Add observe-only required checks for necessary tool invocations.
- Write a precise `output_contract.md`.

## Incidental PPI Details

These are PPI-specific and should not become global contract rules:

- PPI-specific dimensions such as indication, DDI, dose regimen, and
  administration.
- `ppi_distilled_kb.sqlite` schema.
- `lead_id` hashing scheme.
- ECL-specific PPI evidence convergence config.

