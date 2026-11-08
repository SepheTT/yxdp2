"""Pure synthetic expansion and exact-text evidence; no DB/model/application startup."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
import app
from app.schemas.authoring_questions import DraftAnswer, QuestionnaireState, RegisteredItem
from app.services import authoring_questions as q

ROOT=Path(__file__).resolve().parent
assert Path(app.__file__).resolve().is_relative_to(ROOT.parents[1]/'backend')

def case(name):
    draft=str(uuid5(NAMESPACE_URL,'b1:'+name))
    raw='帮我检查住院病历里的 PPI 使用是否合理' if name=='ppi' else '示意：按每个独立测次核对合成报告，逐次保留，不代替专业判断'
    state=QuestionnaireState(original_requirement=raw).model_dump()
    items={}
    def add(key,kind,label,*,aspects=('a',),scenarios=(),fields=(),related=(),roles=()):
        value=RegisteredItem(id=str(uuid5(NAMESPACE_URL,name+':'+key)),kind=kind,label=label,
            aspect_ids=[items[x]['id'] for x in aspects],scenario_ids=[items[x]['id'] for x in scenarios],
            field_ids=[items[x]['id'] for x in fields],related_ids=[items[x]['id'] for x in related],roles=list(roles)).model_dump()
        items[key]=value;state['items'].append(value)
    add('a','aspect','合成：理由与前提' if name=='ppi' else '合成：逐测次核对',aspects=())
    if name=='ppi':
        add('b','aspect','合成：持续或转换',aspects=());add('c','aspect','合成：数量与速率',aspects=())
        scopes=('a','b','c')
        for key,label in [('temporary','合成单次或临时'),('inside','合成任务内执行'),('outside','合成范围外计划'),('interrupted','合成中断或变化后')]:
            add(key,'scenario',label,aspects=scopes)
        for key,label in [('ordered','合成开立时间'),('executed','合成实际执行时间'),('effective','合成有效区间')]:
            add(key,'field',label,roles=('time',),aspects=scopes,scenarios=('temporary','inside','outside','interrupted'))
        add('end','field','合成范围外计划结束端点',roles=('time',),aspects=('b',),scenarios=('outside',))
        add('duration','field','合成范围外计划时长',aspects=('b',),scenarios=('outside',))
        add('quantity','field','合成数量字段',aspects=('c',),scenarios=('temporary','inside'))
        add('rate','field','合成速率字段',aspects=('c',),scenarios=('temporary','inside'))
        add('summary','expression','合成原话：“概括性用途”，未提供答案',roles=('summary',))
        for key,label,scope in [('single','合成单项因素甲',('a',)),('related','合成相关条件乙',('a',)),('threshold','合成参数适用条件丙',('a',)),('counter','合成阶段变化及反证丁',('b',))]:
            add(key,'condition',label,aspects=scope)
        add('parameter','parameter','合成参数丙（无数值或默认单位）',related=('threshold',))
        add('source','source','合成条款来源角色',aspects=scopes,fields=('ordered','executed','effective','end','duration','quantity','rate'))
        add('continuous','relationship','合成跨日、多行和多次关系',aspects=('b',),fields=('executed','effective'))
        add('interruption','relationship','合成中断前后关系',aspects=('b',),fields=('executed','effective'))
    else:
        scenarios=('initial','repeat','revision','join','gap')
        for key,label in zip(scenarios,('合成初次记录','合成复测或新事件','合成更正或撤回','合成跨行跨页配组','合成字段缺失与冲突')):
            add(key,'scenario',label)
        for key,label,scope,roles in [
            ('event','合成事件标识',scenarios,()),('carrier','合成载体标识',scenarios,()),
            ('sample','合成采样时间',('initial','repeat','revision'),('time',)),('report','合成报告时间',('initial','repeat','revision'),('time',)),
            ('export','合成导出时间',('revision','join'),('time',)),('value','合成原始结果表达',('initial','repeat','revision'),()),
            ('unit','合成单位与倍率',('initial','gap'),()),('range','合成参照范围原文',('initial','gap'),()),
            ('state','合成状态及替代关系',('revision',),())]:
            add(key,'field',label,scenarios=scope,roles=roles)
        add('source','source','合成报告正文与表头脚注角色',fields=('event','carrier','sample','report','export','value','unit','range','state'))
        for key,label in [('duplicate','合成同源重复载体'),('new_event','合成再次观察与新事件'),('revision_link','合成更正对应原测次'),('page_join','合成跨行跨页关联')]:
            add(key,'relationship',label,fields=('event','carrier'))
        for key,label in [('blank','合成空白表达'),('bounded','合成限定表达'),('withdrawn','合成撤回状态'),('replacement','合成替代关系')]:
            add(key,'expression',label)
        add('condition','condition','合成范围适用条件')
        add('calc','calculation','合成转换声明（仅登记，不执行）')
        add('operand','representation','合成原值及表示',related=('calc',))
        add('parameter','parameter','合成转换参数（无默认值）',related=('condition',))
    q.validate_items(state)
    return draft,state,items

def record(name):
    draft,state,items=case(name);projection=q.projection(draft,state);rows=projection['questions']
    def ids(template,*keys):
        bound={items[k]['id'] for k in keys}
        return [r['question_id'] for r in rows if r['template_id']==template and bound<=set(r['bindings'])]
    mapping=({
        'P01':ids('G2.purpose','summary'),'P02':ids('G2.single','single'),'P03':ids('G2.premise','related'),
        'P04':ids('G7.value','parameter')+ids('G2.premise','threshold'),
        'P05':sum((ids(t,'temporary') for t in ('G1.include','G1.exclude','G8.na')),[]),
        'P06':ids('G4.repeat','continuous')+ids('G4.segment','interrupted'),'P07':ids('G1.boundary','outside'),
        'P08':ids('G6.missing','b','outside','end')+ids('G6.missing','b','outside','duration'),
        'P09':sum((ids(t,k) for t in ('G3.time_role','G3.window') for k in ('ordered','executed','effective')),[]),
        'P10':ids('G5.stage','interrupted')+ids('G5.counterevidence','counter'),
        'P11':sum((ids(t,k) for t in ('G6.missing','G6.unread','G6.unreadable','G6.conflict','G6.impact') for k in ('quantity','rate','executed','ordered')),[]),
    } if name=='ppi' else {
        'M03':ids('G4.duplicate','duplicate')+ids('G4.repeat','new_event'),
        'M04':ids('G7.meaning','replacement')+ids('G3.version_use','state'),
        'M05':ids('G6.missing','gap','unit')+ids('G6.missing','gap','range'),
        'M06':ids('G4.uncertain_duplicate','revision_link')+ids('G6.conflict','gap','carrier'),
    })
    assert all(mapping.values()),mapping
    assert set(r['template_id'] for r in rows)==set(q.TEMPLATES)
    return dict(evidence_kind='pure_synthetic_expansion_not_clinical_validation',kind=name,draft_id=draft,
        original_requirement=state['original_requirement'],skeleton_version=q.SKELETON_VERSION,total=projection['total'],
        unresolved_count=projection['unresolved_count'],requirements_complete=projection['requirements_complete'],
        by_group=dict(Counter(r['template_id'].split('.')[0] for r in rows)),registered_items=state['items'],entry_mapping=mapping,
        required_manifest_hash=projection['required_manifest_hash'],
        questions=[{k:r[k] for k in ('question_id','template_id','prompt','bindings','status','pending_reason','destination','target_binding')} for r in rows])

def diff():
    draft,state,_=case('lab')
    text='仅在合成前提甲成立时核对，不推断乙；保留“可能”，例外另行核对。\r\n第二行逐字保留。'
    question=next(r for r in q.projection(draft,state)['questions'] if r['template_id']=='G1.unit')
    answer=DraftAnswer(text=text,scope='本题已登记的合成对象',premise='仅在合成前提甲成立时',
        sources=[dict(kind='author_text',fragment=text,original_text=text)]).model_dump()
    state['answers'][question['question_id']]=answer
    candidate=q.projection(draft,state);question=next(r for r in candidate['questions'] if r['question_id']==question['question_id'])
    q.validate_answer(question,answer,candidate['questions'])
    receipt=dict(question_id=question['question_id'],confirmation_id=str(uuid5(NAMESPACE_URL,'b1-unit-receipt')),
        fingerprint=question['fingerprint'],answer_hash=question['answer_hash'],readback_hash=question['readback_hash'],
        source_hash=question['source_hash'],target_before_hash=question['target_before_hash'],dependencies={},
        confirmed_by='synthetic-author',confirmed_at='2026-11-08T00:00:00Z',request_id='synthetic-unit-confirm',
        answer=deepcopy(answer),adopted_text=q.adopted_text(answer,'author'),status='confirmed_author')
    state['confirmations'].append(receipt);confirmed=q.projection(draft,state)
    assert text not in str(candidate['sections']) and confirmed['sections']['checks'].count(text)==1
    assert not confirmed['requirements_complete']
    state['answers'][question['question_id']]['text']='下一份未确认候选不得进入正文。'
    stale=q.projection(draft,state);assert not stale['sections']['checks']
    return dict(evidence_kind='pure_unit_diff_PG_counterparts_are_in_test_authoring_questions_pg',
        raw_answer=text,candidate_body=candidate['sections'],confirmation=receipt,confirmed_body=confirmed['sections'],
        exact_answer_utf8_sha256=__import__('hashlib').sha256(text.encode()).hexdigest(),single_target_append_count=1,
        other_questions_still_unresolved=confirmed['unresolved_count'],after_edit_body=stale['sections'],
        after_edit_status=next(r['status'] for r in stale['questions'] if r['question_id']==question['question_id']))

if __name__=='__main__':
    records=[record('ppi'),record('lab')]
    (ROOT/'synthetic-expansions.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
    (ROOT/'confirmation-diff.json').write_text(json.dumps(diff(),ensure_ascii=False,indent=2)+'\n')
    for value in records:print(value['kind'],value['total'],'unresolved',value['unresolved_count'],'mapped entries',len(value['entry_mapping']))
    print('Exact-text candidate/confirmation/stale diff verified. No DB or model call.')
