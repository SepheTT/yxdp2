"use client";
import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {acceptDecisionExample, archiveAuthoringExample, recomputeDecisionExamples, type DecisionExamples as Comparison, type TrialRun, type DecisionRules} from '@/lib/api';
import {decisionError} from './DecisionRules';

export function DecisionExamples({formDraftId,revision,versionId,rules,rulesHash,refresh,disabled,onGoRule,onRerun}: {
  formDraftId:string;revision:number;versionId:string;rules:DecisionRules;rulesHash:string;refresh:number;disabled:boolean;
  onGoRule:(id:string)=>void;onRerun:(runs:TrialRun[])=>Promise<void>;
}) {
  const [data,setData]=useState<Comparison|null>(null),[error,setError]=useState(''),[working,setWorking]=useState(false),[reload,setReload]=useState(0);
  const identity=`${formDraftId}:${revision}:${versionId}:${rulesHash}:${refresh}`;const live=useRef(identity);live.current=identity;
  useEffect(()=>{
    let alive=true;setData(null);setError('');
    void recomputeDecisionExamples(formDraftId,{expected_revision:revision,version_id:versionId}).then(value=>{
      if(alive && live.current===identity && value.rules_hash===rulesHash)setData(value);
    }).catch(err=>{if(alive)setError(decisionError(err));});
    return ()=>{alive=false;};
  },[identity,reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const changed=data?.examples.filter(e=>e.comparison.status==='recomputed' && e.comparison.changed) || [];
  const same=data?.examples.filter(e=>e.comparison.status==='recomputed' && !e.comparison.changed) || [];
  const needs=data?.examples.filter(e=>e.comparison.status==='needs_trial') || [];
  async function drop(id:string) {
    const at=identity;setWorking(true);setError('');
    try{await archiveAuthoringExample(formDraftId,id);if(live.current===at)setReload(v=>v+1);}
    catch(err){if(live.current===at)setError(decisionError(err));}finally{setWorking(false);}
  }
  const dropButton=(id:string)=><Button variant="link" disabled={disabled || working} onClick={()=>void drop(id)}>不要了</Button>;
  function scores(values?:Record<string,unknown>) {return Object.entries(values || {}).filter(([,v])=>typeof v==='number').map(([id,v])=>`${rules.calculations.find(n=>n.id===id)?.label || '分数'} ${v} 分`).join('；');}
  return <section aria-label="对照例子" className="space-y-3 rounded border p-4"><h3 className="font-medium">对照例子</h3>
    {error && <p role="alert">{error}<Button variant="link" onClick={()=>setReload(v=>v+1)}>重试读取对照例子</Button></p>}
    {!data && !error && <p role="status">正在核对对照例子…</p>}
    {data && <>
      {!!data.examples.length && <p>按修改后的规则重新计算了 {data.examples.length-needs.length} 个对照例子。使用的是上次已核对过的材料内容，这次没有重新读材料。</p>}
      {!data.examples.length && <p>还没有对照例子。核对试跑结果后，可以保存作者认定的结论。</p>}
      {changed.map(e=><article key={e.example_id} className="space-y-2 rounded border p-3"><h4>{e.label} · {e.comparison.conclusion_changed?'结果变了':'等级没变，分数变了'}</h4>
        <p>原先认定：{e.comparison.previous_conclusion} {scores(e.comparison.previous_calculations)} → 现在：{e.comparison.result?.conclusion.label} {scores(e.comparison.result?.calculations)}</p><p>原因：{e.comparison.reason}</p>
        <Button variant="outline" disabled={working} onClick={()=>onGoRule(e.comparison.rule_id || 'conclusion')}>规则改错了，回去修改</Button>
        <Button disabled={disabled || working} onClick={async()=>{const at=identity;setWorking(true);setError('');try{
          await acceptDecisionExample(formDraftId,e.example_id,{expected_revision:revision,version_id:versionId,expected_rules_hash:data.rules_hash});if(live.current===at)setReload(v=>v+1);
        }catch(err){if(live.current===at)setError(decisionError(err));}finally{setWorking(false);}}}>确认改用这个结果</Button>{dropButton(e.example_id)}
      </article>)}
      {!!needs.length && <section className="rounded border p-3"><p>{needs.length} 个例子需要重新试跑</p>{[...new Set(needs.map(e=>e.comparison.message))].map((m,i)=><p key={i}>{m}</p>)}
        {needs.map(e=><p key={e.example_id}>{e.label}{dropButton(e.example_id)}</p>)}
        <Button disabled={disabled || working} onClick={async()=>{setWorking(true);setError('');try{if(needs.some(e=>!e.trial_input))throw new Error('原试跑输入暂不可恢复，请在上方重新选择这些材料试跑，再保存为对照例子。');await onRerun(needs.map(e=>({run_id:e.source_run_id || e.example_id,label:e.label,input:e.trial_input!,verdict:null})));}catch(err){setError(err instanceof Error?err.message:decisionError(err));}finally{setWorking(false);}}}>重新试跑这 {needs.length} 份</Button></section>}
      {!!same.length && <details><summary>结果没变 {same.length} 个</summary>{same.map(e=><p key={e.example_id}>{e.label} · {e.expected.conclusion} {scores(e.expected.calculations)}{dropButton(e.example_id)}</p>)}</details>}
    </>}
  </section>;
}
