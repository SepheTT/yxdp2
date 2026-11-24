import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { ComposerSkill } from './composer-state';
import type { SkillRunConfigV2 } from '@/lib/api';
const api = require('@/lib/api');
const reads: Array<[string, string | undefined]> = [];
let latest = 'v1';
let wrongVersion = false;
const encounter = { encounter_id: 'e', display_summary: '合成病历', default_readable_version_id: 'newer', default_run_ready: true, identifier_summary: [], version_count: 2 };
mock('@/lib/api', { ...api,
  getSkillRunConfigV2: async (id: string, version?: string) => { reads.push([id,version]); return { skill_id: id, skill_name: id, skill_scope: 'general', runtime_adapter: 'deep_agent', preferred_entry_shell: null, launch_contract: { mode: 'chat' }, selected_version_id: wrongVersion ? 'unexpected-v2' : version || latest, selected_version_published: true, can_run: true, description: '处理材料', input_schema: { fields: id === 'files' ? [{ key:'a', label:'材料甲', type:'file', required:true },{key:'b',label:'材料乙',type:'list<file>'}] : [{key:'record',label:'病历',type:id==='list'?'list<encounter>':'encounter',required:true}] }, ...(id==='list'?{workflow_format:'general_workflow_v2'}:{}) }; },
  getLibraryFile: async (id:string) => ({ file_id:id, original_name:'带入.pdf',file_size_bytes:2,lifecycle_status:'active',storage_status:'available',stored_file_exists:true }),
  listRunnableEncounters: async () => ({items:[encounter],total:1}),
  listPatientRecordEncounterVersions: async () => ({ items:[{version_id:'old-fixed',status:'active',processing:{classification:{run_ready:true}}},{version_id:'newer',status:'active',processing:{classification:{run_ready:true}}}] }),
});
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { useComposerMaterials, SkillMaterialChecklist, PendingComposerMaterials } = require('./SkillMaterialChecklist') as typeof import('./SkillMaterialChecklist');
const { newSkillMaterialDraft } = require('../skill-run/skill-run-launch') as typeof import('../skill-run/skill-run-launch');

