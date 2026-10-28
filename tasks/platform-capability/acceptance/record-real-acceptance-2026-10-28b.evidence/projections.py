"""当前正式运行的新增详情、过程、提醒与行耗时，只保存机器字段和比对结果。"""
import safety
import collections
import reproof as r
import current as cur

def main():
    results=[]
    with r.db() as c:
        for it in cur.read(r.OUT/'inventory.json'):
            rid=it['run_id']
            row=c.execute('SELECT inputs_json,output_object_json,agent_trace_json,status,started_at,ended_at,duration_ms FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            inputs=r.obj(row['inputs_json']);o=r.obj(row['output_object_json'])
            before=cur.digest(o)
            http,res=r.api('/api/v1/skill-runs/'+rid)
            entry=dict(run_id=rid,http=http)
            if http==404:
                entry['reason']='studio_eval_excluded_from_production_detail';results.append(entry);continue
            assert http==200
            data=res['data'];marker=inputs.get('_batch_check')
            expected_skill='e6464651-3081-4614-b897-7a834fab11c6' if marker else it['skill_id']
            expected_version='ae9587b5-6b83-4637-a610-aadbd3a3220a' if marker else it['skill_version_id']
            binding=c.execute('SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s',(rid,)).fetchone()
            entry.update(capability_identity_matches=data.get('capability_skill_id')==expected_skill and data.get('capability_version_id')==expected_version,
                wrapper_identity_matches=(data.get('wrapper_skill_id')==it['skill_id'] and data.get('wrapper_version_id')==it['skill_version_id']) if marker else data.get('wrapper_skill_id') is None,
                material_binding_matches=(data.get('material_encounters')==inputs['general_input']['encounters']) if marker else bool(binding) and data.get('material_encounter_id')==binding['encounter_id'] and data.get('material_record_version_id')==binding['version_id'],
                display_fields_present={k:bool(data.get(k)) for k in ('capability_name','operator_display_name','object_display_name')})
            ph,pr=r.api('/api/v1/skill-runs/'+rid+'/progress');assert ph==200
            eh,er=r.api('/api/v1/skill-runs/'+rid+'/events');assert eh==200
            events=er['data']['items']
            progress=pr['data'];projected=progress.get('events',progress.get('items',[]))
            # Endpoint progress uses recent_events, retain only counts if another key is present.
            if not projected:projected=progress.get('recent_events',[])
            starts={};ends={};safe_count=0;record_count=0;pages=0;keywords=0;bad=0
            for ev in events:
                payload=r.obj(ev.get('payload') or ev.get('payload_json'))
                cid=payload.get('tool_call_id');kind=ev.get('event_type')
                if kind=='tool_call_started' and cid:starts[cid]=payload
                if kind in ('tool_call_finished','tool_call_completed','tool_call_failed') and cid:ends[cid]=payload
                if kind=='tool_call_started' and str(payload.get('tool','')).startswith('patient_record_'):
                    record_count+=1;args=payload.get('args') or {}
                    okay=set(args)<= {'parameter_names','page_no','keywords'}
                    if 'page_no' in args:okay &= type(args['page_no']) is int and args['page_no']>0;pages+=1
                    if 'keywords' in args:okay &= isinstance(args['keywords'],list) and len(args['keywords'])<=20 and sum(len(x) for x in args['keywords'])<=400;keywords+=1
                    safe_count+=int(okay);bad+=int(not okay)
            entry['process']=dict(event_count=len(events),progress_event_count=len(projected),started_ids=len(starts),finished_ids=len(ends),paired_ids=len(starts.keys()&ends.keys()),
                orphan_started_ids=len(starts.keys()-ends.keys()),orphan_finished_ids=len(ends.keys()-starts.keys()),record_tool_starts=record_count,safe_record_args=safe_count,page_number_events=pages,keyword_events=keywords,unsafe_arg_events=bad,
                end_events_with_nonnegative_duration=sum(type(v.get('duration_ms')) is int and v['duration_ms']>=0 for v in ends.values()))
            normalized_by_seq={x['seq']:x for x in projected}
            matching=0
            for event in events:
                payload=event.get('payload') or {};item=normalized_by_seq.get(event.get('seq'))
                if not payload.get('tool_call_id'):continue
                assert item is not None and item.get('tool_call_id')==payload['tool_call_id'] and item.get('tool')==payload.get('tool')
                assert item.get('duration_ms')==payload.get('duration_ms')
                matching+=1
            entry['process']['progress_fields_match_raw_events']=matching
            view=data.get('result_view') or {}
            attention=view.get('attention') or []
            entry['attention']=dict(present='attention' in view,count=len(attention),groups=dict(collections.Counter(x.get('group') for x in attention)),all_have_originals=all(bool(x.get('originals')) for x in attention),all_have_sources=all(bool(x.get('sources')) for x in attention),unique_messages=len({x.get('text') for x in attention})==len(attention))
            entry['completion']=data.get('result_completion')
            # Completion can contain clinical labels; retain only platform state and label.
            if isinstance(entry['completion'],dict):entry['completion']={k:entry['completion'].get(k) for k in ('state','label')}
            if marker:
                bh,br=r.api('/api/v1/skill-runs/'+rid+'/batch-check');assert bh==200
                ledger=br['data']['items'];durations=[]
                for item in ledger:
                    child=c.execute('SELECT started_at,ended_at,duration_ms FROM general_runs WHERE run_id=%s',(item.get('child_run_id'),)).fetchone()
                    durations.append(dict(item_index=item['item_index'],child_run_id=item.get('child_run_id'),status=item['status'],timing_fields_present=all(k in item for k in ('started_at','ended_at','duration_ms')),timing_matches_db=all(item.get(k)==(child or {}).get(k) for k in ('started_at','ended_at','duration_ms')),duration_ms=item.get('duration_ms')))
                entry['batch_item_timings']=durations
                assert all(x['timing_fields_present'] and x['timing_matches_db'] for x in durations)
            after=r.obj(c.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['output_object_json'])
            entry['all_gets_report_unchanged']=before==cur.digest(after)
            assert entry['all_gets_report_unchanged'] and entry['capability_identity_matches'] and entry['wrapper_identity_matches'] and entry['material_binding_matches'] and bad==0
            results.append(entry)
    r.dump('current-projections.json',results)
    records=r.dataset();skill='e6464651-3081-4614-b897-7a834fab11c6'
    from urllib.parse import urlencode
    checks=[]
    for ran in (None,'yes','no'):
        params=dict(skill_id=skill,ready_only='true',ids_only='true')
        if ran:params['ran']=ran
        code,res=r.api('/api/v1/patient-records/encounters?'+urlencode(params));assert code==200
        data=res['data'];ids={x['encounter_id'] for x in data['items']}
        checks.append(dict(ran=ran,http=code,total=data['total'],selectable_count=data.get('selectable_count'),returned_count=data.get('returned_count'),items_match_returned_count=len(data['items'])==data.get('returned_count'),frozen_records_in_result=[label for label,x in records.items() if x['encounter_id'] in ids],identity_only=all(set(x)=={'encounter_id','version_id'} for x in data['items'])))
    r.dump('record-list-projection.json',checks)
    print('当前投影核对完毕；仅白名单字段落盘',len(results))

if __name__=='__main__':main()
