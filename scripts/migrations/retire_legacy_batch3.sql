-- Deploy only after removing old application code; take a database backup first.
-- No CASCADE: unexpected dependencies abort the transaction.
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP VIEW IF EXISTS v_nl_authoring_evidence_link_monitor;
DROP VIEW IF EXISTS v_nl_authoring_mapping_gaps;
DROP VIEW IF EXISTS v_nl_authoring_quality;
DROP TABLE IF EXISTS sandbox_runs;
DROP TABLE IF EXISTS case_structured_facts;
DROP TABLE IF EXISTS case_medical_record_maps;
DROP TABLE IF EXISTS nl_authoring_mapping_gaps;
DROP TABLE IF EXISTS catalog_load_events;
DROP TABLE IF EXISTS method_dryrun_runs;
DROP TABLE IF EXISTS chart_qc_consistency_gate_runs;
DROP TABLE IF EXISTS chart_qc_finding_cache;
COMMIT;
