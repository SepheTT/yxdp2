"""#1244: actual-send digest proves encounter section payload was not regrouped."""
import collections
import json
import reproof as r

def keys(value):
    if isinstance(value,dict):
        for k,v in value.items():
            yield k
            yield from keys(v)
    elif isinstance(value,list):
        for v in value:yield from keys(v)

def main():
    ids=[x['run_id'] for x in json.loads((r.OUT/'inventory.json').read_text()) if x.get('run_id')]
    result=[]
    with r.db() as c:
        rows=c.execute('SELECT r.run_id,r.status,r.agent_trace_json,b.version_id FROM general_runs r JOIN encounter_run_bindings b USING(run_id) WHERE r.run_id=any(%s) ORDER BY r.created_at',(ids,)).fetchall()
        for row in rows:
            tr=r.obj(row['agent_trace_json']);steps=tr.get('steps',[])
            actual={s.get('payload_hash') for s in steps if s.get('step')=='material_supplement_delivery' and s.get('tool')=='read_skill_kb_section'}
            returns=[s for s in steps if s.get('step')=='material_tool_return' and s.get('tool')=='read_skill_kb_section']
            previews=[s.get('result_preview','') for s in steps if isinstance(s.get('step'),int) and s.get('tool')=='read_skill_kb_section']
            item=dict(run_id=row['run_id'],status=row['status'],version_prefix=row['version_id'][:8],trace_steps=len(steps),
                short_source_ref_mapping_key_count=sum(k=='short_source_ref_mapping' for k in keys(tr)),
                section_calls=len(previews),section_returns=len(returns),
                section_actual_send_unchanged=sum(s.get('payload_hash') in actual for s in returns),
                ungrouped_results_previews=sum('"results":' in p and '"groups":' not in p for p in previews),
                grouped_previews=sum('"groups":' in p for p in previews),
                section_return_actual_hashes=[dict(payload_hash=s.get('payload_hash'),actual_send_same_hash=s.get('payload_hash') in actual,model_visible_count=s.get('model_visible_count')) for s in returns])
            result.append(item)
    summary=dict(bound_runs=len(result),runs_with_trace=sum(bool(x['trace_steps']) for x in result),short_mapping_keys=sum(x['short_source_ref_mapping_key_count'] for x in result),
        section_calls=sum(x['section_calls'] for x in result),section_returns=sum(x['section_returns'] for x in result),
        section_actual_send_unchanged=sum(x['section_actual_send_unchanged'] for x in result),
        ungrouped_results_previews=sum(x['ungrouped_results_previews'] for x in result),grouped_previews=sum(x['grouped_previews'] for x in result),per_run=result)
    r.dump('check-1244.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k!='per_run'}))
if __name__=='__main__':main()
