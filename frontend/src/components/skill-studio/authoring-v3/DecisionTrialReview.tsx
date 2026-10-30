"use client";

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Dialog, DialogContent, DialogTitle} from '@/components/ui/dialog';
import {Input} from '@/components/ui/input';
import {Textarea} from '@/components/ui/textarea';
import {DecisionResultView} from '@/components/decision-rules/DecisionResultView';
import type {DecisionResult} from '@/components/decision-rules/types';
import {compareDecisionTrial, type TrialComparison, reviewDecisionTrial, saveDecisionExample, type AuthoringAssist, type DecisionItemFeedback, type SavedVersionPreviewDetail, type TrialRun} from '@/lib/api';
import {decisionError} from './DecisionRules';

const choices: {key:DecisionItemFeedback['kind'];label:string}[]=[{key:'source',label:'原文取错了'}, {key:'standard',label:'判断标准不对'}, {key:'missed',label:'漏了内容'}, {key:'other',label:'其他'}];
export function decisionOf(detail?:SavedVersionPreviewDetail):DecisionResult | null {
  const value=(detail?.output_object as {decision?:DecisionResult} | undefined)?.decision;
  return value?.schema_version==='decision_result/v1' ? value : null;
}
export function DecisionTrialReview({formDraftId,revision,versionId,run,detail,disabled,onAssist,onGoRule,onExampleSaved}: {
  formDraftId:string;revision:number;versionId:string;run:TrialRun;detail:SavedVersionPreviewDetail;disabled:boolean;
  onAssist:(assist:AuthoringAssist)=>void;onGoRule:(id:string)=>void;onExampleSaved:()=>void;
}) {
  const d=decisionOf(detail)!;
  const labels=Object.fromEntries(d.rules.inputs.flatMap(n=>[n,...(n.items || [])]).map(n=>[n.id,n.label]));
  function comparisonText(value:unknown):string {
    if(value===null || value===undefined)return '未提供';
    if(typeof value==='boolean')return value?'是':'否';
    if(Array.isArray(value))return value.map(comparisonText).join('；');
    if(typeof value==='object'){
      const item=value as Record<string,unknown>;
      if(typeof item.status==='string'){
        const states:Record<string,string>={value:'已确认',absent:'确认没有',incomplete:'资料不足',unreadable:'看不清',conflict:'原文互相矛盾'};
        return `${states[item.status] || '未提供'}${item.value!==null && item.value!==undefined?'：'+comparisonText(item.value):''}`;
      }
      return Object.entries(item).map(([key,v])=>`${labels[key] || '子项'}：${comparisonText(v)}`).join('；');
    }
    return String(value);
  }
  const [comparison,setComparison]=useState<TrialComparison|null>(null);
  useEffect(()=>{let alive=true;setComparison(null);void compareDecisionTrial(formDraftId,run.run_id,{expected_revision:revision,version_id:versionId}).then(v=>{if(alive)setComparison(v);}).catch(()=>{if(alive)setComparison({status:'unknown',message:'无法确认同条件，请稍后重试'});});return()=>{alive=false;};},[formDraftId,revision,versionId,run.run_id,detail.status]);
  const [problem,setProblem]=useState<string|null>(null),[kind,setKind]=useState<DecisionItemFeedback['kind']|''>(''),[text,setText]=useState('');
  const [saving,setSaving]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[example,setExample]=useState(false);
  const [conclusion,setConclusion]=useState(d.conclusion.label),[scores,setScores]=useState<Record<string,string>>({});
  const identity=`${formDraftId}:${revision}:${versionId}:${run.run_id}`;const live=useRef(identity);live.current=identity;
  const context={expected_revision:revision,version_id:versionId};
  const locked=disabled || saving || detail.status!=='success';
  async function action(fn:()=>Promise<void>) {if(locked)return;const at=identity;setSaving(true);setError('');try{await fn();}catch(err){if(at===live.current)setError(decisionError(err));}finally{if(at===live.current)setSaving(false);}}
  return <section id={`trial-${run.run_id}`} aria-label={`试跑核对 ${run.label}`} className="space-y-3">
    {comparison && <section aria-label="同条件试跑比较" className="rounded border p-3 text-sm">
      {comparison.status!=='compared'?<p>{comparison.message}</p>:<><p>同条件独立试跑比较：{!comparison.facts?.length && !comparison.scores?.length && !comparison.conclusion_changed?'事实、计分与结论一致':'存在差异'}。两次一致不替代作者核对。</p>
        {comparison.facts?.map(f=><p key={f.id}>{f.label}：{comparisonText(f.before)} → {comparisonText(f.after)}</p>)}
        {comparison.scores?.map(f=><p key={f.id}>{f.label}：{comparisonText(f.before)} → {comparisonText(f.after)}{typeof f.before==='number' && typeof f.after==='number'?`（变化 ${f.after-f.before}）`:''}</p>)}
        {comparison.conclusion_changed && <p>结论：{comparison.before_conclusion} → {comparison.after_conclusion}</p>}</>}
    </section>}
    <DecisionResultView decision={d} view={detail.result_view?.source==='author'?detail.result_view:undefined} objectLabel={run.label} reviewDisabled={locked}
      onProblem={id=>{setProblem(id);setKind('');setText('');setNotice('');}}/>
    {error && !problem && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
    <Dialog open={!!problem} onOpenChange={open=>{if(!open && !saving)setProblem(null);}}><DialogContent aria-describedby={undefined} showCloseButton={!saving}><DialogTitle>这一项哪里不对？</DialogTitle>{error && <p role="alert">{error}</p>}
      <fieldset disabled={locked} className="space-y-2">{choices.map(c=><label key={c.key} className="block"><input type="radio" name={`problem-${run.run_id}`} checked={kind===c.key} onChange={()=>setKind(c.key)}/> {c.label}</label>)}
        <label className="block">正确的应该是（可选）<Textarea aria-label="正确的应该是（可选）" maxLength={2000} value={text} onChange={e=>setText(e.target.value)}/></label></fieldset>
      <Button variant="ghost" disabled={saving} onClick={()=>setProblem(null)}>取消</Button><Button disabled={locked || !kind} onClick={()=>void action(async()=>{
        const result=await reviewDecisionTrial(formDraftId,run.run_id,{...context,action:'feedback',rule_id:problem!,kind:kind as DecisionItemFeedback['kind'],text});
        if(live.current!==identity)return;onAssist(result.assist);setProblem(null);setNotice('已记入本次试跑反馈');if(kind==='standard')onGoRule(problem!);
      })}>提交</Button></DialogContent></Dialog>
    {!!run.annotations?.length && <details><summary>本次试跑反馈 {run.annotations.length} 条</summary>{run.annotations.map((a,i)=><p key={i}>{d.rules.checks.concat(d.rules.calculations,d.rules.inputs).find(n=>n.id===a.rule_id)?.label}：{choices.find(c=>c.key===a.kind)?.label}{a.text?`；正确的应该是：${a.text}`:''}</p>)}</details>}
    {example && <section aria-label="保存对照例子" className="space-y-3 rounded border p-4"><h3>你认定的结论</h3>
      <label>正确等级 / 建议<select aria-label="你认定的结论" value={conclusion} disabled={locked} onChange={e=>setConclusion(e.target.value)}>
        {[...d.rules.conclusion.options.map(o=>o.label),'待人工判断'].map(label=><option key={label}>{label}</option>)}</select></label>
      <p>关键分数（可选，不填写时沿用本次分数）</p>{d.rules.calculations.filter(n=>n.unit==='分' || n.op==='sum' || n.op==='select').map(n=><label className="block" key={n.id}>{n.label}<Input type="number" step="any" aria-label={`${n.label}的认定分数`} value={scores[n.id]??''} placeholder={String(d.calculations[n.id]??'')} disabled={locked} onChange={e=>setScores(v=>({...v,[n.id]:e.target.value}))}/></label>)}
      <Button variant="ghost" disabled={saving} onClick={()=>setExample(false)}>取消保存</Button><Button disabled={locked} onClick={()=>void action(async()=>{
        const calculations=Object.fromEntries(Object.entries(d.calculations).filter(([,v])=>typeof v==='number' || v===null)) as Record<string,number|null>;
        Object.entries(scores).forEach(([id,v])=>{if(v.trim())calculations[id]=Number(v);});
        await saveDecisionExample(formDraftId,run.run_id,{...context,label:run.label,conclusion,calculations});
        if(live.current!==identity)return;setExample(false);setNotice('已保存为对照例子');onExampleSaved();
      })}>保存对照例子</Button></section>}
    <div className="flex justify-end gap-2"><Button variant="outline" disabled={locked} onClick={()=>setExample(true)}>保存为对照例子</Button>
      <Button disabled={locked || !!run.reviewed_at} onClick={()=>void action(async()=>{const result=await reviewDecisionTrial(formDraftId,run.run_id,{...context,action:'complete'});if(live.current===identity){onAssist(result.assist);setNotice('本次实际材料试跑已核对完成');}})}>{run.reviewed_at?'已核对完成':'核对完成'}</Button></div>
  </section>;
}
