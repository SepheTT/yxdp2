import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { LibraryFile, PatientRecordRefresh, SkillRunConfigV2 } from '@/lib/api';
import { assignMaterialFiles, MaterialPreparationError, materialStatus, newSkillMaterialDraft, prepareSkillLaunch, validateSkillMaterials, type MaterialFile, type SkillMaterialDraft } from './skill-run-launch';
import type { SelectedRecord } from './RecordPicker';

const config = (fields: Record<string, unknown>[] = [], extra: Partial<SkillRunConfigV2> = {}): SkillRunConfigV2 => ({
  skill_id: 'skill', skill_name: '测试', skill_code: 'test', skill_category: 'general', skill_scope: 'general', selected_version_id: 'pinned-v1', selected_version_published: true,
  input_schema: { fields }, skill_config_json: {}, output_schema_json: {}, can_run: true, ...extra,
});
const record = (id: string): SelectedRecord => ({ encounter_id: id, version_id: `${id}-fixed`, runReady: true, record: { encounter_id: id, default_run_ready: true } as SelectedRecord['record'] });
const metadata = (id = 'existing', name = 'existing.pdf'): LibraryFile => ({ file_id: id, original_name: name, file_size_bytes: 4, lifecycle_status: 'active', storage_status: 'available', stored_file_exists: true } as LibraryFile);
const stored = (slotKey?: string, id = 'existing'): MaterialFile => ({ fileId: id, name: `${id}.pdf`, sizeBytes: 4, slotKey, status: 'readable', source: 'library', metadata: metadata(id) });
const local = (slotKey?: string, name = 'new.pdf'): MaterialFile => ({ localFile: new File(['new'], name), name, sizeBytes: 3, slotKey, status: 'readable', source: 'upload' });
const draft = (c: SkillRunConfigV2, values: Partial<SkillMaterialDraft> = {}): SkillMaterialDraft => ({ ...newSkillMaterialDraft(c), ...values });
const dependencies = {
  readMaterialFile: async (file: MaterialFile) => file,
  hydrateRunPreselection: async (rows: { encounter_id: string; version_id: string }[]) => rows.map(r => ({ ...record(r.encounter_id), ...r })),
  getBatchCheckReadiness: async () => ({ ready: true }),
  prepareRecordInputs: async (): Promise<PatientRecordRefresh[]> => [],
  uploadCaseFiles: async (files: File[]) => files.map(f => `uploaded:${f.name}`),
};
const runtime_options = { safe_mode: false, options: {} };
const general = (payload: Record<string, unknown>) => ({ kind: 'general', payload: { skill_id: 'skill', skill_version_id: 'pinned-v1', general_input: undefined, input_text: undefined, input_files: undefined, supplementary_files: undefined, runtime_options, ...payload }, refreshResults: [] });

