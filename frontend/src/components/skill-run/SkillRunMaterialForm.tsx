"use client";

import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { File, RefreshCw, X } from 'lucide-react';
import { BATCH_OBJECT_MAX, getBatchCheckReadiness, reuseTableReviewMapping, type SkillRunConfigV2 } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { RecordRefreshNotice } from '@/components/patient-records/RecordRefreshNotice';
import { NameListInput, RunInputSections, RunValueInput, decisionUserFields } from './GeneralInputFields';
import { RecordPicker, RecordSelectionSummary } from './RecordPicker';
import SupplementaryFilesControl from './SupplementaryFilesControl';
import { TableReviewPrepare } from './TableReviewPrepare';
import { LibraryMaterialPicker } from '@/components/skill-editor/LibraryMaterialPicker';
import { isWorkflowV2RunConfig } from './workflow-v2-run-form';
import { assignMaterialFiles, batchRecords, fileSlots, materialFields, policySlot, materialStatus, localMaterialFile, readMaterialFile, runFieldLabel, tableTarget, validateSkillMaterials, type SkillMaterialDraft } from './skill-run-launch';
import type { TableMapping } from './table-review-types';

export type MaterialDraftSetter = Dispatch<SetStateAction<SkillMaterialDraft>>;
/** Both entry points use these host checks and the very same readiness result. */
export function useSkillMaterialValidation(config: SkillRunConfigV2, draft: SkillMaterialDraft, setDraft: MaterialDraftSetter) {
  const [revision, retry] = useState(0);
  const ids = [...new Set(draft.files.filter(f => f.fileId).map(f => f.fileId))].join('|');
  useEffect(() => {
    if (!ids) return;
    let live = true;
    const files = draft.files.filter(f => f.fileId);
    setDraft(d => ({ ...d, files: d.files.map(f => f.fileId ? { ...f, metadata: undefined, metadataError: undefined } : f) }));
    void Promise.all(files.map(readMaterialFile)).then(checked => {
      if (live) setDraft(d => ({ ...d, files: d.files.map(f => { const found = checked.find(c => c.fileId === f.fileId); return found ? { ...found, slotKey: f.slotKey } : f; }) }));
    });
    return () => { live = false; };
  }, [ids, revision, config.skill_id, config.selected_version_id, setDraft]);
  const records = batchRecords(config, draft), batch = records.length > 1;
  const recordKey = records.map(row => row.encounter_id + ':' + row.version_id).join('|');
  useEffect(() => {
    if (!batch || !config.selected_version_id) return;
    let live = true;
    setDraft(d => ({ ...d, batchReadiness: undefined }));
    void getBatchCheckReadiness(config.skill_id, config.selected_version_id).then(result => { if (live) setDraft(d => ({ ...d, batchReadiness: result })); })
      .catch(() => { if (live) setDraft(d => ({ ...d, batchReadiness: { ready: false, reason: '批量可用性读取失败，请重试' } })); });
    return () => { live = false; };
  }, [batch, recordKey, config.skill_id, config.selected_version_id, revision, setDraft]);
  return { validation: validateSkillMaterials(config, draft), retry: () => retry(r => r + 1) };
}

