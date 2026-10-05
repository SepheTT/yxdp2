-- Execute with psql -X -qAt against the local application database.
-- Only aggregate counts/statuses and whitelisted capability identities leave PG.
-- Never select inputs, outputs, args, result_preview, names, IDs or patient text.
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '30s';
SELECT jsonb_build_object('query','snapshot','at',transaction_timestamp(),
 'window_start',transaction_timestamp()-interval '7 days','database',current_database(),
 'sentinel_count',(SELECT count(*) FROM skills WHERE skill_code='chart_qc_0603'));

SELECT jsonb_build_object('query','runs','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT runtime_mode,execution_protocol,status,count(*) AS count,
 count(*) FILTER(WHERE agent_trace_json IS NOT NULL) AS agent_traces,
 count(*) FILTER(WHERE workflow_trace_json IS NOT NULL) AS workflow_traces
 FROM general_runs WHERE created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 GROUP BY 1,2,3 ORDER BY 1,2,3) t;

SELECT jsonb_build_object('query','llm','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT source_kind,task_name,status_code,coalesce(error_kind,'none') AS error_kind,count(*) AS count
 FROM llm_call_audit WHERE created_at>=transaction_timestamp()-interval '7 days'
 AND source_kind IN ('general_run','chat_session','agent_runtime_run')
 GROUP BY 1,2,3,4 ORDER BY 1,2,3,4) t;

SELECT jsonb_build_object('query','tools','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT s->>'tool' AS tool,coalesce(s->>'status','not_recorded') AS tool_status,r.status AS run_status,
 count(*) AS count,count(DISTINCT r.run_id) AS runs
 FROM general_runs r CROSS JOIN LATERAL jsonb_array_elements(
 CASE WHEN jsonb_typeof(r.agent_trace_json::jsonb->'steps')='array'
 THEN r.agent_trace_json::jsonb->'steps' ELSE '[]'::jsonb END) s
 WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 AND s->>'tool' IN ('patient_record_overview','patient_record_list_records','patient_record_search',
 'patient_record_read_original','patient_record_qa','patient_record_medication_list','search_skill_kb')
 GROUP BY 1,2,3 ORDER BY 1,2,3) t;

SELECT jsonb_build_object('query','prefetch','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT b->>'block_id' AS block,b->>'block_version' AS version,r.status AS run_status,
 count(*) AS count,count(DISTINCT r.run_id) AS runs,
 count(*) FILTER(WHERE (b->'coverage'->>'pending_count')::int>0) AS partial_count,
 sum((b->'coverage'->>'delivered_count')::int) AS delivered_items
 FROM general_runs r CROSS JOIN LATERAL jsonb_array_elements(
 CASE WHEN jsonb_typeof(r.agent_trace_json::jsonb->'steps')='array'
 THEN r.agent_trace_json::jsonb->'steps' ELSE '[]'::jsonb END) s
 CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(s->'blocks')='array'
 THEN s->'blocks' ELSE '[]'::jsonb END) b
 WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days' AND s->>'step'='material_prefetch'
 AND b->>'block_id' IN ('record.medications','record.basics','record.diagnoses','record.procedures',
 'record.key_labs','record.original_pages','knowledge.topic_search','compute.medication_math')
 GROUP BY 1,2,3 ORDER BY 1,2,3) t;