function publishedConfig(overrides: Partial<SkillRunConfigV2> = {}): SkillRunConfigV2 {
  return {
    skill_id: 'published-skill', skill_name: '围手术期抗菌药物预防用药检查（单份住院病历）',
    skill_code: 'published', skill_category: 'general', skill_scope: 'general',
    execution_profile: 'general_flexible', runtime_adapter: 'deep_agent', runtime_mode: 'deep_agent',
    selected_version_id: 'published-v1', selected_version_published: true, can_run: true,
    preferred_entry_shell: null, skill_config_json: {}, output_schema_json: {},
    launch_contract: { mode: 'chat', result_surface: 'chat_session', entry_label: '开始运行',
      supports_inline_edit: false, export_formats: [], history_mode: 'session' },
    input_schema: { fields: [
      { key: 'encounter', label: '住院病历', type: 'encounter', required: true },
      { key: 'focus_scope', label: '关注范围', type: 'text' },
    ] },
    ...overrides,
  };
}
function renderChecklist(config: SkillRunConfigV2) {
  render(<SkillMaterialChecklist skill={{ skillId: config.skill_id, name: config.skill_name, source: 'menu' }}
    config={config} draft={newSkillMaterialDraft(config)} onChange={() => {}} loading={false} error=""
    onRetry={() => {}} onCancel={() => {}} disabled={false} text="" />);
}
let snapshot: ReturnType<typeof useComposerMaterials>;
function Harness({ record = false }: {record?:boolean}) {
  const [skill,setSkill]=React.useState<ComposerSkill|null>(null),[text,setText]=React.useState('  用户的原话  ');
  const [pending,setPending]=React.useState<import('./PatientRecordPicker').PendingRecordSelection|null>(record?{encounterId:'e',versionId:'old-fixed',label:'旧的固定版本'}:null);
  const files = React.useMemo(()=>record?[]:[{file_id:'file-id',original_name:'带入.pdf'}] as import('./ReferencedFileChips').ReferencedFile[],[]);
  const materials=useComposerMaterials(skill,[],files,pending,()=>setPending(null));snapshot=materials;
  return <><textarea aria-label="用户原文" value={text} onChange={e=>setText(e.target.value)}/>
    {['single','list','files'].map(id=><button key={id} onClick={()=>setSkill({skillId:id,name:id,source:'menu'})}>选择{id}</button>)}
    {skill ? <SkillMaterialChecklist key={skill.skillId} skill={skill} {...materials} onChange={materials.setDraft} onRetry={materials.retry} onCancel={()=>setSkill(null)} text={text} disabled={false} pendingRecords={materials.pendingRecords} onRemovePending={()=>materials.setPendingRecords([])}/>
      : <PendingComposerMaterials records={materials.pendingRecords} files={materials.extraFiles} disabled={false} onClearRecords={()=>materials.setPendingRecords([])} onRemoveFile={()=>{}}/>}
  </>;
}
afterEach(()=>{cleanup();reads.length=0;latest='v1';wrongVersion=false;});
for (const shell of [null, 'chat'] as const) {
  test(`真实病历配置 mode=chat、general、deep_agent、shell=${shell} 显示材料清单`, () => {
    renderChecklist(publishedConfig({ preferred_entry_shell: shell }));
    assert.ok(screen.getByTestId('skill-run-material-form'));
    assert.ok(screen.getByRole('button', { name: '选择病历' }));
    assert.ok(screen.getByLabelText('关注范围'));
    assert.equal(screen.queryByText(/这项能力使用专用运行入口/), null);
  });
}
for (const compact of [false, true]) test(`only a multi-record field shows the limit (compact=${compact})`, () => {
  const { SkillRunMaterialForm } = require('../skill-run/SkillRunMaterialForm') as typeof import('../skill-run/SkillRunMaterialForm');
  for (const type of ['encounter', 'list<encounter>']) {
    const config = publishedConfig({ input_schema: { fields: [{ key: 'record', label: '一次就诊', type, required: true }] } });
    const view = render(<SkillRunMaterialForm config={config} draft={newSkillMaterialDraft(config)} onChange={() => {}} compact={compact} />);
    assert.equal(Boolean(view.queryByText(/最多 300 份/)), type === 'list<encounter>');
    cleanup();
  }
});

