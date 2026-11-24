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
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { formatVersionDisplay } from '@/lib/version-label';
import { Input } from '@/components/ui/input';
import { patientRecordEncounterLabel } from '@/lib/patient-records';

const MAX_RECORD_TERMS = 24;
const splitRecordTerms = (text: string) => text.split(/[，,\n]/).map(term => term.trim()).filter(Boolean);
const RECORD_CHAT_PROGRESS_LABELS: Record<string, string> = {
  '已接受': '准备读取病历',
  '读取原运行进度': '正在查看处理进度',
  '展开查找项': '理解你的问题',
  '查分类信息': '查找相关记录',
  '查原文': '阅读病历原文',
  '整理': '整理回答',
  '追线索': '补找相关记录',
  '核对': '核对回答和原文',
  '读取本版病历': '阅读病历原文',
  '校验来源与准备发布': '核对引用是否出自这份病历',
};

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
  const [retryPrefilled,setRetryPrefilled]=useState(false);
  const savedMessages=useRef<PatientRecordMessageData[]>([]);
  const questionForm=useRef<HTMLFormElement>(null);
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
      if(b.unbound){if(alive.current){savedMessages.current=[];setBinding(null);setRevision(b.revision);setMessages([]);setError('');}return;}
      const h=await getPatientRecordMessages(sessionId);
      if(alive.current&&seq===refreshSeq.current){savedMessages.current=h.items;setBinding(b);setRevision(b.revision);setMessages(previous=>{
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
      const answer=await Promise.race([sendPatientRecordOperation(sessionId,label,operation,{revision:current.revision,focus:splitRecordTerms(focus),clientMessageId,signal:controller.signal,onProgress:p=>{if(alive.current&&!terminalRuns.current.has(p.qa_run_id))setProgress(p);}}),polledAnswer]);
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
  function submitSearch() {
    const keywords = splitRecordTerms(keyword);
    if (keywords.length > MAX_RECORD_TERMS) {
      setError(`一次最多搜索 ${MAX_RECORD_TERMS} 个词，请减少后再搜索。`);
      return;
    }
    if (!keywords.length) {
      setError('请输入要搜索的词。');
      return;
    }
    void send('搜索：' + keyword, {...base, tool:'patient_record_search', keywords, include_other_text:true});
  }
  function submitQuestion() {
    if (splitRecordTerms(focus).length > MAX_RECORD_TERMS) {
      setError(`一次最多填写 ${MAX_RECORD_TERMS} 个关注点，请减少后再发送。`);
      return;
    }
    void send(question);
    setQuestion('');
    setRetryPrefilled(false);
  }
  function prefillRetry(message: PatientRecordMessageData) {
    if (busy || progress || !binding || binding.status === 'voided') return;
    questionForm.current?.querySelector("input")?.focus();
    if (question.trim() || focus.trim()) {
      setError('请先处理当前的问题或重点，再重试。');
      return;
    }
    const index=savedMessages.current.findIndex(item=>item.message_id===message.message_id);
    const original=savedMessages.current[index - 1];
    if (message.result?.binding_revision !== binding.revision || message.result.version_id !== binding.version_id
      || original?.role !== 'user' || !original.content.trim()) {
      setError('请确认当前病历版本，在提问框重新输入问题。');
      return;
    }
    setError('');
    setQuestion(original.content);
    setRetryPrefilled(true);
  }

  const currentVersionLabel = formatVersionDisplay({versionNumber:binding?.upload_sequence}) ?? '版本';
  const latestVersionLabel = formatVersionDisplay({versionNumber:binding?.latest_upload_sequence}) ?? '新版本';
  return <div className="flex h-full min-h-0 min-w-0 flex-col bg-background text-foreground">
    <header className="sticky top-0 z-10 shrink-0 border-b border-faint bg-surface px-6 py-2.5">
      <div className="mx-auto max-w-[760px] space-y-2">
        {binding?<>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1.5">
              <Badge asChild variant="outline" className="max-w-full justify-start whitespace-normal rounded-sm text-xs font-medium leading-5"><p>{patientRecordEncounterLabel(binding)} · 当前固定{currentVersionLabel}</p></Badge>
              <p className="text-xs text-muted-foreground">仅本次就诊、本版本</p>
            </div>
            {!messages.length?<Button type="button" variant="ghost" size="sm" disabled={busy} className="h-8 px-2.5 text-xs" onClick={()=>void unbindPatientRecord(sessionId,binding.revision).then(()=>refresh()).catch(e=>setError(e.message))}>取消绑定</Button>:null}
          </div>
          {binding.status==='voided'?<p role="alert" className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">当前版本已作废；历史记录和原页仍可查阅，恢复后可以重新操作。</p>:null}
          {binding.latest_version_id!==binding.version_id?<p className="text-xs leading-5 text-muted-foreground">已有{latestVersionLabel}（{binding.latest_status==='voided'?'已作废':binding.latest_readable?'可查阅':'处理中'}） <Button type="button" variant="link" size="sm" className="h-auto px-1 py-0 text-xs" disabled={busy||!binding.latest_readable||binding.latest_status!=='active'} onClick={()=>{setBusy(true);void newPatientRecordChat(binding.encounter_id,binding.latest_version_id).then(id=>router.push(`/chat/${id}`)).catch(e=>setError(e.message)).finally(()=>setBusy(false));}}>用新版新建对话</Button></p>:null}
        </>:<Button type="button" variant="outline" size="sm" className="h-8 text-xs" onClick={()=>setPicker(true)}>选择病历</Button>}
        <p className="text-xs leading-5 text-muted-foreground">只问本次病历记载；答案逐条核对原文，不判断用药合理性。</p>
      </div>
    </header>
    {snapshotLinks.length ? <div className="shrink-0 px-6 pt-3"><div aria-label="引用原明细" className="mx-auto flex max-w-[760px] flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-faint bg-surface-raised px-3 py-2">{snapshotLinks.map((link,i)=><a key={`${link.url}:${i}`} href={link.url} className="rounded-sm text-xs leading-5 text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">看原文 · {link.label} · 来源 {i+1}</a>)}<Button variant="ghost" size="sm" className="ml-auto h-7 px-2 text-xs" onClick={()=>setSnapshotLinks([])}>关闭</Button></div></div> : null}
    {error?<div className="shrink-0 px-6 pt-3"><p className="mx-auto max-w-[760px] rounded-md border border-danger-border bg-danger-bg px-4 py-3 text-sm text-danger-fg" role="alert">{error}</p></div>:null}
    <div className="shrink-0 px-6"><div className="mx-auto max-w-[760px] space-y-2 [&>p]:mt-3 [&>p]:rounded-md [&>p]:border [&>p]:border-warning-border [&>p]:bg-warning-bg [&>p]:px-3 [&>p]:py-2 [&>p]:text-xs [&>p]:leading-5"><RecordRefreshNotice results={refreshResults} /></div></div>
    <div className="min-h-0 flex-1 overflow-auto px-6 py-6">
      <div className="mx-auto max-w-[760px] space-y-6">
        {messages.map(message=><div key={message.message_id} className={message.role==='user'?'ml-auto w-fit max-w-full rounded-[20px] bg-surface-subtle px-4 py-3 text-sm leading-7 text-foreground':'min-w-0 text-sm leading-7 text-foreground'}>
          <PatientRecordMessage message={message}
            onPage={s=>void openPage(s)}
            onRetry={binding && binding.status!=='voided' && !busy && !progress ? ()=>prefillRetry(message) : undefined}
            onRead={s=>void send('读原文',{...base,tool:'patient_record_read_original',qa_run_id:message.result!.qa_run_id,source_ref:s.source_ref})}
            onNext={result=>{const next=result.request&&nextPatientRecordOperation(result,result.request);if(next)void send('继续读取',next);}}/>
        </div>)}
      </div>
    </div>
    {binding?<div className="shrink-0 px-6 pb-5 pt-2"><fieldset disabled={busy||!!progress||binding.status==='voided'} className="mx-auto w-full min-w-0 max-w-[760px] space-y-2 rounded-lg border border-border bg-surface px-3 py-2 shadow-sm focus-within:border-ring">
      <form ref={questionForm} className="flex items-end gap-3" onSubmit={e=>{e.preventDefault();submitQuestion();}}>
        <Input aria-label="病历问题" value={question} onChange={e=>{setQuestion(e.target.value);setRetryPrefilled(false);}} placeholder="问问这份病历记载了什么" className="h-16 min-w-0 flex-1 border-0 bg-transparent px-1 py-2 text-sm shadow-none focus-visible:ring-0" required/><Button size="icon" className="mb-1 size-9 shrink-0 rounded-[calc(var(--radius-md)-2px)] text-xs">发送</Button></form>
      {retryPrefilled && <p role="status" className="px-1 text-xs text-muted-foreground">已带入原问题，请确认后发送。</p>}
      <details className="border-t border-faint pt-1">
        <summary className="w-fit cursor-pointer px-1 py-1 text-xs text-muted-foreground">高级</summary>
        <div className="space-y-2 px-1 pb-1 pt-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex shrink-0 items-center gap-1.5"><Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs" onClick={()=>void send('查看就诊概况',{...base,tool:'patient_record_overview'})}>查看就诊概况</Button>
          <label className="flex items-center gap-1 text-xs">记录类型<select aria-label="记录类型" value={category} onChange={e=>setCategory(e.target.value)} className="h-8 w-28 rounded-sm border border-input bg-surface-raised px-2 text-xs text-foreground shadow-sm focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50">{Object.entries(RECORD_CATEGORIES).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
          <Button type="button" variant="ghost" size="sm" className="h-8 px-2 text-xs" onClick={()=>void send(`查看${RECORD_CATEGORIES[category]}`,{...base,tool:'patient_record_list_records',category})}>查看记录</Button></div>
        <form className="flex min-w-[240px] flex-1 items-center gap-1.5" onSubmit={e=>{e.preventDefault();submitSearch();}}>
          <Input aria-label="在病历里找词" className="h-8 min-w-0 flex-1 px-2 text-xs" value={keyword} onChange={e=>setKeyword(e.target.value)} placeholder="输要找的词，多个词用逗号隔开" required/><Button variant="outline" size="sm" className="h-8 px-2 text-xs">搜索</Button></form>
        {binding.source_kind!=="mda_medcase" ? <form className="flex shrink-0 items-center gap-1.5" onSubmit={e=>{e.preventDefault();void send('读原文',{...base,tool:'patient_record_read_original',page_no:page});}}>
          <label className="flex items-center gap-1 text-xs">原文页码<Input type="number" aria-label="原文页码" min={1} value={page} onChange={e=>setPage(Number(e.target.value))} className="h-8 w-16 px-2 text-xs"/></label><Button variant="outline" size="sm" className="h-8 px-2 text-xs">读原文</Button></form> : null}
      </div>
      <label className="block text-xs">重点查看（选填）<Input aria-label="重点查看（选填）" value={focus} onChange={e=>setFocus(e.target.value)} placeholder="例如：入院当天" className="mt-1 h-8 px-2 text-xs"/></label>
        </div>
      </details>
    </fieldset></div>:null}
    {progress?<div className="shrink-0 px-6 pb-5"><section className="mx-auto flex max-w-[760px] items-start justify-between gap-3 rounded-md border border-border bg-surface-raised px-4 py-3 shadow-sm" role="status">
      <p className="min-w-0 text-sm leading-6 text-foreground"><span aria-hidden="true" className="mr-2 inline-block size-3.5 rounded-full border-2 border-primary/25 border-t-primary align-middle motion-safe:animate-spin"/>{RECORD_CHAT_PROGRESS_LABELS[progress.label] || "正在查阅病历"}{progress.read_count ? ` · 已读 ${progress.read_count} 处原文` : ""}</p>
      <Button type="button" variant="outline" size="sm" className="h-8 text-xs" onClick={()=>void cancelPatientRecordRun(sessionId,progress.qa_run_id).catch(e=>setError(e.message))}>取消本次问答</Button></section></div>:busy?<div className="shrink-0 px-6 pb-5"><p role="status" className="mx-auto flex max-w-[760px] items-center gap-2 text-sm text-muted-foreground"><span aria-hidden="true" className="inline-block size-3.5 rounded-full border-2 border-primary/25 border-t-primary motion-safe:animate-spin"/>正在读取病历…</p></div>:null}
    {picker?<PatientRecordPicker open onClose={()=>setPicker(false)} sessionId={sessionId} revision={revision} onBound={()=>void refresh()}/>:null}
    <Dialog open={!!original} onOpenChange={v=>{if(!v){imageRequest.current++;setOriginal(null);}}}><DialogContent aria-describedby={undefined} className="max-h-[90vh] max-w-4xl overflow-auto">
      <DialogHeader><DialogTitle>固定版本原件 · 第 {original?.page} 页</DialogTitle></DialogHeader>
      <p className="text-sm leading-6 text-muted-foreground">按物理页定位；未提供可靠坐标框，请对照整页核实。</p>
      {original?<img src={original.url} alt={`原件第 ${original.page} 页`} className="w-full"/>:null}
    </DialogContent></Dialog>
  </div>;
}
