-- 本机只读核对：仅返回编号、状态码、数值及计数，不返回材料、正文、整个 trace。
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15s';
WITH runs AS (
    SELECT run_id,status,
        COALESCE(NULLIF(output_object_json,''),'{}')::jsonb AS report,
        COALESCE(NULLIF(trace_json,''),'{}')::jsonb AS trace,
        COALESCE(NULLIF(agent_trace_json,''),'{}')::jsonb AS legacy,
        COALESCE(NULLIF(skill_version_snapshot_json,''),'{}')::jsonb AS snapshot
    FROM general_runs
    WHERE run_id='0459e82c-3396-432f-8b00-9efe20f1fb9a'
       OR run_id LIKE '49b18b16%' OR run_id LIKE '492b9217%'
), expanded AS (
    SELECT *,COALESCE(NULLIF(NULLIF(trace->'agent_trace','null'::jsonb),'{}'::jsonb),
        CASE WHEN trace ? 'steps' THEN trace END,legacy) AS agent
    FROM runs
)
SELECT run_id,status,
    CASE WHEN report->>'analysis_completion' IN ('completed','partial','not_completed')
        THEN report->>'analysis_completion' END AS analysis_completion,
    CASE WHEN report#>>'{material_coverage,stop_reason}' ~ '^[a-z_]+$'
        THEN report#>>'{material_coverage,stop_reason}' END AS material_stop_code,
    CASE WHEN jsonb_typeof(report#>'{material_coverage,expected_count}')='number'
        THEN report#>'{material_coverage,expected_count}' END AS expected_count,
    CASE WHEN jsonb_typeof(report#>'{material_coverage,delivered_count}')='number'
        THEN report#>'{material_coverage,delivered_count}' END AS delivered_count,
    CASE WHEN jsonb_typeof(report#>'{material_coverage,pending_count}')='number'
        THEN report#>'{material_coverage,pending_count}' END AS pending_count,
    CASE WHEN jsonb_typeof(report#>'{material_coverage,question_scoped}')='boolean'
        THEN report#>'{material_coverage,question_scoped}' END AS question_scoped,
    (SELECT count(*) FROM jsonb_array_elements(CASE WHEN jsonb_typeof(report->'gaps')='array'
        THEN report->'gaps' ELSE '[]'::jsonb END) g
        WHERE g->>'code'='coverage_incomplete' AND g->>'detail_origin'='model') AS model_coverage_gap_count,
    (SELECT jsonb_agg(jsonb_build_object('code',code,'count',n)) FROM (
        SELECT g->>'code' AS code,count(*) AS n
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(report->'gaps')='array'
            THEN report->'gaps' ELSE '[]'::jsonb END) g
        WHERE g->>'code' ~ '^[a-z_]+$' GROUP BY g->>'code'
    ) codes) AS gap_codes,
    (SELECT jsonb_agg(jsonb_build_object(
        'max_attempts',CASE WHEN jsonb_typeof(s->'max_attempts')='number' THEN s->'max_attempts' END,
        'max_input',CASE WHEN jsonb_typeof(s->'max_input')='number' THEN s->'max_input' END,
        'max_total_input',CASE WHEN jsonb_typeof(s->'max_total_input')='number' THEN s->'max_total_input' END,
        'attempt_source',CASE WHEN s#>>'{limit_sources,max_attempts,source}'
            IN ('platform_default','skill_declared','frozen','environment','model_registry','unknown')
            THEN s#>>'{limit_sources,max_attempts,source}' ELSE 'unknown' END))
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(agent->'steps')='array'
            THEN agent->'steps' ELSE '[]'::jsonb END) s
        WHERE s->>'step'='record_loop_budget') AS actual_budget_receipts,
    (SELECT jsonb_agg(jsonb_build_object('stop_code',COALESCE(s->>'stop_reason',s->>'reason')))
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(agent->'steps')='array'
            THEN agent->'steps' ELSE '[]'::jsonb END) s
        WHERE (s->>'tool'='tool_loop_finalize' OR s->>'step' IN ('tool_loop_stop','findings_complete_submit'))
            AND COALESCE(s->>'stop_reason',s->>'reason') ~ '^[a-z_]+$') AS saved_stop_codes,
    (SELECT jsonb_object_agg(k,v) FROM jsonb_each(COALESCE(snapshot->'_runtime_limits','{}'::jsonb)) frozen(k,v)
        WHERE k IN ('S','C','O','T','max_steps','max_attempts') AND jsonb_typeof(v)='number') AS frozen_constraints,
    CASE WHEN trace#>>'{runtime_limits,result_completion,state}'
        IN ('complete','incomplete','coverage_unknown','processing')
        THEN trace#>>'{runtime_limits,result_completion,state}' END AS saved_completion,
    (SELECT jsonb_agg(jsonb_build_object('code',h->>'code',
        'phase',CASE WHEN h->>'phase' IN ('queue','retrieve','read','assess','submit','organize') THEN h->>'phase' END,
        'effective_value',CASE WHEN jsonb_typeof(h->'effective_value')='number' THEN h->'effective_value' END,
        'used',CASE WHEN jsonb_typeof(h->'used')='number' THEN h->'used' END,
        'attempted',CASE WHEN jsonb_typeof(h->'attempted')='number' THEN h->'attempted' END,
        'reserved',CASE WHEN jsonb_typeof(h->'reserved')='number' THEN h->'reserved' END,
        'source',CASE WHEN h->>'source' IN ('platform_default','skill_declared','frozen','environment','model_registry','unknown')
            THEN h->>'source' ELSE 'unknown' END,
        'unfinished_scope_count',jsonb_array_length(CASE WHEN jsonb_typeof(h->'unfinished')='array'
            THEN h->'unfinished' ELSE '[]'::jsonb END)))
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(trace#>'{runtime_limits,hits}')='array'
            THEN trace#>'{runtime_limits,hits}' ELSE '[]'::jsonb END) h
        WHERE h->>'code' IN ('input_cap','cumulative_input_cap','output_cap','max_steps','max_rounds',
            'model_attempt_cap','time_cap','node_time_cap','read_window_cap','read_total_cap','object_count_cap',
            'tool_result_cap','retry_cap','queue_time_cap','execution_count_cap')) AS normalized_hits
FROM expanded ORDER BY run_id;
ROLLBACK;
-- 沙箱入口核对：仅编号、合同码、计数；不输出提示词、原文或工具参数。
-- 当前版本声明与冻结快照分开；当前声明不是未保存历史字段的替代证明。
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15s';
SELECT r.run_id, r.skill_version_id, r.status, r.runtime_mode, r.execution_protocol,
       COALESCE(NULLIF(v.output_schema_json,''),'{}')::jsonb #>> '{result_contract,kind}' AS current_version_result_kind,
       COALESCE(NULLIF(r.agent_trace_json,''),'{}')::jsonb ->> 'sandbox_started' AS sandbox_started,
       COALESCE(NULLIF(r.trace_json,''),'{}')::jsonb #>> '{runtime_limits,result_completion,state}' AS saved_completion
FROM general_runs r JOIN skill_versions v ON v.skill_version_id=r.skill_version_id
WHERE r.run_id IN ('f510c233-c00b-4fbf-986f-905bebb85559','c3c5eb47-2747-48f1-b80a-2dea017dc834')
ORDER BY r.run_id;
SELECT r.run_id, s->>'tool' AS tool_code, count(*) AS calls
FROM general_runs r
CROSS JOIN LATERAL jsonb_array_elements(COALESCE(
    COALESCE(NULLIF(r.agent_trace_json,''),'{}')::jsonb -> 'steps', '[]'::jsonb)) s
WHERE r.run_id IN ('f510c233-c00b-4fbf-986f-905bebb85559','c3c5eb47-2747-48f1-b80a-2dea017dc834')
  AND s->>'tool' IS NOT NULL
GROUP BY r.run_id,s->>'tool' ORDER BY r.run_id,tool_code;
ROLLBACK;
