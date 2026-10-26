"""补充批量顺序、并发、归档拒绝、真实错误及排除运行证据。"""
import safety
import hashlib
import json
import reproof as r

inventory=json.loads((r.OUT/'inventory.json').read_text())
with r.db() as c:
    excluded=c.execute("SELECT left(run_id,8) run_prefix,status,started_at,ended_at FROM general_runs WHERE left(run_id,8)=any(%s) ORDER BY run_id",(['a5dec031','b60704db','9e0f61b1'],)).fetchall()
    r.dump('excluded-runs-observed.json',excluded)
    for it in inventory:
        if it.get('run_id') and it['name'] in ('正式批量-975afb2d-不存在-4459ee6d','101项边界-全不存在记录'):
            rid=it['run_id']
            status,wrapped=r.api('/api/v1/skill-runs/'+rid+'/batch-check')
            assert status==200
            data=wrapped['data']
            row=c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            inputs=r.obj(row['inputs_json'])
            expected=inputs['general_input']['encounters']
            items=[]
            for x in data['items']:
                index=x['item_index']
                match=all(x[k]==expected[index][k] for k in ('encounter_id','version_id'))
                item={k:x.get(k) for k in ('item_index','status','child_run_id','error_code','analysis_completion')}
                item.update(version_prefix=x['version_id'][:8] if x.get('child_run_id') else None,input_matches=match)
                items.append(item)
            children=c.execute('SELECT run_id,status,started_at,ended_at FROM general_runs WHERE parent_run_id=%s ORDER BY started_at',(rid,)).fetchall()
            marker=inputs.get('_batch_check',{})
            result=dict(run_id=rid,status=data['status'],counts=data['counts'],items=items,children=children,
                configured_concurrency=marker.get('concurrency'),all_input_matching=all(x['input_matches'] for x in items),
                configured_child_seconds=marker.get('child_wait_seconds'))
            if len(items)==101:
                assert all(x['status']=='failed' for x in items)
                result=dict(run_id=rid,status=data['status'],counts=data['counts'],items_count=len(items),
                    all_failed=True,all_input_matching=result['all_input_matching'],child_run_count=len(children))
                r.dump('boundary-101.json',result)
            else:
                assert len(items)==3 and len(children)==2 and result['all_input_matching']
                r.dump('batch.json',result)
    ids=[it['run_id'] for it in inventory if it.get('run_id')]
    assert not any(rid.startswith(('a5dec031','b60704db','9e0f61b1')) for rid in ids)
    details=[]
    declarations=[]
    for rid in ids:
        row=c.execute('SELECT agent_trace_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        snapshot=r.obj(row['skill_version_snapshot_json'])
        material=snapshot.get('_material_plan_snapshot') or {}
        declarations.append(dict(run_id=rid,template=material.get('template'),record_reading_contract=material.get('record_reading_contract'),
            input_types=[dict(name=f.get('name'),type=f.get('type'),required=f.get('required')) for f in (material.get('input_schema') or {}).get('fields',[])],
            blocks=[{k:b.get(k) for k in ('key','block','version')} for b in (material.get('plan') or {}).get('blocks',[])]))
        steps=r.obj(row['agent_trace_json']).get('steps',[])
        for s in steps:
            if s.get('tool')=='patient_record_read_original' and isinstance(s.get('step'),int):
                try: p=json.loads(s.get('result_preview',''))
                except (ValueError,TypeError):continue
                if isinstance(p,dict) and p.get('error'):
                    details.append(dict(run_id=rid,code=p.get('error'),reason=p.get('reason'),
                        retryable=p.get('retryable'),citation_eligible=p.get('citation_eligible')))
    # 错误代码仅允许机器标识，拒绝任意错误正文。
    import re
    for d in details:
        for k in ('code','reason'):
            if d[k] is not None and not (isinstance(d[k],str) and re.fullmatch('[A-Za-z0-9_.:-]{1,120}',d[k])):
                d[k]=None
    r.dump('read-errors.json',details)
    r.dump('frozen-declarations.json',declarations)
print('补充证据已采集；本轮运行数',len(ids))
