"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { AuthoringFormDraft, AuthoringQuestion, QuestionAnswer, QuestionnaireEdit, QuestionnaireItem, QuestionGroup } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { formatAspectNameForDisplay, formatReadbackForDisplay } from "@/lib/authoring-light";
import { blankAnswer, answerSignature, groupNames, itemKinds, questionResolved, questionStatus } from "./questionnaire-model";
import { QuestionSource } from "./QuestionSource";
import { useAuthoringLeaveGuard } from "./use-authoring-form";
import {QuestionGroupChecklist} from './QuestionGroupEditor';
import {QuestionRegistrationMatrix} from './QuestionRegistrationMatrix';
import {QuestionImpactEditor,type ImpactCases} from './QuestionImpactEditor';

type AnswerExtras={dependenciesComplete?:boolean;dependencyDecisionIds?:string[];impactCases?:ImpactCases};
type LocalAnswer = AnswerExtras & {answer: QuestionAnswer; choice: string; modeDrafts?: Record<string,QuestionAnswer>;modeExtras?:Record<string,AnswerExtras>};
export type QuestionActions = {
  editQuestions: (edits: QuestionnaireEdit[]) => Promise<AuthoringFormDraft | undefined>;
  confirmQuestion: (q: AuthoringQuestion) => Promise<AuthoringFormDraft | undefined>;
  confirmQuestionGroup?: (g: QuestionGroup) => Promise<AuthoringFormDraft | undefined>;
};
const inputClass = "mt-1 w-full rounded border bg-background p-2";
export function QuestionAnswerEditor({q, local, onChange, draft, names, busy, actions, onSave, allowConfirm = true}: {
  q: AuthoringQuestion; local: LocalAnswer; onChange: (v: LocalAnswer) => void; draft: AuthoringFormDraft; names: Record<string, string>;
  busy: boolean; actions: QuestionActions; onSave: () => Promise<unknown>; allowConfirm?: boolean;
}) {
  const {answer, choice} = local;
  const latestLocal = useRef(local); latestLocal.current = local;
  const errorRef = useRef<HTMLDivElement>(null);
  const saved = answerSignature(answer) === answerSignature(q.answer) && !!choice && !q.source_unavailable
    && (!draft.questionnaire?.groups || (!q.decision_ref && !!local.dependenciesComplete===!!q.dependencies_complete
      && answerSignature(local.dependencyDecisionIds||[])===answerSignature(q.dependency_decision_ids||[])
      && answerSignature(local.impactCases||[])===answerSignature(q.impact_cases||[])));
  function update(value: Partial<QuestionAnswer>) { const current=latestLocal.current;onChange({...current,answer: {...current.answer, ...value}}); }
  function choose(value: string) {
    const mode = value as QuestionAnswer['requested_disposition'];
    const modeDrafts = {...local.modeDrafts,...(choice?{[choice]:answer}:{})};
    const modeExtras={...local.modeExtras,...(choice?{[choice]:{dependenciesComplete:local.dependenciesComplete,dependencyDecisionIds:local.dependencyDecisionIds,impactCases:local.impactCases}}:{})};
    const next = {...(modeDrafts[value] || {...blankAnswer(),scope:answer.scope,premise:answer.premise}), requested_disposition: mode};
    onChange({...modeExtras[value],answer: next, choice: value, modeDrafts,modeExtras});
  }
  function text(value: string) {
    update({text: value, ...(choice === 'author' ? {sources: [{kind: 'author_text', fragment: value, original_text: value}]} : {})});
  }
  const affectedLabels = q.bindings.flatMap(id => {
    const item = draft.registered_items?.find(i => i.id === id);
    if (!item?.label) return [];
    return item.kind === 'aspect' ? formatAspectNameForDisplay(item.label) : item.label;
  });
  return <div className="space-y-4" id={'question-' + q.question_id} tabIndex={-1} ref={errorRef}>
    <h3 className="font-medium">{q.prompt}</h3>
    <p role="status">{questionStatus[q.status]}{q.unexpanded ? ' · 所需清单尚未展开；请先登记，确实不涉及须说明理由' : ''}</p>
    {q.source_unavailable && <p role="alert">原出处已无法读取。缓存原文已隐藏，请重新选择资料或明确填写作者规定，不能沿用旧确认。</p>}
    <p className="text-sm">影响项：{affectedLabels.join('、') || '整项任务'}。确认只处理本题；不代表院方批准。</p>
    {q.template_id === 'G1.aspects' && <div className="rounded border p-3"><p>本次确认的登记清单（空白类别仍需逐题说明，不自动当作没有）：</p>
      <ul>{draft.registered_items?.map(i=><li key={i.id}>{itemKinds[i.kind]}：{i.label}</li>)}</ul></div>}
    {q.template_id === 'G2.facts' && <div className="rounded border p-3"><p>本方面当前登记的必要字段：</p>
      <ul>{draft.registered_items?.filter(i=>i.kind==='field'&&i.aspect_ids.some(id=>q.bindings.includes(id))).map(i=><li key={i.id}>{i.label}</li>)}</ul>
      {!draft.registered_items?.some(i=>i.kind==='field'&&i.aspect_ids.some(id=>q.bindings.includes(id))) && <label>字段清单仍为空；如果确实没有必要字段，请明确说明理由
        <textarea className={inputClass} value={answer.empty_inventory_reason||''} onChange={e=>update({empty_inventory_reason:e.target.value})}/></label>}</div>}
    <label className="block">本题怎样处理<select className={inputClass} aria-label="本题怎样处理" value={choice} onChange={e => choose(e.target.value)}>
      <option value="" disabled>请选择处理方式</option><option value="author">填写作者规定</option><option value="source">核对资料原条款</option>
      <option value="reference">引用已确认共用决定</option><option value="not_applicable">不涉及，说明理由</option><option value="pending">拿不准，先留着</option>
    </select></label>
    {choice === 'reference' && <label className="block">选择共用决定<select className={inputClass} value={answer.reference_question_id || ''} onChange={e => {
      const ref = draft.questionnaire?.questions.find(item => item.question_id === e.target.value);
      const shared=ref?.decision_ref?draft.questionnaire?.shared_decisions?.[ref.decision_ref]?.answer:undefined;
      update({reference_question_id: ref?.question_id || null, text: shared?.text||ref?.answer.text || '', sources: shared?.sources||ref?.answer.sources || []});
    }}><option value="">请选择已有效确认的决定</option>{draft.questionnaire?.questions.filter(item => item.question_id !== q.question_id
      && questionResolved(item.status) && item.status !== 'confirmed_not_applicable').map(item => <option value={item.question_id} key={item.question_id}>{item.prompt}</option>)}</select></label>}
    {choice === 'source' && <QuestionSource fileIds={draft.form.basis_file_ids} names={names} onSelect={source => {
      const current=latestLocal.current.answer;update({text: current.text + source.fragment, sources: [...current.sources, source]});
    }} />}
    {choice && choice !== 'not_applicable' && choice !== 'pending' && <>
      <label className="block">本次决定（逐字保留）<textarea aria-label="本次决定" rows={5} className={inputClass} value={answer.text} readOnly={choice === 'reference' || choice === 'source' || !!local.impactCases?.length} onChange={e => text(e.target.value)} /></label>
      {draft.questionnaire?.groups&&q.template_id==='G6.impact'&&<QuestionImpactEditor answer={answer} cases={local.impactCases||[]} onChange={(answer,impactCases)=>onChange({...local,answer,impactCases})}/>}
      {choice === 'author' && <p className="text-sm">你主动把这里的文字作为本技能规定；作者确认不等于资料支持或院方批准。</p>}
      <label className="block">适用对象与范围<textarea aria-label="适用对象与范围" rows={2} className={inputClass} value={answer.scope} onChange={e => update({scope: e.target.value})} /></label>
      <label className="block">适用前提<textarea aria-label="适用前提" rows={2} className={inputClass} value={answer.premise} onChange={e => update({premise: e.target.value})} /></label>
      {q.template_id === 'G8.labels' && <label className="block">允许的结论词（每行一个，并在决定原话中写明）<textarea aria-label="允许的结论词" className={inputClass}
        value={answer.labels.join('\n')} onChange={e => update({labels: e.target.value.split('\n')})} /></label>}
    </>}
    {choice === 'not_applicable' && <>
      <label className="block">不涉及的理由<textarea className={inputClass} value={answer.reason} onChange={e => update({reason: e.target.value})} /></label>
      <label className="block">影响范围（哪些内容不再适用）<textarea className={inputClass} value={answer.impact} onChange={e => update({impact: e.target.value})} /></label>
      <p>只关闭本问题，不自动删除任务，也不是运行时排除对象的凭据。</p>
    </>}
    {choice === 'pending' && <>
      <label className="block">待定原因<textarea className={inputClass} value={answer.pending_reason} onChange={e => update({pending_reason: e.target.value})} /></label>
      <label className="block">影响项<textarea className={inputClass} value={answer.impact} onChange={e => update({impact: e.target.value})} /></label>
      <label className="block">由谁补充、下一步做什么<textarea className={inputClass} value={answer.responsibility} onChange={e => update({responsibility: e.target.value})} /></label>
    </>}
    {draft.questionnaire?.groups && <fieldset><legend>本例外实际引用的共用决定</legend>
      {Object.values(draft.questionnaire.shared_decisions||{}).map(d=><label className="block" key={d.decision_id}><input type="checkbox" checked={local.dependencyDecisionIds?.includes(d.decision_id)||false}
        onChange={e=>onChange({...local,dependencyDecisionIds:e.target.checked?[...(local.dependencyDecisionIds||[]),d.decision_id]:(local.dependencyDecisionIds||[]).filter(id=>id!==d.decision_id)})}/>{d.answer.text||d.answer.reason||'待补决定'}</label>)}
      <label className="block"><input type="checkbox" checked={!!local.dependenciesComplete} onChange={e=>onChange({...local,dependenciesComplete:e.target.checked})}/>已完整列明本例外的实际依赖；展示为替代关系不会自动引用父答案</label></fieldset>}
    <Button variant="outline" disabled={busy || !choice} onClick={() => void onSave()}>保存本题候选，查看回读</Button>
    <div className="space-y-3 rounded border p-3" aria-label="本题回读">
      {!saved && <p role="status">当前输入尚未保存；下方是上次保存的回读，不会采用新输入。</p>}
      <p className="font-medium">问题与影响项 → 原话或原条款 → 本次候选 → 正文目标</p>
      <details><summary>原始需求（创建记录）</summary><pre className="whitespace-pre-wrap break-words">{'authoring_questions' in draft.form ? draft.form.authoring_questions?.original_requirement : ''}</pre></details>
      {q.answer.sources?.map((source, index) => <div key={index}><p>{source.kind === 'author_text' ? '作者原话' : source.kind === 'source_text' ? '资料原条款' : '未采用助手候选'}</p>
        <pre className="whitespace-pre-wrap break-words">{source.original_text}</pre></div>)}
      <pre className="whitespace-pre-wrap break-words">{formatReadbackForDisplay(q.readback)}</pre>
      <p>将改的正文位置：{q.destination === 'authoring_only' ? '仅创建记录' : q.destination === 'output_shape' ? '③输出结构' : ({purpose:'用途',input:'输入说明',checks:'检查项与判断规则',basis:'依据说明',output:'输出要求',notes:'注意事项',steps:'处理步骤'} as Record<string,string>)[q.target_binding.section]}</p>
      <div className="grid gap-3 sm:grid-cols-2"><div><p>当前有效句</p><pre className="whitespace-pre-wrap break-words">{q.confirmation?.adopted_text || '本题当前无有效正文句'}</pre></div>
        <div><p>{saved ? '本次已保存候选' : '本地新输入（尚未保存）'}</p><pre className="whitespace-pre-wrap break-words">{answer.requested_disposition === 'not_applicable'
          ? '不涉及：' + answer.reason + '\n影响范围：' + answer.impact : saved ? q.candidate_text || '尚无候选' : answer.text || '尚无候选'}</pre></div></div>
      {q.affected_question_ids.length > 0 && <p>本决定变更会影响 {q.affected_question_ids.length} 个关联问题。自由文字引用无法确定时，保守重核同一方面；旧确认保留历史。</p>}
    </div>
    {allowConfirm && <Button disabled={busy || !saved || choice === 'pending' || !choice} onClick={() => void actions.confirmQuestion(q).then(result => {if (!result) errorRef.current?.focus();})}>
      {choice === 'not_applicable' ? '确认不涉及，仅关闭本题' : '确认并写入'}</Button>}
    <details><summary>查看本题历史确认（旧内容不代表当前有效）</summary>
      {draft.confirmation_history?.filter(c => c.question_id === q.question_id).map((c, i) => <pre key={i} className="whitespace-pre-wrap break-words">{String(c.confirmed_at)}{'\n'}{String(c.adopted_text || '仅创建记录或出处已隐藏')}</pre>)}
    </details>
  </div>;
}

