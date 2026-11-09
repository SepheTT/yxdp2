"""Deterministic group coverage and UI fixtures, with no database or model access."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import json
import gzip
import runpy
from uuid import uuid5, NAMESPACE_URL

from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.authoring_questions import DraftAnswer
from app.services import authoring_questions as q, authoring_question_groups as g

ROOT=Path(__file__).resolve().parent
fixture=runpy.run_path(str(ROOT/'burden-fixtures.py'))


def public(draft,state):
    p=g.compact_public_projection(q.projection(draft,state))
    form=AuthoringFormInput(name='合成创建草稿',authoring_questions=state).model_dump()
    form.update(p['sections'])
    form['authoring_questions']={k:state[k] for k in ('schema_version','original_requirement')}
    return dict(form_draft_id=draft,schema_version='authoring_form_v1',revision=len(state['group_confirmations']),state='editing',
        created_at='2026-11-08T00:00:00Z',updated_at='2026-11-08T00:00:00Z',authoring_flow='questions_v1',authoring_status='incomplete',
        form=form,registered_items=state['items'],questionnaire=p,assist={},confirmation_history=[],authoring_checkpoint=None,authoring_checkpoints=[])


def approve(draft,state,gid):
    identity=draft+':'+gid+':'+str(len(state['group_confirmations']))
    p=q.projection(draft,state);group=next(v for v in p['groups'] if v['group_id']==gid);payload=fixture['payload'](p,gid,request_id=str(uuid5(NAMESPACE_URL,'request:'+identity)))
    g.validate_group(state,p,group,payload,{})
    return g.confirm_state(state,p,group,payload,confirmation_id=str(uuid5(NAMESPACE_URL,'receipt:'+identity)),user_id='synthetic-author',now='2026-11-08T00:00:00Z',revision=0)


if __name__=='__main__':
    snapshots={};records=[]
    for name,n,expected in [('ppi',696,36),('lab',578,38)]:
        draft,state,items=fixture['case'](name)
        snapshots[name+'_initial']=public(draft,state)
        plan=next(p for p in fixture['package'](name,draft,state,items) if p['group']['group_id']=='G6.availability')
        g.save_group(draft,state,fixture['edit_for'](state,plan));snapshots[name+'_staged']=public(draft,state)
        approve(draft,state,'G6.availability');snapshots[name+'_confirmed']=public(draft,state)
        if name=='ppi':
            row=next(r for r in q.manifest(draft,state) if r['template_id']=='G6.missing')
            state['answers'][row['question_id']]=DraftAnswer(requested_disposition='pending',pending_reason='该字段单独待补，不能回退共用答案。').model_dump()
            state['resolution_bindings'][row['question_id']]=dict(resolution_kind='direct',confirmation_id=None)
            snapshots['ppi_exception']=public(draft,state)
        draft,state,items=fixture['case'](name)
        ids={r['question_id'] for r in q.manifest(draft,state)}
        for plan in fixture['package'](name,draft,state,items):
            edit=fixture['edit_for'](state,plan);g.save_group(draft,state,edit)
            if name=='ppi' and edit['group']['group_id']=='G8.shape':snapshots['ppi_output_ready']=public(draft,state)
            approve(draft,state,edit['group']['group_id'])
        last=g.receipts(state)
        state['shape_receipt']=dict(output_decisions={r['question_id']:last[r['question_id']]['confirmation_id'] for r in q.manifest(draft,state) if r['template_id'] in q.OUTPUT|{'G8.labels'}})
        p=q.projection(draft,state)
        assert p['requirements_complete'] and p['resolved_count']==n and len(last)==n
        assert {r['question_id'] for r in p['questions']}==ids
        assert p['confirmation_count']==expected
        counters=Counter(c['family_id'][:2] for c in state['group_confirmations'])
        answer_counters=Counter()
        seen=set()
        for r in p['questions']:
            did=last[r['question_id']]['decision_id']
            if did not in seen:answer_counters[r['template_id'][:2]]+=1;seen.add(did)
        records.append(dict(kind=name,total=n,resolved=n,content_confirmations=p['confirmation_count'],independent_answers=p['independent_answer_count'],
            by_group_confirmations=dict(counters),by_group_answers=dict(answer_counters),
            required_manifest_hash=p['required_manifest_hash'],confirmation_hash=p['confirmation_hash'],body_hash=p['body_hash'],
            body_characters=sum(len(s) for s in p['sections'].values()),
            resolution_map=p['resolution_map'],decision_catalog=list(state['shared_decisions'].values()),
            group_receipts=state['group_confirmations'],adopted_body=p['sections'],
            clinical_validation=False,real_user_time_measured=False))
        print(name,n,'leaves; C=',p['confirmation_count'],'A=',p['independent_answer_count'],dict(counters),dict(answer_counters))
    (ROOT/'burden-ui-fixtures.json.gz').write_bytes(gzip.compress((json.dumps(snapshots,ensure_ascii=False,separators=(',',':'))+'\n').encode(),mtime=0))
    (ROOT/'burden-synthetic-evidence.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
