"use client";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { AbilityAuthoringFormInput, AuthorShapeValue, AuthoringFormDraft, QuestionGroup } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { StepNav, type AbilityStep, type StepState } from "./AbilitySteps";
import { QuestionChecklist, QuestionRegistration } from "./QuestionChecklist";
import { answerSignature, questionResolved } from "./questionnaire-model";
import { useAuthoringLeaveGuard, type useAuthoringForm } from "./use-authoring-form";
import { ResumeFormsDialog } from "./ResumeFormsDialog";
import {resolvedQuestion} from './QuestionGroupEditor';

type State = ReturnType<typeof useAuthoringForm>;
const cls = "mt-1 w-full rounded border bg-background p-2";
export function ManualQuestionShape({state, onDirty, outputPreview, outputDirty}: {state: State; onDirty: (v: boolean) => void; outputPreview:QuestionGroup|null;outputDirty:boolean}) {
  const savedShape = ((state.draft?.form ?? state.form) as AbilityAuthoringFormInput).author_shape;
  const [kind, setKind] = useState(savedShape?.kind || '');
  const [show, setShow] = useState(savedShape?.show || '');
  const [fields, setFields] = useState<AuthorShapeValue['fields']>(savedShape?.fields || []);
  const [sections, setSections] = useState<AuthorShapeValue['sections']>(savedShape?.sections || []);
  const [conclusion, setConclusion] = useState(savedShape?.conclusion || null);
  const changed = answerSignature({kind,show,fields,sections,conclusion}) !== answerSignature({
    kind:savedShape?.kind,show:savedShape?.show,fields:savedShape?.fields,sections:savedShape?.sections,conclusion:savedShape?.conclusion,
  });
  const serial = useRef(0);
  const light=state.draft?.questionnaire?.authoring_profile==='b1_light/v1';
  const coreLabels=state.draft?.questionnaire?.core_questions?.find(q=>q.key==='C10'&&questionResolved(q.status))?.core_answer;
  const labels = light?(coreLabels?.key==='C10'?coreLabels.labels.map(x=>x.word):[]):[...new Set(state.draft?.questionnaire?.questions.filter(q => q.template_id === 'G8.labels' && questionResolved(q.status)).flatMap(q => resolvedQuestion(state.draft!,q).answer.labels) || [])];
  const grouped=!!state.draft?.questionnaire?.groups;
  const outputGroup=state.draft?.questionnaire?.groups?.find(g=>g.group_id==='G8.shape');
  const outputReady=light||!grouped||!!(outputPreview&&outputGroup?.group_readback_hash===outputPreview.group_readback_hash&&outputPreview.can_confirm&&!outputDirty);
  const ready = !!kind && !!show && (kind === 'row' ? fields.length > 0 || !!conclusion : sections.length > 0);
  function edit(fn: () => void) { serial.current++; fn(); }
  useLayoutEffect(()=>onDirty(changed),[changed,onDirty]);
  useAuthoringLeaveGuard(changed);
  function choice(options: string[], change: (v:string[])=>void) {
    return <fieldset><legend>{light?'仅选择“结果用词”中已确认的词':'仅选择②已确认的业务结论词'}</legend>{labels.map(v=><label className="mr-3 inline-flex gap-1" key={v}><input type="checkbox" checked={options.includes(v)} onChange={e=>edit(()=>change(e.target.checked?[...options,v]:options.filter(x=>x!==v)))}/>{v}</label>)}
      {!labels.length && <p>{light?'请先确认“结果用词”。':'尚无有效确认的结论词，请回②核对。'}</p>}</fieldset>;
  }
  return <section className="space-y-4 rounded border p-4">
    <h2 className="font-medium">从空白选择结果样式</h2>
    <p>{light?'这里只确定展示结构；结论用词沿用“结果用词”。':'这里只确定展示结构；结论用词先在②确认。格式示意没有患者结论，不代表运行已经准备好。'}</p>
    <label className="block">输出结构<select aria-label="输出结构" className={cls} value={kind} onChange={e=>edit(()=>{setKind(e.target.value);setFields([]);setSections([]);setConclusion(null);})}>
      <option value="">请选择结构</option><option value="row">表格</option><option value="sections">分节报告</option></select></label>
    <label className="block">展示范围<select aria-label="展示范围" className={cls} value={show} onChange={e=>edit(()=>setShow(e.target.value))}>
      <option value="">请明确选择</option><option value="problems_only">仅列问题与待核对内容</option><option value="all">逐项展示全部内容</option></select></label>
    {kind==='row' && <>
      {fields.map((field,index)=><fieldset className="space-y-2 rounded border p-3" key={field.key}><legend>栏目 {index+1}</legend>
        <label>栏目名称<input aria-label={'栏目名称 '+(index+1)} className={cls} value={field.label} onChange={e=>edit(()=>setFields(v=>v.map((f,i)=>i===index?{...f,label:e.target.value}:f)))}/></label>
        <label>内容类型<select className={cls} value={field.type} onChange={e=>edit(()=>setFields(v=>v.map((f,i)=>i===index?{...f,type:e.target.value,options:[],multi:false}:f)))}>
          <option value="text">文字</option><option value="cited_text">带出处的文字</option><option value="choice">已确认的结论词</option></select></label>
        {field.type==='choice' && choice(field.options,options=>setFields(v=>v.map((f,i)=>i===index?{...f,options}:f)))}
        <Button variant="outline" onClick={()=>edit(()=>setFields(v=>v.filter((_,i)=>i!==index)))}>删除栏目 {index+1}</Button>
      </fieldset>)}
      <Button variant="outline" disabled={fields.length>=20} onClick={()=>edit(()=>setFields(v=>[...v,{key:'f_'+crypto.randomUUID().replace(/-/g,''),label:'',type:'text',options:[],multi:false}]))}>添加空白栏目</Button>
    </>}
    {kind==='sections' && <>
      {sections.map((section,index)=><fieldset className="space-y-2 rounded border p-3" key={section.key}><legend>章节 {index+1}</legend>
        <label>章节名称<input aria-label={'章节名称 '+(index+1)} className={cls} value={section.title} onChange={e=>edit(()=>setSections(v=>v.map((s,i)=>i===index?{...s,title:e.target.value}:s)))}/></label>
        <label className="block"><input type="checkbox" checked={section.cited} onChange={e=>edit(()=>setSections(v=>v.map((s,i)=>i===index?{...s,cited:e.target.checked}:s)))}/> 需要对应原文出处</label>
        <Button variant="outline" onClick={()=>edit(()=>setSections(v=>v.filter((_,i)=>i!==index)))}>删除章节 {index+1}</Button>
      </fieldset>)}
      <Button variant="outline" disabled={sections.length>=20} onClick={()=>edit(()=>setSections(v=>[...v,{key:'s_'+crypto.randomUUID().replace(/-/g,''),title:'',cited:false}]))}>添加空白章节</Button>
    </>}
    {kind && <label className="flex gap-2"><input type="checkbox" checked={!!conclusion} onChange={e=>edit(()=>setConclusion(e.target.checked?{label:'',options:[]}:null))}/>单独展示结论栏目</label>}
    {conclusion && <div className="space-y-2"><label>结论栏目名称<input className={cls} value={conclusion.label} onChange={e=>edit(()=>setConclusion({...conclusion,label:e.target.value}))}/></label>
      {choice(conclusion.options,options=>setConclusion({...conclusion,options}))}</div>}
    <div className="space-y-2 rounded border p-3" aria-label="格式示意"><p>格式示意（无患者结论）</p>
      {kind==='row'?<div className="overflow-x-auto"><table><thead><tr>{[...(conclusion?[conclusion.label]:[]),...fields.map(f=>f.label)].map((v,i)=><th className="border p-2" key={i}>{v||'未命名栏目'}</th>)}</tr></thead><tbody><tr>{[...(conclusion?[conclusion.label]:[]),...fields].map((_,i)=><td className="border p-2" key={i}>（留空）</td>)}</tr></tbody></table></div>
        : sections.map(s=><div key={s.key}><h3>{s.title||'未命名章节'}</h3><p>（留空）</p></div>)}
    </div>
    <p role="status">{changed ? '样式更改尚未确认' : !savedShape ? '尚未选择结果样式' : (light?state.draft?.questionnaire?.optional_shape_valid:state.draft?.questionnaire?.shape_valid) ? '输出结构已独立确认' : '相关业务决定已变化，须重新确认样式'}</p>
    {grouped&&!outputReady&&<p>先保存输出表候选并展开完整回读与名单，再在此一并确认样式。</p>}
    <Button disabled={state.busy || state.conflict || !ready || !outputReady || outputDirty} onClick={async()=>{
      const seq=serial.current;
      const result=await state.confirmQuestionShape({kind:kind as 'row'|'sections',show,fields:kind==='row'?fields:[],sections:kind==='sections'?sections:[],conclusion},light?undefined:outputPreview||undefined);
      const adopted=(result?.form as AbilityAuthoringFormInput|undefined)?.author_shape;
      if(adopted && serial.current===seq){
        setKind(adopted.kind);setShow(adopted.show);setFields(adopted.fields);setSections(adopted.sections);setConclusion(adopted.conclusion);
      }
    }}>{light?'采用结果样式':grouped?'我确认输出表回答、出处适用范围、完整名单与样式':'确认输出结构与已保存的输出问题'}</Button>
  </section>;
}

