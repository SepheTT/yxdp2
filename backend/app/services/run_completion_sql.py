"""Read-only SQL counterpart of saved completion, used BEFORE count/pagination.

No current defaults fill historical evidence gaps. JSON is inspected in PG;
large traces and source prose are not transferred to the list application.
"""


def _parts(alias):
    if alias not in ('gr', 'r'):
        raise ValueError('completion_sql_alias_invalid')
    report = f"COALESCE(NULLIF({alias}.output_object_json,''),'{{}}')::jsonb"
    trace = f"COALESCE(NULLIF({alias}.trace_json,''),'{{}}')::jsonb"
    snapshot = f"COALESCE(NULLIF({alias}.skill_version_snapshot_json,''),'{{}}')::jsonb"
    legacy = f"COALESCE(NULLIF({alias}.agent_trace_json,''),'{{}}')::jsonb"
    agent = f"COALESCE(NULLIF(NULLIF(({trace})->'agent_trace','null'::jsonb),'{{}}'::jsonb),CASE WHEN ({trace}) ? 'steps' THEN {trace} END,{legacy})"
    return report, trace, snapshot, agent


def _array(expr):
    return f"CASE WHEN jsonb_typeof({expr})='array' THEN {expr} ELSE '[]'::jsonb END"


def _number(expr):
    return f"CASE WHEN jsonb_typeof({expr})='number' THEN ({expr})::numeric END"


def _required_coverage(report):
    """SQL counterpart of required_material_coverage; old counts stay intact."""
    coverage = f"COALESCE(({report})->'material_coverage','{{}}'::jsonb)"
    fields = ('expected_count', 'delivered_count', 'pending_count')
    values = [f"({coverage})->'required_{field}'" for field in fields]
    valid = ' AND '.join(f"jsonb_typeof({value})='number' AND ({value})::text ~ '^[0-9]+$'" for value in values)
    valid += (f" AND ({_number(values[0])})=({_number(values[1])})+({_number(values[2])})"
        f" AND jsonb_typeof(({coverage})->'required_expected_complete')='boolean'")
    pairs = ','.join(f"'{field}',{value}" for field, value in zip(fields, values))
    return (f"(CASE WHEN {valid} THEN jsonb_build_object({pairs},"
        f"'expected_complete',({coverage})->'required_expected_complete') ELSE {coverage} END)")


def stop_codes_sql(alias='gr'):
    r, t, _, agent = _parts(alias)
    steps = _array(f"({agent})->'steps'")
    return f"""SELECT raw FROM (VALUES (({r})#>>'{{completion,stop_reason}}'),
        (({r})#>>'{{material_coverage,stop_reason}}'), (({agent})->>'stop_reason')) v(raw)
        UNION SELECT COALESCE(s->>'stop_reason',s->>'reason') FROM jsonb_array_elements({steps}) s
        WHERE s->>'step' IN ('findings_complete_submit','tool_loop_stop') OR s->>'tool'='tool_loop_finalize'"""


