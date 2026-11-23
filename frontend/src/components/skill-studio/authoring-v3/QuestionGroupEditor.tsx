"use client";
import {useEffect,useRef,useState} from 'react';
import type {AuthoringFormDraft,AuthoringQuestion,QuestionGroup,QuestionGroupDraft,QuestionAnswer,QuestionnaireEdit,SharedQuestionDecisionInput} from '@/lib/api';
import {Button} from '@/components/ui/button';
import {answerSignature,blankAnswer,groupNames,itemKinds,questionResolved,questionStatus} from './questionnaire-model';
import {QuestionSource} from './QuestionSource';
import {QuestionCoverageTable} from './QuestionCoverageTable';
import {QuestionAnswerEditor,type QuestionActions} from './QuestionChecklist';
import {useAuthoringLeaveGuard} from './use-authoring-form';
import {QuestionImpactEditor,gapNames as gaps} from './QuestionImpactEditor';

const cls='mt-1 w-full rounded border bg-background p-2';
const groupEpoch=(g:QuestionGroup)=>g.group_readback_hash+':'+!!g.source_unavailable;
const questionEpoch=(q:AuthoringQuestion)=>q.readback_hash+':'+!!q.source_unavailable;
const hasInput=(a:QuestionAnswer)=>!!(a.text||a.reason||a.pending_reason||a.scope||a.premise||a.impact||a.responsibility||a.sources.length||a.labels.length);
type TableInput={group:QuestionGroupDraft;decisions:SharedQuestionDecisionInput[]};
type NADraft={templates:string[];reason:string;impact:string;kinds:SharedQuestionDecisionInput['empty_inventory_kinds']};
type ExceptionInput={answer:QuestionAnswer;choice:string;dependenciesComplete?:boolean;dependencyDecisionIds?:string[];impactCases?:SharedQuestionDecisionInput['impact_cases']};
function candidate(d:SharedQuestionDecisionInput):SharedQuestionDecisionInput {
  return {decision_id:d.decision_id,template_id:d.template_id,answer:d.answer,dependency_decision_ids:d.dependency_decision_ids,
    dependencies_complete:d.dependencies_complete,empty_inventory_kinds:d.empty_inventory_kinds,impact_cases:d.impact_cases};
}
export function resolvedQuestion(draft:AuthoringFormDraft,q:AuthoringQuestion) {
  const decision=q.decision_ref?draft.questionnaire?.shared_decisions?.[q.decision_ref]:undefined;
  return q.decision_ref?{...q,answer:decision?.answer||blankAnswer(),source_unavailable:q.source_unavailable||decision?.source_unavailable}:q;
}
function serverInput(draft:AuthoringFormDraft,g:QuestionGroup):TableInput {
  return {group:g.draft,decisions:Object.values(draft.questionnaire?.shared_decisions||{}).filter(d=>g.template_ids.includes(d.template_id)).map(candidate)};
}

