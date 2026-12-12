import {
  BATCH_OBJECT_MAX, createBatchCheck, createUnifiedSkillRun, getBatchCheckReadiness,
  getLibraryFile, startTableReview, uploadCaseFiles,
  type ChatRunOrigin, type BatchCheckCreatePayload, type LibraryFile, type PatientRecordRefresh,
  type SkillRunConfigV2, type SkillRunCreatePayload, type TableReviewStartPayload,
} from '@/lib/api';
import { prepareRecordInputs } from '@/lib/patient-record-refresh';
import { decisionUserFields, type GeneralValues } from './GeneralInputFields';
import { hydrateRunPreselection } from './run-preselection';
import type { SelectedRecord } from './RecordPicker';
import { supplementaryRequest, type SupplementarySelection } from './SupplementaryFilesControl';
import { isWorkflowV2RunConfig, workflowV2DefaultValues, workflowV2RunFields, workflowV2RunInput, workflowV2UploadPlan, type WorkflowV2FileSelection } from './workflow-v2-run-form';
import { libraryMaterialIssue } from '@/lib/library-material';

// Older record skills saved the platform's default field name "一次就诊"; readers know it as picking a record.
export function runFieldLabel(field: Record<string, unknown>) {
  const label = String(field.label || field.key);
  return label === '一次就诊' && ['encounter', 'list<encounter>'].includes(String(field.type)) ? '病历' : label;
}

export type MaterialFile = {
  fileId?: string; localFile?: File; name: string; sizeBytes?: number; slotKey?: string;
  status: 'uploading' | 'parsing' | 'readable' | 'searchable' | 'missing' | 'failed';
  source: 'upload' | 'library'; metadata?: LibraryFile; metadataError?: string;
};
export type SkillMaterialDraft = {
  values: GeneralValues; files: MaterialFile[]; recordsByField: Record<string, SelectedRecord[]>;
  preparedTable: { fileId: string; mapping: TableReviewStartPayload['mapping']; materialHash: string } | null;
  supplementary: SupplementarySelection[]; supplementaryBusy?: boolean;
  preparing?: boolean; preparationError?: string; refreshResults?: PatientRecordRefresh[];
  batchReadiness?: { ready: boolean; reason?: string; focus_field_key?: string };
};
export type MaterialValidation = { missing: string[]; errors: string[]; ready: boolean; tableStructureOnly?: boolean; hasTableColumns?: boolean; materialLabel?: string };
export type PreparedLaunch = (
  | { kind: 'general'; payload: SkillRunCreatePayload }
  | { kind: 'record_batch'; payload: BatchCheckCreatePayload }
  | { kind: 'table'; payload: TableReviewStartPayload }) & { refreshResults?: PatientRecordRefresh[]; requestedSkill?: { skill_id: string; skill_version_id: string } };