def completion_state_sql(alias='gr'):
    r, t, snapshot, _ = _parts(alias)
    coverage = _required_coverage(r)
    items, ledger, gaps = (_array(f"({r})->'{key}'") for key in ('items', 'ledger', 'gaps'))
    sections = _array(f"({r})->'sections'")
    expected = f"({r})#>'{{completion,expected_pairs}}'"
    pair_count = f'jsonb_array_length({items})'
    pairs_valid = f"""jsonb_typeof({expected})='number' AND ({_number(expected)})={pair_count}
        AND (SELECT count(DISTINCT jsonb_build_array(i->>'object_id',i->>'check_id'))
            FROM jsonb_array_elements({items}) i)={pair_count}"""
    missing = f"""EXISTS(SELECT 1 FROM jsonb_array_elements({items}) i WHERE
        i->>'origin'='host_missing' OR i->>'conclusion_code'='not_checked' OR i->>'completion_state'='not_checked')"""
    full_table = f"""({r})->>'table_ref' IS NOT NULL AND ({r})->>'schema_version'='check_items/v1'
        AND ({r})#>>'{{completion,host_missing_pairs}}'='0'
        AND ({pairs_valid}) AND NOT ({missing})"""
    stops = stop_codes_sql(alias)
    budget_codes = "'input_cap','cumulative_input_cap','time_cap','max_steps','max_rounds','model_attempt_cap'"
    stopped = f"""EXISTS(SELECT 1 FROM ({stops}) codes WHERE raw IS NOT NULL AND raw<>'findings_complete')
        AND NOT (({full_table}) AND (
            NOT EXISTS(SELECT 1 FROM ({stops}) codes
                WHERE raw IS NOT NULL AND raw NOT IN ('findings_complete','tool_call_repeated'))
            OR (({r})#>>'{{completion,status}}'='complete' AND NOT EXISTS(SELECT 1 FROM ({stops}) codes
                WHERE raw IS NOT NULL AND raw<>'findings_complete' AND raw NOT IN ({budget_codes})))))"""
    # Prefer a frozen declaration over report navigation labels, as Python does.
    config = f"""COALESCE(({snapshot})->'skill_config',
        NULLIF(({snapshot})->>'skill_config_json','')::jsonb,'{{}}'::jsonb)"""
    plan = f"COALESCE(({config})->'material_plan',({snapshot})#>'{{_material_plan_snapshot,plan}}','{{}}'::jsonb)"
    blocks = _array(f"({plan})->'blocks'")
    medication = f"EXISTS(SELECT 1 FROM jsonb_array_elements({blocks}) b WHERE b->>'block'='record.medications')"
    question = f"""CASE WHEN ({plan})<>'{{}}'::jsonb THEN
        COALESCE(({plan})->>'ledger_mode',CASE WHEN {medication} THEN 'medication_entries' ELSE 'not_applicable' END)='not_applicable'
        AND NOT ({medication}) ELSE ({r})#>>'{{material_coverage,ledger_mode}}'='not_applicable'
        OR (({r})#>'{{material_coverage,ledger_mode}}' IS NULL AND ({r})->>'ledger_status'='not_applicable'
            AND jsonb_array_length({ledger})=0) END"""
    question = f'COALESCE(({question}),false)'
    scoped = f"""(({question}) OR (({r})->>'schema_version' IS NULL AND NOT (({r}) ? 'decision')
        AND COALESCE(({r})#>>'{{material_coverage,question_scoped}}','false')='true'))"""
    known_ledger = f"""jsonb_array_length({ledger})>0
        AND ({coverage})->>'expected_complete'='true'
        AND COALESCE(({r})#>>'{{material_coverage,question_scoped}}','false')<>'true'
        AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements({ledger}) l WHERE l->>'entry_id' IS NULL)
        AND (SELECT count(DISTINCT l->>'entry_id') FROM jsonb_array_elements({ledger}) l)=jsonb_array_length({ledger})"""
    ledger_closed = f"""({known_ledger}) AND ({r})->>'ledger_status'='complete'
        AND jsonb_array_length({_array(f"({r})->'issues'")})=0
        AND jsonb_array_length({_array(f"({r})->'ledger_missing_entries'")})=0
        AND ({coverage})->>'pending_count'='0'
        AND ({coverage})->'expected_count'=({coverage})->'delivered_count'
        AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements({ledger}) l WHERE l->>'verdict'<>'not_applicable')"""
    blocking_gap = f"""EXISTS(SELECT 1 FROM jsonb_array_elements({gaps}) g WHERE g->>'code'='coverage_incomplete'
        AND NOT ((g ? 'reasons' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements_text({_array("g->'reasons'")}) reason
            WHERE reason NOT IN ('degraded_to_manual','class_confirmation')))
          OR (({question}) AND g ? 'reasons' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements_text({_array("g->'reasons'")}) reason
            WHERE reason NOT IN ('material_incomplete','material_gap','items_not_checked')))
          OR COALESCE(g->>'removed_issue','false')='true'
          OR strpos(COALESCE(g->>'detail',''),'已移除，需人工复核')>0
          OR strpos(COALESCE(g->>'detail',''),'保留已核实事实支持的问题，需人工核对')>0
          OR (COALESCE(g->>'detail','')='未形成治疗用药检查结论' AND ({ledger_closed}))))"""
    coverage_missing = f"""jsonb_typeof(({coverage})->'expected_count')='number'
        AND jsonb_typeof(({coverage})->'delivered_count')='number'
        AND ({_number(f"({coverage})->'expected_count'")})>0
        AND ({_number(f"({coverage})->'expected_count'")})>({_number(f"({coverage})->'delivered_count'")})"""
    # New summaries are a projection, never authority to override saved gaps.
    return f"""CASE
        WHEN {alias}.status IN ('pending','queued','running','retrying') THEN 'processing'
        WHEN {alias}.status IN ('failed','error','cancelled','stopped','blocked') THEN 'incomplete'
        WHEN EXISTS(SELECT 1 FROM jsonb_array_elements({gaps}) g WHERE g->>'code'='coverage_incomplete'
            AND g->>'detail_origin'='model') OR (({coverage_missing}) AND NOT ({scoped})) THEN 'incomplete'
        WHEN EXISTS(SELECT 1 FROM jsonb_array_elements({_array(f"({t})#>'{{runtime_limits,hits}}'")}) h
            WHERE h->>'enforced'='true' AND h->>'effect'='incomplete'
            AND COALESCE(h->>'phase','')<>'organize') THEN 'incomplete'
        WHEN ({t})#>>'{{runtime_limits,result_completion,state}}' IN ('complete','incomplete','coverage_unknown','processing')
            AND NOT (({scoped}) AND COALESCE(({coverage_missing}),false))
            THEN ({t})#>>'{{runtime_limits,result_completion,state}}'
        WHEN ({stopped}) THEN 'incomplete'
        WHEN ({r})->>'schema_version'='check_items/v1' THEN
            CASE WHEN ({pairs_valid}) AND NOT ({missing}) THEN 'complete' ELSE 'incomplete' END
        WHEN ({r})->>'schema_version'='check_runner/v1' THEN CASE
            WHEN EXISTS(SELECT 1 FROM jsonb_array_elements({_array(f"({r})->'cells'")}) cell WHERE
                cell->>'code'='not_checked' OR cell->>'gap' IN ('not_submitted','invalid_submission','call_failed'))
              OR EXISTS(SELECT 1 FROM jsonb_array_elements({_array(f"({r})->'units'")}) u WHERE COALESCE(u->>'status','')<>'decided')
              OR EXISTS(SELECT 1 FROM jsonb_array_elements({_array(f"({r})->'pairs'")}) p WHERE p->>'status'='db_unavailable')
              OR COALESCE(({r})#>>'{{coverage,unassigned}}','0') NOT IN ('0','false','[]')
              OR ({r})#>>'{{completion,technical_incomplete}}'='true' THEN 'incomplete'
            WHEN ({r}) ?& ARRAY['cells','units','checks','completion']
              AND jsonb_typeof(({r})#>'{{completion,total}}')='number'
              AND ({_number(f"({r})#>'{{completion,total}}'")})=jsonb_array_length({_array(f"({r})->'cells'")}) THEN 'complete'
            ELSE 'coverage_unknown' END
        WHEN ({r}) ? 'sections' AND ({r}) ? 'rows' THEN CASE
            WHEN EXISTS(SELECT 1 FROM jsonb_array_elements({sections}) s WHERE
                COALESCE(s->>'status','') NOT IN ('complete','no_entries_declared')
                OR jsonb_array_length({_array("s->'gaps'")})>0 OR jsonb_array_length({_array("s->'gap_units'")})>0) THEN 'incomplete'
            WHEN jsonb_array_length({sections})>0 THEN 'complete' ELSE 'coverage_unknown' END
        WHEN ({r})->>'encounter_ref' IS NOT NULL AND ({r})->>'schema_version' IS NULL AND NOT ({r} ? 'decision') THEN CASE
            WHEN ({blocking_gap}) OR (({r})#>>'{{material_coverage,interrupted}}'='true')
                OR (({question}) AND COALESCE(({r})->'report_degradation','{{}}'::jsonb) NOT IN ('{{}}'::jsonb,'null'::jsonb)) THEN 'incomplete'
            WHEN NOT COALESCE(({question}),false) AND (EXISTS(SELECT 1 FROM jsonb_array_elements({ledger}) l WHERE
                l->>'verdict' IN ('not_checked','partial_checked') OR EXISTS(SELECT 1 FROM jsonb_each(
                    CASE WHEN jsonb_typeof(l->'dimensions')='object' THEN l->'dimensions' ELSE '{{}}'::jsonb END) d
                    WHERE d.value->>'verdict'='not_checked'))
                OR jsonb_array_length({_array(f"({r})->'ledger_missing_entries'")})>0) THEN 'incomplete'
            WHEN NOT ({question}) AND COALESCE(({r})#>>'{{material_coverage,question_scoped}}','false')<>'true'
                AND jsonb_typeof(({coverage})->'pending_count')='number'
                AND ({_number(f"({coverage})->'pending_count'")})>0 THEN 'incomplete'
            WHEN ({scoped}) AND ({coverage_missing}) THEN 'coverage_unknown'
            WHEN ({question}) OR ({known_ledger}) THEN 'complete' ELSE 'coverage_unknown' END
        ELSE 'coverage_unknown' END"""