SELECT jsonb_build_object('query','declared_blocks','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT b->>'block' AS block,b->>'version' AS version,r.status AS run_status,count(*) AS count
 FROM general_runs r CROSS JOIN LATERAL jsonb_array_elements(CASE
 WHEN jsonb_typeof(r.skill_version_snapshot_json::jsonb#>'{_material_plan_snapshot,plan,blocks}')='array'
 THEN r.skill_version_snapshot_json::jsonb#>'{_material_plan_snapshot,plan,blocks}' ELSE '[]'::jsonb END) b
 WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 AND b->>'block' IN ('record.medications','record.basics','record.diagnoses','record.procedures',
 'record.key_labs','record.original_pages','knowledge.topic_search','compute.medication_math')
 GROUP BY 1,2,3 ORDER BY 1,2,3) t;

SELECT jsonb_build_object('query','templates','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT r.skill_version_snapshot_json::jsonb#>>'{_material_plan_snapshot,template,id}' AS template,
 r.skill_version_snapshot_json::jsonb#>>'{_material_plan_snapshot,template,version}' AS version,
 r.skill_version_snapshot_json::jsonb#>>'{_material_plan_snapshot,template,variant}' AS variant,
 r.status AS run_status,
 coalesce(r.agent_trace_json::jsonb#>>'{patient_record_report,analysis_completion}','not_recorded') AS analysis_status,
 count(*) AS count
 FROM general_runs r WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 AND r.skill_version_snapshot_json::jsonb#>>'{_material_plan_snapshot,template,id}'='check_one_record'
 GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5) t;

SELECT jsonb_build_object('query','input_fields','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT f->>'type' AS type,r.status AS run_status,count(*) AS count,count(DISTINCT r.run_id) AS runs
 FROM general_runs r CROSS JOIN LATERAL jsonb_array_elements(CASE
 WHEN jsonb_typeof(r.skill_version_snapshot_json::jsonb#>'{_material_plan_snapshot,input_schema,fields}')='array'
 THEN r.skill_version_snapshot_json::jsonb#>'{_material_plan_snapshot,input_schema,fields}' ELSE '[]'::jsonb END) f
 WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 AND f->>'type' IN ('text','number','textarea','select','date','switch','encounter','list<encounter>')
 GROUP BY 1,2 ORDER BY 1,2) t;

SELECT jsonb_build_object('query','workflow_nodes','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT n->>'type' AS type,n->>'status' AS node_status,r.status AS run_status,
 count(*) AS count,count(DISTINCT r.run_id) AS runs
 FROM general_runs r CROSS JOIN LATERAL jsonb_array_elements(CASE
 WHEN jsonb_typeof(r.workflow_trace_json::jsonb->'nodes')='array'
 THEN r.workflow_trace_json::jsonb->'nodes' ELSE '[]'::jsonb END) n
 WHERE r.created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 AND n->>'type' IN ('start_input','document_extract','grounded_structure_extract','knowledge_retrieval','llm',
 'template_transform','list_operator','skill','condition','merge','iteration','external_action','output',
 'table_prepare','table_review_result')
 GROUP BY 1,2,3 ORDER BY 1,2,3) t;

SELECT jsonb_build_object('query','domain_receipts','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT tool_name,status,count(*) AS count FROM domain_tool_receipts
 WHERE created_at>=transaction_timestamp()-interval '7 days'
 AND tool_name IN ('patient_record_overview','patient_record_list_records','patient_record_search',
 'patient_record_read_original','patient_record_qa','patient_record_medication_list','search_skill_kb','document_source_quote')
 GROUP BY 1,2 ORDER BY 1,2) t;

SELECT jsonb_build_object('query','controlled_profiles','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT controlled_publication_contract_json->>'contract_version' AS profile,status,count(*) AS count
 FROM chat_sessions WHERE greatest(created_at::timestamptz,last_message_at::timestamptz,
 controlled_publication_enrolled_at)>=transaction_timestamp()-interval '7 days'
 AND controlled_publication_contract_json->>'contract_version' LIKE 'default-agent-%/v%'
 GROUP BY 1,2 ORDER BY 1,2) t;

SELECT jsonb_build_object('query','finalizations','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT finalization_kind,count(*) AS count FROM assistant_finalization_receipts
 WHERE created_at>=transaction_timestamp()-interval '7 days' GROUP BY 1 ORDER BY 1) t;

SELECT jsonb_build_object('query','binding_provenance','rows',coalesce(jsonb_agg(t),'[]')) FROM (
 SELECT runtime_mode,count(*) AS runs,
 count(*) FILTER(WHERE agent_trace_json::jsonb ? 'catalog_revision' OR workflow_trace_json::jsonb ? 'catalog_revision') AS catalog_revision_present,
 count(*) FILTER(WHERE agent_trace_json::jsonb ? 'implementation_hash' OR workflow_trace_json::jsonb ? 'implementation_hash') AS implementation_hash_present,
 count(*) FILTER(WHERE agent_trace_json::jsonb ? 'dependencies' OR workflow_trace_json::jsonb ? 'dependencies') AS catalog_dependencies_present
 FROM general_runs WHERE created_at::timestamptz>=transaction_timestamp()-interval '7 days'
 GROUP BY 1 ORDER BY 1) t;
COMMIT;
