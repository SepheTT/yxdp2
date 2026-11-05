"use client";

import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ExternalLink, Files, X } from 'lucide-react';
import { getSkillRunConfigV2, type SkillRunConfigV2 } from '@/lib/api';
import { isDedicatedSkillRunEntry } from '@/lib/skill-launch';
import { Button } from '@/components/ui/button';
import { SkillRunMaterialForm, type MaterialDraftSetter } from '@/components/skill-run/SkillRunMaterialForm';
import { hydrateRunPreselection } from '@/components/skill-run/run-preselection';
import type { SelectedRecord } from '@/components/skill-run/RecordPicker';
import { assignMaterialFiles, materialFields, localMaterialFile, materialRunPageHref, newSkillMaterialDraft, tableTarget, type MaterialFile, type SkillMaterialDraft } from '@/components/skill-run/skill-run-launch';
import type { ComposerSkill } from './composer-state';
import type { PendingRecordSelection } from './PatientRecordPicker';
import type { AttachedFile } from './ChatInputArea';
import type { ReferencedFile } from './ReferencedFileChips';

const emptyDraft = (): SkillMaterialDraft => ({ values: {}, files: [], recordsByField: {}, supplementary: [], preparedTable: null });
export function useComposerMaterials(skill: ComposerSkill | null, attached: AttachedFile[], referenced: ReferencedFile[], pending: PendingRecordSelection | null, onPendingConsumed?: () => void) {
  const [config, setConfig] = useState<SkillRunConfigV2 | null>(null);
  const [error, setError] = useState(''), [loading, setLoading] = useState(false), [revision, retry] = useState(0);
  const [draft, setDraft] = useState<SkillMaterialDraft>(emptyDraft);
  const [pendingRecords, setPendingRecords] = useState<SelectedRecord[]>([]);
  const consumePending = useRef(onPendingConsumed); consumePending.current = onPendingConsumed;
  const latestDraft = useRef(draft); latestDraft.current = draft;
  const latestPending = useRef(pendingRecords); latestPending.current = pendingRecords;
  const pinned = useRef<{ selection: string; versionId: string } | null>(null);
  const selection = `${skill?.skillId || ''}:${skill?.versionId || ''}`;
  useEffect(() => {
    let live = true;
    const previous = { ...latestDraft.current, files: [...latestDraft.current.files, ...latestDraft.current.supplementary.filter(s => !latestDraft.current.files.some(f => f.fileId === s.file_id)).map(s => ({ fileId: s.file_id, name: s.name, status: 'readable' as const, source: 'library' as const }))] };
    const pool = [...new Map([...latestPending.current, ...Object.values(previous.recordsByField).flat()].map(r => [`${r.encounter_id}:${r.version_id}`, r])).values()];
    setPendingRecords(pool); setConfig(null); setError('');
    setDraft({ ...emptyDraft(), files: previous.files.map(f => ({ ...f, slotKey: undefined })) });
    if (!skill) { setLoading(false); return; }
    setLoading(true);
    const requestedVersion = skill.versionId || (pinned.current?.selection === selection ? pinned.current.versionId : undefined);
    void getSkillRunConfigV2(skill.skillId, requestedVersion).then(async value => {
      if (value.skill_id !== skill.skillId || !value.selected_version_id || value.selected_version_published === false || requestedVersion && value.selected_version_id !== requestedVersion) throw Error('所选技能版本不可用，请重新选择');
      const recordFields = materialFields(value).filter(f => f.type === 'encounter' || f.type === 'list<encounter>');
      const next = { ...newSkillMaterialDraft(value), files: assignMaterialFiles(value, latestDraft.current.files.map(f => ({ ...f, slotKey: undefined }))) };
      if (pool.length && recordFields.length === 1) next.recordsByField[String(recordFields[0].key)] = await hydrateRunPreselection(pool, value.skill_id);
      if (live) { pinned.current = { selection, versionId: value.selected_version_id! }; setConfig(value); setDraft(d => ({ ...next, files: assignMaterialFiles(value, d.files) })); if (recordFields.length === 1) setPendingRecords([]); }
    }).catch(reason => { if (live) setError(reason instanceof Error ? reason.message : '技能材料要求加载失败'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [selection, revision]);
  // Chat attachments retain their own upload lifecycle. Existing IDs are reused and verified by the shared form.
  const externalKey = JSON.stringify([attached.map(f => [f.batchId, f.file.name, f.fileId, f.uploading, f.error]), referenced.map(f => f.file_id)]);
  const externalIds = useRef(new Set<string>());
  useEffect(() => {
    const inputs: MaterialFile[] = [
      ...attached.map(f => ({ fileId: f.fileId, localFile: f.file, name: f.file.name, sizeBytes: f.file.size, source: 'upload' as const,
        status: f.uploading ? 'uploading' as const : f.error ? 'failed' as const : 'readable' as const })),
      ...referenced.map(f => ({ fileId: f.file_id, name: f.original_name, source: 'library' as const, status: 'readable' as const })),
    ];
    const id = (f: MaterialFile) => f.source === 'upload' && f.localFile ? `local:${f.localFile.name}:${f.localFile.size}:${f.localFile.lastModified}` : `id:${f.fileId}`;
    const currentIds = new Set(inputs.map(id)), oldIds = externalIds.current;
    externalIds.current = currentIds;
    setDraft(d => {
      const kept = d.files.filter(f => !oldIds.has(id(f)) || currentIds.has(id(f)));
      for (const file of inputs) {
        const index = kept.findIndex(f => id(f) === id(file));
        if (index >= 0) kept[index] = { ...kept[index], ...file }; else if (!oldIds.has(id(file))) kept.push(file);
      }
      return { ...d, files: config ? assignMaterialFiles(config, kept) : kept };
    });
  }, [externalKey, config]);
  const pendingKey = pending ? `${pending.encounterId}:${pending.versionId}` : '';
  useEffect(() => {
    if (!pending || !config) return;
    let live = true;
    if (config) setDraft(d => ({ ...d, preparing: true }));
    void hydrateRunPreselection([{ encounter_id: pending.encounterId, version_id: pending.versionId }], config?.skill_id || '').then(rows => {
      if (!live) return;
      const recordFields = config ? materialFields(config).filter(f => f.type === 'encounter' || f.type === 'list<encounter>') : [];
      if (recordFields.length === 1) { setDraft(d => ({ ...d, recordsByField: { ...d.recordsByField, [String(recordFields[0].key)]: [...new Map([...(d.recordsByField[String(recordFields[0].key)] || []), ...rows].map(r => [`${r.encounter_id}:${r.version_id}`, r])).values()] }, preparing: false, preparationError: undefined, refreshResults: [] })); consumePending.current?.(); }
      else { setPendingRecords(rows); consumePending.current?.(); setDraft(d => ({ ...d, preparing: false })); }
    }).catch(reason => { if (live) setDraft(d => ({ ...d, preparing: false, preparationError: reason instanceof Error ? reason.message : '固定版本病历暂不可用' })); });
    return () => { live = false; };
  }, [pendingKey, config]);
  const extraFiles = draft.files.filter(f => !attached.some(a => a.file === f.localFile || a.fileId && a.fileId === f.fileId) && !referenced.some(r => r.file_id === f.fileId));
  const addLocalFiles = (files: File[]) => setDraft(d => ({ ...d, files: config ? assignMaterialFiles(config, [...d.files, ...files.map(localMaterialFile)]) : [...d.files, ...files.map(localMaterialFile)] }));
  return { addLocalFiles, extraFiles, config, draft, setDraft, pendingRecords, setPendingRecords, error, loading, retry: () => retry(r => r + 1) };
}

export function SkillMaterialChecklist({ skill, config, draft, onChange, loading, error, onRetry, onCancel, disabled, text, pendingRecords = [], onRemovePending }: {
  skill: ComposerSkill; config: SkillRunConfigV2 | null; draft: SkillMaterialDraft; onChange: MaterialDraftSetter;
  loading: boolean; error: string; onRetry: () => void; onCancel: () => void; disabled: boolean; text: string;
  pendingRecords?: SelectedRecord[]; onRemovePending?: () => void;
}) {
  const router = useRouter();
  const [opening, setOpening] = useState(false), [handoffError, setHandoffError] = useState('');
  // Pin the initial table file. The table widget's own edits invalidate its hash without remounting it.
  const initialTableFile = useRef(draft.files.find(f => f.fileId)?.fileId);
  if (config && !initialTableFile.current) initialTableFile.current = draft.files.find(f => f.fileId)?.fileId;
  const recordFields = config ? materialFields(config).filter(f => f.type === 'encounter' || f.type === 'list<encounter>') : [];
  const dedicated = isDedicatedSkillRunEntry(config);
  return <section data-testid="skill-material-checklist" className="mb-2 space-y-2 rounded-md border border-faint bg-surface-raised p-3 text-left">
    <div className="flex flex-wrap items-center gap-2 text-sm"><strong>{config?.skill_name || skill.name}</strong><span className="text-muted-foreground">· {config?.description || config?.clinical_intent || (loading ? '读取材料要求…' : '用途未填写')}</span>
      <button type="button" className="ml-auto inline-flex items-center gap-1 text-xs text-muted-foreground" aria-label={`取消技能 ${skill.name}`} disabled={disabled || opening} onClick={onCancel}>取消技能<X className="size-3" /></button></div>
    {loading ? <p role="status" className="text-xs">正在读取材料要求…</p> : error ? <p role="alert" className="text-xs text-destructive">{error}<Button type="button" variant="link" disabled={disabled} onClick={onRetry}>重试</Button></p>
      : config && !dedicated ? <SkillRunMaterialForm key={`${config.skill_id}:${config.selected_version_id}`} config={config} draft={draft} onChange={onChange} compact disabled={disabled || opening} text={text} preselectedFileId={tableTarget(config) ? initialTableFile.current : undefined} /> : null}
    {pendingRecords.length ? <div className="text-xs text-muted-foreground"><Files className="mr-1 inline size-3" />{pendingRecords.length} 份病历尚未分配，请选择用途或移除后另开病历问答。
      {recordFields.length ? <select aria-label="病历用于" value="" disabled={disabled} className="rounded-sm border border-input bg-background p-1" onChange={event => { const key = event.target.value; if (!key) return; onChange(d => ({ ...d, recordsByField: { ...d.recordsByField, [key]: [...(d.recordsByField[key] || []), ...pendingRecords] } })); onRemovePending?.(); }}><option value="">请选择病历用途</option>{recordFields.map(f => <option key={String(f.key)} value={String(f.key)}>{String(f.label || f.key)}</option>)}</select> : null}<Button type="button" variant="link" disabled={disabled} onClick={onRemovePending}>移除未分配病历</Button></div> : null}
    {config ? <><p className="text-xs text-muted-foreground">{dedicated ? '此技能使用专用运行入口，材料需在运行页填写。' : '请打开技能运行页确认材料并开始运行。输入文字保留为草稿；命名文字项需明确填写。'}</p>
      <Button type="button" variant="outline" size="sm" disabled={disabled || opening || draft.preparing || draft.files.some(f => f.status === 'uploading') || pendingRecords.length > 0}
        onClick={async () => { setOpening(true); setHandoffError(''); try { router.push(dedicated ? `/skills/${encodeURIComponent(config.skill_id)}/run?skill_version_id=${encodeURIComponent(config.selected_version_id || '')}` : await materialRunPageHref(config, draft)); }
          catch (reason) { setHandoffError(reason instanceof Error ? reason.message : '材料未能带入，请重试'); } finally { setOpening(false); } }}><ExternalLink className="mr-1 size-3" />{opening ? '正在带入材料…' : '打开技能运行页'}</Button></> : null}
    {handoffError ? <p role="alert" className="text-xs text-destructive">{handoffError}</p> : null}
  </section>;
}


export function PendingComposerMaterials({ records, files, disabled, onClearRecords, onRemoveFile }: {
  records: SelectedRecord[]; files: MaterialFile[]; disabled: boolean; onClearRecords: () => void; onRemoveFile: (file: MaterialFile) => void;
}) {
  const router = useRouter();
  const [error, setError] = useState('');
  return <div className="space-y-1 text-xs text-muted-foreground">
    {records.length ? <div><Files className="mr-1 inline size-3" />已选 {records.length} 份固定版本病历。请选择技能处理。
      <Button type="button" variant="link" disabled={disabled} onClick={onClearRecords}>移除病历</Button>
      {records.length === 1 ? <Button type="button" variant="link" disabled={disabled} onClick={async () => {
        try { const { newPatientRecordChat } = await import('@/lib/patient-record-chat'); const row = records[0]; const id = await newPatientRecordChat(row.encounter_id, row.version_id); router.push(`/chat/${id}`); }
        catch { setError('无法打开病历问答，请重试'); }
      }}>打开病历问答</Button> : null}
    </div> : null}
    {files.map((file, index) => <span className="mr-1 inline-flex items-center gap-1 rounded-sm border border-faint bg-surface-raised px-2 py-1" key={index}>{file.name} · 请选技能处理<button type="button" disabled={disabled} aria-label={`移除草稿文件 ${file.name}`} onClick={() => onRemoveFile(file)}><X className="size-3" /></button></span>)}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}
