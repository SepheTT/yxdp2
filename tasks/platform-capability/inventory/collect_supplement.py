"""Additional read-only projections. See collect_inventory.py for transport rules."""
import json
from pathlib import Path
import collect_inventory as ci

ci.static_inventory()
ci.queries=json.loads((ci.OUT/'queries.json').read_text())
known={r['item_id'] for r in ci.items}|{'workflow_v1','general_workflow_v1','general_workflow_v2'}
known_cte="WITH known(token) AS (VALUES "+','.join("('"+x.replace("'","''")+"')" for x in sorted(known))+') '
for env in ['local','middle']:
    file=ci.OUT/f'metadata-{env}.json'; data=json.loads(file.read_text())
    schema=data['schema']; tables={r['table_name'] for r in schema}
    def query(label,sql):
        try: data[label]=ci.sql(env,label,sql)
        except Exception as exc: data['errors'].append({'query':label,'reason':str(exc)})
    query('Q15-version-more-tokens',known_cte+"SELECT skill_version_id,"+','.join(ci.tokens_expr(c,'SELECT token FROM known')+' AS '+c+'_tokens' for c in ['input_schema_json','output_schema_json','compiled_dsl_json','skill_config_json','runtime_bundle_json','authoring_bundle_json','launch_contract_json','authoring_meta_json'])+' FROM skill_versions ORDER BY skill_version_id')
    if any(x['query']=='Q15-version-more-tokens' for x in data['errors']) and data.get('Q15-version-more-tokens'):
        data['errors']=[x for x in data['errors'] if x['query']!='Q15-version-more-tokens']
    import sys
    if '--tokens-only' in sys.argv:
        file.write_text(json.dumps(data,ensure_ascii=False,indent=2))
        (ci.OUT/'queries.json').write_text(json.dumps(ci.queries,ensure_ascii=False,indent=2))
        print(json.dumps({'environment':env,'versions':len(data.get('Q15-version-more-tokens',[])),'errors':data['errors']},ensure_ascii=False),flush=True)
        continue
    query('Q16-chat-runtime-counts',"SELECT runtime_kind,runtime_lifecycle_state,count(*) AS sessions,count(*) FILTER (WHERE COALESCE(NULLIF(last_message_at,''),created_at)::timestamptz >= current_timestamp-interval '90 days') AS sessions_active_90d FROM chat_sessions GROUP BY runtime_kind,runtime_lifecycle_state")
    query('Q17-chat-source-contracts',"SELECT controlled_publication_contract_json->>'contract_version' AS contract_version,count(*) AS sessions,count(*) FILTER (WHERE COALESCE(NULLIF(last_message_at,''),created_at)::timestamptz >= current_timestamp-interval '90 days') AS sessions_active_90d FROM chat_sessions WHERE controlled_publication_contract_json IS NOT NULL GROUP BY controlled_publication_contract_json->>'contract_version'")
    query('Q18-pi-profiles',"SELECT s.runtime_profile,b.state,count(*) AS runs,count(*) FILTER (WHERE b.created_at >= current_timestamp-interval '90 days') AS runs_90d,max(b.created_at) AS last_run FROM agent_run_bindings b JOIN agent_session_bindings s ON s.session_id=b.session_id GROUP BY s.runtime_profile,b.state")
    query('Q19-data-table-counts',"SELECT skill_id,count(*) FILTER (WHERE enabled=true) AS enabled_tables FROM skill_data_tables GROUP BY skill_id ORDER BY skill_id")
    query('Q20-models',"SELECT model_id,provider_id,model_alias,model_name,display_name,status,capabilities FROM llm_model_registry ORDER BY model_id")
    query('Q21-model-routes',"SELECT task_name,capability,model_id FROM llm_task_routing ORDER BY task_name,capability")
    query('Q22-model-task-usage',"SELECT model_id,task_name,count(*) AS attempts_90d,count(DISTINCT run_id) AS linked_runs_90d FROM llm_call_audit WHERE created_at::timestamptz >= current_timestamp-interval '90 days' GROUP BY model_id,task_name")
    query('Q23-general-trace-symbols',"SELECT run_id,"+','.join(ci.tokens_expr(c,known)+' AS '+c+'_symbols' for c in ['trace_json','agent_trace_json','workflow_trace_json'])+' FROM general_runs ORDER BY run_id')
    query('Q24-chat-skill-references',"SELECT skill_id,count(*) AS references,count(*) FILTER (WHERE COALESCE(NULLIF(last_message_at,''),created_at)::timestamptz >= current_timestamp-interval '90 days') AS active_references_90d FROM (SELECT c.*,v.skill_id FROM chat_sessions c CROSS JOIN LATERAL (VALUES (c.pinned_skill_id),(c.default_skill_id)) v(skill_id)) q WHERE skill_id IS NOT NULL GROUP BY skill_id")
    data['final_clock']=ci.sql(env,'Q25-final-clock',"SELECT current_timestamp AS snapshot_at,current_timestamp-interval '90 days' AS cutoff_at,current_setting('default_transaction_read_only') AS read_only")
    file.write_text(json.dumps(data,ensure_ascii=False,indent=2))
    (ci.OUT/'queries.json').write_text(json.dumps(ci.queries,ensure_ascii=False,indent=2))
    print(json.dumps({'environment':env,'supplement_counts':{k:len(v) for k,v in data.items() if k.startswith(('Q15','Q16','Q17','Q18','Q19','Q20','Q21','Q22','Q23','Q24'))},'errors':data['errors']},ensure_ascii=False),flush=True)
