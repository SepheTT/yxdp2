"use client";

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle} from '@/components/ui/alert-dialog';
import {Textarea} from '@/components/ui/textarea';
import EnhancedFilePicker from '@/components/skill-editor/EnhancedFilePicker';
import {draftDecisionRules, getAuthoringForm, getLibraryFile, identifyDecisionRules,
  type AbilityAuthoringFormInput, type AuthoringAssist, type AuthoringFormDraft} from '@/lib/api';
import {formError} from './use-authoring-form';

function outlineFailureReason(message='', detail='') {
  if(/用时过长|超时|timeout/i.test(message))return '整理评分章节用时过长，请重试。';
  if(/模型.*不能使用/.test(message))return message;
  if(/重叠|同时符合|同时命中|overlap/.test(detail))return '助手把最后怎样给建议的分数范围写重了，请重试。';
  if(/空档|没有写怎么处理|没有命中|未覆盖|gap/.test(detail))return '助手漏写了部分分数对应的建议，请重试。';
  if(/引文|原文|部分名称|行号/.test(detail))return '助手没有把评分章节或引用的内容与标准原文对应好，请重试。';
  return '助手这次没有把评分章节、满分或建议分档整理完整，请重试。';
}

export function DecisionSource({draft, form, assist, dirty, disabled, names, onAssist, onSaved, onNext}: {
  draft: AuthoringFormDraft | null; form: AbilityAuthoringFormInput; assist: AuthoringAssist; dirty: boolean; disabled: boolean;
  names: Record<string,string>; onAssist: (value: AuthoringAssist)=>void; onSaved: (value: AuthoringFormDraft)=>Promise<void>; onNext: ()=>void;
}) {
  const prior = assist.decision_draft;
  const [source,setSource]=useState<'attachment'|'library'|'text'|'later'|''>(prior?.source || '');
  const [fileIds,setFileIds]=useState<string[]>(prior?.file_ids || []), [text,setText]=useState(prior?.text || '');
  const [selectedNames,setSelectedNames]=useState<Record<string,string>>({});
  const [picker,setPicker]=useState(false), [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [checking,setChecking]=useState(false), [reselect,setReselect]=useState(false);
  type SourceChoice = {source:'attachment'|'library'|'text';file_ids:string[];text:string};
  const [replacement,setReplacement]=useState<SourceChoice|null>(null);
  const attempted=useRef('');
  const identity=`${draft?.form_draft_id}:${draft?.revision}`;
  const liveIdentity=useRef(identity); liveIdentity.current=identity;
  const identify=assist.decision_identification;
  const running=prior?.status==='running' && prior.revision===draft?.revision &&
    (!prior.updated_at && !prior.started_at || Date.now()-Date.parse(prior.updated_at || prior.started_at!)<600000);
  const fileKey=fileIds.join(',');
  useEffect(()=>{
    let stopped=false;
    const missing=fileIds.filter(id=>!selectedNames[id] && !names[id] && !identify?.sources?.some(s=>s.file_id===id && s.name));
    if(missing.length)void Promise.allSettled(missing.map(id=>getLibraryFile(id))).then(results=>{
      if(stopped)return;
      const resolved:Record<string,string>={};
      results.forEach((r,i)=>{if(r.status==='fulfilled')resolved[missing[i]]=r.value.original_name;});
      setSelectedNames(previous=>({...previous,...resolved}));
    });
    return ()=>{stopped=true;};
  },[fileKey,identity]); // eslint-disable-line react-hooks/exhaustive-deps
  function fileName(id:string) {return selectedNames[id] || names[id] || identify?.sources?.find(s=>s.file_id===id)?.name || '标准文件名暂未读到';}
  async function check(notNeeded=false) {
    if(!draft || dirty || disabled || checking)return;
    const at=identity;setChecking(true);setError('');
    try { const result=await identifyDecisionRules(draft.form_draft_id,draft.revision,notNeeded);
      if(liveIdentity.current===at && result.assist)onAssist(result.assist);
    } catch(reason) { if(liveIdentity.current===at)setError(formError(reason)); }
    finally {setChecking(false);}
  }
  useEffect(()=>{
    if(!draft || form.decision || running || dirty || disabled || checking || identify?.revision===draft.revision || attempted.current===identity)return;
    attempted.current=identity;void check();
  }); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(()=>{
    if(!draft || !running)return;
    let stopped=false;
    const timer=window.setInterval(()=>{void getAuthoringForm(draft.form_draft_id).then(value=>{
      if(stopped)return;
      if(value.revision!==draft.revision){void onSaved(value).then(()=>{if(value.assist?.decision_draft?.status==='done' && 'decision' in value.form && value.form.decision)onNext();});}
      else if(value.assist)onAssist(value.assist);
    }).catch(()=>{if(!stopped)setError('暂时读不到整理进度，请稍后回来继续。');});},2000);
    return ()=>{stopped=true;window.clearInterval(timer);};
  },[draft?.form_draft_id,draft?.revision,running]); // eslint-disable-line react-hooks/exhaustive-deps
  async function start(retry=false, choice?:SourceChoice) {
    const selectedSource=choice?.source || (retry?prior?.source:source);
    if(!draft || !selectedSource || selectedSource==='later' || disabled || dirty || busy || running)return;
    setBusy(true);setError('');const at=identity;
    try {
      const result=await draftDecisionRules(draft.form_draft_id,draft.revision,
        retry && prior?.source ? {source:prior.source,file_ids:prior.file_ids,text:prior.text,retry_failed:true} :
        choice || {source:selectedSource,file_ids:selectedSource==='text'?[]:fileIds,text:selectedSource==='text'?text:''});
      if(liveIdentity.current!==at)return;
      if(result.draft){await onSaved(result.draft);onNext();}
      else if(result.status==='running'){const value=await getAuthoringForm(draft.form_draft_id);if(value.assist)onAssist(value.assist);}
      else setError(result.message || '这次没整理出来，你写的标准仍保留在这里。');
    }catch(reason){setError(formError(reason));}
    finally{setBusy(false);}
  }
  if(!form.decision && !(identify?.has_fixed_rules && identify.revision===draft?.revision) && !running && prior?.revision!==draft?.revision) {
    if(identify?.author_declined && identify.revision===draft?.revision && !error)return <p role="status" className="text-sm">{identify.reason}
      <Button variant="ghost" disabled={checking || disabled || dirty} onClick={()=>void check()}>请助手重新识别</Button></p>;
    return identify?.status==='failed' || error ? <p role="status" className="text-sm">{error || identify?.message}
      <Button variant="ghost" disabled={checking || disabled || dirty} onClick={()=>void check()}>重新核对</Button></p> : null;
  }
  function requestStart(choice?:SourceChoice) {
    if((!source || source==='later') && !choice)return;
    const selected=choice || {source:source as SourceChoice['source'],file_ids:source==='text'?[]:fileIds,text:source==='text'?text:''};
    if(form.decision)setReplacement(selected);else void start(false,selected);
  }
  const found=identify && identify.revision===draft?.revision ? (identify.source_file_ids || []).map(id=>
    identify.sources?.find(s=>s.file_id===id) || {file_id:id,source:'library' as const,name:names[id]}) : [];
  const foundIds=found.map(s=>s.file_id);
  function chooseLibrary() {setSource('library');setFileIds(foundIds);setPicker(true);}
  const locked=disabled || dirty || busy || running;
  const outlineFailed=prior?.stage==='outline';
  const outlineReason=outlineFailureReason(prior?.message,prior?.outline_detail || '');
  const failedLatest=!running && prior?.revision===draft?.revision && (prior?.status==='failed' || prior?.status==='running');
  const savedAt=prior?.saved_at || (prior?.status==='done'?prior.updated_at:undefined);
  const savedTime=savedAt && !Number.isNaN(Date.parse(savedAt))?new Date(savedAt).toLocaleString('zh-CN',{hour12:false}):'此前';
  const attachments=form.assets.filter(a=>['reference','input_sample','output_sample','template'].includes(a.role));
  return <Card><CardHeader><CardTitle className="text-base">助手发现：这项工作有固定的评分标准</CardTitle>
    <p className="text-sm">{identify?.reason || '下一步会整理成评分规则，请你核对。确认后每份材料按同一套标准计算。'}</p></CardHeader>
    <CardContent className="space-y-3">
      {form.decision && <>{!failedLatest && <p>评分规则已保存，可以在第③步继续核对。</p>}<div className="flex flex-wrap gap-2"><Button variant="outline" disabled={locked} onClick={onNext}>去确认评分规则</Button>
        <Button variant="outline" disabled={locked} onClick={()=>setReselect(true)}>重新整理评分规则</Button></div></>}
      {(!form.decision || reselect) && <>
        {!!found.length && <div className="space-y-2 rounded-md border p-3"><p>助手找到：{found.map(s=>`《${s.name || names[s.file_id] || '评分标准'}》`).join('、')}</p>
          <div className="flex gap-2"><Button disabled={locked} onClick={()=>requestStart({source:found.every(s=>s.source==='attachment')?'attachment':'library',file_ids:foundIds,text:''})}>用这份</Button>
            <Button variant="outline" disabled={locked} onClick={chooseLibrary}>换一份</Button></div></div>}
        <fieldset disabled={disabled || dirty || busy || running} className="space-y-2"><legend className="mb-2 text-sm font-medium">评分标准从哪里来？</legend>
          {([['attachment','已上传的随附文件'],['library','从资料库选择'],['text','我直接写本院的标准'],['later','暂时没有，先保存草稿']] as const).map(([key,label])=>
            <label key={key} className="flex gap-2 text-sm"><input type="radio" name="decision-source" value={key} checked={source===key}
              onChange={()=>{if(key==='library')chooseLibrary();else {setSource(key);setFileIds(key==='attachment'?found.filter(s=>s.source==='attachment').map(s=>s.file_id):[]);}}}/>{label}</label>)}
          {source==='attachment' && <div className="space-y-2 pl-5">{attachments.length ? attachments.map(a=><label key={a.file_id} className="flex gap-2 text-sm">
            <input type="checkbox" checked={fileIds.includes(a.file_id)} onChange={e=>setFileIds(ids=>e.target.checked?[...ids,a.file_id]:ids.filter(id=>id!==a.file_id))}/>{fileName(a.file_id)}</label>)
            : <p className="text-sm">请先上传标准文档。</p>}</div>}
          {source==='library' && <><Button variant="outline" onClick={()=>setPicker(true)}>选择标准文件</Button>
            {fileIds.map(id=><p key={id} className="text-sm">{fileName(id)}</p>)}</>}
          {source==='text' && <label className="block text-sm">本院的评分标准<Textarea aria-label="本院的评分标准" value={text} maxLength={24000} onChange={e=>setText(e.target.value)} /></label>}
        </fieldset>
        {source==='later' ? <p role="status" className="text-sm">需求已保存为草稿。准备好标准后回来继续，助手不会代写本院口径。</p> :
          <Button disabled={disabled || dirty || busy || running || !source || (source==='text'?!text.trim():!fileIds.length)} onClick={()=>requestStart()}>{busy || running?'正在整理评分规则…':'整理评分规则'}</Button>}
        {!form.decision && <div className="space-y-1 border-t pt-3 text-sm"><p>助手判断不对？要判断的条件每次随输入变化时，用不上规则表。</p>
          <Button variant="outline" disabled={locked || checking} onClick={()=>void check(true)}>这个技能不需要规则表（按我的描述判断）</Button></div>}
      </>}
      {(busy || running) && <p role="status" className="text-sm">{prior?.stage==='parts' ?
        `正在整理第 ${prior.current_index || (prior.done || 0)+1}/${prior.total} 部分：${prior.current_part || '准备中'}（已完成 ${prior.done || 0} 部分）` :
        '正在整理标准大纲…'}。可以离开页面，回来继续。</p>}
      {failedLatest && <div role="status" className="space-y-2 text-sm">
        {form.decision && <p>当前使用的是 {savedTime} 整理好的规则；最近一次重新整理没有完成：原因如下。</p>}
        <p>{prior!.status==='running'?'上次整理已中断，已完成的部分仍保留。':outlineFailed?outlineReason:prior!.message}</p>
        {prior!.failed_parts?.map(p=><p key={p.prefix}>{p.name}：{p.message}</p>)}
        {(prior!.outline_detail || prior!.failed_parts?.some(p=>p.detail)) && <details><summary>技术详情</summary>
          {prior!.outline_detail && <pre className="whitespace-pre-wrap break-words">{prior!.outline_detail}</pre>}
          {prior!.failed_parts?.filter(p=>p.detail).map(p=><div key={p.prefix}><b>{p.name}</b><pre className="whitespace-pre-wrap break-words">{p.detail}</pre></div>)}
        </details>}
        <Button variant="outline" disabled={disabled || dirty || busy} onClick={()=>void start(true)}>{form.decision || outlineFailed?'重试':'重试失败的部分'}</Button>
      </div>}
      {error && <p role="alert" className="text-sm">{error}</p>}
    </CardContent>
    <AlertDialog open={!!replacement} onOpenChange={open=>{if(!open)setReplacement(null);}}><AlertDialogContent>
      <AlertDialogHeader><AlertDialogTitle>重新整理评分规则？</AlertDialogTitle>
        <AlertDialogDescription>会替换当前评分规则，已回答的问题和已存的对照例子需要重新核对。</AlertDialogDescription></AlertDialogHeader>
      <AlertDialogFooter><AlertDialogCancel>取消</AlertDialogCancel><AlertDialogAction disabled={locked} onClick={()=>{if(replacement)void start(false,replacement);}}>确认重新整理</AlertDialogAction></AlertDialogFooter>
    </AlertDialogContent></AlertDialog>
    <EnhancedFilePicker open={picker} initialFileIds={fileIds} referenceDocumentsOnly authoringBindableOnly maxFiles={16} excludeFileIds={new Set<string>()}
      onClose={()=>setPicker(false)} onConfirm={selection=>{setFileIds(selection.map(s=>s.file.file_id));setSelectedNames(Object.fromEntries(selection.map(s=>[s.file.file_id,s.file.original_name])));setPicker(false);}}/>
  </Card>;
}