export function QuestionGroupChecklist({draft,names,busy,actions,output=false,onShape,onDirty,registerSave,focusQuestionId,onPreview,canLeave}: {
  draft:AuthoringFormDraft;names:Record<string,string>;busy:boolean;actions:QuestionActions;output?:boolean;onShape:()=>void;
  onDirty:(v:boolean)=>void;registerSave:(fn:()=>Promise<boolean>)=>void;focusQuestionId?:string;onPreview?:(g:QuestionGroup|null)=>void;canLeave?:()=>boolean;
}) {
  const groups=(draft.questionnaire?.groups||[]).filter(g=>output?g.group_id==='G8.shape':g.group_id!=='G8.shape');
  const light=draft.questionnaire?.authoring_profile==='b1_light/v1';
  const questions=(draft.questionnaire?.questions||[]).filter(q=>!light||draft.questionnaire?.template_responsibilities?.[q.template_id]!=='P'&&q.template_id!=='G1.aspects');
  const [active,setActive]=useState('');
  const [inputs,setInputs]=useState<Record<string,TableInput>>({});
  const inputEpochs=useRef<Record<string,string>>({});
  const [exceptionId,setExceptionId]=useState('');
  const [exceptions,setExceptions]=useState<Record<string,ExceptionInput>>({});
  const exceptionEpochs=useRef<Record<string,string>>({});
  const [preview,setPreview]=useState<Record<string,string>>({});
  const [naDrafts,setNADrafts]=useState<Record<string,NADraft>>({});
  const [customDirty,setCustomDirty]=useState(false);
  const customSave=useRef<()=>Promise<boolean>>(async()=>true);
  const registerCustom=useRef((fn:()=>Promise<boolean>)=>{customSave.current=fn;});
  const seeded=useRef<Record<string,TableInput>>({});
  const liveTables=useRef<Record<string,TableInput>>({});
  const group=groups.find(g=>g.group_id===active)||groups.find(g=>g.unresolved_count>0&&!g.unconfirmed_dependency_question_ids?.length)||groups.find(g=>g.unresolved_count>0)||groups[0];
  function openEditor(groupId:string,questionId=''){
    if(group?.group_id===groupId&&exceptionId===questionId)return;
    if(canLeave&&!canLeave())return;
    setActive(groupId);setExceptionId(questionId);
  }
  useEffect(()=>{const q=questions.find(q=>q.question_id===focusQuestionId);if(q?.family_id)openEditor(q.family_id,q.question_id);},[focusQuestionId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{if(exceptionId&&exceptionId===focusQuestionId){const element=document.getElementById('question-'+exceptionId);element?.focus();element?.scrollIntoView({block:'nearest'});}},[exceptionId,focusQuestionId]);
  const tableEdits=Object.entries(inputs).filter(([gid,value])=>{
    const g=groups.find(g=>g.group_id===gid);return g&&(!g.source_unavailable||inputEpochs.current[gid]===groupEpoch(g))&&answerSignature(value)!==answerSignature(serverInput(draft,g));
  }).map(([,value])=>({action:'save_group' as const,...value}));
  const exceptionEdits=Object.entries(exceptions).filter(([qid,value])=>{
    const q=questions.find(q=>q.question_id===qid);return q&&(!q.source_unavailable||exceptionEpochs.current[qid]===questionEpoch(q))&&(answerSignature(q.answer)!==answerSignature(value.answer)||q.resolution_kind!=='direct'
      ||!!value.dependenciesComplete!==!!q.dependencies_complete||answerSignature(value.dependencyDecisionIds||[])!==answerSignature(q.dependency_decision_ids||[])
      ||answerSignature(value.impactCases||[])!==answerSignature(q.impact_cases||[]));
  }).map(([qid,value])=>({action:'answer' as const,question_id:qid,answer:value.answer,
    dependencies_complete:!!value.dependenciesComplete,dependency_decision_ids:value.dependencyDecisionIds||[],impact_cases:value.impactCases||[]}));
  const pendingNA=Object.values(naDrafts).some(v=>v.templates.length||v.reason||v.impact||v.kinds.length);
  const dirty=tableEdits.length+exceptionEdits.length>0||customDirty||pendingNA;
  useAuthoringLeaveGuard(dirty);
  useEffect(()=>{onDirty(dirty);},[dirty,onDirty]);
  const saveRef=useRef(async()=>true);
  async function saveTables(edits:QuestionnaireEdit[]) {
    const captured=Object.fromEntries(edits.filter(e=>e.action==='save_group').map(e=>[e.group!.group_id,inputs[e.group!.group_id]]));
    const prepared=edits.map(e=>e.action==='save_group'?{...e,group:{...e.group!,members:e.group!.members.map(m=>({...m,replaces_resolution_ref:questions.find(q=>q.question_id===m.question_id)?.resolution_ref||null}))}}:e);
    const result=await actions.editQuestions(prepared);
    if(result)setInputs(prev=>Object.fromEntries(Object.entries(prev).filter(([gid,value])=>!captured[gid]||answerSignature(value)!==answerSignature(captured[gid]))));
    return result;
  }
  saveRef.current=async()=>{
    const edits=[...tableEdits,...exceptionEdits];
    if(edits.length&&!await saveTables(edits))return false;
    // A staged decision remains local until the author adds it to the table.
    return await customSave.current()&&!pendingNA;
  };
  useEffect(()=>{registerSave(()=>saveRef.current());},[registerSave]);
  useEffect(()=>{onPreview?.(group&&preview[group.group_id]===group.group_readback_hash&&!dirty&&!group.source_unavailable?group:null);},[group,preview,dirty,onPreview]);
  if(!group)return <p>正在读取主题表与完整覆盖清单；名单未就绪时不能确认。</p>;
  const server=serverInput(draft,group);
  if(!seeded.current[group.group_id])seeded.current[group.group_id]=server.decisions.length?server:{...server,decisions:group.template_ids.map(template_id=>({
    decision_id:crypto.randomUUID(),template_id,answer:blankAnswer(),dependency_decision_ids:[],dependencies_complete:false,empty_inventory_kinds:[],impact_cases:[]}))};
  const local=group.source_unavailable&&inputEpochs.current[group.group_id]!==groupEpoch(group)?server:inputs[group.group_id]||((server.decisions.length)?server:seeded.current[group.group_id]);
  liveTables.current[group.group_id]=local;
  const groupDirty=tableEdits.some(e=>e.group.group_id===group.group_id);
  const legacyDirects=questions.filter(q=>q.family_id===group.family_id&&q.resolution_kind==='direct'&&questionResolved(q.status));
  const na=naDrafts[group.group_id]||{templates:[],reason:'',impact:'',kinds:[]};
  function updateNA(value:Partial<NADraft>){setNADrafts(prev=>({...prev,[group!.group_id]:{...na,...value}}));}
  const naProtected=na.templates.some(t=>local.decisions.some(d=>d.template_id===t&&(d.answer.text||d.answer.reason||d.answer.pending_reason||d.answer.sources.length)));
  function applyNA(){
    const decisions=local.decisions.filter(d=>!na.templates.includes(d.template_id));
    const members=local.group.members.filter(m=>!na.templates.includes(local.decisions.find(d=>d.decision_id===m.decision_id)?.template_id||''));
    for(const template_id of na.templates){const decision_id=crypto.randomUUID();decisions.push({decision_id,template_id,answer:{...blankAnswer(),requested_disposition:'not_applicable',reason:na.reason,impact:na.impact},
      dependency_decision_ids:[],dependencies_complete:false,empty_inventory_kinds:na.kinds,impact_cases:[]});
      questions.filter(q=>q.template_id===template_id&&q.resolution_kind!=='direct').forEach(q=>members.push({question_id:q.question_id,decision_id,replaces_resolution_ref:q.resolution_ref||null,replace_independent:false}));}
    change({group:{...local.group,members},decisions});setNADrafts(prev=>({...prev,[group!.group_id]:{templates:[],reason:'',impact:'',kinds:[]}}));
  }
  function change(value:TableInput) {liveTables.current[group!.group_id]=value;inputEpochs.current[group!.group_id]=groupEpoch(group!);setInputs(prev=>({...prev,[group!.group_id]:value}));setPreview(prev=>({...prev,[group!.group_id]:''}));onPreview?.(null);}
  function decisionChange(id:string,value:Partial<SharedQuestionDecisionInput>) {
    const current=liveTables.current[group!.group_id]||local;
    change({...current,decisions:current.decisions.map(d=>d.decision_id===id?{...d,...value}:d)});
  }
  function chooseMembers(did:string,qids:string[],replaceIndependent=false) {
    const next=local.group.members.filter(m=>m.decision_id!==did&&!qids.includes(m.question_id));
    qids.forEach(qid=>{const q=questions.find(q=>q.question_id===qid)!;next.push({question_id:qid,decision_id:did,
      replaces_resolution_ref:q.resolution_ref||null,replace_independent:replaceIndependent});});
    change({...local,group:{...local.group,members:next}});
  }
  const viewed=preview[group.group_id]===group.group_readback_hash&&!dirty;
  const exceptionQuestion=questions.find(q=>q.question_id===exceptionId&&q.family_id===group.family_id);
  const exception=exceptionQuestion?exceptionQuestion.source_unavailable&&exceptionEpochs.current[exceptionQuestion.question_id]!==questionEpoch(exceptionQuestion)?{answer:blankAnswer(),choice:''}:exceptions[exceptionQuestion.question_id]||{answer:resolvedQuestion(draft,exceptionQuestion).answer,
    choice:hasInput(resolvedQuestion(draft,exceptionQuestion).answer)?resolvedQuestion(draft,exceptionQuestion).answer.requested_disposition:'',
    dependenciesComplete:exceptionQuestion.dependencies_complete,dependencyDecisionIds:exceptionQuestion.dependency_decision_ids,impactCases:exceptionQuestion.impact_cases}:null;
  const progress=draft.questionnaire?.table_progress;
  return <div className="space-y-4">
    {light?<p className="text-sm text-muted-foreground">可以只补充这次需要明确的细节，不必填完整张表；未采用的内容按通常的判断方法处理。</p>:!output&&<div role="status"><p>确认表 {progress?.confirmed||0}/{progress?.total||32}，待补 {progress?.pending||0} 表，待重核 {progress?.stale||0} 表。</p>
      <p>本轮内容确认 {draft.questionnaire?.confirmation_count||0} 次；独立答案 {draft.questionnaire?.independent_answer_count||0} 份。覆盖项有效 {draft.questionnaire?.resolved_count}/{draft.questionnaire?.total}。</p>
      {!!draft.questionnaire?.legacy_confirmation_receipt_count&&<p>另保留旧逐项凭据 {draft.questionnaire.legacy_confirmation_receipt_count} 项；旧凭据数量不计作本轮点击次数。</p>}</div>}
    <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(12rem,1fr)_minmax(0,4fr)]">
      {!output&&<nav aria-label="主题表目录" className="max-h-[75vh] overflow-y-auto rounded border p-3">{Object.entries(groupNames).map(([key,title])=>{
        const list=groups.filter(g=>g.group===key);return list.length?<details key={key} open={group.group===key}><summary>{title}</summary><ul>{list.map(g=><li key={g.group_id}>
          <button className="my-2 text-left underline" type="button" aria-current={group.group_id===g.group_id?'true':undefined} onClick={()=>openEditor(g.group_id)}>
            {g.title} · {light?(g.resolved_count?'已采用补充':g.stale_count?'有修改，当前按通常的判断方法':'按通常的判断方法'):g.status==='confirmed'?'已确认':g.stale_count?`部分待重核 ${g.stale_count} 项`:`待补 ${g.unresolved_count} 项`}</button></li>)}</ul></details>:null;
      })}<Button variant="outline" onClick={onShape}>{light?'结果栏目与排序':'到③输出样式'}</Button></nav>}
      <section className="min-w-0 space-y-4" aria-label="当前主题表">
        <h2 className="font-medium">{group.title}</h2><p>同一问题可明确共用；不同问题各自留格。独立例外不会被范围填充覆盖。当前成员名单封闭，后续新增项须另行确认。</p>
        {!!group.unconfirmed_dependency_question_ids?.length&&<div role="status" className="rounded border p-3"><p>本表登记关联的参数定义尚未确认。可先保存本表输入，实际采用前须核对参数值、单位与边界；声明依赖完整不能取消登记关联。</p>
          {group.unconfirmed_dependency_question_ids.map(id=>{const q=questions.find(q=>q.question_id===id);return q?<p key={id}><button type="button" className="underline" onClick={()=>openEditor(q.family_id||'')}>先核对：{q.prompt}</button></p>:null;})}</div>}
        {legacyDirects.length>0&&<div><p>本表还有 {legacyDirects.length} 项有效直接回答。可以逐项保留原答案作为本表候选，原凭据不会在保存候选时撤销；新采用仍须本次完整回读与确认。</p>
          <Button variant="outline" disabled={busy||dirty} onClick={()=>{const decisions=local.decisions.filter(d=>d.answer.text||d.answer.reason||local.group.members.some(m=>m.decision_id===d.decision_id));const members=[...local.group.members];
            for(const q of legacyDirects){const decision_id=crypto.randomUUID();decisions.push({decision_id,template_id:q.template_id,answer:q.answer,dependency_decision_ids:q.dependency_decision_ids||[],dependencies_complete:!!q.dependencies_complete,empty_inventory_kinds:[],impact_cases:q.impact_cases||[]});
              const index=members.findIndex(m=>m.question_id===q.question_id);if(index>=0)members.splice(index,1);members.push({question_id:q.question_id,decision_id,replaces_resolution_ref:q.resolution_ref||null,replace_independent:true});}
            change({group:{...local.group,members},decisions});}}>将本表有效直接回答逐项列为候选，保留原文与确认历史</Button></div>}
        {!output&&<details><summary>{light?'为选中的问题共用一份“不涉及”说明':'为本主题明确选择的模板共用一份“不涉及”理由'}</summary>
          <p>{light?'先保存填写，再核对实际适用的内容；已有独立答案和例外会保留。':'只生成候选；逐模板、逐成员保留去向。已有独立答案、未保存输入和例外均保留，不跨主题批准。'}</p>
          {group.template_ids.filter(t=>!['G1.aspects','G2.facts'].includes(t)).map(t=><label className="block" key={t}><input type="checkbox" checked={na.templates.includes(t)} onChange={e=>updateNA({templates:e.target.checked?[...na.templates,t]:na.templates.filter(v=>v!==t)})}/>{group.template_prompts[t]}</label>)}
          <label className="block">这份共用声明的不涉及理由<textarea className={cls} value={na.reason} onChange={e=>updateNA({reason:e.target.value})}/></label>
          <label className="block">这份声明的影响范围<textarea className={cls} value={na.impact} onChange={e=>updateNA({impact:e.target.value})}/></label>
          <label>若以某类登记清单为空为前提，明确选择<select multiple className={cls} value={na.kinds} onChange={e=>updateNA({kinds:Array.from(e.target.selectedOptions).map(o=>o.value as typeof na.kinds[number])})}>{Object.entries(itemKinds).map(([key,title])=><option key={key} value={key}>{title}</option>)}</select></label>
          {naProtected&&<p role="status">{light?'选中的问题已有独立填写，请回原处核对；本说明不会覆盖它。':'选中模板已有独立候选，请回原格核对；本声明不会覆盖它。'}</p>}
          <Button variant="outline" disabled={busy||!na.templates.length||!na.reason.trim()||!na.impact.trim()||naProtected} onClick={applyNA}>{light?'保存所选内容的不涉及说明':'为选中模板及上列当前成员生成不涉及候选'}</Button>
          {(na.reason||na.impact||na.templates.length>0)&&<p>请先生成明确候选，或清空此声明；尚未把这些输入作为有效回答。</p>}
        </details>}
        {group.source_unavailable&&<p role="alert">本表出处已无法读取，原文与旧回读已隐藏。请重新选择可读条款；旧确认不能继续采用。</p>}
        <div className="overflow-x-auto"><table className="w-full border-collapse" aria-label="本表独立回答格"><thead><tr><th className="border p-2 text-left">问题与独立回答</th><th className="border p-2 text-left">明确采用范围</th></tr></thead>
          <tbody>{local.decisions.map((d,index)=><DecisionRow key={d.decision_id+(group.source_unavailable?':unavailable':'')} decision={d} number={index+1} group={group} draft={draft} names={names} busy={busy}
            assignments={Object.fromEntries(local.group.members.map(m=>[m.question_id,m.decision_id]))}
            members={local.group.members.filter(m=>m.decision_id===d.decision_id).map(m=>m.question_id)}
            onChange={value=>decisionChange(d.decision_id,value)} onSelect={ids=>chooseMembers(d.decision_id,ids)}
            onRemove={qid=>change({...local,group:{...local.group,members:local.group.members.filter(m=>m.question_id!==qid)}})} />)}</tbody></table></div>
        {local.decisions.length>8&&<p role="status">本表不同回答较多，建议按同一主题分批核对；未选项继续待补，内容不会截断。</p>}
        <label>需要不同答案的问题<select className={cls} aria-label="添加独立回答的问题" value="" onChange={e=>{if(e.target.value)change({...local,decisions:[...local.decisions,{decision_id:crypto.randomUUID(),template_id:e.target.value,
          answer:blankAnswer(),dependency_decision_ids:[],dependencies_complete:false,empty_inventory_kinds:[],impact_cases:[]}]});}}><option value="">为本表问题添加一份不同范围的回答</option>
          {group.template_ids.map(t=><option key={t} value={t}>{group.template_prompts[t]}</option>)}</select></label>
        <Button variant="outline" disabled={busy||!groupDirty} onClick={()=>void saveTables([{action:'save_group',...local}])}>保存本表候选，生成完整回读</Button>
        {!groupDirty&&!group.can_confirm&&group.members.length>0&&!group.source_unavailable&&<Button variant="outline" disabled={busy||dirty} onClick={()=>void saveTables([{action:'save_group',...local}])}>按当前采用关系重新保存本表候选</Button>}
        {groupDirty&&<p role="status">整表输入尚未保存；旧名单和旧回读不能批准当前输入。</p>}
        <Button variant="outline" disabled={busy||dirty||!group.members.length||group.source_unavailable} onClick={()=>setPreview(prev=>({...prev,[group.group_id]:group.group_readback_hash}))}>展开本表完整回读与采用名单</Button>
        {viewed&&<div className="space-y-4 rounded border p-3" aria-label="本表确认预览">
          <p>本次采用 {group.members.length} 项；另有 {group.exceptions.length} 项未纳入或单独处理。下面展示完整名单，未使用隐藏筛选。</p>
          <details><summary>原始需求（仅创建记录）</summary><pre className="whitespace-pre-wrap break-words">{'authoring_questions' in draft.form?draft.form.authoring_questions?.original_requirement:''}</pre></details>
          {!!group.registration_snapshot?.length&&<div><p>本表核对的登记清单及精确关联：</p><div className="overflow-x-auto"><table className="w-full text-sm" aria-label="本表登记关联回读"><thead><tr><th>登记项</th><th>当前关联集合</th><th>范围声明</th></tr></thead><tbody>{group.registration_snapshot.map(({item,scope})=><tr key={item.id}>
            <th className="border p-2 text-left">{itemKinds[item.kind]}：{item.label}</th><td className="border p-2">{[...item.aspect_ids,...item.scenario_ids,...item.field_ids,...item.related_ids].map(id=>draft.registered_items?.find(i=>i.id===id)?.label).join(' → ')||'当前空关联集合'}{item.roles?.includes('time')?'；时间角色已登记':''}</td>
            <td className="border p-2">{scope?.state==='selected'?'已明确当前集合':scope?.state==='not_applicable'?`关联不涉及：${scope.reason}；影响：${scope.impact}`:'范围待明确'}</td></tr>)}</tbody></table></div></div>}
          {group.decisions.map((d,index)=><article key={d.decision_id} className="space-y-2 border-b pb-3"><h3>回答 {index+1}：{group.template_prompts[d.template_id]}</h3>
            <pre className="whitespace-pre-wrap break-words">{d.answer.requested_disposition==='not_applicable'?`不涉及：${d.answer.reason}\n影响：${d.answer.impact}`:
              `适用条件：对【${d.answer.scope}】，在【${d.answer.premise}】时，【${d.answer.text}】。`}</pre>
            {d.impact_cases?.map((entry,index)=><p key={index}>{entry.gap_types.map(t=>gaps[t]).join('／')}：{entry.fragment}</p>)}
            <p>例外与缺口处理分别在对应表核对；此处列出的其他决定不随本次批准。</p>
            {d.answer.sources.map((s,i)=><div key={i}><p>{s.kind==='source_text'?'资料原条款及必要上下文':'作者原话'}；适用说明：{s.applicability||d.answer.scope}</p>
              <pre className="whitespace-pre-wrap break-words">{s.original_text}</pre>
              {s.kind==='source_text'&&<><p>已绑定当前资料版本，本次确认会重新核对原文及权限。</p><details><summary>出处版本与定位诊断</summary><p>{s.parse_run_id||s.document_ir_hash}；{s.item_id}</p></details>
                {(group.source_context_by_binding?.[d.decision_id+':'+i]||[]).map(c=><pre className="whitespace-pre-wrap break-words" key={c.id}>{c.text}</pre>)}</>}</div>)}
            <p>依赖：{d.dependencies_complete?'已声明完整清单':'关系还说不清，修改时保守重核'}；{d.dependency_decision_ids.map(id=>{
              const dep=draft.questionnaire?.shared_decisions?.[id];return dep?.answer.text||'依赖待确认';}).join('；')||'未列出其他共用决定'}</p>
            {Array.from(new Set(group.members.filter(m=>m.decision_id===d.decision_id).flatMap(m=>Object.keys(m.forced_dependencies||{})))).map(id=><p key={id}>登记关联强制保留：{questions.find(q=>q.question_id===id)?.prompt}；采用成员：{group.members.filter(m=>m.decision_id===d.decision_id&&id in (m.forced_dependencies||{})).map(m=>questions.find(q=>q.question_id===m.question_id)?.bindings.map(b=>draft.registered_items?.find(i=>i.id===b)?.label).join(' → ')).join('；')}</p>)}
            <p>正文去向：{questions.find(q=>q.template_id===d.template_id)?.destination==='authoring_only'?'仅创建记录':output?(light?'结果栏目与排序':'③输出结构'):'当前有效正文；同一决定只生成一次，范围逐项留来历'}</p>
            {group.body_changes?.filter(change=>change.decision_id===d.decision_id).map(change=><div className="grid gap-2 sm:grid-cols-2" key={change.decision_id}><div><p>本次成员当前有效句</p><pre className="whitespace-pre-wrap break-words">{change.before.filter(Boolean).join('\n\n')||'当前没有有效正文句'}</pre></div>
              <div><p>本次候选正文句</p><pre className="whitespace-pre-wrap break-words">{change.after||'本决定留在创建记录或输出结构，不写正文句'}</pre></div></div>)}
          </article>)}
          <QuestionCoverageTable rows={group.coverage_rows} templateNames={group.template_prompts} decisionNames={Object.fromEntries(group.decisions.map((d,i)=>[d.decision_id,`回答 ${i+1}`]))}/>
          {!!group.related_decision_refs?.length&&<details><summary>同范围已确认的前提、参数、例外、缺口及结论（只读，不随本表批准）</summary>
            {group.related_decision_refs.map(ref=>{const d=draft.questionnaire?.shared_decisions?.[ref.decision_id];return d&&!d.source_unavailable?<article key={ref.decision_id}><p>{draft.questionnaire?.groups?.find(g=>g.template_ids.includes(ref.template_id))?.template_prompts[ref.template_id]} · 第 {ref.content_revision} 版</p>
              <pre className="whitespace-pre-wrap break-words">{d.answer.text||`不涉及：${d.answer.reason}；影响：${d.answer.impact}`}</pre></article>:null;})}</details>}
          {(!output||light)&&<Button disabled={busy||!group.can_confirm||!actions.confirmQuestionGroup} onClick={()=>void actions.confirmQuestionGroup?.(group)}>
            我确认本表所列回答、出处适用范围及采用名单（采用 {group.members.length} 项）</Button>}
          {output&&<p>{light?'本表补充与结果样式分别采用，不增加主要要求的确认数。':'本表回答、名单与下方样式通过同一个最终按钮确认。'}</p>}
        </div>}
        <details open={!!exceptionId}><summary>单独例外／先留待定／取消例外再沿用</summary>
          <select aria-label="选择单独处理的覆盖项" className={cls} value={exceptionId} onChange={e=>openEditor(group.group_id,e.target.value)}><option value="">选择具体项</option>
            {questions.filter(q=>q.family_id===group.family_id).map(q=><option key={q.question_id} value={q.question_id}>{q.prompt} · {questionStatus[q.status]}</option>)}</select>
          {exceptionQuestion&&exception&&<><QuestionAnswerEditor q={resolvedQuestion(draft,exceptionQuestion)} local={exception}
            onChange={value=>{exceptionEpochs.current[exceptionQuestion.question_id]=questionEpoch(exceptionQuestion);setExceptions(prev=>({...prev,[exceptionQuestion.question_id]:value}));}} draft={draft} names={names} busy={busy} actions={actions}
            onSave={()=>actions.editQuestions([{action:'answer',question_id:exceptionQuestion.question_id,answer:exception.answer,
              dependencies_complete:!!exception.dependenciesComplete,dependency_decision_ids:exception.dependencyDecisionIds||[],impact_cases:exception.impactCases||[]}])} allowConfirm={!output}/>
            <label>明确取消这项例外并拟沿用<select className={cls} value="" onChange={e=>{if(e.target.value){chooseMembers(e.target.value,[exceptionQuestion.question_id],true);
              setExceptions(prev=>{const next={...prev};delete next[exceptionQuestion.question_id];return next;});}}}><option value="">选择本表回答；保存并重新核对名单后才生效</option>
              {local.decisions.filter(d=>d.template_id===exceptionQuestion.template_id).map((d,i)=><option key={d.decision_id} value={d.decision_id}>回答 {i+1}：{d.answer.text||d.answer.reason||'尚未填写'}</option>)}</select></label></>}
        </details>
      </section>
    </div>
    {!output&&<details><summary>查看完整覆盖清单（{draft.questionnaire?.total} 项）与单题入口</summary><ul>{questions.map(q=><li key={q.question_id}>
      <button type="button" className="text-left underline" onClick={()=>{if(q.family_id==='G8.shape')onShape();else openEditor(q.family_id||group.group_id,q.question_id);}}>
        {q.prompt} · {questionStatus[q.status]}{q.decision_ref?' · 已绑定共用回答':''}</button></li>)}</ul></details>}
    {!output&&<CustomQuestions draft={draft} names={names} busy={busy} actions={actions} onDirty={setCustomDirty} registerSave={registerCustom.current}/ >}
  </div>;
}

