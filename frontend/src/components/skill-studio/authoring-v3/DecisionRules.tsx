"use client";

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {answerDecisionRule, calculateDecisionRules, confirmDecisionRules, reviewDecisionChapter, getDecisionTrialData, getAuthoringForm, cancelDecisionProposal, proposeDecisionChange, saveDecisionRules, skipDecisionQuestion,
  ApiRequestError, type AbilityAuthoringFormInput, type AuthoringFormDraft, type DecisionCalculation, type DecisionCondition,
  type DecisionFact, type DecisionNode, type DecisionProposal, type DecisionQuestion, type DecisionRules as Rules} from '@/lib/api';
import {formError} from './use-authoring-form';
import {conditionText, findRule, replaceRule, ruleNodes, ruleSummary, rowConditionText, scoreValueText, authorSentence, proposalDiff, changedText, simpleSumMaximum} from '@/components/decision-rules/presentation';

const CONFLICT='内容刚有修改，请按最新内容重新整理';
export const decisionError=(error:unknown)=>error instanceof ApiRequestError && error.status===409?CONFLICT:formError(error);
const selectClass='rounded-md border bg-background px-2 py-2 text-sm';

function SimpleCondition({value,rules,onChange,disabled,label}: {value:DecisionCondition;rules:Rules;onChange:(c:DecisionCondition)=>void;disabled:boolean;label:string}) {
  if(!('op' in value) || !('ref' in value.left) || !('literal' in value.right) || Array.isArray(value.right.literal))
    return <p className="text-sm">{conditionText(value,rules)}</p>;
  const ref=value.left.ref, literal=value.right.literal;
  const input=findRule(rules,ref);
  const choices=input?.type==='boolean'?[{id:'true',label:'是'},{id:'false',label:'否'}]:input?.options;
  return <div className="flex flex-wrap items-center gap-2"><span className="text-sm">{input?.label || '已核对的内容'}</span>
    <select className={selectClass} aria-label={`${label}的条件`} disabled={disabled} value={value.op} onChange={e=>onChange({...value,op:e.target.value as typeof value.op})}>
      {(['eq','ne','lt','lte','gt','gte'] as const).map(op=><option key={op} value={op}>{ {eq:'为',ne:'不是',lt:'不足',lte:'不超过',gt:'超过',gte:'达到或超过'}[op]}</option>)}
    </select>
    {choices?.length?<select className={selectClass} disabled={disabled} aria-label={`${label}的判断值`} value={String(choices.find(o=>o.id===literal)?.id || choices.find(o=>'value' in o && o.value===literal)?.id || literal)} onChange={e=>{
      const choice=choices.find(o=>String(o.id)===e.target.value);if(choice)onChange({...value,right:{literal:input?.type==='boolean'?choice.id==='true':choice.id}});
    }}>{choices.map(o=><option key={o.id} value={String(o.id)}>{o.label}</option>)}</select>:
      <Input className="w-36" disabled={disabled} type={typeof literal==='number'?'number':'text'} aria-label={`${label}的判断值`} value={String(literal)}
        onChange={e=>{if(e.target.value.trim())onChange({...value,right:{literal:typeof literal==='number'?Number(e.target.value):e.target.value}});}}/>}
  </div>;
}

