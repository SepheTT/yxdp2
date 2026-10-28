"use client";

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {Textarea} from '@/components/ui/textarea';
import EnhancedFilePicker from '@/components/skill-editor/EnhancedFilePicker';
import {draftDecisionRules, getAuthoringForm, identifyDecisionRules,
  type AbilityAuthoringFormInput, type AuthoringAssist, type AuthoringFormDraft} from '@/lib/api';
import {formError} from './use-authoring-form';

export function DecisionSource({draft, form, assist, dirty, disabled, names, onAssist, onSaved, onNext}: {
  draft: AuthoringFormDraft | null; form: AbilityAuthoringFormInput; assist: AuthoringAssist; dirty: boolean; disabled: boolean;
  names: Record<string,string>; onAssist: (value: AuthoringAssist)=>void; onSaved: (value: AuthoringFormDraft)=>Promise<void>; onNext: ()=>void;
}) {
  const prior = assist.decision_draft;
  const [source,setSource]=useState<'attachment'|'library'|'text'|'later'|''>(prior?.source || '');
  const [fileIds,setFileIds]=useState<string[]>(prior?.file_ids || []), [text,setText]=useState(prior?.text || '');
  const [selectedNames,setSelectedNames]=useState<Record<string,string>>({});
  const [picker,setPicker]=useState(false), [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [checking,setChecking]=useState(false);
  const attempted=useRef('');
  const identity=`${draft?.form_draft_id}:${draft?.revision}`;
  const liveIdentity=useRef(identity); liveIdentity.current=identity;
  const identify=assist.decision_identification;
  const running=prior?.status==='running' && prior.revision===draft?.revision &&
    (!prior.updated_at && !prior.started_at || Date.now()-Date.parse(prior.updated_at || prior.started_at!)<600000);
  async function check() {
    if(!draft || dirty || disabled || checking)return;
    const at=identity;setChecking(true);
    try { const result=await identifyDecisionRules(draft.form_draft_id,draft.revision);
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
  async function start(retry=false) {
    const selectedSource=retry?prior?.source:source;
    if(!draft || !selectedSource || selectedSource==='later' || busy || running)return;
    setBusy(true);setError('');const at=identity;
    try {
      const result=await draftDecisionRules(draft.form_draft_id,draft.revision,
        retry && prior?.source ? {source:prior.source,file_ids:prior.file_ids,text:prior.text,retry_failed:true} :
        {source:selectedSource,file_ids:selectedSource==='text'?[]:fileIds,text:selectedSource==='text'?text:''});
      if(liveIdentity.current!==at)return;
      if(result.draft){await onSaved(result.draft);onNext();}
      else if(result.status==='running'){const value=await getAuthoringForm(draft.form_draft_id);if(value.assist)onAssist(value.assist);}
      else setError(result.message || '这次没整理出来，你写的标准仍保留在这里。');
    }catch(reason){setError(formError(reason));}
    finally{setBusy(false);}
  }
  if(!form.decision && !(identify?.has_fixed_rules && identify.revision===draft?.revision) && !running && prior?.revision!==draft?.revision) {
    return identify?.status==='failed' || error ? <p role="status" className="text-sm">{error || identify?.message}
      <Button variant="ghost" disabled={checking || disabled || dirty} onClick={()=>void check()}>重新核对</Button></p> : null;
  }
  const attachments=form.assets.filter(a=>['reference','input_sample','output_sample','template'].includes(a.role));
  return <Card><CardHeader><CardTitle className="text-base">助手发现：这项工作有固定的评分标准</CardTitle>
    <p className="text-sm">{identify?.reason || '下一步会整理成评分规则，请你核对。确认后每份材料按同一套标准计算。'}</p></CardHeader>
    <CardContent className="space-y-3">
      {form.decision ? <><p>评分规则已保存，可以在第③步继续核对。</p><Button variant="outline" onClick={onNext}>去确认评分规则</Button></> : <>
        <fieldset disabled={disabled || dirty || busy || running} className="space-y-2"><legend className="mb-2 text-sm font-medium">评分标准从哪里来？</legend>
          {([['attachment','已上传的随附文件'],['library','从资料库选择'],['text','我直接写本院的标准'],['later','暂时没有，先保存草稿']] as const).map(([key,label])=>
            <label key={key} className="flex gap-2 text-sm"><input type="radio" name="decision-source" value={key} checked={source===key}
              onChange={()=>{setSource(key);setFileIds([]);if(key==='library')setPicker(true);}}/>{label}</label>)}
          {source==='attachment' && <div className="space-y-2 pl-5">{attachments.length ? attachments.map(a=><label key={a.file_id} className="flex gap-2 text-sm">
            <input type="checkbox" checked={fileIds.includes(a.file_id)} onChange={e=>setFileIds(ids=>e.target.checked?[...ids,a.file_id]:ids.filter(id=>id!==a.file_id))}/>{names[a.file_id] || '已上传的标准文件'}</label>)
            : <p className="text-sm">请先上传标准文档。</p>}</div>}
          {source==='library' && <><Button variant="outline" onClick={()=>setPicker(true)}>选择标准文件</Button>
            {fileIds.map(id=><p key={id} className="text-sm">{selectedNames[id] || names[id] || '已选择标准文件'}</p>)}</>}
          {source==='text' && <label className="block text-sm">本院的评分标准<Textarea aria-label="本院的评分标准" value={text} maxLength={24000} onChange={e=>setText(e.target.value)} /></label>}
        </fieldset>
        {source==='later' ? <p role="status" className="text-sm">需求已保存为草稿。准备好标准后回来继续，助手不会代写本院口径。</p> :
          <Button disabled={disabled || dirty || busy || running || !source || (source==='text'?!text.trim():!fileIds.length)} onClick={()=>void start()}>{busy || running?'正在整理评分规则…':'整理评分规则'}</Button>}
      </>}
      {(busy || running) && <p role="status" className="text-sm">{prior?.stage==='parts' ?
        `正在整理第 ${prior.current_index || (prior.done || 0)+1}/${prior.total} 部分：${prior.current_part || '准备中'}（已完成 ${prior.done || 0} 部分）` :
        '正在整理标准大纲…'}。可以离开页面，回来继续。</p>}
      {!running && prior?.revision===draft?.revision && (prior?.status==='failed' || prior?.status==='running') && <div role="status" className="space-y-2 text-sm">
        <p>{prior.status==='running'?'上次整理已中断，已完成的部分仍保留。':prior.message}</p>
        {prior.failed_parts?.map(p=><p key={p.prefix}>{p.name}：{p.message}</p>)}
        <Button variant="outline" disabled={disabled || dirty || busy} onClick={()=>void start(true)}>重试失败的部分</Button>
      </div>}
      {error && <p role="alert" className="text-sm">{error}</p>}
    </CardContent>
    <EnhancedFilePicker open={picker} referenceDocumentsOnly authoringBindableOnly maxFiles={16} excludeFileIds={new Set<string>()}
      onClose={()=>setPicker(false)} onConfirm={selection=>{setFileIds(selection.map(s=>s.file.file_id));setSelectedNames(Object.fromEntries(selection.map(s=>[s.file.file_id,s.file.original_name])));setPicker(false);}}/>
  </Card>;
}