function DecisionRow({decision:d,number,group,draft,names,busy,members,assignments,onChange,onSelect,onRemove}:{
  decision:SharedQuestionDecisionInput;number:number;group:QuestionGroup;draft:AuthoringFormDraft;names:Record<string,string>;busy:boolean;members:string[];
  assignments:Record<string,string>;
  onChange:(v:Partial<SharedQuestionDecisionInput>)=>void;onSelect:(ids:string[])=>void;onRemove:(id:string)=>void;
}) {
  const [choice,setChoice]=useState(hasInput(d.answer)?d.answer.requested_disposition:'');
  const modes=useRef<Record<string,Pick<SharedQuestionDecisionInput,'answer'|'impact_cases'|'empty_inventory_kinds'>>>({});
  const [scopeIds,setScopeIds]=useState<string[]>([]);
  const light=draft.questionnaire?.authoring_profile==='b1_light/v1';
  const a=d.answer;
  const latest=useRef(d);latest.current=d;
  const update=(v:Partial<QuestionAnswer>)=>{const answer={...latest.current.answer,...v};latest.current={...latest.current,answer};onChange({answer});};
  function chooseMode(value:string){
    if(choice)modes.current[choice]={answer:a,impact_cases:d.impact_cases,empty_inventory_kinds:d.empty_inventory_kinds};
    const saved=modes.current[value]||{answer:{...blankAnswer(),scope:a.scope,premise:a.premise},impact_cases:[],empty_inventory_kinds:[]};
    setChoice(value);onChange({...saved,answer:{...saved.answer,requested_disposition:value as QuestionAnswer['requested_disposition']}});
  }
  const questions=(draft.questionnaire?.questions||[]).filter(q=>q.template_id===d.template_id);
  const range=questions.filter(q=>(!scopeIds.length||scopeIds.some(id=>q.bindings.includes(id)))&&q.resolution_kind!=='direct');
  const selectable=range.filter(q=>!assignments[q.question_id]||assignments[q.question_id]===d.decision_id);
  const separate=range.filter(q=>assignments[q.question_id]&&assignments[q.question_id]!==d.decision_id);
  const namesById=Object.fromEntries((draft.registered_items||[]).map(i=>[i.id,i.label]));
  return <tr><td className="space-y-3 border p-3 align-top">
    <h3>回答 {number}：{group.template_prompts[d.template_id]}</h3>
    <label>处理方式<select className={cls} aria-label={`回答 ${number} 处理方式`} value={choice} onChange={e=>chooseMode(e.target.value)}>
      <option value="" disabled>请选择处理方式</option><option value="author">作者规定</option><option value="source">资料原条款</option><option value="not_applicable">本主题不涉及</option><option value="pending">先留待定</option></select></label>
    {choice==='source'&&<QuestionSource groupMode fileIds={draft.form.basis_file_ids} names={names} onSelect={s=>{const current=latest.current.answer;update({text:current.text+s.fragment,sources:[...current.sources,s]});}}/>}
    {(choice==='author'||choice==='source')&&<><label className="block">逐字回答<textarea className={cls} aria-label={`回答 ${number} 原话`} rows={4} value={a.text} readOnly={choice==='source'||!!d.impact_cases?.length} onChange={e=>update({text:e.target.value,sources:[{kind:'author_text',fragment:e.target.value,original_text:e.target.value}]})}/></label>
      <label className="block">适用对象与范围<textarea className={cls} value={a.scope} onChange={e=>update({scope:e.target.value})}/></label>
      <label className="block">适用前提<textarea className={cls} value={a.premise} onChange={e=>update({premise:e.target.value})}/></label>
      {d.template_id==='G8.labels'&&<label>允许的结论词（每行一个，须在原话中写明）<textarea className={cls} value={a.labels.join('\n')} onChange={e=>update({labels:e.target.value.split('\n')})}/></label>}
      {d.template_id==='G2.facts'&&<label>没有必要字段时的空清单理由<textarea className={cls} value={a.empty_inventory_reason||''} onChange={e=>update({empty_inventory_reason:e.target.value})}/></label>}
      {d.template_id==='G6.impact'&&<QuestionImpactEditor answer={a} cases={d.impact_cases||[]} onChange={(answer,impact_cases)=>onChange({answer,impact_cases})}/>}
    </>}
    {choice==='not_applicable'&&<><label>不涉及理由<textarea className={cls} value={a.reason} onChange={e=>update({reason:e.target.value})}/></label>
      <label>影响范围<textarea className={cls} value={a.impact} onChange={e=>update({impact:e.target.value})}/></label>
      <label>若理由以某类登记清单为空为前提，明确选择<select className={cls} multiple value={d.empty_inventory_kinds} onChange={e=>onChange({empty_inventory_kinds:Array.from(e.target.selectedOptions).map(o=>o.value as typeof d.empty_inventory_kinds[number])})}>
        {Object.entries(itemKinds).map(([key,title])=><option key={key} value={key}>{title}</option>)}</select></label><p>不自动删除任务；已登记的计算不能借“无计算”声明关闭。</p></>}
    {choice==='pending'&&<><label>待定原因<textarea className={cls} value={a.pending_reason} onChange={e=>update({pending_reason:e.target.value})}/></label><label>影响与后续责任<textarea className={cls} value={a.impact} onChange={e=>update({impact:e.target.value})}/></label></>}
    <fieldset><legend>实际引用了哪些已确认决定</legend>{Object.values(draft.questionnaire?.shared_decisions||{}).filter(x=>x.decision_id!==d.decision_id).map(dep=><label key={dep.decision_id} className="block">
      <input type="checkbox" checked={d.dependency_decision_ids.includes(dep.decision_id)} onChange={e=>onChange({dependency_decision_ids:e.target.checked?[...d.dependency_decision_ids,dep.decision_id]:d.dependency_decision_ids.filter(id=>id!==dep.decision_id)})}/>{dep.answer.text||dep.answer.reason||'未填写决定'}</label>)}
      <label className="block"><input type="checkbox" checked={d.dependencies_complete} onChange={e=>onChange({dependencies_complete:e.target.checked})}/>我已完整列明实际内容依赖；未勾选表示关系还说不清，修改时保守重核</label></fieldset>
  </td><td className="space-y-3 border p-3 align-top">
    <label>{light?'只列出含以下内容的范围（未选时展示本题全部内容）':'只列出含以下任一登记项的范围（未选时展示当前完整模板名单）'}<select className={cls} multiple value={scopeIds} onChange={e=>setScopeIds(Array.from(e.target.selectedOptions).map(o=>o.value))}>
      {(draft.registered_items||[]).filter(i=>questions.some(q=>q.bindings.includes(i.id))).map(i=><option key={i.id} value={i.id}>{i.label}</option>)}</select></label>
    <p>当前可选 {selectable.length} 项；独立例外与未确认独立输入单列，批量填充不会覆盖。</p>
    <p className="text-sm">{Array.from(new Map(selectable.map(q=>[q.bindings.map(id=>namesById[id]).join(' → ')||'整项任务／未展开占位',true])).keys()).join('；')}</p>
    <Button variant="outline" disabled={busy||!choice||!selectable.length} onClick={()=>onSelect(selectable.map(q=>q.question_id))}>将本回答用于上列当前范围（{selectable.length} 项，尚未确认）</Button>
    {separate.length>0&&<div className="rounded border p-2"><p>下列 {separate.length} 项已有另一格候选，普通填充会保留它们：</p><ul>{separate.map(q=><li key={q.question_id}>{q.bindings.map(id=>namesById[id]).join(' → ')||'整项任务／占位'}</li>)}</ul>
      <Button variant="outline" disabled={busy||!choice} onClick={()=>onSelect([...members,...separate.map(q=>q.question_id)])}>明确将上列另一格采用关系改为本回答（保留原回答文字）</Button></div>}
    <p>已明确选择 {members.length} 项</p><details><summary>调整所选逐项名单</summary><ul>{members.map(id=>{const q=questions.find(q=>q.question_id===id);return <li key={id} className="text-sm">{q?.bindings.map(id=>namesById[id]).join(' → ')||'整项任务／占位'}
      <button type="button" className="ml-2 underline" onClick={()=>onRemove(id)}>先留待定</button></li>;})}</ul></details>
  </td></tr>;
}