// Explicit pre-extraction request fixtures: these assert the old business bodies,
// not a second invocation of the same serializer as an oracle.
const fixtures: Array<{ name: string; c: SkillRunConfigV2; d: Partial<SkillMaterialDraft>; expected: unknown }> = [
  { name: '无 schema 文本', c: config(), d: { values: { _text: '  原文  ' } }, expected: general({ input_text: '原文' }) },
  { name: '一般字段与开关保留类型', c: config([{ key: 'q', type: 'textarea', required: true }, { key: 'yes', type: 'switch' }]), d: { values: { q: '  中文  ', yes: false } }, expected: general({ general_input: { q: '中文', yes: false } }) },
  { name: 'decision 原始值和可选零值', c: config([{ key: 'q', type: 'text', decision_input: 'q' }, { key: 'cost', type: 'number', decision_input: 'cost' }]), d: { values: { q: ' 原文 ', cost: '0' } }, expected: general({ general_input: { q: ' 原文 ', cost: '0' } }) },
  { name: '单文件槽本地上传', c: config([{ key: 'report', type: 'file', required: true }]), d: { files: [local('report')] }, expected: general({ general_input: { report: 'uploaded:new.pdf' }, input_files: ['uploaded:new.pdf'] }) },
  { name: '已有 ID 单槽自动归入', c: config([{ key: 'report', type: 'file', required: true }]), d: { files: [stored()] }, expected: general({ general_input: { report: 'existing' }, input_files: ['existing'] }) },
  { name: '无命名槽合同附件', c: config([{ key: 'notes', type: 'textarea', required: false }], { launch_contract: { accepts_file_types: ['pdf'], requires_upload: true } as never }), d: { files: [local()] }, expected: general({ input_files: ['uploaded:new.pdf'] }) },
  { name: '固定单份病历与关注范围', c: config([{ key: 'encounter', type: 'encounter', required: true }, { key: 'focus', type: 'text' }]), d: { recordsByField: { encounter: [record('e1')] }, values: { focus: ' 留意这里 ' } }, expected: general({ general_input: { encounter: { encounter_id: 'e1', version_id: 'e1-fixed' }, focus: '留意这里' }, supplementary_files: [] }) },
  { name: '工作流标量和 false', c: config([{ key: 'q', type: 'text', required: true }, { key: 'flag', type: 'boolean', required: true }, { key: 'n', type: 'number' }, { key: 'mode', type: 'enum', options: ['甲', '乙'] }], { workflow_format: 'general_workflow_v2' }), d: { values: { q: ' 问题 ', flag: 'false', n: '0', mode: '乙' } }, expected: general({ general_input: { q: '问题', flag: 'false', n: '0', mode: '乙' } }) },
  { name: '工作流单病历保留对象', c: config([{ key: 'patient', type: 'encounter', required: true }], { workflow_format: 'general_workflow_v2' }), d: { recordsByField: { patient: [record('e1')] } }, expected: general({ general_input: { patient: { encounter_id: 'e1', version_id: 'e1-fixed' } } }) },
  { name: '工作流列表保持列表', c: config([{ key: 'patients', type: 'list<encounter>', required: true }], { workflow_format: 'general_workflow_v2' }), d: { recordsByField: { patients: [record('e1'), record('e2')] } }, expected: general({ general_input: { patients: [{ encounter_id: 'e1', version_id: 'e1-fixed' }, { encounter_id: 'e2', version_id: 'e2-fixed' }] } }) },
];
for (const fixture of fixtures) test(`运行页抽取前请求体一致：${fixture.name}`, async () => {
  const input = draft(fixture.c, fixture.d);
  assert.equal(validateSkillMaterials(fixture.c, input).ready, true, materialStatus(validateSkillMaterials(fixture.c, input)));
  assert.deepEqual(await prepareSkillLaunch(fixture.c, input, dependencies), fixture.expected);
});

for (const flow of [false, true]) test(`多命名槽 ID/File 混合与 input_files 去重（workflow=${flow}）`, async () => {
  const c = config([{ key: 'report', type: 'file', required: true }, { key: 'refs', type: 'list<file>' }], flow ? { workflow_format: 'general_workflow_v2' } : {});
  const prepared = await prepareSkillLaunch(c, draft(c, { files: [stored('report'), local('refs'), stored('refs')] }), dependencies);
  assert.equal(prepared.kind, 'general');
  assert.deepEqual(prepared.payload, general({ general_input: { report: 'existing', refs: ['uploaded:new.pdf', 'existing'] }, input_files: ['existing', 'uploaded:new.pdf'] }).payload);
});