function NodeControls({node,rules,onChange,disabled}: {node:DecisionNode;rules:Rules;onChange:(v:DecisionNode)=>void;disabled:boolean}) {
  function number(key:'value'|'init'|'min'|'max',label:string) {
    return <label className="block text-sm" key={key}>{label}<Input type="number" aria-label={`${node.label}的${label}`} disabled={disabled}
      value={typeof node[key]==='number'?node[key]:''} onChange={e=>{const v={...node};if(e.target.value==='')delete v[key];else v[key]=Number(e.target.value);onChange(v);}}/></label>;
  }
  return <div className="space-y-3">
    {node.when && <SimpleCondition value={node.when} rules={rules} label={node.label} disabled={disabled} onChange={when=>onChange({...node,when})}/>}
    {typeof node.value==='number' && number('value','得分')}
    {typeof node.value==='object' && node.value!==null && <p className="text-sm">{scoreValueText(node.value,rules)}；可用下面的一句话调整取分项。</p>}
    {node.result && <label className="block text-sm">建议<select className={`${selectClass} ml-2`} aria-label={`${node.label}的建议`} disabled={disabled} value={node.result} onChange={e=>onChange({...node,result:e.target.value})}>
      {rules.conclusion.options.map(o=><option key={o.id} value={o.id}>{o.label}</option>)}</select></label>}
    {node.op==='sum' && <>{number('init','开始时的分数')}{number('min','最低分')}{number('max','最高分')}
      {node.terms?.map((term,i)=><label key={i} className="block text-sm">{term.ref?findRule(rules,term.ref)?.label || '已核对的次数':'固定分数'}{term.ref?'每次计入的分数':'得分'}
        <Input type="number" disabled={disabled} aria-label={`${node.label}的第${i+1}项分数`} value={term.ref?term.weight??1:term.literal??0}
          onChange={e=>{if(e.target.value!=='')onChange({...node,terms:node.terms?.map((t,index)=>index===i?{...t,...(term.ref?{weight:Number(e.target.value)}:{literal:Number(e.target.value)})}:t)});}}/></label>)}</>}
    {node.type==='datetime' && <label className="block text-sm">时间从哪件事、哪个时刻算起<Input aria-label={`${node.label}的时间含义`} disabled={disabled} value={node.meaning || ''} onChange={e=>onChange({...node,meaning:e.target.value})}/></label>}
    {node.missing && <label className="block text-sm">找不到判断依据时<select className={`${selectClass} ml-2`} aria-label={`${node.label}找不到判断依据时`} disabled={disabled} value={node.missing.action}
      onChange={e=>onChange({...node,missing:e.target.value==='unknown'?{action:'unknown'}:{action:'use_value',statuses:['absent','incomplete'],value:node.type==='boolean'?false:node.type==='choice'?(node.options?.[0]?.id??''):node.type==='events'?[]:0,basis:{author_text:''}}})}>
      <option value="unknown">待人工判断</option>{node.type!=='datetime' && <option value="use_value">按本院明确的处理办法计分</option>}</select>
      {node.missing.action==='use_value' && <span className="mt-2 block space-y-2">
        {node.type==='choice' || node.type==='boolean'?<select aria-label={`${node.label}缺资料时采用的内容`} className={selectClass} disabled={disabled} value={String(node.missing.value)} onChange={e=>{
          const value=node.type==='boolean'?e.target.value==='true':e.target.value;
          onChange({...node,missing:{...node.missing!,value}});
        }}>{node.type==='boolean'?<><option value="true">是</option><option value="false">否</option></>:node.options?.map(o=><option key={o.id} value={String(o.id)}>{o.label}</option>)}</select>:
          node.type==='number'?<Input aria-label={`${node.label}缺资料时的分数`} type="number" disabled={disabled} value={String(node.missing.value??0)} onChange={e=>onChange({...node,missing:{...node.missing!,value:Number(e.target.value)}})}/>:<span>按没有记录处理</span>}
        <span className="block">在什么情况下使用：</span>{(['absent','incomplete'] as const).map(status=><label key={status} className="mr-3 inline-flex gap-1"><input type="checkbox" checked={node.missing?.statuses?.includes(status) || false} disabled={disabled}
          onChange={e=>onChange({...node,missing:{...node.missing!,statuses:e.target.checked?[...(node.missing?.statuses || []),status]:node.missing?.statuses?.filter(s=>s!==status)}})}/>{status==='absent'?'确认没有':'本次未找到依据'}</label>)}
        <Input aria-label={`${node.label}缺资料处理的依据`} placeholder="请写明本院处理办法的依据" disabled={disabled} value={node.missing.basis?.author_text || node.missing.basis?.quote || ''}
          onChange={e=>onChange({...node,missing:{...node.missing!,basis:{author_text:e.target.value}}})}/>
      </span>}
    </label>}
    {node.rows && <div className="max-h-[55vh] overflow-auto rounded-md border"><table className="w-full text-left text-sm"><thead className="sticky top-0 bg-card"><tr><th className="p-2">什么情况</th><th className="p-2">{node.id==='conclusion'?rules.conclusion.label || '建议':'评分办法'}</th></tr></thead>
      <tbody>{node.rows.map((row,i)=><tr key={row.id} className="border-t"><td className="p-2 align-top">{row.label}</td><td className="space-y-2 p-2"><NodeControls node={row} rules={rules} disabled={disabled}
        onChange={value=>onChange({...node,rows:node.rows?.map((r,index)=>index===i?value:r)})}/></td></tr>)}</tbody></table></div>}
  </div>;
}