export function SkillRunMaterialForm({ config, draft, onChange, disabled = false, compact = false, text, preselectedFileId, fromRunId, initiallyPickRecords = false }: {
  config: SkillRunConfigV2; draft: SkillMaterialDraft; onChange: MaterialDraftSetter;
  disabled?: boolean; compact?: boolean; initiallyPickRecords?: boolean; text?: string; preselectedFileId?: string; fromRunId?: string;
}) {
  const [pickerField, setPickerField] = useState<string | null>(() => initiallyPickRecords ? String(materialFields(config).find(f => f.type === 'encounter')?.key || '') || null : null);
  const [pickMany, setPickMany] = useState(initiallyPickRecords);
  const [libraryPicker, setLibraryPicker] = useState(false);
  const [readyWrapperKey, setReadyWrapperKey] = useState("");
  const [restore, setRestore] = useState<{ loading: boolean; mapping?: TableMapping; notice?: string }>({ loading: Boolean(fromRunId && preselectedFileId) });
  const table = tableTarget(config), flow = isWorkflowV2RunConfig(config), fields = materialFields(config), slots = fileSlots(config);
  const { validation, retry } = useSkillMaterialValidation(config, draft, onChange);
  const records = batchRecords(config, draft);
  const recordFields = fields.filter(f => f.type === 'encounter' || f.type === 'list<encounter>');
  const textFields = fields.filter(f => ['text', 'textarea', 'string'].includes(String(f.type)));
  const files = assignMaterialFiles(config, draft.files);
  const wrapperKey = config.skill_id + ":" + config.selected_version_id;
  const checkBeforeSelecting = !compact && !flow && records.length < 2 &&
    recordFields.some(field => field.type === 'encounter' && field.multiple !== false);
  useEffect(() => {
    if (!checkBeforeSelecting || !config.selected_version_id) return;
    let active = true;
    void getBatchCheckReadiness(config.skill_id, config.selected_version_id)
      .then(result => { if (active) setReadyWrapperKey(result.ready ? wrapperKey : ""); })
      .catch(() => { if (active) setReadyWrapperKey(""); });
    return () => { active = false; };
  }, [checkBeforeSelecting, config.skill_id, config.selected_version_id, wrapperKey]);
  const canPickMany = !compact && (readyWrapperKey === wrapperKey || draft.batchReadiness?.ready === true);
  useEffect(() => {
    if (!table || !fromRunId || !preselectedFileId) return;
    let live = true;
    void reuseTableReviewMapping(fromRunId).then(mapping => {
      if (!mapping?.sheet || !Array.isArray(mapping.header_rows) || !mapping.column_mapping) throw Error('mapping unavailable');
      if (live) setRestore({ loading: false, mapping });
    }).catch(() => { if (live) setRestore({ loading: false, notice: '未能带入上次运行的设置（可能无权查看或旧运行未保存设置），请重新核对列对应和分组。' }); });
    return () => { live = false; };
  }, [fromRunId, preselectedFileId, table?.skill_id, table?.skill_version_id]);
  const setValue = (key: string, value: string | boolean) => onChange(d => ({ ...d, values: { ...d.values, [key]: value } }));
  const setRecords = (key: string, selected: import('./RecordPicker').SelectedRecord[]) => onChange(d => ({ ...d,
    recordsByField: { ...d.recordsByField, [key]: selected }, supplementary: d.supplementary.map(file => file.role === 'patient_data' && JSON.stringify((d.recordsByField[key] || []).map(r => [r.encounter_id,r.version_id])) !== JSON.stringify(selected.map(r => [r.encounter_id,r.version_id])) ? { ...file, association_confirmed: false } : file),
    preparationError: undefined, refreshResults: [], batchReadiness: undefined }));
  const declaredSlot = policySlot(config);
  function renderField(input: Record<string, unknown>) {
    // The declared main material is required on this page even where the graph marks it optional.
    const field = declaredSlot && input.key === declaredSlot.key ? declaredSlot : input;
    const key = String(field.key), type = String(field.type);
    const focus = ['focus', 'focus_scope'].includes(key) && recordFields.length > 0;
    // Only the skill's own example is shown; a fixed sample would not fit every skill.
    const example = typeof field.example === 'string' && field.example.trim() ? field.example : '';
    const label = focus ? String(field.label || '').trim() && field.label !== key ? String(field.label) : '关注范围' : runFieldLabel(field);
    const id = flow ? `${type === 'file' || type === 'list<file>' ? 'workflow-file' : 'workflow-input'}-${key}` : key;
    const textType = focus || (flow && type === 'text' && !field.decision_input) ? 'textarea' : String(field.format || type);
    const optionalText = !field.required && ['text', 'textarea', 'string'].includes(textType);
    // The field's own example is shown right below and "（选填）" beside the name; a generic sentence here would fit no skill.
    const placeholder = typeof field.placeholder === 'string' && field.placeholder.trim() ? field.placeholder : undefined;
    const optionalHintId = optionalText ? id + '-optional' : undefined;
    const onValue = (value: string | boolean) => setValue(key, value);
    const selected = draft.recordsByField[key] || [];
    const supportsMany = type === 'encounter' && canPickMany && field.multiple !== false;
    return <div key={key} className={compact ? 'flex flex-wrap items-start gap-2 border-t border-faint py-2' : 'space-y-2'}>
      <div className={compact ? 'min-w-24 pt-2 text-xs' : ''}>
        <Label htmlFor={id}>{label}{field.required ? ' *' : ''}</Label>
        {optionalText && <span className="ml-1 text-xs text-muted-foreground" id={optionalHintId}>（选填）</span>}
      </div>
      <div className="min-w-0 flex-1 space-y-2">
        {type === 'encounter' || type === 'list<encounter>' ? <><RecordSelectionSummary records={selected}
          max={field.multiple === false || (type === 'encounter' && selected.length < 2) ? 1 : BATCH_OBJECT_MAX}
          showLimit={type === 'list<encounter>' || selected.length > 1}
          onEdit={() => { setPickMany(selected.length > 1); setPickerField(key); }}
          onClear={() => setRecords(key, [])} disabled={disabled} compact={compact} />
          {supportsMany ? <Button type="button" variant="link" size="sm" disabled={disabled}
            onClick={() => { setPickMany(true); setPickerField(key); }}>选择多份病历</Button> : null}</>
          : config.material_policy?.field === key ? <Button type="button" id={id} variant="outline" disabled={disabled}
              onClick={() => setLibraryPicker(true)}>{files.length ? '更换资料' : '选择或上传资料'}</Button>
          : type === 'file' || type === 'list<file>' ? <Input id={id} aria-label={label} type="file" multiple={type === 'list<file>'} disabled={disabled}
            onChange={e => { const added = Array.from(e.target.files || []).map(file => ({ ...localMaterialFile(file), slotKey: key })); onChange(d => ({ ...d, files: [...d.files, ...added] })); e.target.value = ''; }} />
            : field.name_list === true && typeof field.maxLength === 'number' ? <NameListInput id={id} max={field.maxLength}
                describedBy={optionalHintId} value={String(draft.values[key] ?? '')} disabled={disabled} onChange={onValue} />
            : textType === 'textarea' ? <Textarea id={id} rows={4} aria-describedby={optionalHintId} placeholder={placeholder} maxLength={typeof field.maxLength === "number" ? field.maxLength : undefined} value={String(draft.values[key] ?? '')}
                disabled={disabled} onChange={event => onValue(event.target.value)} />
              : ['text', 'string'].includes(textType) ? <Input id={id} aria-describedby={optionalHintId} placeholder={placeholder} maxLength={typeof field.maxLength === "number" ? field.maxLength : undefined} value={String(draft.values[key] ?? '')}
                disabled={disabled} onChange={event => onValue(event.target.value)} />
              : <RunValueInput id={id} field={field} value={draft.values[key]} disabled={disabled} onChange={onValue} />}
        {example ? <p className="text-xs text-muted-foreground">示例：{example}</p> : null}
        {records.length > 1 && draft.batchReadiness?.focus_field_key === key ? <p className="text-xs text-muted-foreground">这段疑点用于所有所选病历。不同病历的内容请分别运行。</p> : null}
        {field.description ? <p className="text-xs text-muted-foreground">{String(field.description)}</p> : null}
        {text && textFields.length === 1 && textFields[0].key === key ? <Button type="button" variant="link" size="sm" disabled={disabled} onClick={() => setValue(key, text)}>将输入文字用于此项</Button> : null}
      </div>
    </div>;
  }
  return <div className="min-w-0 space-y-3" data-testid="skill-run-material-form">
    {table ? <>
      {restore.notice ? <p role="note" className="text-xs text-muted-foreground">{restore.notice}</p> : null}
      {restore.loading ? <p role="status">正在读取上次运行的设置…</p> : <TableReviewPrepare declaredColumns={config.table_columns} requiredGrouping={config.batch_grouping} inputPolicy={config.table_input_policy} skillId={table.skill_id} versionId={table.skill_version_id} canRun={!disabled && config.can_run !== false}
        preparationOnly allowLibrary preselectedFileId={preselectedFileId} restoredMapping={restore.mapping} onPrepared={(value, replacedFileId) => onChange(d => {
          if (!value) return { ...d, preparedTable: null,
            files: replacedFileId ? d.files.filter(f => f.fileId !== replacedFileId) : d.files };
          const { libraryFileName, ...preparedTable } = value;
          const selected = d.files.find(f => f.fileId === value.fileId);
          return { ...d, preparedTable, files: [
            ...d.files.filter(f => f.fileId !== value.fileId && f.fileId !== preselectedFileId && f.fileId !== d.preparedTable?.fileId),
            { fileId: value.fileId, name: '审核表', status: 'readable', source: 'upload', ...selected,
              ...(libraryFileName ? { name: libraryFileName, source: 'library' as const } : {}) },
          ] };
        })} />}
    </> : <div data-testid={flow ? 'workflow-input-fields' : 'general-input-fields'} className="space-y-3">
      <RunInputSections fields={fields} renderField={renderField} enabled={decisionUserFields(fields).length > 0} />
      {!fields.length && !flow && !config.material_policy ? <div><Label htmlFor="general-input-text">输入内容</Label><Textarea id="general-input-text" placeholder="请输入本次要处理的内容" disabled={disabled} value={String(draft.values._text || '')} onChange={e => setValue('_text', e.target.value)} />{text ? <Button type="button" variant="link" disabled={disabled} onClick={() => setValue('_text', text)}>将输入文字用于此项</Button> : null}</div> : null}
      {config.material_policy?.required === false && <p className="text-sm">本次使用能力固定的主资料。</p>}
      {slots.some(s => s.key === '_attachments') ? renderField({ ...slots[0], key: '_attachments', label: '输入文件', type: 'list<file>' }) : null}
      {declaredSlot && !fields.some(f => f.key === declaredSlot.key) ? renderField(declaredSlot) : null}
      {records.length === 1 ? <SupplementaryFilesControl value={draft.supplementary} onChange={supplementary => onChange(d => ({ ...d, supplementary }))} onBusyChange={supplementaryBusy => onChange(d => ({ ...d, supplementaryBusy }))} disabled={disabled} /> : null}
      {!records.length && draft.supplementary.length ? <p className="text-xs text-muted-foreground">已保留 {draft.supplementary.length} 份补充资料，请选择一份病历并重新确认关联。<Button type="button" variant="link" disabled={disabled} onClick={() => onChange(d => ({ ...d, supplementary: [] }))}>清空补充资料</Button></p> : null}
      {records.length > 1 ? <p className="text-xs text-muted-foreground">多份病历将逐份检查，一次最多 {BATCH_OBJECT_MAX} 份。批量不共享补充资料；需共用文件或其它材料时请改为单份。{draft.supplementary.length ? <Button type="button" variant="link" disabled={disabled} onClick={() => onChange(d => ({ ...d, supplementary: [] }))}>清空补充资料</Button> : null}</p> : null}
    </div>}
    {draft.preparing ? <p role="status">正在核对所选材料…</p> : null}
    {files.map((file, index) => <div key={`${file.fileId || file.name}:${index}`} className="flex flex-wrap items-center gap-2 rounded-sm border border-faint bg-surface-raised px-2 py-1 text-xs">
      <File className="size-4 shrink-0" /><span>{file.name} · {file.metadataError || (file.status === 'uploading' ? '上传中' : file.status === 'missing' || file.status === 'failed' ? '不可用' : file.fileId && !file.metadata ? '核对中' : '可读取')}</span>
      {!table && slots.length > 1 ? <label>用于：<select aria-label={`${file.name}用于`} className="rounded-sm border border-input bg-background p-1" disabled={disabled} value={file.slotKey || ''}
        onChange={e => { const slotKey = e.target.value; onChange(d => ({ ...d, files: d.files.map((f, i) => i === index ? { ...f, slotKey } : f) })); }}><option value="">请选择用途</option>{slots.map(s => <option key={String(s.key)} value={String(s.key)}>{String(s.label || s.key)}</option>)}</select></label> : null}
      <button type="button" disabled={disabled} aria-label={`移除材料 ${file.name}`} onClick={() => onChange(d => ({ ...d, files: d.files.filter((_, i) => i !== index), preparedTable: table ? null : d.preparedTable }))}><X className="size-4" /></button>
    </div>)}
    <RecordRefreshNotice results={draft.refreshResults || []} />
    <p role="status" className={validation.ready ? 'text-xs text-success-fg' : 'text-xs text-muted-foreground'}>{materialStatus(validation, records.length)}</p>
    {files.some(f => f.metadataError || f.status === 'missing') || draft.batchReadiness?.ready === false ? <Button type="button" size="sm" variant="link" disabled={disabled} onClick={retry}><RefreshCw className="mr-1 size-3" />重新核对材料</Button> : null}
    {pickerField && !disabled ? <RecordPicker open skillId={config.skill_id} value={draft.recordsByField[pickerField] || []}
      max={fields.find(f => f.key === pickerField)?.multiple === false || (fields.find(f => f.key === pickerField)?.type === 'encounter' && (!pickMany || !canPickMany))
        ? 1 : BATCH_OBJECT_MAX}
      onOpenChange={open => { if (!open) setPickerField(null); }} onConfirm={selected => setRecords(pickerField, selected)} /> : null}
    {libraryPicker && config.material_policy?.field && <LibraryMaterialPicker open extensions={config.material_policy.extensions}
      onClose={() => setLibraryPicker(false)} onSelect={file => onChange(d => ({...d, files: [{fileId: file.file_id,
        name: file.original_name, sizeBytes: file.file_size_bytes, source: 'library', status: 'readable',
        metadata: file, slotKey: config.material_policy?.field || undefined}]}))} />}
  </div>;
}
