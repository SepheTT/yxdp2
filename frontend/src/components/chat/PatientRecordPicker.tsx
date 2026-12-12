"use client";
import { useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { type PatientRecordEncounter, type PatientRecordVersion } from '@/lib/api';
import { bindPatientRecord, newPatientRecordChat } from '@/lib/patient-record-chat';
import { EMPTY_HIS_MESSAGE, patientRecordRunReady } from '@/lib/patient-records';
import { ENCOUNTER_PAGE_SIZE, useEncounterPage } from '@/components/patient-records/useEncounterPage';
import { safeVisitTitle, RecordVisitSummary, visitEvidenceHref } from '@/components/patient-records/RecordVisitSummary';
import { RecordVersionChoices } from '@/components/patient-records/RecordVersionChoices';
import { Input } from '@/components/ui/input';
import { Files, X } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';

export type PendingRecordSelection = {encounterId:string;versionId:string;label:string};
export function PatientRecordPicker({open,onClose,sessionId,onBound,revision=0,mode='bind_chat',onSelect,title,description,selectActionLabel,numberType}:{open:boolean;onClose:()=>void;sessionId?:string;onBound?:()=>void;revision?:number;mode?:'bind_chat'|'select_material';onSelect?:(record:PendingRecordSelection)=>void;title?:string;description?:string;selectActionLabel?:string;numberType?:'medical_record_no'}) {
  const router=useRouter();
  const [q,setQ]=useState('');
  const [page,setPage]=useState(0);
  const filters=useMemo(()=>({q:q.trim()||undefined,number_type:numberType}),[q,numberType]);
  const {items:encounters,result,loading,error:loadError,retry}=useEncounterPage(open,filters,page,true);
  const [selected,setSelected]=useState<PatientRecordEncounter|null>(null);
  const [error,setError]=useState(''); const [busy,setBusy]=useState(false);
  useEffect(()=>{
    if (!open) return;
    setSelected(null);setError('');setQ('');setPage(0);
  },[open]);
  async function choose(version:PatientRecordVersion) {
    if(!selected || mode==='select_material' && !patientRecordRunReady(version))return;setBusy(true);setError('');
    try {
      if(mode==='select_material') {onSelect?.({encounterId:selected.encounter_id,versionId:version.version_id,label:`${safeVisitTitle(selected)} · 第 ${version.upload_sequence} 版`});}
      else if(sessionId){await bindPatientRecord(sessionId,selected.encounter_id,version.version_id,revision);onBound?.();}
      else {const id=await newPatientRecordChat(selected.encounter_id,version.version_id);router.push(`/chat/${id}`);}
      onClose();
    }catch(e){setError(e instanceof Error?e.message:'绑定失败');}finally{setBusy(false);}
  }
  return <Dialog open={open} onOpenChange={value=>{if(!value)onClose();}}><DialogContent aria-describedby={undefined} className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
    <DialogHeader><DialogTitle>{title||'选择病历'}</DialogTitle></DialogHeader>
    <p>{description||(mode==='select_material'?'选一份病历来试。选好后不会马上开始。':'选一份病历来问。这次对话只看这一份；病历有更新时可以另开对话。')}</p>
    {error?<p role="alert">{error}</p>:null}{busy?<p role="status">正在读取…</p>:null}
    {!selected?<>
    <Input type="search" aria-label="搜索病历" placeholder={numberType?'病案号':'病案号或就诊号'} value={q} onChange={event=>{setPage(0);setQ(event.target.value);}} />
    {loadError?<p role="alert">{loadError} <button type="button" onClick={retry}>重试</button></p>:null}
    {loading?<p role="status">正在读取…</p>:null}
    {encounters.map(e=><div className="rounded border p-3" key={e.encounter_id}>
      <button type="button" className="mb-2 w-full text-left font-medium" onClick={()=>{setError('');setSelected(e);}}>
        {safeVisitTitle(e)}{e.version_count > 1 ? ` · ${e.version_count} 个版本` : ''} · {e.default_empty_source ? EMPTY_HIS_MESSAGE : e.default_readable_version_id ? '已整理好，可以用' : '处理中'}
      </button>
      <RecordVisitSummary summary={e.visit_summary}
        evidenceHref={field => e.default_readable_version_id ? visitEvidenceHref(e.encounter_id, e.default_readable_version_id, field) : undefined} />
    </div>)}
    {!loading&&!loadError&&!encounters.length?<p>没有可读取的就诊。</p>:null}
    {result&&(page+1)*ENCOUNTER_PAGE_SIZE<result.total?<button type="button" disabled={loading||Boolean(loadError)} onClick={()=>setPage(p=>p+1)}>加载更多</button>:null}
    </>:<><button type="button" className="underline" disabled={busy} onClick={()=>{setError('');setSelected(null);}}>返回就诊列表</button>
      <RecordVersionChoices encounterId={selected.encounter_id} requireReady={mode==='select_material'} disabled={busy}
        actionLabel={mode==='select_material'?(selectActionLabel||'选择此版'):`固定此版${sessionId?'':'并新建对话'}`} onChoose={version=>void choose(version)} />
    </>}
    <button type="button" onClick={onClose}>取消</button>
  </DialogContent></Dialog>;
}

/** Sending a record draft requests recommendations; choosing a skill prepares its materials. */
export function PatientRecordDraftTag({record,onRemove,disabled,skillId}:{record:PendingRecordSelection;onRemove:()=>void;disabled:boolean;skillId?:string}) {
  const router=useRouter();
  const [opening,setOpening]=useState(false);
  const [error,setError]=useState('');
  return <div className="space-y-1 text-xs text-muted-foreground">
    <span className="inline-flex items-center gap-2 rounded-sm border border-faint bg-surface-raised px-2 py-1"><Files className="size-4" />{record.label}
      <button type="button" disabled={disabled||opening} aria-label="移除所选病历" onClick={onRemove}><X className="size-4" /></button>
    </span>
    <div className="flex flex-wrap gap-2">
      <span>发送后会推荐能处理这份病历的技能，也可从“技能”菜单直接选。</span>
      {skillId && <button type="button" disabled={disabled} className="text-primary" onClick={()=>router.push(`/skills/${encodeURIComponent(skillId)}/run?encounter_id=${encodeURIComponent(record.encounterId)}&record_version_id=${encodeURIComponent(record.versionId)}`)}>打开运行页</button>}
      <button type="button" disabled={disabled||opening} className="text-primary" onClick={async()=>{
        setOpening(true);setError('');try{const id=await newPatientRecordChat(record.encounterId,record.versionId);router.push(`/chat/${id}`);}
        catch{setError('无法打开病历问答，请重试');}finally{setOpening(false);}
      }}>打开病历问答</button>
    </div>
    {error && <p role="alert" className="text-danger-fg">{error}</p>}
  </div>;
}