function CustomQuestions({draft,names,busy,actions,onDirty,registerSave}:{draft:AuthoringFormDraft;names:Record<string,string>;busy:boolean;actions:QuestionActions;onDirty:(v:boolean)=>void;registerSave:(fn:()=>Promise<boolean>)=>void}) {
  const custom=(draft.questionnaire?.questions||[]).filter(q=>!q.family_id);
  const [id,setId]=useState('');
  const [locals,setLocals]=useState<Record<string,ExceptionInput>>({});
  const epochs=useRef<Record<string,string>>({});
  const q=custom.find(q=>q.question_id===id)||custom.find(q=>!questionResolved(q.status))||custom[0];
  const edits=custom.filter(q=>locals[q.question_id]&&(!q.source_unavailable||epochs.current[q.question_id]===questionEpoch(q))&&(answerSignature(locals[q.question_id].answer)!==answerSignature(q.answer)
    ||!!locals[q.question_id].dependenciesComplete!==!!q.dependencies_complete||answerSignature(locals[q.question_id].dependencyDecisionIds||[])!==answerSignature(q.dependency_decision_ids||[])
    ||answerSignature(locals[q.question_id].impactCases||[])!==answerSignature(q.impact_cases||[]))).map(q=>({action:'answer' as const,question_id:q.question_id,
      answer:locals[q.question_id].answer,dependencies_complete:!!locals[q.question_id].dependenciesComplete,dependency_decision_ids:locals[q.question_id].dependencyDecisionIds||[],impact_cases:locals[q.question_id].impactCases||[]}));
  const dirty=edits.length>0;
  useAuthoringLeaveGuard(dirty);
  useEffect(()=>{onDirty(dirty);},[dirty,onDirty]);
  const saveRef=useRef(async()=>true);saveRef.current=async()=>!edits.length||!!await actions.editQuestions(edits);
  useEffect(()=>{registerSave(()=>saveRef.current());},[registerSave]);
  if(!q)return null;
  const local=q.source_unavailable&&epochs.current[q.question_id]!==questionEpoch(q)?{answer:blankAnswer(),choice:''}:locals[q.question_id]||{answer:q.answer,choice:hasInput(q.answer)?q.answer.requested_disposition:'',dependenciesComplete:q.dependencies_complete,dependencyDecisionIds:q.dependency_decision_ids,impactCases:q.impact_cases};
  return <details open><summary>补充问题与范围修订（仍须单独确认）</summary><select className={cls} value={q.question_id} onChange={e=>setId(e.target.value)}>{custom.map(q=><option key={q.question_id} value={q.question_id}>{q.prompt} · {questionStatus[q.status]}</option>)}</select>
    {q.template_id.startsWith('scope.')?<><p>{q.prompt}；确认前保留原覆盖范围。</p><Button disabled={busy} onClick={()=>void actions.confirmQuestion(q)}>确认本项范围修订</Button></>:
      <QuestionAnswerEditor q={q} local={local} onChange={v=>{epochs.current[q.question_id]=questionEpoch(q);setLocals(prev=>({...prev,[q.question_id]:v}));}} draft={draft} names={names} busy={busy} actions={actions}
        onSave={()=>actions.editQuestions([{action:'answer',question_id:q.question_id,answer:local.answer,dependencies_complete:!!local.dependenciesComplete,dependency_decision_ids:local.dependencyDecisionIds||[],impact_cases:local.impactCases||[]}])}/>}</details>;
}