export function QuestionnaireWorkspace({state, names, name, processing, basis, returnTo, onLoad}: {
  state: State; names: Record<string,string>; name: React.ReactNode; processing: React.ReactNode; basis: React.ReactNode;
  returnTo: string; onLoad: (id:string)=>void;
}) {
  const [step,setStep]=useState<AbilityStep>(state.draft?.authoring_checkpoint?4:2);
  const [focusQuestionId,setFocusQuestionId]=useState('');
  const [resume,setResume]=useState(false);
  const [questionDirty,setQuestionDirty]=useState(false);
  const [outputDirty,setOutputDirty]=useState(false);
  const [shapeDirty,setShapeDirty]=useState(false);
  const [registrationDirty,setRegistrationDirty]=useState(false);
  const [outputPreview,setOutputPreview]=useState<QuestionGroup|null>(null);
  const [requirement,setRequirement]=useState((state.form as AbilityAuthoringFormInput).authoring_questions?.original_requirement || '');
  const saveQuestions=useRef<()=>Promise<unknown>>(async()=>{});
  const saveOutputs=useRef<()=>Promise<unknown>>(async()=>{});
  const saveRegistration=useRef<()=>Promise<unknown>>(async()=>{});
  const registerQuestions=useCallback((fn:()=>Promise<unknown>)=>{saveQuestions.current=fn;},[]);
  const registerOutputs=useCallback((fn:()=>Promise<unknown>)=>{saveOutputs.current=fn;},[]);
  const registerRegistration=useCallback((fn:()=>Promise<unknown>)=>{saveRegistration.current=fn;},[]);
  const draft=state.draft;
  const previousDraftId=useRef(draft?.form_draft_id);
  useEffect(()=>{
    if(!draft)return;
    if(previousDraftId.current&&previousDraftId.current!==draft.form_draft_id){
      setRequirement((draft.form as AbilityAuthoringFormInput).authoring_questions?.original_requirement||'');
      setQuestionDirty(false);setOutputDirty(false);setRegistrationDirty(false);setShapeDirty(false);setOutputPreview(null);setFocusQuestionId('');
      setStep(draft.authoring_checkpoint?4:2);
    }
    previousDraftId.current=draft.form_draft_id;
  },[draft?.form_draft_id]); // Preserve newer first-save typing; reset only when another saved draft is loaded.
  const unsaved = registrationDirty || questionDirty || outputDirty || shapeDirty || state.dirty
    || requirement !== (state.form as AbilityAuthoringFormInput).authoring_questions?.original_requirement;
  useAuthoringLeaveGuard(requirement !== (state.form as AbilityAuthoringFormInput).authoring_questions?.original_requirement);
  const errorRef=useRef<HTMLDivElement>(null);
  useEffect(()=>{if(state.error)errorRef.current?.focus();},[state.error]);
  const states: Record<AbilityStep,StepState> = {1:draft?'done':'todo',2:draft?.questionnaire?.unresolved_count===0?'done':'todo',
    3:draft?.questionnaire?.shape_valid?'done':'todo',4:draft?.authoring_checkpoint?'done':draft?.authoring_status==='stale'?'stale':'todo'};
  async function saveIncomplete() { await state.save(); await saveRegistration.current(); await saveQuestions.current(); await saveOutputs.current(); }
  return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'创建能力'}]}/><Main className="min-w-0 space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><div><h1 className="text-xl font-semibold">创建能力</h1><p>逐项核对本清单，保存完整创建草稿。运行版本尚未准备。</p></div>
      <div className="flex gap-2"><Button variant="ghost" asChild><a href={returnTo}>返回</a></Button><Button variant="outline" disabled={state.busy} onClick={()=>setResume(true)}>继续填写</Button></div></div>
    <StepNav questions step={step} states={states} notes={{2:draft?.questionnaire?.table_progress?`${draft.questionnaire.table_progress.pending} 表待补，${draft.questionnaire.table_progress.stale} 表待重核`:draft?String(draft.questionnaire?.unresolved_count||0)+' 项未解决':'等待保存'}}
      onOpen={setStep}/>
    <div role="status">{state.busy?'正在保存或核对…':unsaved?'本页有未保存或未确认输入':'已保存的状态以服务器清单为准'}</div>
    {state.error && <div role="alert" tabIndex={-1} ref={errorRef} className="space-y-2 rounded border p-3"><p>{state.error}</p>
      {state.questionErrorIds?.map(id=>{const q=draft?.questionnaire?.questions.find(q=>q.question_id===id);return q?<p key={id}><button type="button" className="text-left underline" onClick={()=>{setFocusQuestionId(id);setStep(q.destination==='output_shape'?3:2);}}>定位到：{q.prompt}</button></p>:null;})}
      {state.conflict && <><p>当前输入仍保留。可复制后重新读取服务器内容，逐项比较再提交。</p><Button variant="outline" onClick={()=>{
        if(draft && window.confirm('重新读取会替换当前表单元信息。请先复制要保留的输入，再逐题比较。'))void state.load(draft.form_draft_id);
      }}>读取服务器内容以比较</Button></>}
    </div>}
    <div hidden={step!==1} className="space-y-4">{name}{processing}
      <label className="block">原始需求（仅创建记录）<textarea aria-label="原始需求" className={cls} rows={6} value={requirement} onChange={e=>setRequirement(e.target.value)}/></label>
      <Button variant="outline" disabled={state.busy} onClick={()=>void state.editQuestions([{action:'requirement',text:requirement}])}>保存原话修改并重核任务范围</Button>
      <section className="space-y-2 rounded border p-4"><h2>已有依据资料（可选）</h2>{basis}<p>只选择已有授权原文，不会因为绑定而整份采用。样例和附件不进入完整草稿正文。</p></section>
      <Button onClick={()=>setStep(2)}>下一步：核对与补充</Button>
    </div>
    {!draft && <p>原话正在保存；若未成功，请点击保存未完成草稿重试。可以先写不完整内容。</p>}
    {draft && <>
      <div hidden={step!==2} className="space-y-4">
        <div className="rounded border p-3"><p>这份草稿沿用原来的填写方式。可以主动改为只确认 10 件事；仍适用的业务细则继续作为进阶补充。系统处理说明改由系统负责，混合说明和涉及主要范围的内容需重新核对。原回答和历史保留，不会自动成为十题的确认内容。</p>
          <Button variant="outline" disabled={state.busy||unsaved} onClick={()=>void state.editQuestions([{action:'upgrade_light'}])}>改为确认 10 件事</Button></div>
        {!draft.questionnaire?.groups&&<div className="rounded border p-3"><p>这是逐题版草稿。可主动启用表格方式；保留原话、直接答案、确认与历史，不替原有内容补组确认。空关联仍须明确。</p>
          <Button variant="outline" disabled={state.busy||unsaved} onClick={()=>void state.editQuestions([{action:'upgrade_groups'}])}>启用表格与共用回答</Button></div>}
        <QuestionRegistration key={'registration:'+draft.form_draft_id} draft={draft} busy={state.busy||state.conflict} actions={state} onDirty={setRegistrationDirty} registerSave={registerRegistration}/>
        <QuestionChecklist key={'questions:'+draft.form_draft_id} draft={draft} names={names} busy={state.busy||state.conflict} actions={state} onShape={()=>setStep(3)}
          focusQuestionId={focusQuestionId} onDirty={setQuestionDirty} registerSave={registerQuestions}/><Button onClick={()=>setStep(3)}>到③填写输出结构</Button></div>
      <div hidden={step!==3} className="space-y-4"><QuestionChecklist key={'output:'+draft.form_draft_id} output draft={draft} names={names} busy={state.busy||state.conflict} actions={state} onShape={()=>{}}
        focusQuestionId={focusQuestionId} onDirty={setOutputDirty} registerSave={registerOutputs} onPreview={setOutputPreview}/><ManualQuestionShape key={'shape:'+draft.form_draft_id} state={state} onDirty={setShapeDirty} outputPreview={outputPreview} outputDirty={outputDirty}/>
        <Button variant="outline" onClick={()=>setStep(4)}>查看④草稿摘要</Button></div>
      <div hidden={step!==4} className="space-y-4"><h2 className="font-medium">完整创建草稿</h2>
        {draft.authoring_checkpoint ? <p role="status">完整创建草稿已保存，尚未生成运行版本</p> : <p role="status">{draft.authoring_status==='stale'?'上次完整创建草稿已过期。':'尚未保存完整创建草稿。'}仍有 {draft.questionnaire?.unresolved_count} 项未解决，输出结构{draft.questionnaire?.shape_valid?'已确认':'尚未有效确认'}。</p>}
        <p>已核对本清单不等于院方批准或临床准确性验收。后续生成、试跑和使用资格另行核对。</p>
        <Button disabled={state.busy||state.conflict||unsaved} onClick={()=>void state.completeQuestions().then(value=>{if(value)setStep(4);})}>保存完整草稿</Button>
        {unsaved && <p>请先保存候选、逐题核对并独立确认输出结构。</p>}
        {draft.questionnaire?.groups&&<div><p>按表定位待补内容：</p><ul>{draft.questionnaire.groups.filter(g=>g.unresolved_count>0).map(g=><li key={g.group_id}><button type="button" className="underline" onClick={()=>{setFocusQuestionId(draft.questionnaire!.questions.find(q=>q.family_id===g.family_id&&!questionResolved(q.status))?.question_id||'');setStep(g.group_id==='G8.shape'?3:2);}}>{g.title}：{g.unresolved_count} 项待补，{g.stale_count} 项待重核</button></li>)}</ul></div>}
        <details open={!draft.authoring_checkpoint&&!draft.questionnaire?.groups}><summary>未解决覆盖目录</summary><ul className="space-y-2">{draft.questionnaire?.questions.filter(q=>!questionResolved(q.status)).map(q=><li key={q.question_id}>
          <button type="button" className="text-left underline" onClick={()=>{setFocusQuestionId(q.question_id);setStep(q.destination==='output_shape'?3:2);}}>{q.prompt}</button>
        </li>)}</ul></details>
        {draft.retired_items?.length ? <div><h3>本次不再检查的内容</h3><ul>{draft.retired_items.map((r,i)=><li key={i}>{r.item.label}：{r.reason}</li>)}</ul></div>:null}
        <details><summary>历史完整草稿快照</summary>{draft.authoring_checkpoints?.map(c=><p key={c.checkpoint_id}>保存时间 {new Date(c.created_at).toLocaleString('zh-CN')} · {c.valid?'当前有效':'历史快照，不能代表当前稿'}</p>)}</details>
      </div>
      <details><summary>当前已采用正文（只包含当前有效确认）</summary><pre className="whitespace-pre-wrap break-words rounded border p-3">{draft.confirmed_body || Object.values(draft.questionnaire?.sections||{}).filter(Boolean).join('\n\n')}</pre></details>
    </>}
    <div className="sticky bottom-0 flex flex-wrap gap-3 rounded border bg-card p-3"><Button variant="outline" disabled={state.busy||state.conflict} onClick={()=>void saveIncomplete()}>保存未完成草稿</Button>
      <p className="text-sm">保存候选不会自动确认。没有资料、样例或助手也可继续填写。</p></div>
  </Main><ResumeFormsDialog open={resume} onClose={()=>setResume(false)} onSelect={id=>{
    if(unsaved&&!window.confirm('还有未保存输入。请先保存或复制，再载入其他草稿。继续载入？'))return;setResume(false);onLoad(id);
  }}/></>;
}
