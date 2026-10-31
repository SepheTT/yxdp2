"""Batch order, child isolation, 101-item boundary, cancellation; readonly DB."""
import collections
import json
import reproof as r

def main():
    inventory=json.loads((r.OUT/'inventory.json').read_text())
    with r.db() as c:
        for label,filename in [('正式批量-975afb2d-不存在-4459ee6d','batch.json'),('101项边界-全不存在记录','boundary-101.json')]:
            rid=next(x['run_id'] for x in inventory if x['name']==label)
            row=c.execute('SELECT status,inputs_json,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            inputs=r.obj(row['inputs_json']);out=r.obj(row['output_object_json'])
            expected=inputs['general_input']['encounters']
            items=c.execute('SELECT i.item_index,i.status,i.child_run_id,i.error_code,i.encounter_id,i.version_id,r.started_at,r.ended_at FROM workflow_v2_iteration_items i LEFT JOIN general_runs r ON r.run_id=i.child_run_id WHERE i.parent_run_id=%s ORDER BY i.item_index',(rid,)).fetchall()
            saved=[]
            for item in items:
                i=item['item_index']
                saved.append({k:item[k] for k in ('item_index','status','child_run_id','error_code','started_at','ended_at')})
                saved[-1].update(version_prefix=(item['version_id'] or '')[:8],
                    input_matches=all(item[k]==expected[i][k] for k in ('encounter_id','version_id')))
            data=dict(run_id=rid,status=row['status'],configured_concurrency=inputs.get('_batch_check',{}).get('concurrency'),
                expected_items=len(expected),actual_items=len(items),counts=dict(collections.Counter(x['status'] for x in items)),
                batch_status=out.get('batch_status') if out.get('batch_status') in ('completed','completed_with_failures','cancelled','partial') else None,ordered_items_matching=sum(x['input_matches'] for x in saved),items=saved)
            r.dump(filename,data)
            print(label,{k:v for k,v in data.items() if k not in ('items','batch_status')})
        rid=next(x['run_id'] for x in inventory if x['name']=='取消用例')
        row=c.execute('SELECT status,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        data=json.loads((r.OUT/'cancel.json').read_text())
        data.update(final_status=row['status'],report_present=bool(r.obj(row['output_object_json'])),model_calls_final=c.execute('SELECT count(*) n FROM llm_call_audit WHERE run_id=%s',(rid,)).fetchone()['n'])
        r.dump('cancel.json',data)
        print('cancel',data)
if __name__=='__main__':main()