test('多病历只走批量 readiness，保留 decision 输入和固定版本', async () => {
  const c = config([{ key: 'record', type: 'encounter', required: true }, { key: 'focus', type: 'text' }, { key: 'choice', type: 'select', decision_input: 'choice', options: ['甲'] }]);
  const d = draft(c, { recordsByField: { record: [record('e1'), record('e2')] }, values: { focus: ' 范围 ', choice: '甲' }, batchReadiness: { ready: true } });
  assert.deepEqual(await prepareSkillLaunch(c, d, dependencies), { kind: 'record_batch', payload: { skill_id: 'skill', skill_version_id: 'pinned-v1', encounters: [{ encounter_id: 'e1', version_id: 'e1-fixed' }, { encounter_id: 'e2', version_id: 'e2-fixed' }], focus: ' 范围 ', general_input: { choice: '甲' } }, refreshResults: [] });
  assert.equal(validateSkillMaterials(c, { ...d, batchReadiness: { ready: false, reason: '没有已发布包装器' } }).ready, false);
  await assert.rejects(prepareSkillLaunch(c, d, { ...dependencies, getBatchCheckReadiness: async () => ({ ready: false, reason: '包装器已撤销' }) }), /包装器已撤销/);
  assert.equal(validateSkillMaterials(c, { ...d, supplementary: [{ file_id: 's', name: '补充', role: 'reference', association_confirmed: false }] }).ready, false);
  assert.equal(validateSkillMaterials(c, { ...d, files: [stored()] }).ready, false);
});

test('批量提交只核对固定版本和可用性，不逐份刷新 HIS；单份继续刷新', async () => {
  const c = config([{ key: 'record', type: 'encounter', required: true }]);
  const refreshed: unknown[] = [], hydrated: unknown[] = [], readiness: string[] = [];
  const deps = { ...dependencies,
    hydrateRunPreselection: async (resources: { encounter_id: string; version_id: string }[]) => { hydrated.push(resources); return dependencies.hydrateRunPreselection(resources); },
    getBatchCheckReadiness: async (skillId: string) => { readiness.push(skillId); return { ready: true }; },
    prepareRecordInputs: async (resources: unknown) => { refreshed.push(resources); return []; },
  };
  const batch = await prepareSkillLaunch(c, draft(c, { recordsByField: { record: [record('e1'), record('e2')] }, batchReadiness: { ready: true } }), deps);
  assert.equal(batch.kind, 'record_batch');
  assert.equal(hydrated.length, 1); assert.deepEqual(readiness, ['skill']);
  assert.equal(refreshed.length, 0, 'HIS refresh belongs to the queued worker for batches');
  await prepareSkillLaunch(c, draft(c, { recordsByField: { record: [record('e1')] } }), deps);
  assert.equal(refreshed.length, 1, 'single-record refresh keeps its existing behavior');
});

test('文件槽 0/1/多槽只按槽映射；单 file 放两份报错', () => {
  const noSlots = config([{ key: 'q', type: 'text' }]);
  assert.equal(validateSkillMaterials(noSlots, draft(noSlots, { files: [local()] })).ready, false);
  const one = config([{ key: 'a', type: 'file', required: true }]);
  assert.equal(assignMaterialFiles(one, [local()])[0].slotKey, 'a');
  assert.match(materialStatus(validateSkillMaterials(one, draft(one, { files: [local(), local()] }))), /只能放一个文件/);
  const many = config([{ key: 'a', type: 'file' }, { key: 'b', type: 'file' }]);
  assert.equal(assignMaterialFiles(many, [local()])[0].slotKey, undefined);
  assert.match(materialStatus(validateSkillMaterials(many, draft(many, { files: [local()] }))), /请选择文件用途/);
});
for (const [name, mutate] of [
  ['缺元数据', (f: MaterialFile) => ({ ...f, metadata: undefined })],
  ['缺大小', (f: MaterialFile) => ({ ...f, sizeBytes: undefined })],
  ['404', (f: MaterialFile) => ({ ...f, status: 'failed' as const, metadataError: '文件不可访问' })],
  ['丢失', (f: MaterialFile) => ({ ...f, status: 'missing' as const })],
  ['上传中', (f: MaterialFile) => ({ ...f, status: 'uploading' as const })],
] as const) test(`${name}阻断 ready 与 prepare`, async () => {
  const c = config([{ key: 'a', type: 'file', required: true }]), d = draft(c, { files: [mutate(stored('a'))] });
  assert.equal(validateSkillMaterials(c, d).ready, false);
  await assert.rejects(prepareSkillLaunch(c, d, dependencies), MaterialPreparationError);
});