export const resourceOnly = ({ encounter_id, version_id }: SelectedRecord) => ({ encounter_id, version_id });
export function materialFields(config: SkillRunConfigV2): Record<string, unknown>[] {
  if (config.material_policy?.required === false) return [];
  const raw = config.input_schema?.fields || [];
  return isWorkflowV2RunConfig(config) ? [...workflowV2RunFields(config), ...decisionUserFields(raw)] : raw;
}
/** The declared main-material slot; versions saved before their graph named it still get one. */
export function policySlot(config: SkillRunConfigV2): Record<string, unknown> | null {
  const field = config.material_policy?.required ? config.material_policy.field : undefined;
  if (!field) return null;
  const declared = materialFields(config).find(f => f.key === field);
  return declared ? { ...declared, required: true } : { key: field, label: '主资料', type: 'file', required: true };
}
export function fileSlots(config: SkillRunConfigV2) {
  const policy = policySlot(config);
  const fields = materialFields(config).filter(f => f.type === 'file' || f.type === 'list<file>')
    .map(f => policy && f.key === policy.key ? policy : f);
  if (policy && !fields.some(f => f.key === policy.key)) fields.push(policy);
  if (!fields.length && !config.material_policy && !isWorkflowV2RunConfig(config) && (config.launch_contract?.requires_upload || config.launch_contract?.accepts_file_types?.length))
    return [{ key: '_attachments', label: '输入文件', type: 'list<file>', required: Boolean(config.launch_contract.requires_upload) }];
  return fields;
}
export function tableTarget(config: SkillRunConfigV2) {
  return config.table_review_profile === 'user_table_review/v1'
    ? { skill_id: config.skill_id, skill_version_id: config.selected_version_id || '' } : config.table_batch_entry;
}
export function batchRecords(config: SkillRunConfigV2, draft: SkillMaterialDraft) {
  if (isWorkflowV2RunConfig(config)) return [];
  const fields = materialFields(config).filter(f => f.type === 'encounter' || f.type === 'list<encounter>');
  return fields.length === 1 && fields[0].type === 'encounter' ? draft.recordsByField[String(fields[0].key)] || [] : [];
}
export function newSkillMaterialDraft(config: SkillRunConfigV2): SkillMaterialDraft {
  const fields = materialFields(config);
  const values = isWorkflowV2RunConfig(config) ? workflowV2DefaultValues(workflowV2RunFields(config))
    : Object.fromEntries(fields.filter(f => f.type !== 'switch' || typeof f.defaultValue === 'boolean')
      .map(f => [String(f.key), f.type === 'switch' ? Boolean(f.defaultValue) : String(f.defaultValue ?? '')]));
  return { values, files: [], recordsByField: {}, preparedTable: null, supplementary: [] };
}
/** Type/slot matching only; never infer a file's purpose from its name or content. */
export function assignMaterialFiles(config: SkillRunConfigV2, files: MaterialFile[]): MaterialFile[] {
  const slots = fileSlots(config);
  return files.map(file => ({ ...file, slotKey: slots.length === 1 ? String(slots[0].key) : slots.some(s => s.key === file.slotKey) ? file.slotKey : undefined }));
}
export function materialFromMetadata(file: MaterialFile, metadata: LibraryFile): MaterialFile {
  if (metadata.file_id !== file.fileId || typeof metadata.original_name !== 'string' || !metadata.original_name.trim() || (!Number.isFinite(metadata.file_size_bytes) || metadata.file_size_bytes < 0)) return { ...file, metadata: undefined, metadataError: '文件元数据不完整，请重试', status: 'failed' };
  const available = metadata.lifecycle_status === 'active' && metadata.storage_status === 'available' && metadata.stored_file_exists !== false;
  return { ...file, name: metadata.original_name, sizeBytes: metadata.file_size_bytes, metadata,
    metadataError: undefined, status: available ? metadata.is_searchable ? 'searchable' : 'readable' : 'missing' };
}
export function localMaterialFile(file: File): MaterialFile { return { localFile: file, name: file.name, sizeBytes: file.size, status: 'readable', source: 'upload' }; }
export async function readMaterialFile(file: MaterialFile): Promise<MaterialFile> {
  if (!file.fileId) return file;
  try { return materialFromMetadata(file, await getLibraryFile(file.fileId)); }
  catch { return { ...file, metadata: undefined, metadataError: '文件不可访问或已丢失，请重试', status: 'failed' }; }
}
export function validateSkillMaterials(config: SkillRunConfigV2, draft: SkillMaterialDraft): MaterialValidation {
  const missing: string[] = [], errors: string[] = [];
  const fields = materialFields(config), slots = fileSlots(config), files = assignMaterialFiles(config, draft.files);
  const records = batchRecords(config, draft), batch = records.length > 1;
  const flow = isWorkflowV2RunConfig(config), table = tableTarget(config);
  if (!config.selected_version_id) errors.push('请先选择可运行版本');
  if (config.can_run === false) errors.push(config.block_message || config.block_reason || '当前技能不能运行');
  if (draft.preparing) errors.push('正在核对材料');
  if (draft.preparationError) errors.push(draft.preparationError);
  if (draft.refreshResults?.some(r => r.status === 'updated')) errors.push('病历有更新，请重新核对版本');
  if (draft.supplementary.length && records.length !== 1) errors.push('补充资料仅支持一份病历，请选择单份病历或清空补充资料');
  if (draft.supplementaryBusy) errors.push('补充资料正在上传');
  try { supplementaryRequest(draft.supplementary); } catch (error) { errors.push((error as Error).message); }
  if (table && files.length > 1) errors.push('表格一次只能选择一个文件，请移除多余文件');
  if (table) { if (!draft.preparedTable?.materialHash) missing.push('表格预览与列对应确认'); else if (!draft.files.some(f => f.fileId === draft.preparedTable?.fileId)) errors.push('表格文件尚未核对'); }
  else {
    for (const field of fields) {
      const key = String(field.key), label = runFieldLabel(field), type = String(field.type);
      if (type === 'file' || type === 'list<file>') continue;
      if (type === 'encounter' || type === 'list<encounter>') {
        const selected = draft.recordsByField[key] || [];
        if (field.required && !selected.length) missing.push(label);
        const allowsBatch = !flow && records === draft.recordsByField[key];
        if (type === 'encounter' && !allowsBatch && selected.length > 1) errors.push(`${label}只能选择一份病历`);
        if (selected.length > BATCH_OBJECT_MAX) errors.push(`${label}最多 ${BATCH_OBJECT_MAX} 份`);
        if (new Set(selected.map(r => r.encounter_id)).size !== selected.length) errors.push(`${label}不能重复选择同一就诊`);
        if (selected.some(r => !r.version_id || !(r.runReady ?? r.record?.default_run_ready))) errors.push(`${label}尚未就绪，请重新选择固定版本`);
        continue;
      }
      const value = draft.values[key], text = String(value ?? '').trim();
      // Preserve the formal page's attachment-only general input contract.
      const attachmentOnly = !flow && !fields.some(f => f.type === 'encounter') && files.length && config.launch_contract?.accepts_file_types?.length;
      if (field.required && type !== 'switch' && !(flow && type === 'boolean') && !text && !attachmentOnly) missing.push(label);
      if (type === 'number' && text && !Number.isFinite(Number(text))) errors.push(`${label}须为有效数字`);
      const length = String(value ?? '').length;
      // A pasted name list is kept whole on the page and refused here, never cut.
      if (typeof field.maxLength === 'number' && length > field.maxLength) errors.push(`${label}超过 ${field.maxLength} 字（现在 ${length} 字），请删减`);
      if (['enum', 'select'].includes(String(field.format || type)) && text) {
        const options = Array.isArray(field.options) ? field.options : [];
        if (!options.some(o => String(typeof o === 'object' && o ? o.value : o) === text)) errors.push(`${label}请选择有效选项`);
      }
    }
    for (const slot of slots) {
      const selected = files.filter(f => f.slotKey === slot.key), label = String(slot.label || slot.key);
      if (slot.required && !selected.length) missing.push(label);
      if (slot.type === 'file' && selected.length > 1) errors.push(`${label}只能放一个文件，请移除多余文件或更改用途`);
    }
    if (!fields.length && !flow && !config.material_policy && !String(draft.values._text || '').trim() && !files.length) missing.push('运行内容或输入文件');
    if (!config.material_policy && config.launch_contract?.requires_upload && !files.length) missing.push('输入文件');
    if (batch) {
      if (draft.supplementary.length || files.length || fields.some(f => !['encounter', 'list<encounter>'].includes(String(f.type)) && (f.key !== (draft.batchReadiness?.focus_field_key || 'focus') || f.required) && !f.decision_input && (f.required || String(draft.values[String(f.key)] ?? '').trim())))
        errors.push('多份病历只支持逐份使用病历本身的材料；请清空补充资料，或选择一份病历填写其它输入');
      if (!draft.batchReadiness?.ready) errors.push(draft.batchReadiness?.reason || '正在核对批量运行是否可用');
    }
  }
  for (const file of files) {
    if (!table && !file.slotKey) errors.push(`${file.name}请选择文件用途${!slots.length ? '：此技能没有文件项，请移除或显式添加为补充资料' : ''}`);
    if (file.status === 'uploading') errors.push(`${file.name}正在上传`);
    if (['missing', 'failed'].includes(file.status)) errors.push(`${file.name}：${file.metadataError || '文件已丢失或不可用'}`);
    if (file.fileId && (!file.metadata || !Number.isFinite(file.sizeBytes))) errors.push(`${file.name}的元数据待核对`);
    if (!file.fileId && !file.localFile) errors.push(`${file.name}没有可用文件`);
    if (config.material_policy) {
      if (!file.fileId || !file.metadata) errors.push('请从资料库选择可读取的主资料');
      else if (config.material_policy.required) {
        const issue = libraryMaterialIssue(file.metadata, config.material_policy.extensions);
        if (issue) errors.push(`${file.name}：${issue}`);
      }
    }
    const contract = config.launch_contract;
    const ext = file.name.split('.').pop()?.toLowerCase() || '';
    if (contract?.accepts_file_types?.length && !contract.accepts_file_types.some(t => t.replace(/^\./, '').toLowerCase() === ext)) errors.push(`${file.name}类型不符合要求，仅支持 ${contract.accepts_file_types.join('、')}`);
    if (contract?.max_file_size_mb && (file.sizeBytes ?? file.localFile?.size ?? 0) > contract.max_file_size_mb * 1024 * 1024) errors.push(`${file.name}不能超过 ${contract.max_file_size_mb} MB`);
  }
  if (config.launch_contract?.max_files_per_run && files.length > config.launch_contract.max_files_per_run) errors.push(`最多上传 ${config.launch_contract.max_files_per_run} 个文件`);
  const inputFields = fields.filter(f => !['file', 'list<file>', 'encounter', 'list<encounter>'].includes(String(f.type)));
  const hasRequired = [...fields, ...slots].some(field => field.required) || Boolean(config.launch_contract?.requires_upload);
  const hasValues = inputFields.some(f => {
    const value = draft.values[String(f.key)];
    return typeof value === 'boolean' || Boolean(value?.trim());
  });
  const materialLabel = hasRequired ? undefined
    : files.length ? '输入文件已就绪' : hasValues || Object.values(draft.recordsByField).some(rows => rows.length)
      ? '运行材料已就绪' : fields.length || slots.length ? '尚未填写选填材料' : '可以开始运行';
  return { missing: [...new Set(missing)], errors: [...new Set(errors)], ready: !missing.length && !errors.length,
    materialLabel, ...(table ? { tableStructureOnly: true, hasTableColumns: Boolean(config.table_columns?.length) } : {}) };
}
export function materialStatus(validation: MaterialValidation, count = 0) {
  return validation.ready && validation.tableStructureOnly ? (validation.hasTableColumns
    ? '表格结构已核对；请对照用法说明确认所需信息。' : '表格结构已核对；本技能未声明必要列，尚未核对所需信息是否齐全。')
    : validation.ready ? `${validation.materialLabel || '✓ 必填已齐'}${count > 1 ? ` · ${count} 份病历将逐份检查` : ''}`
    : [validation.missing.length ? `还缺：${validation.missing.join('、')}` : '', ...validation.errors].filter(Boolean).join('；');
}
export class MaterialPreparationError extends Error {
  constructor(message: string, public refreshResults: PatientRecordRefresh[] = [], public materialDraft?: SkillMaterialDraft) { super(message); }
}
const defaultDependencies = { uploadCaseFiles, getBatchCheckReadiness, hydrateRunPreselection, prepareRecordInputs, readMaterialFile };
/** Shared preparation rechecks mutable host state; it never creates a run. */
export async function prepareSkillLaunch(config: SkillRunConfigV2, draft: SkillMaterialDraft, dependencies: Partial<typeof defaultDependencies> = {}): Promise<PreparedLaunch> {
  const deps = { ...defaultDependencies, ...dependencies };
  const fail = (value: SkillMaterialDraft) => { const result = validateSkillMaterials(config, value); if (!result.ready) throw new MaterialPreparationError(materialStatus(result), value.refreshResults, value); };
  fail(draft);
  const checked = { ...draft, files: await Promise.all(draft.files.map(deps.readMaterialFile)), recordsByField: { ...draft.recordsByField } };
  try { for (const [key, rows] of Object.entries(checked.recordsByField)) checked.recordsByField[key] = await deps.hydrateRunPreselection(rows.map(resourceOnly), config.skill_id); }
  catch (reason) { checked.preparationError = reason instanceof Error ? reason.message : '病历状态已变化，请重新选择'; fail(checked); }
  const records = batchRecords(config, checked);
  if (records.length > 1) {
    try { checked.batchReadiness = await deps.getBatchCheckReadiness(config.skill_id, config.selected_version_id!); }
    catch { checked.batchReadiness = { ready: false, reason: '批量可用性读取失败，请重试' }; }
  }
  fail(checked);
  const table = tableTarget(config);
  if (table) { const prepared = checked.preparedTable!; return { kind: 'table', ...(table.skill_id !== config.skill_id || table.skill_version_id !== config.selected_version_id ? { requestedSkill: { skill_id: config.skill_id, skill_version_id: config.selected_version_id! } } : {}), payload: { ...table, file_id: prepared.fileId, mapping: prepared.mapping, material_hash: prepared.materialHash } }; }
  const fields = materialFields(config), flow = isWorkflowV2RunConfig(config);
  const refreshRecords = async () => {
    const results = await deps.prepareRecordInputs(checked.recordsByField);
    if (results.some(r => r.status === 'updated')) throw new MaterialPreparationError('病历有更新，请重新核对版本', results);
    return results;
  };
  if (records.length > 1) return { kind: 'record_batch', payload: { skill_id: config.skill_id, skill_version_id: config.selected_version_id!, encounters: records.map(resourceOnly), focus: String(checked.values[checked.batchReadiness?.focus_field_key || 'focus'] || ''), general_input: Object.fromEntries(decisionUserFields(fields).filter(f => String(checked.values[String(f.key)] ?? '').trim()).map(f => [String(f.key), checked.values[String(f.key)]])) }, refreshResults: [] };
  const files = assignMaterialFiles(config, checked.files);
  const uploaded = new Map<MaterialFile, string>();
  let general: Record<string, unknown> = {};
  if (flow) {
    const workflowFiles: WorkflowV2FileSelection = Object.fromEntries(fileSlots(config).map(slot => [String(slot.key), files.filter(f => f.slotKey === slot.key)]));
    const flowFields = workflowV2RunFields(config);
    const plan = workflowV2UploadPlan(flowFields, workflowFiles);
    const ids = plan.files.length ? await deps.uploadCaseFiles(plan.files) : [];
    if (ids.length !== plan.files.length) throw Error('文件上传未完成');
    let cursor = 0;
    for (const slot of fileSlots(config)) for (const file of files.filter(f => f.slotKey === slot.key)) uploaded.set(file, file.fileId || ids[cursor++]);
    const resources = Object.fromEntries(fields.filter(f => f.type === 'encounter' || f.type === 'list<encounter>').map(f => {
      const rows = (checked.recordsByField[String(f.key)] || []).map(resourceOnly);
      return [String(f.key), f.type === 'encounter' ? rows[0] || null : rows];
    }));
    general = workflowV2RunInput(flowFields, Object.fromEntries(Object.entries(checked.values).map(([k, v]) => [k, String(v)])), workflowFiles, ids, resources);
    for (const field of decisionUserFields(fields)) if (String(checked.values[String(field.key)] ?? '').trim()) general[String(field.key)] = checked.values[String(field.key)];
  } else {
    for (const slot of fileSlots(config)) {
      const chosen = files.filter(f => f.slotKey === slot.key), locals = chosen.filter(f => !f.fileId);
      const ids = locals.length ? await deps.uploadCaseFiles(locals.map(f => f.localFile!)) : [];
      if (ids.length !== locals.length) throw Error('文件上传未完成');
      let cursor = 0;
      for (const file of chosen) uploaded.set(file, file.fileId || ids[cursor++]);
    }
    for (const field of fields) {
      const key = String(field.key), type = String(field.type), value = checked.values[key];
      if (type === 'encounter' || type === 'list<encounter>') { const rows = (checked.recordsByField[key] || []).map(resourceOnly); if (rows.length || type === 'list<encounter>') general[key] = type === 'encounter' ? rows[0] : rows; }
      else if (type === 'file' || type === 'list<file>') { const ids = files.filter(f => f.slotKey === key).map(f => uploaded.get(f)!); if (ids.length) general[key] = type === 'file' ? ids[0] : ids; }
      else if (type === 'switch') general[key] = Boolean(value);
      else if (String(value ?? '').trim()) general[key] = field.decision_input ? value : String(value).trim();
    }
  }
  const inputFiles = [...new Set([...files.filter(f => f.fileId).map(f => f.fileId!), ...uploaded.values()])];
  const refresh = await refreshRecords();
  return { kind: 'general', payload: { skill_id: config.skill_id, skill_version_id: config.selected_version_id || undefined,
    general_input: Object.keys(general).length ? general : undefined,
    input_text: !config.material_policy && !fields.length && !flow ? String(checked.values._text || '').trim() || undefined : undefined,
    input_files: inputFiles.length ? inputFiles : undefined,
    supplementary_files: fields.some(f => f.type === 'encounter') && !flow ? supplementaryRequest(checked.supplementary) : undefined,
    runtime_options: { safe_mode: false, options: {} } }, refreshResults: refresh };
}
export async function launchPreparedSkillRun(launch: PreparedLaunch, chatOrigin?: ChatRunOrigin): Promise<{ run_id: string }> {
  const origin = chatOrigin ? { chat_origin: { ...chatOrigin, ...(launch.requestedSkill ? { requested_skill_id: launch.requestedSkill.skill_id, requested_version_id: launch.requestedSkill.skill_version_id } : {}) } } : {};
  if (launch.kind === 'table') return startTableReview({ ...launch.payload, ...origin });
  if (launch.kind === 'record_batch') return createBatchCheck({ ...launch.payload, ...origin });
  return createUnifiedSkillRun({ ...launch.payload, ...origin });
}