def limit_code_filter_sql(alias='gr'):
    from app.services.runtime_limit_visibility import ALIASES, LIMITS
    _, trace, _, _ = _parts(alias)
    mapping = ' '.join(f"WHEN '{raw}' THEN '{code}'" for raw, code in ALIASES.items())
    codes = ','.join(f"'{code}'" for code in LIMITS)
    return f"""EXISTS(SELECT 1 FROM jsonb_array_elements({_array(f"({trace})#>'{{runtime_limits,hits}}'")}) h
        WHERE h->>'enforced'='true' AND h->>'code'=%s)
        OR EXISTS(SELECT 1 FROM ({stop_codes_sql(alias)}) c WHERE
            (CASE raw {mapping} ELSE raw END) IN ({codes}) AND (CASE raw {mapping} ELSE raw END)=%s)"""


def list_trace_sql(alias='gr'):
    _, trace, _, agent = _parts(alias)
    return f"""jsonb_build_object('runtime_limits',({trace})->'runtime_limits','agent_trace',
        jsonb_build_object('stop_reason',({agent})->'stop_reason','steps',COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'tool',s->>'tool','step',s->>'step','reason',s->>'reason','stop_reason',s->>'stop_reason'))
          FROM jsonb_array_elements({_array(f"({agent})->'steps'")}) s
          WHERE s->>'tool'='tool_loop_finalize' OR s->>'step' IN ('findings_complete_submit','tool_loop_stop')),'[]'::jsonb)))::text"""
