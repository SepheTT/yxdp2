# Knowledge Asset v3a-1b0 Source Audit

- status: `ok`
- writes_db: `false`

## Candidates

| candidate | exists | kind | target | raw_count | unit | authoritative | notes |
| --- | --- | --- | --- | ---: | --- | --- | --- |
| clinical_dictionaries_json | true | json_dir | structured_dictionary | 186 | json_top_level_entry | true | source_of_truth_named_by_build_ppi_distilled_kb, dir_file_count:14 |
| ppi_single_agentic_sqlite | true | sqlite | derived_reference | 449 | sqlite_table_row | false | derived_from_clinical_dictionaries_json, table_counts:{"administration_constraints":6,"conditional_indications":1,"ddi_interactions":36,"dose_regimens":25,"drug_aliases":118,"evidence_refs":241,"indication_concepts":17,"metadata":3,"negative_boundaries":2} |
| distilled_discussion_markdown | false | markdown | not_authoritative | 0 | unknown | false | discussion_document_not_confirmed_source_schema, source_missing |
| scratchpad_491_dump | false | markdown | text_record全集 | 0 | unknown | false | local_dump_may_not_exist_in_repo, source_missing |
| db_collection_39b67e70 | false | db_collection | text_record全集 | 0 | unknown | false | db_read_optional_not_required_for_zero_write_probe, source_missing |

## Notes

- T0 reports raw record counts only. Canonical record counts are produced by T1 adapter probe.
- PostgreSQL writes are out of scope for v3a-1b0.