function ItemRow({item, busy, actions, onDirty}: {item: QuestionnaireItem; busy: boolean; actions: QuestionActions;
  onDirty: (id: string, dirty: boolean) => void}) {
  const [label, setLabel] = useState(item.label);
  const [reason, setReason] = useState('');
  useEffect(()=>{onDirty(item.id,label!==item.label||!!reason);},[item.id,item.label,label,reason,onDirty]);
  return <li className="space-y-2 rounded border p-2">
    <p>{itemKinds[item.kind]}：{item.label}</p>
    <details><summary>修改名称或申请停止检查</summary>
      <label>新名称<input className={inputClass} value={label} onChange={e => setLabel(e.target.value)} /></label>
      <Button variant="outline" disabled={busy || !label.trim() || label === item.label} onClick={() => void actions.editQuestions([{action:'rename_item',item_id:item.id,label}])}>保存名称修改</Button>
      <label className="block">停止检查的原因<textarea className={inputClass} value={reason} onChange={e => setReason(e.target.value)} /></label>
      <Button variant="outline" disabled={busy || !reason.trim()} onClick={async()=>{
      if(await actions.editQuestions([{action:'request_remove',item_id:item.id,reason}]))
        setReason(current=>current===reason?'':current);
    }}>提出停止检查申请，保留原分母待确认</Button>
    </details>
  </li>;
}