function ProposalView({proposal,busy,onCancel,onAccept}: {proposal:DecisionProposal;busy:boolean;onCancel:()=>void;onAccept:()=>void}) {
  const diff=proposalDiff(proposal.before,proposal.after);
  if(proposal.unchanged)return <section aria-label="助手建议这样改" className="space-y-3 rounded-md border p-3">
    <p className="font-medium">助手认为现有规则已经符合你的回答，请核对：</p>
    {proposal.before.map((line,i)=><p key={i} className="text-sm">{line}</p>)}
    <div className="flex justify-end gap-2"><Button variant="ghost" disabled={busy} onClick={onCancel}>不对，取消</Button><Button disabled={busy} onClick={onAccept}>对，就是这样</Button></div>
  </section>;
  function lineText(line:string,index:number,other:string[]) {
    const parts=changedText(other[index] || '',line);
    return <p key={index} className="text-sm">{parts.prefix}<mark>{parts.change}</mark>{parts.suffix}</p>;
  }
  return <section aria-label="助手建议这样改" className="space-y-3 rounded-md border p-3"><h4 className="font-medium">助手建议这样改</h4>
    <div className="grid gap-3 md:grid-cols-2"><div className="rounded-md bg-secondary p-3"><b>原来</b>{diff.removed.map((line,i)=>lineText(line,i,diff.added))}</div>
      <div className="rounded-md bg-secondary p-3"><b>改后</b>{diff.added.map((line,i)=>lineText(line,i,diff.removed))}</div></div>
    {!!diff.removed.length && <p className="text-xs">{diff.added.length?'改动 / 删除':'删除'} {diff.removed.length} 行{diff.added.length?`，改动 / 新增 ${diff.added.length} 行`:''}</p>}
    {!diff.removed.length && !!diff.added.length && <p className="text-xs">新增 {diff.added.length} 行</p>}
    {!!diff.unchanged.length && <details><summary>其他 {diff.unchanged.length} 行未变</summary>{diff.unchanged.map((line,i)=><p key={i} className="text-sm">{line}</p>)}</details>}
    <p className="text-xs text-muted-foreground">{proposal.affected_examples===null?'对照例子影响数量暂不可得，请在试跑时核对。':`${proposal.affected_examples} 个对照例子的结果会变`}</p>
    <div className="flex justify-end gap-2"><Button variant="ghost" disabled={busy} onClick={onCancel}>取消建议</Button><Button disabled={busy} onClick={onAccept}>确认修改</Button></div>
  </section>;
}

function Question({question,authorText,busy,onAnswer,onSkip}: {question:DecisionQuestion;authorText:string;busy:boolean;onAnswer:(answer:string)=>void;onSkip:()=>void}) {
  const [selected,setSelected]=useState(''),[text,setText]=useState('');
  const quote=authorSentence(question.quote,authorText);
  return <fieldset disabled={busy} className="space-y-2 rounded-md border border-warning-border bg-warning-bg p-3">
    <legend className="px-1 text-sm font-medium">{question.question}</legend>{quote && <p className="whitespace-pre-wrap text-sm">你的原话：“{quote}”</p>}
    {[...question.options,'都不对，我来说明'].map((option,i)=><label key={i} className="flex gap-2 text-sm"><input type="radio" name={`question-${question.id}`} checked={selected===option} onChange={()=>setSelected(option)}/>{option}</label>)}
    {selected==='都不对，我来说明' && <Textarea aria-label="说明本院口径" maxLength={4000} value={text} onChange={e=>setText(e.target.value)}/>}
    {question.status==='skipped' && <p className="text-xs">已先跳过，仍需要确认。</p>}
    <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onSkip}>先跳过</Button><Button disabled={!selected || selected==='都不对，我来说明' && !text.trim()} onClick={()=>onAnswer(selected==='都不对，我来说明'?text:selected)}>确定</Button></div>
  </fieldset>;
}