test('文件类型、大小、总数量，数字与枚举均参与同一 ready', () => {
  const c = config([{ key: 'docs', type: 'list<file>' }, { key: 'n', label: '数字', type: 'number' }, { key: 'choice', label: '选项', type: 'enum', options: ['甲'] }], { launch_contract: { accepts_file_types: ['pdf'], max_file_size_mb: 1, max_files_per_run: 1 } as never });
  const d = draft(c, { values: { n: 'NaN', choice: '猜测' }, files: [local('docs', 'a.exe'), { ...local('docs'), sizeBytes: 2 * 1024 * 1024 }] });
  const result = validateSkillMaterials(c, d);
  assert.equal(result.ready, false); assert.equal(result.errors.length, 5);
  assert.match(materialStatus(result), /数字须为有效数字.*选项请选择有效选项.*类型不符合.*不能超过.*最多上传/);
});

test('病历 single/list 基数、未就绪与多病历项不自动批量', () => {
  for (const type of ['encounter', 'list<encounter>']) {
    const c = config([{ key: 'p', type, required: true }], { workflow_format: 'general_workflow_v2' });
    assert.equal(validateSkillMaterials(c, draft(c)).ready, false);
    const d = draft(c, { recordsByField: { p: [record('e1'), record('e2')] } });
    assert.equal(validateSkillMaterials(c, d).ready, type === 'list<encounter>');
    assert.equal(validateSkillMaterials(c, { ...d, recordsByField: { p: [{ ...record('e1'), runReady: false }] } }).ready, false);
  }
  const c = config([{ key: 'p1', type: 'encounter' }, { key: 'p2', type: 'encounter' }]);
  assert.equal(validateSkillMaterials(c, draft(c, { recordsByField: { p1: [record('e1'), record('e2')] } })).ready, false);
});

test('updated 停止提交并保留原版本；failed 使用原读取版本并传回提示', async () => {
  const c = config([{ key: 'p', type: 'encounter', required: true }]), d = draft(c, { recordsByField: { p: [record('e1')] } });
  const updated = [{ status: 'updated', version_id: 'new' }] as PatientRecordRefresh[];
  await assert.rejects(prepareSkillLaunch(c, d, { ...dependencies, prepareRecordInputs: async () => updated }), error => error instanceof MaterialPreparationError && error.refreshResults === updated);
  assert.equal(d.recordsByField.p[0].version_id, 'e1-fixed');
  const failed = [{ status: 'failed', version_id: 'e1-fixed' }] as PatientRecordRefresh[];
  const result = await prepareSkillLaunch(c, d, { ...dependencies, prepareRecordInputs: async () => failed });
  assert.deepEqual(result.refreshResults, failed);
  assert.ok(result.kind === 'general');
  assert.deepEqual(result.payload.general_input, { p: { encounter_id: 'e1', version_id: 'e1-fixed' } });
});

test('prepare 复验文件/病历状态变化，阻断上传与运行', async () => {
  const c = config([{ key: 'p', type: 'encounter' }, { key: 'a', type: 'file' }]), d = draft(c, { files: [stored('a')], recordsByField: { p: [record('e1')] } });
  let uploads = 0;
  await assert.rejects(prepareSkillLaunch(c, d, { ...dependencies, readMaterialFile: async f => ({ ...f, status: 'missing' }), uploadCaseFiles: async () => { uploads++; return []; } }), /不可用/);
  await assert.rejects(prepareSkillLaunch(c, d, { ...dependencies, hydrateRunPreselection: async () => { throw Error('固定版本已不可用'); } }), /固定版本已不可用/);
  assert.equal(uploads, 0);
});

test('补充资料关联确认与上传状态先阻断，确认后保留正式请求体', async () => {
  const c = config([{ key: 'p', type: 'encounter' }]);
  const d = draft(c, { recordsByField: { p: [record('e1')] }, supplementary: [{ file_id: 's', name: '补充', role: 'patient_data', association_confirmed: false }] });
  assert.equal(validateSkillMaterials(c, d).ready, false);
  d.supplementary[0].association_confirmed = true;
  assert.equal(validateSkillMaterials(c, { ...d, supplementaryBusy: true }).ready, false);
  const result = await prepareSkillLaunch(c, d, dependencies);
  assert.ok(result.kind === 'general');
  assert.deepEqual(result.payload.supplementary_files, [{ file_id: 's', role: 'patient_data', association_confirmed: true }]);
});