type RegistrationProps = {draft: AuthoringFormDraft; busy: boolean; actions: QuestionActions;
  onDirty?: (v: boolean)=>void; registerSave?: (fn:()=>Promise<boolean>)=>void};
export function QuestionRegistration(props: RegistrationProps) {
  return props.draft.questionnaire?.groups?<QuestionRegistrationMatrix {...props}/>:<LegacyQuestionRegistration {...props}/>;
}
function LegacyQuestionRegistration({draft, busy, actions, onDirty, registerSave}: RegistrationProps) {
  const [kind, setKind] = useState<QuestionnaireItem['kind']>('aspect');
  const [label, setLabel] = useState('');
  const [roles,setRoles]=useState<('time'|'summary')[]>([]);
  const [aspects, setAspects] = useState<string[]>([]);
  const [scenarios, setScenarios] = useState<string[]>([]);
  const [fields, setFields] = useState<string[]>([]);
  const [related, setRelated] = useState<string[]>([]);
  const [custom, setCustom] = useState('');
  const [customHost, setCustomHost] = useState('');
  const [trigger, setTrigger] = useState<'add_question' | 'source_ambiguity'>('add_question');
  const pending = useRef(false);
  const [dirtyRows, setDirtyRows] = useState<Record<string, boolean>>({});
  const reportRow = useCallback((id: string, value: boolean)=>setDirtyRows(prev=>prev[id]===value?prev:{...prev,[id]:value}),[]);
  const dirty = !!label || !!custom || Object.values(dirtyRows).some(Boolean);
  pending.current = dirty;
  useEffect(()=>{onDirty?.(dirty);},[dirty,onDirty]);
  useEffect(()=>{registerSave?.(async()=>!pending.current);},[registerSave]);
  const items = draft.registered_items || [];
  const groups = (itemKind: QuestionnaireItem['kind'], selected: string[], change: (v: string[]) => void, title: string) =>
    <fieldset className="space-y-1"><legend>{title}</legend>{items.filter(i => i.kind === itemKind).map(i => <label key={i.id} className="block">
      <input type="checkbox" checked={selected.includes(i.id)} onChange={e => change(e.target.checked ? [...selected,i.id] : selected.filter(id => id !== i.id))} /> {i.label}</label>)}</fieldset>;
  return <details open={!items.some(i => i.kind === 'aspect')} className="space-y-3 rounded border p-4"><summary className="font-medium">登记要核对的方面、字段与情形</summary>
    <p>由作者登记实际内容，不由平台猜测。清单为空仍有未展开问题；确实不涉及时逐题说明原因。</p>
    <label>登记类型<select className={inputClass} value={kind} onChange={e => {setKind(e.target.value as typeof kind);setRoles([]);setAspects([]);setScenarios([]);setFields([]);setRelated([]);}}>
      {Object.entries(itemKinds).map(([key,title]) => <option key={key} value={key}>{title}</option>)}</select></label>
    <label className="block">名称<input aria-label="登记项名称" className={inputClass} value={label} onChange={e => setLabel(e.target.value)} /></label>
    {kind==='field' && <label className="block"><input type="checkbox" checked={roles.includes('time')} onChange={e=>setRoles(e.target.checked?['time']:[])}/>这是时间字段，分别核对其含义和使用窗口</label>}
    {kind==='expression' && <label className="block"><input type="checkbox" checked={roles.includes('summary')} onChange={e=>setRoles(e.target.checked?['summary']:[])}/>这是一段概括性说明，单独核对是否足以支持判断</label>}
    {kind !== 'aspect' && groups('aspect',aspects,setAspects,'适用于哪些检查方面')}
    {kind === 'field' && groups('scenario',scenarios,setScenarios,'适用情形（只选有关情形；不选则按本方面所有情形展开）')}
    {['source','relationship'].includes(kind) && groups('field',fields,setFields,'对应哪些属性或字段')}
    {kind === 'representation' && groups('calculation',related,setRelated,'属于哪项计算或转换')}
    {['parameter','rule','expression','dispute'].includes(kind) && groups('condition',related,setRelated,'与哪些已登记条件相关（保留同一条件关联）')}
    <Button disabled={busy || !label.trim()} onClick={async () => {
      const entered = label;
      const result = await actions.editQuestions([{action:'add_item',kind,label,roles,aspect_ids:aspects,scenario_ids:scenarios,field_ids:fields,related_ids:related}]);
      if (result) setLabel(current => current === entered ? '' : current);
    }}>登记并展开固定问题</Button>
    <ul className="max-h-80 space-y-2 overflow-y-auto">{items.map(item => <ItemRow key={item.id} item={item} busy={busy} actions={actions} onDirty={reportRow}/>)}</ul>
    <div className="space-y-2 border-t pt-3">
      <label>补充问题的来由<select className={inputClass} value={trigger} onChange={e => setTrigger(e.target.value as typeof trigger)}><option value="add_question">作者补充</option><option value="source_ambiguity">手工记录资料疑问</option></select></label>
      <label>归属登记项<select className={inputClass} value={customHost} onChange={e => setCustomHost(e.target.value)}><option value="">请选择</option>{items.map(i => <option key={i.id} value={i.id}>{i.label}</option>)}</select></label>
      <label>补充问法<textarea className={inputClass} value={custom} onChange={e => setCustom(e.target.value)} /></label>
      <Button variant="outline" disabled={busy || !custom.trim() || !customHost} onClick={async () => {
        const entered=custom;const result=await actions.editQuestions([{action:trigger,label:custom,related_ids:[customHost]}]);
        if(result)setCustom(v=>v===entered?'':v);
      }}>保存补充问题（不替代必问项）</Button>
    </div>
  </details>;
}

