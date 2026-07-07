# Knowledge Asset v3a-1b1 Import Report

This is structured dictionary staging, not the 491/497 text corpus.

- writes_db: `True`
- committed: `True`
- collection_id: `knowledge-v3a1b1-53e20ab65ca289df5d16349b`
- source_authority: `ppi_table_batch_v1_clinical_dictionaries`
- source_manifest_id: `sha256:53e20ab65ca289df5d16349b51aec5bb94c4e81f3e251a584aedc5d759d58bc2`
- canonical_record_count: `186`
- imported_item_count: `95`
- skipped_unimportable_count: `91`
- capsule_count: `269`
- max_execution_class: `{'support_only': 95}`
- item_review_status: `{'pending': 95}`
- capsule_review_status: `{'pending': 269}`
- rule_assets_inserted: `0`
- rule_collections_inserted: `0`

## Notes

- All imported items are staging material and must remain `support_only` until a later review/publish step.
- Records without complete source refs are excluded from DB rows and written to the unimportable report.