test('a record draft explains sending for recommendations and direct menu selection', () => {
  const { PatientRecordDraftTag } = require('./PatientRecordPicker') as typeof import('./PatientRecordPicker');
  render(<PatientRecordDraftTag record={{ encounterId: 'e', versionId: 'v', label: '合成病历' }} disabled={false} onRemove={() => {}} />);
  assert.ok(screen.getByText('发送后会推荐能处理这份病历的技能，也可从“技能”菜单直接选。'));
  assert.equal(screen.queryByText(/请先选技能并打开运行页处理/), null);
});
for (const entry of ['wrapper', 'table', 'file-fields'] as const) {
  test(`真实 file+mapping 配置 mode=chat 的 ${entry} 显示材料清单`, () => {
    renderChecklist(publishedConfig({ skill_name: '表格技能', input_schema: { fields: [
      { key: 'file', label: '表格文件', type: 'file', required: true },
      { key: 'mapping', label: '列对应', type: 'text', required: true },
    ] }, ...(entry === 'wrapper' ? { table_batch_entry: { skill_id: 'table-batch', skill_version_id: 'table-v1' } }
      : entry === 'table' ? { table_review_profile: 'user_table_review/v1' } : {}) }));
    assert.ok(screen.getByTestId('skill-run-material-form'));
    if (entry === 'file-fields') {
      assert.ok(screen.getByLabelText('表格文件'));
      assert.ok(screen.getByLabelText(/列对应/));
    } else {
      assert.ok(screen.getByTestId('table-review-prepare'));
      assert.ok(screen.getByLabelText('上传审核表'));
    }
    assert.equal(screen.queryByText(/这项能力使用专用运行入口/), null);
  });
}
for (const overrides of [{ preferred_entry_shell: 'case_workspace' }, { skill_scope: 'case' }] as const) {
  test(`专用入口 ${JSON.stringify(overrides)} 与运行页判定一致`, () => {
    renderChecklist(publishedConfig(overrides));
    assert.ok(screen.getByText(/这项能力使用专用运行入口/));
    assert.equal(screen.queryByTestId('skill-run-material-form'), null);
  });
}
test('固定病历归入对应项，取消回草稿，再选 list 保持原版本与列表',async()=>{
  render(<Harness record/>);fireEvent.click(screen.getByText('选择single'));
  await waitFor(()=>assert.equal(snapshot.draft.recordsByField.record?.[0]?.version_id,'old-fixed'));
  assert.equal(snapshot.draft.recordsByField.record.length,1);
  assert.equal((screen.getByLabelText('用户原文') as HTMLTextAreaElement).value,'  用户的原话  ');
  fireEvent.click(screen.getByRole('button',{name:'取消选择 single'}));
  await waitFor(()=>assert.equal(snapshot.pendingRecords[0]?.version_id,'old-fixed'));
  assert.ok(screen.getByRole('button',{name:'打开病历问答'}));
  fireEvent.click(screen.getByText('选择list'));
  await waitFor(()=>assert.equal(snapshot.draft.recordsByField.record?.[0]?.version_id,'old-fixed'));
  assert.equal(Array.isArray(snapshot.draft.recordsByField.record),true);
  assert.equal(snapshot.pendingRecords.length,0);assert.equal((screen.getByLabelText('用户原文') as HTMLTextAreaElement).value,'  用户的原话  ');
});
test('选、取消、换技能保留文件；换技能清除旧槽位与标量值，不猜多槽用途',async()=>{
  render(<Harness/>);fireEvent.click(screen.getByText('选择files'));
  await waitFor(()=>assert.ok(screen.getByLabelText('带入.pdf用于')));
  assert.equal((screen.getByLabelText('带入.pdf用于') as HTMLSelectElement).value,'');
  fireEvent.change(screen.getByLabelText('带入.pdf用于'),{target:{value:'a'}});
  assert.equal(snapshot.draft.files[0].slotKey,'a');
  fireEvent.click(screen.getByRole('button',{name:'取消选择 files'}));
  await waitFor(()=>assert.equal(snapshot.config,null));
  fireEvent.click(screen.getByText('选择files'));
  await waitFor(()=>assert.ok(screen.getByLabelText('带入.pdf用于')));
  assert.equal(snapshot.draft.files[0].slotKey,undefined);
  assert.equal(snapshot.draft.files[0].fileId,'file-id');
  assert.equal((screen.getByLabelText('用户原文') as HTMLTextAreaElement).value,'  用户的原话  ');
});
test('配置重试仍请求已固定版本，不能随发布切换到新版本',async()=>{
  render(<Harness record/>);fireEvent.click(screen.getByText('选择single'));
  await waitFor(()=>assert.equal(snapshot.config?.selected_version_id,'v1'));
  latest='v2';
  await React.act(async()=>snapshot.retry());
  await waitFor(()=>assert.ok(reads.some(([id,version])=>id==='single'&&version==='v1')));
  assert.equal(snapshot.config?.selected_version_id,'v1');
});


test('Host 未兑现固定版本时显示失败，不接受最新版替换',async()=>{
  render(<Harness record/>);fireEvent.click(screen.getByText('选择single'));
  await waitFor(()=>assert.equal(snapshot.config?.selected_version_id,'v1'));
  wrongVersion=true;
  await React.act(async()=>snapshot.retry());
  await waitFor(()=>assert.match(snapshot.error,/所选能力版本不可用/));
  assert.equal(snapshot.config,null);
  assert.equal(screen.queryByRole('button',{name:'打开运行页'}),null);
});
