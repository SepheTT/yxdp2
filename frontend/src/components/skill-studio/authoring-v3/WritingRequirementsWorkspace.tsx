"use client";

import {useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {Header} from '@/components/layout/header';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import type {AbilityAuthoringFormInput, AuthorShapeValue} from '@/lib/api';
import {StepNav, type AbilityStep} from './AbilitySteps';
import {lightAuthoringStyles} from './light-authoring-styles';
import {useAuthoringLeaveGuard, type useAuthoringForm} from './use-authoring-form';

type State = ReturnType<typeof useAuthoringForm>;
type Part = {key: string; title: string; requirement: string; prioritySources: string[]};
export const writingKey = () => 'writing_' + crypto.randomUUID().replace(/-/g, '').slice(0, 24);
export function writingShape(parts: Part[]): AuthorShapeValue {
  return {kind:'sections', show:'all', conclusion:null, fields:[], sections:parts.map(p=>({key:p.key,title:p.title,cited:true}))};
}
export function writingSourcePriorities(parts: Part[]): AbilityAuthoringFormInput['writing_section_source_priorities'] {
  const selected = parts.filter(part => part.prioritySources.length);
  return selected.length ? Object.fromEntries(selected.map(part => [part.key, part.prioritySources])) : undefined;
}

/** The writing form owns the chapters and requirements together. Step ③ only
 * previews this same value; it cannot silently propose another business shape. */
export function WritingRequirementsWorkspace({state, returnTo, names, materials, trial, published, generationBlocked, onGenerate, onSelectReferences, onReviseRequirement}: {
  state: State; returnTo: string; names: Record<string,string>; materials: ReactNode; trial: (stale: boolean, onChooseBasis: () => void) => ReactNode;
  published: boolean; generationBlocked: boolean; onGenerate: () => Promise<unknown>;
  onSelectReferences: () => void; onReviseRequirement: () => Promise<void>;
}) {
  const form = state.form as AbilityAuthoringFormInput;
  const [parts, setParts] = useState<Part[]>(()=>form.author_shape?.sections.map(s=>({key:s.key,title:s.title,
    requirement:form.writing_section_requirements?.[s.key]||'',prioritySources:form.writing_section_source_priorities?.[s.key]||[]}))||[]);
  const sourceOptions = state.draft?.writing_source_options || [];
  const sourceLabels = new Map(sourceOptions.map(source => [source.id, source.label]));
  const missingSourceLabel = '已保存的原文（名称暂不可用）';
  const [step,setStep]=useState<AbilityStep>(()=>state.generated&&!state.generationStale?4:2),[message,setMessage]=useState('');
  const mainRef=useRef<HTMLElement>(null);
  useLayoutEffect(()=>{
    const main=mainRef.current;if(!main)return;
    const measure=()=>{const box=main.getBoundingClientRect();if(!box.width)return;main.style.setProperty('--bl-footer-left',box.left+36+'px');main.style.setProperty('--bl-footer-width',box.width-72+'px');};
    measure();const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(measure);observer?.observe(main);window.addEventListener('resize',measure);
    return()=>{observer?.disconnect();window.removeEventListener('resize',measure);};
  },[]);
  const locked=state.loading||state.busy||state.conflict||!!state.loadFailedId;
  const incompleteTitle=parts.some(p=>!p.title.trim());
  const duplicateTitle=new Set(parts.map(p=>p.title.trim()).filter(Boolean)).size!==parts.filter(p=>p.title.trim()).length;
  const missing= !parts.length ? '请先填写章节和每节内容要求。' : incompleteTitle ? '请给新加的章节填写标题，或去掉这一节。' : duplicateTitle ? '章节标题重名，请改成能区分的名称。' : parts.some(p=>!p.requirement.trim()) ? '每一节都需要写明内容要求。' : '';
  // Untitled rows cannot pass the existing AuthorShape schema. They stay on
  // screen, with an explicit save block; no typed row is silently discarded.
  const localUnsaved=incompleteTitle||duplicateTitle;
  const confirmed=!!form.author_shape_confirmation&&!state.dirty&&!missing&&!localUnsaved;
  const trialFresh=!!state.generated&&!state.generationStale&&!state.dirty&&!localUnsaved;
  const generateBlocked=locked||generationBlocked||!confirmed||localUnsaved;
  useAuthoringLeaveGuard(state.dirty||localUnsaved);
  function edit(values:Partial<AbilityAuthoringFormInput>) {
    const {author_shape_confirmation:_stale,...current}=state.form as AbilityAuthoringFormInput;
    state.change({...current,...values});setMessage('');
  }
  function editParts(next:Part[]) {
    setParts(next);setMessage('');
    if(next.some(p=>!p.title.trim())||new Set(next.map(p=>p.title.trim())).size!==next.length)return;
    edit({author_shape:next.length?writingShape(next):undefined,writing_section_requirements:Object.fromEntries(next.map(p=>[p.key,p.requirement])),
      writing_section_source_priorities:writingSourcePriorities(next)});
  }
  function patch(key:string,values:Partial<Part>){editParts(parts.map(p=>p.key===key?{...p,...values}:p));}
  function move(index:number,delta:number){const next=[...parts];[next[index],next[index+delta]]=[next[index+delta],next[index]];editParts(next);}
  function moveSource(part: Part, index: number, offset: number) {
    const prioritySources = [...part.prioritySources];
    [prioritySources[index], prioritySources[index + offset]] = [prioritySources[index + offset], prioritySources[index]];
    patch(part.key, {prioritySources});
  }
  async function save(){if(incompleteTitle||duplicateTitle){setMessage(missing);return;}if(await state.save())setMessage('草稿已保存。');}
  async function confirm(){
    if(missing||locked)return;
    if(await state.confirmWritingShape(writingShape(parts)))setMessage('结果样子已确认并保存。');
  }
  async function generate(){if(generateBlocked)return;const result=await onGenerate();if(result){setStep(4);setMessage('试跑版本已生成，请选择一份病历试跑。');}}
  async function revise(){if(incompleteTitle||duplicateTitle){setMessage(missing);return;}await onReviseRequirement();}
  function open(target:AbilityStep){if(target===1){void revise();return;}setStep(target);setMessage('');}
  const fixedSources=<p className="rounded-md border border-faint bg-surface-raised p-4 text-sm text-muted-foreground">事实保留可核对的出处；核不实的句子就地标注；没有核实不能写成没有发生。</p>;
  const confirmAction=<Button disabled={locked||!!missing} onClick={()=>void confirm()}>{state.busy?'正在保存…':'样子对了，确认'}</Button>;
  return <><Header breadcrumbs={[{label:'能力',href:returnTo},{label:'创建能力'}]}/><style>{lightAuthoringStyles}</style>
    <main ref={mainRef} className="b1-light space-y-5" data-testid="writing-workspace">
      <div className="bl-page-head"><div><h1>{step===2?'核对与补充':step===3?'看结果样子':'试一试并发布'}</h1><p>把这次工作写清楚，以后每次选一份病历，就按这些要求整理。</p></div>
        <div className="flex gap-2"><Button variant="outline" asChild><a href={returnTo}>返回</a></Button></div></div>
      <StepNav step={step} states={{1:'done',2:confirmed?'done':'todo',3:confirmed?'done':'todo',4:trialFresh&&published?'done':state.generated&&!trialFresh?'stale':'todo'}} notes={state.generated&&!trialFresh?{4:'试跑结果是旧的'}:{}} onOpen={open}/>
      {state.error&&<div role="alert" className="bl-callout bl-error"><p>{state.error}</p>{!state.conflict&&<Button variant="outline" disabled={locked} onClick={()=>void save()}>重新保存</Button>}</div>}
      {message&&<p role="status" className="bl-callout">{message}</p>}
      <Card><CardContent><div className="flex items-start justify-between gap-6"><div><p className="font-medium">根据每次选中的一份住院病历，整理成你确认的几节正文。</p>
        <p className="mt-2 whitespace-pre-wrap text-sm text-muted-foreground">你的原话：{form.authoring_entry?.original_text||form.purpose}</p></div>
        <Button variant="ghost" disabled={locked} onClick={()=>void revise()}>修改我的要求</Button></div></CardContent></Card>
      {step===2?<div className="grid grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] items-start gap-5">
        <Card><CardHeader><CardTitle>1　写成什么样</CardTitle><p className="text-sm text-muted-foreground">{confirmed?'章节和内容要求已确认；修改后需要重新确认。':'助手建议，待你确认'}</p></CardHeader><CardContent className="space-y-4">
          <label className="block space-y-2"><span className="text-sm font-medium">结果标题</span><Input aria-label="结果标题" value={form.name==='未命名能力'?'':form.name} disabled={locked} onChange={e=>edit({name:e.target.value})}/></label>
          <div className="flex items-center justify-between gap-3"><h3>章节顺序与每节要求</h3><span className="text-xs text-muted-foreground">可修改、增删和调整顺序</span></div>
          {!!sourceOptions.length && <p className="text-xs text-muted-foreground">病历很长时，按每章的原文列表从上往下优先读。</p>}
          {!parts.length&&<p className="bl-callout bl-warning">你还没有指定章节，助手也没有给出可用建议。请先写第一节要叫什么、写哪些内容。</p>}
          {parts.map((p,i)=>{
            const remainingSources = sourceOptions.filter(source => !p.prioritySources.includes(source.id));
            return <div key={p.key} className="space-y-3 rounded-md border border-faint p-3"><div className="flex items-center gap-2"><span className="text-xs text-muted-foreground">{i+1}</span>
            <Input aria-label={`第${i+1}节标题`} value={p.title} placeholder="这一节叫什么" disabled={locked} onChange={e=>patch(p.key,{title:e.target.value})}/>
            <Button aria-label={`上移第${i+1}节`} variant="ghost" size="sm" disabled={locked||i===0} onClick={()=>move(i,-1)}>↑</Button>
            <Button aria-label={`下移第${i+1}节`} variant="ghost" size="sm" disabled={locked||i===parts.length-1} onClick={()=>move(i,1)}>↓</Button>
            <Button aria-label={`删除第${i+1}节`} variant="ghost" size="sm" disabled={locked} onClick={()=>editParts(parts.filter(x=>x.key!==p.key))}>去掉</Button></div>
            <label className="block space-y-1"><span className="text-xs text-muted-foreground">这一节写哪些内容，写到什么程度</span><Textarea className="min-h-[64px]" aria-label={`第${i+1}节内容要求`} value={p.requirement} disabled={locked} onChange={e=>patch(p.key,{requirement:e.target.value})}
              placeholder="写清要整理的内容；如果需要分析或建议，也在这里说明口径和依据。"/></label>
            {(sourceOptions.length > 0 || p.prioritySources.length > 0) && <fieldset className="space-y-2">
              <legend className="text-xs text-muted-foreground">这章先读哪些原文 <span className="ml-1">选填</span></legend>
              {p.prioritySources.length > 0 && <ol className="list-decimal space-y-1 pl-5">
                {p.prioritySources.map((id, index) => {
                  const label = sourceLabels.get(id) || missingSourceLabel;
                  return <li key={id} className="text-sm"><div className="flex items-center gap-2 rounded-md bg-secondary px-2">
                    <span className="min-w-0 flex-1 break-words">{label}</span>
                    <Button aria-label={`上移第${i+1}节原文 ${label}`} variant="ghost" size="sm" disabled={locked || index===0} onClick={()=>moveSource(p,index,-1)}>↑</Button>
                    <Button aria-label={`下移第${i+1}节原文 ${label}`} variant="ghost" size="sm" disabled={locked || index===p.prioritySources.length-1} onClick={()=>moveSource(p,index,1)}>↓</Button>
                    <Button aria-label={`去掉第${i+1}节原文 ${label}`} variant="ghost" size="sm" disabled={locked} onClick={()=>patch(p.key,{prioritySources:p.prioritySources.filter(source=>source!==id)})}>去掉</Button>
                  </div></li>;
                })}
              </ol>}
              {remainingSources.length > 0 && <select aria-label={`给第${i+1}节添加优先原文`} className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm disabled:opacity-50"
                value="" disabled={locked} onChange={e=>{
                  const id = e.currentTarget.value;
                  if (remainingSources.some(source=>source.id===id)) patch(p.key,{prioritySources:[...p.prioritySources,id]});
                }}>
                <option value="">添加原文</option>
                {remainingSources.map(source=><option key={source.id} value={source.id}>{source.label}</option>)}
              </select>}
            </fieldset>}
          </div>;})}
          <Button variant="outline" disabled={locked} onClick={()=>editParts([...parts,{key:writingKey(),title:'',requirement:'',prioritySources:[]}])}>＋ 加一节</Button>
          {incompleteTitle||duplicateTitle?<p role="status" className="text-sm text-warning-fg">{missing}这一行尚未保存。</p>:<p className="text-xs text-muted-foreground">需要分析或建议时，在对应一节中写清判断口径和依据。</p>}
        </CardContent></Card>
        <div className="space-y-5"><Card><CardHeader><CardTitle>2　使用哪些材料</CardTitle></CardHeader><CardContent className="space-y-4">
          <div className="bl-callout"><p className="font-medium text-foreground">每次选择的一份住院病历</p><p className="mt-1">会读取本次病历的完整原文，按你确认的范围组织内容。</p></div>
          <label className="block space-y-2"><span className="text-sm font-medium">重点整理哪些记录或时间范围<span className="ml-2 text-xs font-normal text-muted-foreground">选填</span></span><Textarea aria-label="材料组织范围" value={form.input} disabled={locked} onChange={e=>edit({input:e.target.value})} placeholder="例如：重点写这次住院期间的经过。这里不会限制病历原文的读取范围。"/></label>
          <div className="space-y-2"><p className="text-sm font-medium">另外参考的资料<span className="ml-2 text-xs font-normal text-muted-foreground">选填</span></p><p className="text-xs text-muted-foreground">样例或模板不会作为本次事实来源。</p>
            {!form.basis_file_ids.length&&<p className="text-xs text-muted-foreground">还没有选择参考资料。</p>}
            {form.basis_file_ids.map(id=><div className="flex items-center gap-2 rounded-md bg-secondary p-2 text-sm" key={id}><span className="min-w-0 flex-1 break-words">{names[id]||'正在读取资料名称…'}</span><Button aria-label={`移除参考资料 ${names[id]||id}`} variant="ghost" size="sm" disabled={locked} onClick={()=>edit({basis_file_ids:form.basis_file_ids.filter(x=>x!==id)})}>去掉</Button></div>)}
            <Button variant="outline" size="sm" disabled={locked} onClick={onSelectReferences}>选择参考资料</Button></div>
          <label className="block space-y-2"><span className="text-sm font-medium">参考资料怎样使用<span className="ml-2 text-xs font-normal text-muted-foreground">选填</span></span><Textarea aria-label="参考资料使用要求" value={form.basis} disabled={locked} onChange={e=>edit({basis:e.target.value})} placeholder="如有另外的解释或判断依据，写明用在哪一节。"/></label>
        </CardContent></Card><Card><CardHeader><CardTitle>3　信息没找到时怎么写</CardTitle></CardHeader><CardContent className="space-y-3"><p className="text-sm text-muted-foreground">未读到、未记载或记录矛盾会如实说明；没有核实不能写成“无”或“正常”。</p>
          <label className="block space-y-2"><span className="text-sm font-medium">信息没找到时的写法与其他要求<span className="ml-2 text-xs font-normal text-muted-foreground">选填</span></span><Textarea aria-label="信息没找到时的写法与其他要求" value={form.notes} disabled={locked} onChange={e=>edit({notes:e.target.value})} placeholder="可不填。如有额外的表达要求，在这里补充；不据此推断记录中没有的信息。"/></label><p className="text-xs text-muted-foreground">原话中的其他要求也保留在这里，可以修改。没有额外要求，留空即可继续。</p>
        </CardContent></Card></div>
      </div>:step===3?<Card data-testid="writing-shape-preview"><CardHeader><CardTitle>确认结果样子</CardTitle><p className="text-sm text-muted-foreground">示意，不是真结果：只看章节、顺序和每节内容要求{parts.some(p=>p.prioritySources.length)?'，以及先读的原文':''}。改内容请回②。</p></CardHeader><CardContent>
        <div className="mx-auto max-w-[840px] space-y-6 rounded-md border border-faint bg-card p-8"><h2 className="text-center">{form.name==='未命名能力'?'尚未填写标题':form.name}</h2>
          {parts.map((p,i)=><section key={p.key} className="space-y-2"><h3>{i+1}　{p.title||'尚未填写章节名'}</h3><p className="text-sm text-muted-foreground">内容要求：{p.requirement||'尚未填写，请回②补充'}</p>
            {p.prioritySources.length > 0 && <p className="text-sm text-muted-foreground">这章先读哪些原文：{p.prioritySources.map(id=>sourceLabels.get(id)||missingSourceLabel).join(' → ')}</p>}
            <p className="text-sm text-muted-foreground">这里将按这一节的要求整理正文。<span className="ml-1 rounded bg-secondary px-1 text-xs text-primary">出处</span></p></section>)}
          {missing&&<p className="bl-callout bl-warning">{missing}请回②补充。</p>}
          <p className="bl-callout">核不实的句子会在原处标注“尚未核实”，其余内容继续保留。</p></div>
      </CardContent></Card>:<div className="space-y-5">
        {(!state.generated||!trialFresh)&&<Card><CardContent className="space-y-3 pt-6"><p className="font-medium">{state.generated?'要求已有改动，请重新确认并生成试跑版本。':'按确认的章节和要求生成试跑版本，再选择一份病历查看实际正文和出处。'}</p>
          {!confirmed&&<p className="text-sm text-muted-foreground">先回③确认当前的章节和内容要求。</p>}
          <Button disabled={generateBlocked} onClick={()=>void generate()}>{state.busy?'正在生成…':'生成试跑版本'}</Button></CardContent></Card>}
        {state.prepared?.issues.length?<Card><CardContent className="space-y-2 pt-6">{state.prepared.issues.map((issue,index)=><p key={index}>{'message_template' in issue?issue.message_template:'请核对当前要求后重新生成。'}</p>)}</CardContent></Card>:null}
        {trial(localUnsaved, () => { open(2); onSelectReferences(); })}
      </div>}
      {step===2&&<details className="rounded-md border bg-card p-4"><summary className="cursor-pointer text-sm">随附样例、模板与文件</summary><div className="mt-3">{materials}</div></details>}
      {fixedSources}
      <div className="bl-footer"><div><p>{step===2?'核对三组内容后，再确认结果样子。':step===4&&trialFresh?'核对试跑正文与出处，通过后按现有检查发布。':confirmed?'已确认并保存，可以生成试跑版本。':'先核对章节和内容要求，再确认结果样子。'}</p><p aria-live="polite">{state.busy?'正在保存…':state.dirty||localUnsaved?'有更改未保存':'草稿已保存'}</p></div>
        <div className="flex items-center gap-3">{step!==2&&<Button variant="outline" disabled={locked} onClick={()=>setStep(2)}>← 回②修改内容</Button>}
          <Button variant="outline" disabled={locked||incompleteTitle||duplicateTitle} onClick={()=>void save()}>保存草稿</Button>
          {step===2?<Button disabled={locked||!!missing} onClick={()=>setStep(3)}>下一步：看结果样子</Button>:step===3&&!confirmed?confirmAction:step===3?<Button disabled={generateBlocked} onClick={()=>void generate()}>{state.busy?'正在生成…':'生成试跑版本'}</Button>:null}
        </div></div>
    </main></>;
}