test('表格必须确认 material_hash；目标是固定的 table_batch_entry', async () => {
  const c = config([], { table_batch_entry: { skill_id: 'table-wrapper', skill_version_id: 'wrapper-v1' } });
  const d = draft(c, { files: [stored()], preparedTable: { fileId: 'existing', mapping: { sheet: 'Sheet1' } as never, materialHash: 'hash' } });
  assert.equal(validateSkillMaterials(c, { ...d, preparedTable: null }).ready, false);
  const status = materialStatus(validateSkillMaterials(c, d));
  assert.match(status, /表格结构已核对/);
  assert.match(status, /未声明必要列/);
  assert.doesNotMatch(status, /必填已齐|准备好/);
  assert.deepEqual(await prepareSkillLaunch(c, d, dependencies), { kind: 'table', requestedSkill: { skill_id: 'skill', skill_version_id: 'pinned-v1' }, payload: { skill_id: 'table-wrapper', skill_version_id: 'wrapper-v1', file_id: 'existing', mapping: { sheet: 'Sheet1' }, material_hash: 'hash' } });
});

test('all-optional declarations show a truthful empty state without altering submission', async () => {
  const c = config([{ key: 'notes', type: 'textarea' }, { key: 'flag', type: 'switch' }], {
    launch_contract: { accepts_file_types: ['pdf'] } as never,
  });
  const empty = draft(c, { values: { notes: '  ' } });
  const validation = validateSkillMaterials(c, empty);
  assert.equal(validation.ready, true);
  assert.equal(materialStatus(validation), '尚未填写选填材料');
  const withFalse = draft(c, { values: { notes: '', flag: false } });
  assert.equal(materialStatus(validateSkillMaterials(c, withFalse)), '运行材料已就绪');
  const withFile = draft(c, { files: [stored()] });
  assert.equal(materialStatus(validateSkillMaterials(c, withFile)), '输入文件已就绪');
  assert.equal((await prepareSkillLaunch(c, empty, dependencies)).kind, 'general');
});

test('the published wrapper determines the one shared focus field', async () => {
  const c = config([{ key: 'encounter', type: 'encounter', required: true }, { key: 'focus_scope', type: 'textarea' }]);
  const ready = { ready: true, focus_field_key: 'focus_scope' };
  const d = draft(c, { recordsByField: { encounter: [record('first'), record('second')] },
    values: { focus_scope: '共享合成疑点' }, batchReadiness: ready });
  const launch = await prepareSkillLaunch(c, d, { ...dependencies, getBatchCheckReadiness: async () => ready });
  assert.equal(launch.kind, 'record_batch');
  if (launch.kind === 'record_batch') {
    assert.equal(launch.payload.focus, '共享合成疑点');
    assert.deepEqual(launch.payload.encounters.map(row => row.version_id), ['first-fixed', 'second-fixed']);
  }
  assert.equal(validateSkillMaterials(c, { ...d, batchReadiness: { ready: true } }).ready, false);
});

test('名单字段整段保留，超过上限时阻止开始并说明字数', () => {
  const c = config([{ key: 'ask_00aa11bb', label: '本月重点药品名单', type: 'textarea', required: true, maxLength: 5000, name_list: true, asked_at_run: true }]);
  const pasted = Array.from({ length: 300 }, (_, i) => `药品${i}`).join('\n');
  assert.equal(validateSkillMaterials(c, draft(c, { values: { ask_00aa11bb: pasted } })).ready, true);
  const over = validateSkillMaterials(c, draft(c, { values: { ask_00aa11bb: 'x'.repeat(5001) } }));
  assert.equal(over.ready, false);
  assert.match(materialStatus(over), /本月重点药品名单超过 5000 字（现在 5001 字），请删减/);
});