export function DecisionRules({draft,disabled,dirty,onSaved,onNext,shapeConfirmed,focusRule}: {draft:AuthoringFormDraft;disabled:boolean;dirty:boolean;
  focusRule?:{id:string;seq:number}|null;shapeConfirmed:boolean;onSaved:(d:AuthoringFormDraft)=>Promise<void>;onNext:()=>void}) {
  const form=draft.form as AbilityAuthoringFormInput, rules=form.decision!;
  const questions=form.questions || [], pending=questions.filter(q=>q.status!=='answered');
  const [search,setSearch]=useState(''),[filter,setFilter]=useState('all'),[expanded,setExpanded]=useState<string[]>([]);
  const [editing,setEditing]=useState<string|null>(null),[edited,setEdited]=useState<DecisionNode|null>(null);
  const prior=draft.assist?.decision_proposal;
  const [instruction,setInstruction]=useState(prior?.revision===draft.revision?prior.instruction:''),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [organizing,setOrganizing]=useState(false);
  const [proposal,setProposal]=useState<DecisionProposal|null>(prior?.revision===draft.revision?prior:null);
  const identity=`${draft.form_draft_id}:${draft.revision}`;const current=useRef(identity);current.current=identity;
  const locked=disabled || dirty || busy;
  const rank=(n:DecisionNode)=>rules.inputs.some(i=>i.id===n.id)?0:/小计$/.test(n.label)?2:1;
  const blocks=ruleNodes(rules).sort((a,b)=>rank(a)-rank(b)), validation=draft.decision_validation;
  const authorText=[form.name,form.purpose,form.checks,form.steps,form.notes,form.output,form.input,form.basis].filter(Boolean).join('\n');
  const technicalIssues=(validation?.errors || []).filter(i=>!['gap','overlap'].includes(i.code));
  function adjustmentText(issue:{code:string;id:string;message:string}) {const name=blocks.find(n=>contains(n,issue.id))?.label || '这部分评分办法';const words:Record<string,string>={type:'计分内容还没有整理好，请核对每种情况分别得多少分',reference:'用到了尚未列明的资料，请补充要核对的内容',state_type:'缺资料的判断还没有整理好，请核对要找的原始资料',unit:'分值或计量单位没有统一，请核对',default_type:'缺资料时采用的内容不在评分标准中，请调整',schema:'还有内容未填写完整，请核对',limit:'内容超过了当前可处理的范围，请按章节分开整理'};return words[issue.code]?`${name}：${words[issue.code]}。`:issue.message;}
  const localChanged=!!editing && !!edited && JSON.stringify(edited)!==JSON.stringify(findRule(rules,editing));
  const changed=draft.assist?.decision_edited_ids || [];
  function contains(node:DecisionNode,id?:string|null):boolean {return !!id && (node.id===id || id.startsWith(node.id+'.') || [...(node.rows || [])].some(n=>contains(n,id)));}
  function belongs(node:DecisionNode,q:DecisionQuestion) {return contains(node,q.rule_id) || contains(node,q.path?.split('.')[0]) || q.related_rule_ids?.some(id=>contains(node,id));}
  function questionOwner(q:DecisionQuestion){return blocks.find(n=>contains(n,q.rule_id)) || blocks.find(n=>contains(n,q.path?.split('.')[0])) || blocks.find(n=>belongs(n,q));}
  function groupName(n:DecisionNode){return n.group || (rules.inputs.some(i=>i.id===n.id)?'需要核对的资料':n.id==='conclusion'?'最后怎样给建议':rules.manual.some(i=>i.id===n.id)?'哪些情况需要人工判断':'评分办法');}
  function searchText(n:DecisionNode):string {return [n.label,n.instruction,n.basis?.quote,ruleSummary(n,rules),...[...(n.rows || []),...(n.items || [])].map(searchText)].join(' ');}
  const groups=[...new Set([...blocks.map(groupName),'哪些情况需要人工判断'])];
  const chapters=draft.decision_chapters || [];
  const allReviewed=chapters.length>0 && chapters.every(c=>c.reviewed) && groups.every(g=>chapters.some(c=>c.id===g));
  function openNode(node:DecisionNode) {
    setExpanded(ids=>[...new Set([...ids,groupName(node),node.id])]);
    window.setTimeout(()=>document.getElementById(`decision-${node.id}`)?.scrollIntoView?.({block:'center',behavior:'smooth'}),0);
  }
  useEffect(()=>{
    const next=draft.assist?.decision_proposal;
    setProposal(next?.revision===draft.revision?next:null);
  },[draft.form_draft_id,draft.revision,draft.assist?.decision_proposal]);
  useEffect(()=>{
    if(!proposal || proposal.revision!==draft.revision)return;
    const owner=blocks.find(n=>contains(n,proposal.target_id));if(owner){openNode(owner);setEditing(owner.id);}
  },[proposal?.target_id,proposal?.revision]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{
    if(!focusRule)return;
    setSearch('');setFilter('all');const node=blocks.find(n=>contains(n,focusRule.id));if(node){edit(node);}
  },[focusRule?.id,focusRule?.seq]); // eslint-disable-line react-hooks/exhaustive-deps
  function goQuestion(q=pending[0]) {
    setSearch('');setFilter('all');const node=questionOwner(q) || blocks.find(n=>n.id==='conclusion');if(node)openNode(node);
  }
  async function action(run:()=>Promise<void>) {if(locked)return;setBusy(true);setError('');try{await run();}catch(reason){setError(decisionError(reason));}finally{setBusy(false);setOrganizing(false);}}
  async function save(next:Rules, nextQuestions=questions, revision=draft.revision) {
    const value=await saveDecisionRules(draft.form_draft_id,revision,next,nextQuestions);
    await onSaved(value);setEditing(null);setEdited(null);setProposal(null);
  }
  function acceptProposal() {if(!proposal)return;void action(async()=>{
    if(proposal.revision!==draft.revision)throw new ApiRequestError(409,CONFLICT);
    const updated=questions.map(q=>q.id===proposal.question_id?{...q,status:'answered' as const,answer:proposal.instruction}:q);
    await save(proposal.decision,updated,proposal.revision);
  });}
  function cancelProposal() {void action(async()=>{
    const next=await cancelDecisionProposal(draft.form_draft_id,draft.revision);
    setProposal(null);setEditing(null);setEdited(null);await onSaved(next);
  });}
  function edit(node:DecisionNode) {setEditing(node.id);setEdited(structuredClone(node));setInstruction('');setProposal(null);openNode(node);}
  function propose() {if(!editing || !instruction.trim())return;const at=identity;void action(async()=>{
    setOrganizing(true);const value=await proposeDecisionChange(draft.form_draft_id,draft.revision,editing,instruction);
    if(current.current!==at){setError(CONFLICT);return;}
    if(value.status==='done')setProposal(value);else setError(value.message || '这次没能整理出改法，你写的那句话仍保留在这里。');
  });}
  function answer(q:DecisionQuestion,text:string) {const at=identity;void action(async()=>{
    setOrganizing(true);const value=await answerDecisionRule(draft.form_draft_id,draft.revision,q.id,text);
    if(current.current!==at){setError(CONFLICT);return;}
    if(value.status==='applied'){setProposal(null);setEditing(null);setEdited(null);setInstruction('');await onSaved(value.draft);}
    else if(value.status==='done'){setProposal(value);setInstruction(text);const owner=blocks.find(n=>contains(n,value.target_id));setEditing(owner?.id || value.target_id);setEdited(null);if(owner)openNode(owner);}
    else setError(value.message || '这次没能整理出改法，请重试。');
  });}
  const canConfirm=!pending.length && validation?.valid===true && !!draft.decision_hash && !locked && shapeConfirmed && allReviewed;
  return <div className="space-y-4" aria-label="评分规则">
    <p className="text-sm text-muted-foreground">助手整理的规则可能有漏译或理解偏差，请逐章对照原文核对后勾选。</p>
    <div className="sticky top-0 z-10 space-y-3 rounded-md border bg-card p-3">
      <div className="flex flex-wrap items-center justify-between gap-2"><p role="status" className="text-sm">{pending.length?`还有 ${pending.length} 处需要确认，确认完才能去试跑`:technicalIssues.length?`还有 ${technicalIssues.length} 处评分办法需要调整`:'评分规则中的问题已处理，请核对结果样子后继续。'}</p>
        {!!pending.length && <Button variant="outline" onClick={()=>goQuestion()}>去确认</Button>}</div>
      <div className="flex flex-wrap gap-2"><Input className="min-w-40 flex-1" placeholder="搜索规则，比如：安全性" aria-label="搜索规则" value={search} onChange={e=>setSearch(e.target.value)}/>
        <select className={selectClass} aria-label="筛选规则" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option><option value="pending">只看待确认</option><option value="edited">只看我改过的</option></select></div>
    </div>
    {organizing && <p role="status" className="text-sm">助手正在整理改法…</p>}
    {!!technicalIssues.length && <section className="space-y-2 rounded-md border p-3" aria-label="需要调整的地方"><p className="font-medium">需要调整的地方（{technicalIssues.length} 处）</p><p className="text-sm">这些评分办法还没有整理好，请调整后再试跑。</p>
      {technicalIssues.map((issue,i)=><div key={i} className="text-sm"><span>{adjustmentText(issue)}</span><Button variant="link" size="sm" onClick={()=>{setSearch('');setFilter('all');const node=blocks.find(n=>contains(n,issue.id)) || blocks.find(n=>n.id==='conclusion');if(node)edit(node);}}>调整这里</Button></div>)}
    </section>}
    {pending.length>20 && <details className="rounded-md border p-3"><summary>共 {pending.length} 处需要确认，按章节查看（每组先显示 20 处）</summary>
      {groups.filter(group=>pending.some(q=>{const owner=questionOwner(q);return owner && groupName(owner)===group;})).map(group=><div key={group}><b>{group}</b>{pending.filter(q=>{const owner=questionOwner(q);return owner && groupName(owner)===group;}).map(q=><div key={q.id}><Button variant="link" onClick={()=>goQuestion(q)}>{q.question}</Button></div>)}</div>)}
    </details>}
    {groups.map(group=>{
      const all=blocks.filter(n=>groupName(n)===group);
      const subtotal=all.find(n=>rank(n)===2 && n.op==='sum' && n.max!=null);
      const maximum=subtotal && simpleSumMaximum(subtotal,rules);
      const visible=all.filter(n=>(!search || [searchText(n),group,...questions.filter(q=>belongs(n,q)).map(q=>q.question)].join(' ').includes(search)) &&
        (filter!=='pending' || pending.some(q=>questionOwner(q)?.id===n.id)) && (filter!=='edited' || changed.some(id=>contains(n,id))));
      if(!visible.length && (all.length || search || filter!=='all'))return null;
      const chapter=chapters.find(c=>c.id===group);
      const count=pending.filter(q=>{const owner=questionOwner(q);return owner && groupName(owner)===group;}).length;
      const relatedGroups=[...new Set(pending.filter(q=>all.some(n=>belongs(n,q))).map(q=>questionOwner(q)).filter((n):n is DecisionNode=>!!n && groupName(n)!==group).map(groupName))];
      return <section key={group} className="rounded-md border" aria-label={group}><div className="flex flex-wrap items-center gap-2 pr-4"><button type="button" className="flex flex-1 items-center justify-between gap-3 p-4 text-left font-medium" aria-expanded={expanded.includes(group)}
        onClick={()=>setExpanded(ids=>ids.includes(group)?ids.filter(id=>id!==group):[...ids,group])}><span>{group}</span><span className="text-sm">{count?`${count} 处待确认 · `:''}{expanded.includes(group)?'收起':'展开'}</span></button>
        <label className="inline-flex items-center gap-2 text-sm"><input type="checkbox" aria-label={`${group}：我已对照原文核对这一章`} checked={!!chapter?.reviewed && !(localChanged && all.some(n=>contains(n,editing)))} disabled={locked || !!editing || !!proposal || !chapter}
          onChange={e=>{const reviewed=e.target.checked;if(chapter)void action(async()=>onSaved(await reviewDecisionChapter(draft.form_draft_id,draft.revision,chapter.id,chapter.content_hash,reviewed)));}}/>我已对照原文核对这一章</label></div>
        <p className="px-4 pb-3 text-sm text-muted-foreground">{visible.slice(0,6).map(n=>n.label).join(' · ')}{visible.length>6?`等 ${visible.length} 项`:''}</p>
        {maximum!=null && subtotal?.max!=null && maximum>subtotal.max && <p className="px-4 pb-3 text-sm">本章各项满分合计 {maximum} 分，超过本章满分 {subtotal.max} 分，可能有二选一的条目，请核对</p>}
        {!!relatedGroups.length && <p className="px-4 pb-3 text-sm text-muted-foreground">相关问题见{relatedGroups.join('、')}</p>}
        {expanded.includes(group) && <div className="space-y-3 p-3 pt-0">{visible.map(node=>{
          const related=questions.filter(item=>belongs(node,item) && questionOwner(item)?.id!==node.id && item.status!=='answered');
          const q=questions.filter(item=>questionOwner(item)?.id===node.id);
          const issues=(validation?.errors || []).filter(i=>contains(node,i.id));
          const kind=rank(node), previous=visible[visible.indexOf(node)-1];
          const hasContent=!!node.rows?.length && editing!==node.id || issues.length>0 || related.length>0 || q.some(item=>item.status!=='answered') || editing===node.id;
          return <div key={node.id} className="space-y-2">{(!previous || rank(previous)!==kind) && <h4 className="text-sm font-medium">{kind===0?'要核对的内容':kind===2?'小计':'怎么给分'}</h4>}<Card id={`decision-${node.id}`} className="scroll-mt-32"><CardHeader className={hasContent?'pb-3':'border-b-0 pb-3'}><div className="flex items-center justify-between gap-2"><CardTitle className="text-base">{node.label}</CardTitle>
            <Button size="sm" variant="outline" disabled={locked} onClick={()=>edit(node)}>修改</Button></div><p className="text-sm">{ruleSummary(node,rules)}</p></CardHeader>
            {hasContent && <CardContent className="space-y-3">
              {node.rows && editing!==node.id && <div className="max-h-96 overflow-auto"><table className="w-full text-left text-sm"><thead className="sticky top-0 bg-card"><tr><th className="p-2">什么情况</th><th className="p-2">{node.id==='conclusion'?rules.conclusion.label || '建议':'评分办法'}</th></tr></thead>
                <tbody>{node.rows.map(row=><tr key={row.id} className="border-t"><td className="p-2">{rowConditionText(row,rules)}</td><td className="p-2">{row.value!==undefined?scoreValueText(row.value,rules):rules.conclusion.options.find(o=>o.id===row.result)?.label || ''}</td></tr>)}</tbody></table></div>}
              {issues.map((issue,i)=><div key={i} className="text-sm"><p>{validation?.errors.includes(issue) && !['gap','overlap'].includes(issue.code)?adjustmentText(issue):issue.message}</p>{validation?.errors.includes(issue) && <Button variant="link" size="sm" onClick={()=>edit(node)}>调整这里</Button>}</div>)}
              {related.map(item=><Button key={item.id} variant="link" onClick={()=>goQuestion(item)}>与{questionOwner(item)?.label}一起确认：{item.question}</Button>)}
              {q.filter(item=>item.status!=='answered').slice(0,20).map(item=><Question key={`${item.id}:${item.status}`} question={item} authorText={authorText} busy={locked} onAnswer={text=>answer(item,text)}
                onSkip={()=>void action(async()=>onSaved(await skipDecisionQuestion(draft.form_draft_id,draft.revision,item.id)))}/>)}
              {q.filter(item=>item.status!=='answered').length>20 && <details><summary>其余 {q.filter(item=>item.status!=='answered').length-20} 处需要确认</summary>{q.filter(item=>item.status!=='answered').slice(20).map(item=><Question key={`${item.id}:${item.status}`} question={item} authorText={authorText} busy={locked} onAnswer={text=>answer(item,text)} onSkip={()=>void action(async()=>onSaved(await skipDecisionQuestion(draft.form_draft_id,draft.revision,item.id)))}/>)}</details>}
              {editing===node.id && edited && <div className="grid gap-4 md:grid-cols-2"><aside className="space-y-3 rounded-md bg-secondary p-3 text-sm">
                {(['quote','author_text'] as const).map(key=>{
                  const excerpts=[...new Set([node,...(node.rows || []),...(node.items || [])].map(r=>r.basis?.[key]).filter(Boolean))];
                  return <div key={key}><b>{key==='quote'?'标准原文':'你的原话'}</b><p className="whitespace-pre-wrap">{excerpts.join('\n') || (key==='quote'?'这一部分没有单独摘录标准原文，请对照所选标准核对。':'这一部分没有单独摘录你的原话。')}</p></div>;
                })}</aside><div className="space-y-3">
                <p className="text-sm text-muted-foreground">多个条件可在下方用一句话说明改法。</p>
                <NodeControls node={edited} rules={rules} disabled={locked} onChange={setEdited}/></div></div>}
              {editing===node.id && <div className="space-y-3"><label className="block text-sm">也可以用一句话说要怎么改<Textarea aria-label="一句话改规则" maxLength={4000} value={instruction} disabled={locked} onChange={e=>setInstruction(e.target.value)} placeholder="比如：找不到依据时不计分，待人工判断"/></label>
                {localChanged && <p className="text-xs text-muted-foreground">请先保存上面的修改，再用一句话调整。</p>}
                <Button variant="outline" disabled={locked || !instruction.trim() || localChanged} onClick={propose}>照这样改</Button>
                {proposal && proposal.target_id===node.id && <ProposalView proposal={proposal} busy={locked} onCancel={cancelProposal} onAccept={acceptProposal}/>}
                <div className="flex justify-end gap-2"><Button variant="ghost" disabled={busy} onClick={()=>{if(proposal){cancelProposal();return;}setEditing(null);setEdited(null);}}>取消</Button>
                  {edited && <Button disabled={locked} onClick={()=>void action(async()=>save(replaceRule(rules,node.id,edited)))}>保存修改</Button>}</div>
              </div>}
              {proposal && proposal.target_id!==editing && (contains(node,proposal.target_id)) && <ProposalView proposal={proposal} busy={locked} onCancel={cancelProposal} onAccept={acceptProposal}/>}
            </CardContent>}</Card></div>;
        })}{!all.length && <p className="text-sm text-muted-foreground">找不到判断依据、看不清或原文互相矛盾时，待人工判断。</p>}</div>}
      </section>;
    })}
    {filter==='edited' && !changed.length && <p className="text-sm">还没有修改过评分规则。</p>}
    {validation && !validation.valid && <p role="status" className="text-sm">评分规则还有需要处理的地方，处理后才能继续。</p>}
    <DecisionCalculator key={draft.decision_hash} rules={rules} draft={draft} disabled={locked || validation?.valid!==true}/>
    {error && <div role="alert" className="space-y-2 text-sm"><p>{error}</p>{error===CONFLICT && <Button variant="outline" disabled={busy} onClick={()=>void action(async()=>{
      const latest=await getAuthoringForm(draft.form_draft_id);setProposal(null);setEdited(null);await onSaved(latest);
    })}>读取最新内容，保留我写的那句话</Button>}</div>}
    {!shapeConfirmed && <p className="text-sm">请在“结果样子”标签确认输出内容。</p>}
    <div className="flex justify-end"><Button disabled={!canConfirm || !!editing || !!proposal} onClick={()=>void action(async()=>{
      const value=await confirmDecisionRules(draft.form_draft_id,draft.revision,draft.decision_hash!);await onSaved(value);onNext();
    })}>{busy?'正在保存…':'确认，下一步：试跑与发布'}</Button></div>
  </div>;
}

