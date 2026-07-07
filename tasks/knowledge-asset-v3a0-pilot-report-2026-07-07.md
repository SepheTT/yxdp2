# Knowledge asset v3a-0 pilot report

- Status: GO
- Fixture validation errors: 0
- Direct DDI engine finding count: 1
- Direct DDI rule ids: v3a0_ppi_ddi_clopidogrel_omeprazole_v3a0_rule
- Source/RAG candidate count: 3

## Routing

- `ppi_ddi_clopidogrel_omeprazole_v3a0` -> `hard_rule` / `hard_finding`
- `ppi_conditional_bleeding_risk_v3a0` -> `fact_gap` / `checklist_or_insufficient_info`
  - missing_facts: patient.diagnoses, patient.gi_bleeding_history
- `ppi_long_term_reassessment_v3a0` -> `source_rag` / `grounded_answer`
- `ppi_high_risk_factor_definition_v3a0` -> `source_rag` / `grounded_answer`

## Notes

- v3a-0 uses fixture JSON only; no permanent DDL or registry.
- DB-backed DDI smoke is covered by `backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection.KnowledgeAssetV3a0DdiDbSmokeTests`.
- PPI deterministic engine can emit hard findings (`finding_type=issue`) but not first-class checklist/fact_gap results yet.

## Verification

- `backend.tests.unit.test_knowledge_asset_v3a0_schema backend.tests.unit.test_knowledge_asset_v3a0_routing backend.tests.unit.test_knowledge_asset_v3a0_source_rag backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection`: passed, 16 tests.
- `KnowledgeAssetV3a0DdiDbSmokeTests`: executed against a temporary PostgreSQL schema and passed.
- `PpiDdiCompatibilityDistillationTests.test_omeprazole_with_clopidogrel_triggers_high_dedicated_rule`: passed.
