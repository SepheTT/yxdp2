"use client";
import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import {citationTargets,citationHref,citationLocationLabel} from '@/lib/patient-record-location';
import { patientRecordPageImage, refreshPatientRecordBeforeRun, type PatientRecordRefresh } from '@/lib/api';
import { RecordRefreshNotice } from '@/components/patient-records/RecordRefreshNotice';
import { getPatientRecordSource,getPatientRecordBinding,getPatientRecordMessages,sendPatientRecordOperation,newPatientRecordChat,
  nextPatientRecordOperation,unbindPatientRecord,type PatientRecordBinding,type PatientRecordMessage as PatientRecordMessageData,
  type PatientRecordOperation,type PatientRecordSource } from '@/lib/patient-record-chat';
import { PatientRecordMessage } from './PatientRecordMessage';
import { getPatientRecordRun,cancelPatientRecordRun,type PatientRecordProgress } from '@/lib/patient-record-chat';
import { PatientRecordPicker } from './PatientRecordPicker';
import { RECORD_CATEGORIES } from './PatientRecordResultCard';
import { Dialog,DialogContent,DialogHeader,DialogTitle } from '@/components/ui/dialog';
import { patientRecordEncounterLabel } from '@/lib/patient-records';
export function PatientRecordChat({sessionId}:{sessionId:string}) {
  const router=useRouter();const [binding,setBinding]=useState<PatientRecordBinding|null>(null);
  const [revision,setRevision]=useState(0);
  const [messages,setMessages]=useState<PatientRecordMessageData[]>([]);const [error,setError]=useState('');
  const [refreshResults,setRefreshResults]=useState<PatientRecordRefresh[]>([]);
  const [progress,setProgress]=useState<PatientRecordProgress|null>(null);
  const [focus,setFocus]=useState('');
  const [busy,setBusy]=useState(false);const [picker,setPicker]=useState(false);
  const [keyword,setKeyword]=useState('');const [category,setCategory]=useState('basic_info');
  const [page,setPage]=useState(1);const [question,setQuestion]=useState('');
  const [snapshotLinks,setSnapshotLinks]=useState<{url:string;label:string}[]>([]);
  const [original,setOriginal]=useState<{url:string;page:number;version:string}|null>(null);
  // Both transport and polling read the same durable run. Once terminal, late progress cannot reopen it.
  const terminalCompletion=useRef<((answer:{message_id:string;content:string;result:NonNullable<PatientRecordMessageData['result']>})=>void)|null>(null);const beforeSendIds=useRef(new Set<string>());
  const terminalRuns=useRef(new Set<string>());const pendingUser=useRef<PatientRecordMessageData|null>(null);const refreshSeq=useRef(0);
  const alive=useRef(true); const imageRequest=useRef(0);const operationLock=useRef(false);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;imageRequest.current++;};},[]);
  useEffect(()=>()=>{if(original)URL.revokeObjectURL(original.url);},[original]);
  async function refresh() {
    const seq=++refreshSeq.current;
    try {const b=await getPatientRecordBinding(sessionId);
      if(b.unbound){if(alive.current){setBinding(null);setRevision(b.revision);setMessages([]);setError('');}return;}
      const h=await getPatientRecordMessages(sessionId);
      if(alive.current&&seq===refreshSeq.current){setBinding(b);setRevision(b.revision);setMessages(previous=>{
          const items=h.items.map(m=>m.result?.status==='running'&&terminalRuns.current.has(m.result.qa_run_id) ? previous.find(old=>old.message_id===m.message_id&&old.result?.status!=='running')||m : m);
          return pendingUser.current && !items.some(m=>m.role==='user'&&!beforeSendIds.current.has(m.message_id)&&m.content===pendingUser.current!.content) ? [...items,pendingUser.current] : items;
        });
        if(h.items.some(m=>m.role==='user' && !beforeSendIds.current.has(m.message_id) && m.content===pendingUser.current?.content))pendingUser.current=null;setError('');
        const checked = h.items.at(-1)?.result?.source_refresh;
        if (checked) setRefreshResults([checked]);
        const running=h.items.find(m=>m.result?.kind==='patient_record_qa'&&m.result.status==='running');
        if(running?.result && !terminalRuns.current.has(running.result.qa_run_id))setProgress({qa_run_id:running.result.qa_run_id,message_id:running.message_id,step:0,label:'读取原运行进度',calls:0});
        else {for(const m of h.items)if(m.result?.kind==='patient_record_qa'&&m.result.status!=='running')terminalRuns.current.add(m.result.qa_run_id);setProgress(null);}}}
    catch(e){if(alive.current)setError(e instanceof Error?e.message:'读取失败');}
  }
  useEffect(()=>{void refresh(); const focus=()=>void refresh();window.addEventListener('focus',focus);
    return()=>window.removeEventListener('focus',focus);},[sessionId]); // keyed by session in ChatView
  useEffect(()=>{
    if(!progress)return;
    let active=true;
    const run=progress.qa_run_id;
    let timer:ReturnType<typeof setTimeout>;
    const poll=async()=>{
      try {
        const state=await getPatientRecordRun(sessionId,run);
        if(!active||terminalRuns.current.has(run))return;
        if(state.status!=='running'){
          terminalRuns.current.add(run);setProgress(null);
          if(state.result)terminalCompletion.current?.({message_id:state.message_id,content:'病历问答结果',result:state.result});
          await refresh();
        } else {
          setProgress({...state.progress,qa_run_id:run,message_id:state.message_id});
          timer=setTimeout(()=>void poll(),1500);
        }
      } catch(e){if(active){setError(e instanceof Error?e.message:'读取进度失败');timer=setTimeout(()=>void poll(),1500);}}
    };
    timer=setTimeout(()=>void poll(),1500);
    return()=>{active=false;clearTimeout(timer);};
  },[sessionId,progress?.qa_run_id]);
  async function send(label:string,operation?:PatientRecordOperation) {
    if(operationLock.current)return;operationLock.current=true;setBusy(true);setError('');
    const optimistic={message_id:crypto.randomUUID(),role:'user',content:label};
    refreshSeq.current++;beforeSendIds.current=new Set(messages.map(m=>m.message_id));
    pendingUser.current=optimistic;setMessages(items=>[...items,optimistic]);
    try {const current=await getPatientRecordBinding(sessionId);
      if(current.unbound){if(alive.current){setBinding(null);setRevision(current.revision);}throw new Error('绑定已取消，请重新选择病历');}
      if(alive.current)setBinding(current);
      const requestIdentity=JSON.stringify({label,operation,revision:current.revision,focus});
      const pendingKey=`patient-record-pending:${sessionId}`;
      let saved:{identity:string;id:string}|null=null;
      try{saved=JSON.parse(sessionStorage.getItem(pendingKey)||'null');}catch{/* ignore corrupt local UI state */}
      if (!operation && saved?.identity !== requestIdentity) {
        const checked = await refreshPatientRecordBeforeRun(current.version_id);
        if (alive.current) setRefreshResults([checked]);
        if (checked.status === 'updated') {pendingUser.current=null;setMessages(items=>items.filter(m=>m.message_id!==optimistic.message_id));setQuestion(label);return;}
      }
      const clientMessageId=saved?.identity===requestIdentity?saved.id:crypto.randomUUID();
      sessionStorage.setItem(pendingKey,JSON.stringify({identity:requestIdentity,id:clientMessageId}));
      const controller=new AbortController();
      // A terminal poll can settle the send even if the transport is still delivering older progress.
      const polledAnswer=new Promise<{message_id:string;content:string;result:NonNullable<PatientRecordMessageData['result']>}>(resolve=>{terminalCompletion.current=resolve;});
      const answer=await Promise.race([sendPatientRecordOperation(sessionId,label,operation,{revision:current.revision,focus:focus.split(/[，,\n]/).map(s=>s.trim()).filter(Boolean),clientMessageId,signal:controller.signal,onProgress:p=>{if(alive.current&&!terminalRuns.current.has(p.qa_run_id))setProgress(p);}}),polledAnswer]);
      controller.abort();terminalCompletion.current=null;
      if(answer?.result?.kind==='patient_record_qa')terminalRuns.current.add(answer.result.qa_run_id);
      if(alive.current){setProgress(null);if(answer)setMessages(items=>[...items.filter(m=>m.message_id!==answer.message_id),{...answer,role:'assistant'}]);}
      sessionStorage.removeItem(pendingKey);if(alive.current)void refresh();}
    catch(e){pendingUser.current=null;if(alive.current){await refresh();setError(`${label}失败：${e instanceof Error?e.message:'操作失败'}；刷新只读取原运行。`);}}
    finally{terminalCompletion.current=null;operationLock.current=false;if(alive.current)setBusy(false);}
  }
  async function openPage(source:PatientRecordSource) {
    const request=++imageRequest.current;
    try{source=await getPatientRecordSource(sessionId,source.source_ref);
      const targets=citationTargets(source);
      if(targets.length){if(alive.current&&request===imageRequest.current)setSnapshotLinks(targets.map(t=>({url:citationHref(binding!.encounter_id,t),label:citationLocationLabel({locator:source.locator ?? source.locators?.find(l=>l.unit_id===t.unit)})})));return;}
      if(!source.page_no)throw new Error('引用位置未核实');
      const url=await patientRecordPageImage(source.version_id,source.page_no);
      if(alive.current&&request===imageRequest.current)setOriginal({url,page:source.page_no,version:source.version_id});else URL.revokeObjectURL(url);}
    catch(e){if(alive.current&&request===imageRequest.current)setError(e instanceof Error?e.message:'原页无法读取');}
  }
  const base={binding_revision:binding?.revision||1};
  return <div className="flex h-full flex-col">
    <header className="sticky top-0 space-y-2 border-b bg-background p-4">
      {binding?<><p>{patientRecordEncounterLabel(binding)} · 当前固定第 {binding.upload_sequence} 版</p>
        <p>仅本次就诊、本版本</p>
        {binding.status==='voided'?<p role="alert">当前版本已作废；历史记录和原页仍可查阅，恢复后可以重新操作。</p>:null}
        {binding.latest_version_id!==binding.version_id?<p>当前固定第 {binding.upload_sequence} 版；已有第 {binding.latest_upload_sequence} 版（{binding.latest_status==='voided'?'已作废':binding.latest_readable?'可查阅':'处理中'}） <button type="button" className="underline" disabled={busy||!binding.latest_readable||binding.latest_status!=='active'} onClick={()=>{setBusy(true);void newPatientRecordChat(binding.encounter_id,binding.latest_version_id).then(id=>router.push(`/chat/${id}`)).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>用新版新建对话</button></p>:null}
        {!messages.length?<button type="button" disabled={busy} className="underline" onClick={()=>void unbindPatientRecord(sessionId,binding.revision).then(()=>refresh()).catch(e=>setError(e.message))}>取消绑定</button>:null}
      </>:<button type="button" onClick={()=>setPicker(true)}>选择病历</button>}
      <p className="text-sm text-muted-foreground">只问本次病历记载；答案逐条核对原文，不判断用药合理性。</p>
    </header>
    {snapshotLinks.length ? <div aria-label="引用原明细" className="p-4">{snapshotLinks.map((link,i)=><a key={`${link.url}:${i}`} href={link.url} className="mr-3 underline">看原文 · {link.label} · 来源 {i+1}</a>)}<button onClick={()=>setSnapshotLinks([])}>关闭</button></div> : null}
    {error?<p className="p-4" role="alert">{error}</p>:null}
    <RecordRefreshNotice results={refreshResults} />
    <div className="flex-1 space-y-4 overflow-auto p-4">
      {messages.map(message=><PatientRecordMessage key={message.message_id} message={message}
        onPage={s=>void openPage(s)}
        onRead={s=>void send('读原文',{...base,tool:'patient_record_read_original',qa_run_id:message.result!.qa_run_id,source_ref:s.source_ref})}
        onNext={result=>{const next=result.request&&nextPatientRecordOperation(result,result.request);if(next)void send('继续读取',next);}}/>)}
    </div>
    {binding?<fieldset disabled={busy||!!progress||binding.status==='voided'} className="space-y-3 border-t p-4">
      <div className="flex flex-wrap gap-3"><button type="button" onClick={()=>void send('查看概况',{...base,tool:'patient_record_overview'})}>查看概况</button>
        <select aria-label="记录类别" value={category} onChange={e=>setCategory(e.target.value)}>{Object.entries(RECORD_CATEGORIES).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>
        <button type="button" onClick={()=>void send('查看分类',{...base,tool:'patient_record_list_records',category})}>查看分类</button></div>
      <form className="flex flex-wrap gap-3" onSubmit={e=>{e.preventDefault();void send('搜索：'+keyword,{...base,tool:'patient_record_search',keywords:keyword.split(/[，,\n]/).map(s=>s.trim()).filter(Boolean),include_other_text:true});}}>
        <input aria-label="搜索词" className="rounded border p-2" value={keyword} onChange={e=>setKeyword(e.target.value)} placeholder="关键词，逗号分隔，最多24词" required/><button>搜索</button></form>
      {binding.source_kind!=="mda_medcase" ? <form className="flex gap-3" onSubmit={e=>{e.preventDefault();void send('读原文',{...base,tool:'patient_record_read_original',page_no:page});}}>
        <input type="number" aria-label="原文页码" min={1} value={page} onChange={e=>setPage(Number(e.target.value))} className="w-20 rounded border p-2"/><button>读原文</button></form> : null}
      <input aria-label="重点找什么" value={focus} onChange={e=>setFocus(e.target.value)} placeholder="重点找什么（可选，逗号分隔）" className="w-full rounded border p-2"/>
      <form className="flex gap-3" onSubmit={e=>{e.preventDefault();void send(question);setQuestion('');}}>
        <input aria-label="病历问题" value={question} onChange={e=>setQuestion(e.target.value)} placeholder="询问本版病历记载了什么" className="flex-1 rounded border p-2" required/><button>发送</button></form>
    </fieldset>:null}
    {progress?<section className="border-t p-4" role="status"><p>展开 → 查分类 → 查原文 → 整理 → 补查 → 核对</p><p>{progress.label} · 已调用 {progress.calls} 次 · 已读 {progress.read_count||0} 段</p>
      <button type="button" className="underline" onClick={()=>void cancelPatientRecordRun(sessionId,progress.qa_run_id).catch(e=>setError(e.message))}>取消本次问答</button></section>:busy?<p role="status">正在读取病历…</p>:null}
    {picker?<PatientRecordPicker open onClose={()=>setPicker(false)} sessionId={sessionId} revision={revision} onBound={()=>void refresh()}/>:null}
    <Dialog open={!!original} onOpenChange={v=>{if(!v){imageRequest.current++;setOriginal(null);}}}><DialogContent aria-describedby={undefined} className="max-h-[90vh] max-w-4xl overflow-auto">
      <DialogHeader><DialogTitle>固定版本原件 · 第 {original?.page} 页</DialogTitle></DialogHeader>
      <p>按物理页定位；未提供可靠坐标框，请对照整页核实。</p>
      {original?<img src={original.url} alt={`原件第 ${original.page} 页`} className="w-full"/>:null}
    </DialogContent></Dialog>
  </div>;
}