export function QuestionChecklist(props: {
  draft: AuthoringFormDraft; names: Record<string, string>; busy: boolean; actions: QuestionActions; output?: boolean;
  onShape: () => void; onDirty: (v: boolean) => void; registerSave: (fn: () => Promise<unknown>) => void; focusQuestionId?: string; onPreview?:(g:QuestionGroup|null)=>void;
}) {
  return props.draft.questionnaire?.groups?<QuestionGroupChecklist {...props}/>:<LegacyQuestionChecklist {...props}/>;
}
function LegacyQuestionChecklist({draft, names, busy, actions, output = false, onShape, onDirty, registerSave, focusQuestionId}: {
  draft: AuthoringFormDraft; names: Record<string,string>; busy: boolean; actions: QuestionActions; output?: boolean;
  onShape: () => void; onDirty: (dirty: boolean) => void; registerSave: (save: () => Promise<unknown>) => void;
  focusQuestionId?: string;
}) {
  const questions = draft.questionnaire?.questions || [];
  const shown = output ? questions.filter(q => q.destination === 'output_shape') : questions;
  const [active, setActive] = useState('');
  useEffect(()=>{if(focusQuestionId && shown.some(q=>q.question_id===focusQuestionId))setActive(focusQuestionId);},[focusQuestionId]); // eslint-disable-line react-hooks/exhaustive-deps
  const [locals, setLocals] = useState<Record<string, LocalAnswer>>({});
  const q = shown.find(q => q.question_id === active) || shown.find(q => !questionResolved(q.status)) || shown[0];
  useEffect(()=>{if(q && focusQuestionId===q.question_id)document.getElementById('question-'+q.question_id)?.focus();},[q?.question_id,focusQuestionId]);
  const edits = Object.entries(locals).filter(([id, local]) => questions.some(q => q.question_id === id
    && answerSignature(q.answer) !== answerSignature(local.answer))).map(([id, local]) => ({action:'answer' as const,question_id:id,answer:local.answer}));
  const dirty = edits.length > 0;
  useAuthoringLeaveGuard(dirty);
  useEffect(() => {onDirty(dirty);}, [dirty, onDirty]);
  const saveRef=useRef(async()=>{});
  saveRef.current=async()=>{if(edits.length)await actions.editQuestions(edits);};
  useEffect(()=>{registerSave(()=>saveRef.current());},[registerSave]);
  if (!q) return <p>尚未取得问题清单，请重新读取草稿。</p>;
  const cachedLocal = locals[q.question_id];
  const local = q.source_unavailable && cachedLocal?.answer.sources.some(s=>s.kind==='source_text') ? {answer:blankAnswer(),choice:''} : cachedLocal || {answer: q.source_unavailable ? blankAnswer() : q.answer,
    choice: q.status === 'open' || q.source_unavailable ? '' : q.answer.requested_disposition};
  const index = shown.findIndex(item => item.question_id === q.question_id);
  return <div className="space-y-4">
    {!output && <p role="status">固定清单共 {draft.questionnaire?.total} 项，已有效核对 {draft.questionnaire?.resolved_count} 项，未解决 {draft.questionnaire?.unresolved_count} 项。每次只处理一个决定。</p>}
    <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(14rem,1fr)_minmax(0,3fr)]">
      <nav aria-label={output ? '输出问题目录' : '全部问题目录'} className="max-h-[70vh] overflow-y-auto rounded border p-3">
        {Object.entries(groupNames).map(([group,title]) => {
          const list = shown.filter(item => item.template_id.split('.')[0] === group);
          if (!list.length) return null;
          return <details key={group} open={q.template_id.split('.')[0] === group}><summary>{title} · {list.filter(item=>!questionResolved(item.status)).length} 项未解决</summary>
            <ol className="space-y-2 pt-2">{list.map(item => <li key={item.question_id}><button type="button" className="w-full break-words text-left text-sm underline"
              aria-current={q.question_id===item.question_id?'true':undefined} onClick={()=>setActive(item.question_id)}>
              {item.prompt} · {questionStatus[item.status]}{item.destination==='output_shape'?' · 到③确认':''}</button></li>)}</ol>
          </details>;
        })}
      </nav>
      <div className="min-w-0 space-y-4">
        {q.destination === 'output_shape' && !output ? <><h3>{q.prompt}</h3><p>本题到③确认，总完成清单仍保留此项。</p><Button onClick={onShape}>到③填写输出结构</Button></>
          : q.template_id.startsWith('scope.') ? <><h3>{q.prompt}</h3><p>确认后才从当前有效任务移除；历史及原因保留。被引用的项须先处理依赖。</p>
            <Button disabled={busy} onClick={()=>void actions.confirmQuestion(q)}>确认停止检查这项内容</Button></>
          : <QuestionAnswerEditor key={q.question_id} q={q} local={local} onChange={value=>setLocals(v=>({...v,[q.question_id]:value}))}
            draft={draft} names={names} busy={busy} actions={actions} allowConfirm={!output}
            onSave={()=>actions.editQuestions([{action:'answer',question_id:q.question_id,answer:local.answer}])} />}
        <div className="flex flex-wrap justify-between gap-2">
          <Button variant="outline" disabled={index===0} onClick={()=>setActive(shown[index-1].question_id)}>上一题</Button>
          <span>{index+1} / {shown.length}</span>
          <Button variant="outline" disabled={index===shown.length-1} onClick={()=>setActive(shown[index+1].question_id)}>下一题</Button>
        </div>
      </div>
    </div>
  </div>;
}
