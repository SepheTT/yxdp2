# Knowledge Asset v3a-1b0 Adapter Probe

- source_authority: `ppi_table_batch_v1_clinical_dictionaries`
- source_manifest_id: `sha256:2c9cd7300523947c3d3b447348eafe56cb909a2425c4a6cc1fdfc553fa25b3ce`
- source_sha256: `sha256:d7767f6de938e429227233c4be89cf5fbe30e72cbe1ca88b2abfbb5aafd50a3b`
- schema_fingerprint: `sha256:5de4e6b07b5a7edb044283cdaf0fc8ed6bbe247213853aecc1a20c864f50b9af`
- writes_db: `false`
- canonical_record_count: `186`
- source_ref_coverage: `0.5108`
- quote_text_coverage: `0.5108`
- stable_item_key_collision_count: `0`
- degraded_identity_count: `0`

## Item Types

- `admin`: 6
- `conditional_indication`: 21
- `ddi`: 36
- `definition`: 80
- `dose`: 36
- `policy_constraint`: 2
- `recommendation`: 5

## Per-File Source Ref Coverage

- `administration_constraints.json`: 6/6 (1.0)
- `conditional_indications.json`: 1/1 (1.0)
- `ddi_catalog.json`: 36/36 (1.0)
- `dose_regimens.json`: 25/25 (1.0)
- `dose_table.json`: 0/7 (0.0)
- `drug_classes.json`: 0/10 (0.0)
- `drug_master.json`: 0/26 (0.0)
- `gastroprotection_risk_model.json`: 5/9 (0.5556)
- `hp_eradication_regimens.json`: 4/4 (1.0)
- `indication_concepts.json`: 0/17 (0.0)
- `negative_boundaries.json`: 2/2 (1.0)
- `special_population_flags.json`: 0/27 (0.0)
- `special_population_guidance.json`: 5/5 (1.0)
- `sup_risk_factors.json`: 11/11 (1.0)

## Skipped / Unimportable

- `missing_source_refs`: 91

## Notes

- T1 reports canonical record counts produced by the adapter.
- v3a-1b0 still does not import records into PostgreSQL.
