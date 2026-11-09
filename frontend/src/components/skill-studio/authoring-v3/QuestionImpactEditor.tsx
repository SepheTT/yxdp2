"use client";
import {useRef} from 'react';
import type {QuestionAnswer,QuestionSource,SharedQuestionDecisionInput} from '@/lib/api';
import {Button} from '@/components/ui/button';
import {answerSignature} from './questionnaire-model';

export const gapNames={missing:'没有记载',unread:'未读完',unreadable:'看不清',conflict:'记载冲突',invalid:'记录无效',ambiguous:'含义不明'} as const;
export type ImpactCases=SharedQuestionDecisionInput['impact_cases'];
export function QuestionImpactEditor({answer,cases,onChange}:{answer:QuestionAnswer;cases:ImpactCases;onChange:(answer:QuestionAnswer,cases:ImpactCases)=>void}) {
  const pool=useRef<QuestionSource[]>([]);
  answer.sources.filter(s=>s.kind==='source_text').forEach(s=>{if(!pool.current.some(x=>answerSignature(x)===answerSignature(s)))pool.current.push(s);});
  function changeFragment(index:number,text:string,source?:QuestionSource) {
    const entries=cases.map((entry,i)=>i===index?{...entry,fragment:text}:entry);
    let cursor=0;
    const groups=cases.map(entry=>{
      const sources:QuestionSource[]=[];let size=0;
      while(cursor<answer.sources.length&&size<entry.fragment.length){const s=answer.sources[cursor++];sources.push(s);size+=s.fragment.length;}
      return sources;
    });
    const sources=answer.requested_disposition==='source'?entries.flatMap((_,i)=>i===index?(source?[source]:[]):groups[i]):
      entries.map(entry=>({kind:'author_text' as const,fragment:entry.fragment,original_text:entry.fragment}));
    onChange({...answer,text:entries.map(entry=>entry.fragment).join(''),sources},entries);
  }
  return <fieldset className="space-y-2 rounded border p-2"><legend>六类缺口分别影响哪里（影响说明不是第七类缺口）</legend>
    <Button variant="outline" type="button" onClick={()=>onChange(answer,[{gap_types:Object.keys(gapNames) as (keyof typeof gapNames)[],fragment:answer.text}])}>明确声明这六类缺口共用上方影响说明</Button>
    <Button variant="outline" type="button" onClick={()=>onChange({...answer,text:'',sources:[]},Object.keys(gapNames).map(t=>({gap_types:[t as keyof typeof gapNames],fragment:''})))}>分别填写六类缺口的不同影响</Button>
    {cases.map((entry,index)=><label className="block" key={index}>{entry.gap_types.map(t=>gapNames[t]).join('／')}
      {answer.requested_disposition==='source'?<><select className="w-full rounded border p-2" value="" onChange={e=>{if(e.target.value!==''){const source=pool.current[Number(e.target.value)];changeFragment(index,source.fragment,source);}}}>
        <option value="">为此影响格选择已选取的实际条款</option>{pool.current.map((s,i)=><option key={i} value={i}>{s.original_text}；适用说明：{s.applicability}</option>)}</select><pre className="whitespace-pre-wrap">{entry.fragment}</pre></>:
        <textarea aria-label={`${entry.gap_types.map(t=>gapNames[t]).join('／')} 的影响`} className="w-full rounded border p-2" value={entry.fragment} onChange={e=>changeFragment(index,e.target.value)}/>}
    </label>)}
  </fieldset>;
}