function initialFacts(rules:Rules):Record<string,DecisionFact> {
  return Object.fromEntries(rules.inputs.map(i=>[i.id,i.type==='events' || i.type==='datetime'?{status:'incomplete'}:{status:'value',value:i.type==='choice'?(i.options?.[0]?.id):i.type==='boolean'?false:i.domain?.min??0,sources:[]}]));
}
function FactControl({node,fact,onChange}: {node:DecisionNode;fact:DecisionFact;onChange:(v:DecisionFact)=>void}) {
  const state=fact.status || 'incomplete';
  const [rawNumber,setRawNumber]=useState('');
  const known=(value:unknown)=>onChange({status:'value',value,sources:[]});
  return <div className="space-y-2 rounded-md border p-3"><label className="block text-sm font-medium">{node.label}<select className={`${selectClass} ml-2`} aria-label={`${node.label}的资料状态`} value={state} onChange={e=>onChange({status:e.target.value as DecisionFact['status'],...(e.target.value==='value'?{value:node.type==='events'?[]:node.type==='boolean'?false:node.type==='choice'?(node.options?.[0]?.id):node.type==='number'?node.domain?.min??0:''}:{})})}>
    <option value="value">有资料</option><option value="incomplete">不清楚（资料不足）</option><option value="absent">确认没有</option><option value="unreadable">看不清</option><option value="conflict">原文互相矛盾</option></select></label>
    {state==='value' && (node.type==='choice' || node.type==='boolean'?<select className={selectClass} aria-label={node.label} value={String(fact.value)} onChange={e=>known(node.type==='boolean'?e.target.value==='true':e.target.value)}>
      {node.type==='boolean'?<><option value="true">是</option><option value="false">否</option></>:node.options?.map(o=><option key={o.id} value={String(o.id)}>{o.label}</option>)}</select>:
      node.type==='events'?<div className="space-y-2">{(Array.isArray(fact.value)?fact.value as DecisionFact[]:[]).map((event,index)=><div key={index} className="space-y-2 border-l pl-3"><p className="text-sm">第 {index+1} 次记录</p>
        {node.items?.map(child=><FactControl key={child.id} node={child} fact={(event.value as Record<string,DecisionFact>)?.[child.id] || {status:'incomplete'}} onChange={value=>known((fact.value as DecisionFact[]).map((item,n)=>n===index?{...item,value:{...(item.value as Record<string,DecisionFact>),[child.id]:value}}:item))}/>)}
        <Button variant="ghost" onClick={()=>known((fact.value as DecisionFact[]).filter((_,n)=>n!==index))}>移除这次记录</Button></div>)}<Button variant="outline" onClick={()=>known([...(Array.isArray(fact.value)?fact.value:[]),{status:'value',value:{},sources:[]}])}>添加一次记录</Button></div>:
      <Input aria-label={node.label} type={node.type==='datetime'?'datetime-local':'number'} step={node.type==='datetime' && node.precision==='second'?1:'any'} value={typeof fact.value==='number' || typeof fact.value==='string'?fact.value:rawNumber}
        onChange={e=>{setRawNumber(e.target.value);if(e.target.value==='')onChange({status:'incomplete'});else known(node.type==='datetime'?e.target.value:Number(e.target.value));}}/>)}
    {node.instruction && <p className="text-xs text-muted-foreground">{node.instruction}</p>}
  </div>;
}
export function DecisionCalculator({rules,draft,disabled}: {rules:Rules;draft:AuthoringFormDraft;disabled:boolean}) {
  const [facts,setFacts]=useState(()=>initialFacts(rules)),[result,setResult]=useState<DecisionCalculation|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [example,setExample]=useState(true),[trialLabel,setTrialLabel]=useState('');
  const [trial,setTrial]=useState<{label:string;facts:Record<string,DecisionFact>}|null>(null);
  useEffect(()=>{setFacts(initialFacts(rules));setResult(null);setExample(true);setTrialLabel('');},[draft.decision_hash]); // eslint-disable-line react-hooks/exhaustive-deps
  const versionId=draft.generation?.apply_result?.version_id || draft.last_applied_generation?.apply_result?.version_id;
  useEffect(()=>{let alive=true;setTrial(null);if(versionId)void getDecisionTrialData(draft.form_draft_id,{expected_revision:draft.revision,version_id:versionId}).then(value=>{if(alive)setTrial(value.trial);}).catch(()=>undefined);return()=>{alive=false;};},[draft.form_draft_id,draft.revision,versionId]);
  const identity=`${draft.revision}`;const live=useRef(identity);live.current=identity;
  return <details className="rounded-md border p-4"><summary className="cursor-pointer text-sm">用几个数看看怎么算（可选）</summary><div className="mt-3 space-y-3">
    <p className="text-sm text-muted-foreground">只按下面填的内容计算，不检查实际材料。{example?'当前为示例数据，不代表实际材料。':trialLabel?`当前使用上次试跑的材料内容（${trialLabel}），没有重新读材料。`:'当前为你手工填写的数据。'}</p>
    {trial && <Button variant="outline" disabled={disabled || busy} onClick={()=>{setFacts(structuredClone(trial.facts));setResult(null);setExample(false);setTrialLabel(trial.label);}}>使用上次试跑的数据（{trial.label}）</Button>}
    <fieldset disabled={disabled || busy} className="grid gap-3 md:grid-cols-2">{rules.inputs.map(node=><FactControl key={node.id} node={node} fact={facts[node.id] || {status:'incomplete'}}
      onChange={value=>{setFacts(v=>({...v,[node.id]:value}));setResult(null);setExample(false);setTrialLabel('');}}/>)}</fieldset>
    <Button disabled={disabled || busy} onClick={async()=>{setBusy(true);setError('');const at=identity;try{const value=await calculateDecisionRules(draft.form_draft_id,draft.revision,rules,facts);if(live.current===at)setResult(value);}
      catch(reason){setError(decisionError(reason));}finally{setBusy(false);}}}>{busy?'正在试算…':'试算'}</Button>
    {result && <div role="status" className="space-y-2 rounded-md border p-3"><b>试算结果 · {result.conclusion.label}</b>
      {result.scores.map((score,i)=><p key={i} className="text-sm">{score.label}：{score.value===null?'资料不足，待人工判断':Array.isArray(score.value)?'已按每次记录分别计算':score.value}</p>)}<p className="text-sm">依据：{result.explanation}</p></div>}
    {error && <p role="alert">{error}</p>}
  </div></details>;
}
