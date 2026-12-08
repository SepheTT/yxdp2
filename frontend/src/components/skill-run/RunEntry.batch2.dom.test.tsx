import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { test, afterEach } from 'node:test';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://127.0.0.1/'});
for (const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLSelectElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','File']) Object.defineProperty(globalThis,key,{value:key==='window'?dom.window:(dom.window as any)[key],configurable:true});
Object.assign(globalThis,{React,self:dom.window,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),sessionStorage:dom.window.sessionStorage,
  requestAnimationFrame:(fn:FrameRequestCallback)=>setTimeout(()=>fn(0),0),cancelAnimationFrame:clearTimeout});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const rows = Array.from({length:350},(_,i)=>({encounter_id:`e${i}`,uploaded_by:'u',hospital:'合成医院',source:'合成来源',hospital_values:['合成医院'],source_values:['合成来源'],display_summary:`合成病历${i}`,identifier_summary:[{identifier_type:'medical_record_no',raw_value:`SYN-${i}`}],encounter_time:`2026-10-${String(i%25+1).padStart(2,'0')}`,created_at:'2026-10-01',revision:1,default_readable_version_id:`v${i}`,default_run_ready:i!==1,version_count:1,active_version_count:1,voided_version_count:0,voided:false,latest_skill_run:i===0?{run_id:'old',created_at:'2026-10-20T00:00:00Z',status:'success',conclusion:'部分合理'}:undefined}));
const calls:Array<{name:string;args:any[]}>=[];const pushes:string[]=[];
let config:any;
let recordAvailability:object|null=null;
let actor='member';let startFailure=false;let refreshUpdated=false;let batchFailure=false;
let deferred: ((v:any)=>void)|null=null;
const base={skill_id:'s',skill_name:'合成技能',skill_scope:'general',description:'合成的一句话说明',selected_version_id:'sv',selected_version_label:'package-20261024042033',selected_version_number:3,selected_version_published:true,can_run:true,skill_config_json:{},output_schema_json:{},input_schema:{fields:[{key:'record',label:'病历',type:'encounter',required:true}]}};
const realApi=require('@/lib/api');
mock('@/lib/api',{...realApi,
 listSkills:async()=>[{skill_id:'s',skill_name:'合成技能',runnable_version_id:'sv',runnable_version_label:'package-20261024042033',runnable_version_number:3}],
 getLibraryFile:async(id:string)=>({file_id:id,original_name:id==='chat-file'?'chat.txt':'synthetic.xlsx',file_size_bytes:10,lifecycle_status:'active',storage_status:'available',stored_file_exists:true}),
 getFeatureFlags:async()=>({}),
 listLibraryFiles:async(filters:any)=>{
   calls.push({name:'library',args:[filters]});
   return {total:3,items:['library.csv','replacement.csv','library.pdf'].map(name=>({
     file_id:name,original_name:name,lifecycle_status:'active',storage_status:'available',stored_file_exists:true,
   }))};
 },
 getBatchCheckReadiness:async()=>({ready:true,wrapper_version_id:'wv'}),
 getSkillRunConfigV2:async(...args:any[])=>{calls.push({name:'config',args});return args[2]?.length && recordAvailability ? {...config,...recordAvailability} : config;},getSkillRunsMaintenanceStatus:async()=>null,
 listRunnableEncounters:async(filters:any,options:any={})=>{calls.push({name:'list',args:[filters,options]});
   if(filters.q==='defer')return new Promise(resolve=>{deferred=resolve;});
   let filtered=rows.filter(row=>(!filters.ready_only||row.default_run_ready)&&(!filters.q||row.identifier_summary[0].raw_value.includes(filters.q))&&(!filters.ran||Boolean(row.latest_skill_run)===(filters.ran==='yes')));
   const selectable=filtered.filter(row=>row.default_run_ready);
   const items=options.ids_only?selectable.slice(0,300).map(row=>({encounter_id:row.encounter_id,version_id:row.default_readable_version_id})):filtered.slice(options.offset||0,(options.offset||0)+(options.limit||50));
   return {items,total:filtered.length,selectable_count:selectable.length,returned_count:items.length,location_options:[],organizing_count:1};},
 getPatientRecordEncounter:async(id:string)=>rows.find(row=>row.encounter_id===id),
 listPatientRecordEncounterVersions:async(id:string)=>({items:[{version_id:`v${id.slice(1)}`,status:'active',processing:{classification:{run_ready:true}}}]}),
 refreshPatientRecordBeforeRun:async(version_id:string)=>{calls.push({name:'refresh',args:[version_id]});return {status:refreshUpdated?'updated':'not_needed',version_id,new_version_id:'updated'};},
 createUnifiedSkillRun:async(...args:any[])=>{calls.push({name:'single',args});if(startFailure)throw Error('合成运行错误');return {run_id:'one'};},
 createBatchCheck:async(...args:any[])=>{calls.push({name:'batch',args});if(batchFailure)throw Error('合成网关超时');return {run_id:'many'};},
 uploadCaseFiles:async(...args:any[])=>{calls.push({name:'upload',args});return ['uploaded-file'];},
 uploadFiles:async()=>['table-file'],
 inspectTableReview:async(...args:any[])=>{calls.push({name:'inspect',args});return {sheets:['Sheet1'],columns:[{column:'A',label:'内容'}],fields:{内容:'内容'},mapping:{sheet:'Sheet1',header_rows:[1],data_start_row:2,column_mapping:{内容:'A'},mapping_version:'user-table-coordinates/v1'}};},
 previewTableReview:async(...args:any[])=>{calls.push({name:'preview',args});return {ready:true,counts:{objects:3,rows:3,missing_group_keys:0},material_hash:'frozen-hash',samples:[]};},
 startTableReview:async(...args:any[])=>{calls.push({name:'table',args});return {run_id:'table-run'};},
});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'u',role:actor}})});
mock('next/navigation',{useRouter:()=>({push:(href:string)=>pushes.push(href),replace:()=>{}}),redirect:(href:string)=>{pushes.push(href);}});
mock('@/components/layout/header',{Header:()=>null});mock('@/components/layout/main',{Main:({children}:any)=><main>{children}</main>});
const {render,fireEvent,screen,waitFor,cleanup,act}=require('@testing-library/react') as typeof import('@testing-library/react');
const {UnifiedSkillRunPage}=require('./UnifiedSkillRunPage');const {RecordPicker,RecordSelectionSummary}=require('./RecordPicker');
const {readRunPreselection}=require('./run-preselection');
async function openRun(extra:object={}, initial:object=base){config={...initial};const view=render(<UnifiedSkillRunPage skillId="s" versionId="sv" {...extra}/>);await waitFor(()=>assert.ok(screen.getByText('合成的一句话说明')));return view;}
afterEach(()=>reset());
function reset(){cleanup();calls.length=0;pushes.length=0;sessionStorage.clear();actor='member';refreshUpdated=false;startFailure=false;batchFailure=false;recordAvailability=null;}

test('selected fixed record prerequisites still block shared launch and preserve alternative-version handoff',async()=>{
 recordAvailability={can_run:false,block_reason:'PATIENT_RECORD_FACTS_PAUSED',block_message:'所选病历的事实暂不可用',alternative_versions:[{version_id:'alternative',label:'可用版本'}]};
 await openRun({fixedEncounter:{encounter_id:'e0',version_id:'v0'}});
 await waitFor(()=>assert.match(screen.getByRole('alert').textContent||'',/所选病历的事实暂不可用/));
 assert.ok(calls.some(c=>c.name==='config' && JSON.stringify(c.args[2])==='["v0"]'));
 assert.equal((screen.getByTestId('create-run-button') as HTMLButtonElement).disabled,true);
 const href=screen.getByRole('link',{name:'改用 其他已发布版本'}).getAttribute('href')!;
 const url=new URL(href,'http://localhost');
 assert.equal(url.searchParams.get('skill_version_id'),'alternative');
 assert.equal(url.searchParams.get('encounter_id'),'e0');assert.equal(url.searchParams.get('record_version_id'),'v0');
 // A prerequisite block must still let users correct the material selection.
 fireEvent.click(screen.getByRole('button',{name:'清空'}));
 await waitFor(()=>assert.equal(screen.queryByRole('alert'),null));
 assert.equal(calls.filter(c=>c.name==='single'||c.name==='batch').length,0);
});

test('row/group requirements reach both the formal page and the compact shared material form',async()=>{
 const {SkillRunMaterialForm}=require('./SkillRunMaterialForm');
 const {newSkillMaterialDraft}=require('./skill-run-launch');
 for(const compact of [false,true])for(const grouping of ['row','group']){
  config={...base,table_review_profile:'user_table_review/v1',batch_grouping:grouping,input_schema:{fields:[]}};
  function Harness(){const [draft,setDraft]=React.useState(()=>newSkillMaterialDraft(config));return <SkillRunMaterialForm config={config} draft={draft} onChange={setDraft} compact preselectedFileId="attached"/>;}
  render(compact?<Harness/>:<UnifiedSkillRunPage skillId="s" preselectedFileId="attached"/>);
  await waitFor(()=>assert.ok(screen.getByLabelText('用于合并的编号列')));
  const picker=screen.getByLabelText('用于合并的编号列') as HTMLSelectElement;
  const preview=screen.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement;
  assert.equal(picker.disabled,grouping==='row');assert.equal(picker.value,'');
  assert.equal(preview.disabled,grouping==='group');assert.equal(preview.type,'button');
  if(grouping==='group'){fireEvent.change(picker,{target:{value:'内容'}});assert.equal(preview.disabled,false);}
  assert.equal(calls.filter(c=>c.name==='table').length,0);
  reset();
 }
});

test('record picker: safe filters, page selection, pagination, cancel and latest conclusion',async()=>{
 let confirmed:any[]=[];let closed=false;
 render(<RecordPicker open skillId="s" value={[]} onOpenChange={(v:boolean)=>{closed=!v;}} onConfirm={(v:any[])=>{confirmed=v;}}/>);
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 await waitFor(()=>assert.ok(screen.getByText('另有 1 份病历尚未就绪，准备完成后才能选')));
 assert.equal(calls.filter(c=>c.name==='list').length,1); // counts arrive with the first page
 assert.match(screen.getByRole('table').textContent||'',/已完成/);
 assert.doesNotMatch(screen.getByRole('table').textContent||'',/部分合理|未见问题/);
 assert.match(screen.getByRole('table').textContent||'',/没跑过/);
 fireEvent.click(screen.getByLabelText('全选本页'));assert.ok(screen.getByRole('button',{name:'确定（50 份）'}));
 fireEvent.click(screen.getByRole('button',{name:'下一页'}));await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-51')));
 fireEvent.click(screen.getByRole('button',{name:'上一页'}));await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 assert.equal((screen.getByLabelText('选择病案号 SYN-0') as HTMLInputElement).checked,true);
 fireEvent.click(screen.getByLabelText('只看能运行的'));await waitFor(()=>assert.ok(screen.getByLabelText('病案号 SYN-1 病历还在整理，完成后可运行')));
 assert.equal((screen.getByLabelText('病案号 SYN-1 病历还在整理，完成后可运行') as HTMLInputElement).disabled,true);
 assert.equal(screen.queryByLabelText('医院或来源'),null);
 fireEvent.change(screen.getByLabelText('就诊时间'),{target:{value:'custom'}});
 fireEvent.change(screen.getByLabelText('就诊开始日期'),{target:{value:'2026-01-01'}});fireEvent.change(screen.getByLabelText('就诊结束日期'),{target:{value:'2026-10-26'}});
 fireEvent.change(screen.getByLabelText('这个能力跑过没有'),{target:{value:'yes'}});
 fireEvent.change(screen.getByLabelText('搜索病历'),{target:{value:'SYN-0'}});
 await waitFor(()=>assert.equal(calls.filter(c=>c.name==='list').at(-1)?.args[0].q,'SYN-0'));
 const filters=calls.filter(c=>c.name==='list').at(-1)!.args[0];assert.deepEqual(filters,{skill_id:'s',q:'SYN-0',ready_only:false,ran:'yes',encounter_time_from:'2026-01-01',encounter_time_to:'2026-10-26'});
 fireEvent.click(screen.getByRole('button',{name:'取消'}));assert.ok(screen.getByRole('alertdialog'));fireEvent.click(screen.getByRole('button',{name:'放弃选择'}));assert.equal(closed,true);assert.deepEqual(confirmed,[]);reset();
});

for (const compact of [false, true]) for (const [type, multiple, single] of [
 ['encounter', undefined, true], ['encounter', false, true], ['list<encounter>', false, true], ['list<encounter>', undefined, false],
] as const) test(`shared material form picker: ${type}, multiple=${multiple}, compact=${compact}`, async () => {
 const {SkillRunMaterialForm}=require('./SkillRunMaterialForm');
 const {newSkillMaterialDraft}=require('./skill-run-launch');
 const fieldConfig={...base,input_schema:{fields:[{key:'record',label:'一次就诊',type,required:true,...(multiple===false?{multiple:false}:{})}]}};
 let snapshot:any;
 function Harness(){const [draft,setDraft]=React.useState(()=>newSkillMaterialDraft(fieldConfig));snapshot=draft;return <SkillRunMaterialForm config={fieldConfig} draft={draft} onChange={setDraft} compact={compact}/>;}
 render(<Harness/>); fireEvent.click(screen.getByRole('button',{name:'选择病历'}));
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 assert.equal(Boolean(screen.queryByText('选择一份准备完成的病历。')),single);
 assert.equal(Boolean(screen.queryByText(/一次最多 300 份；只选择准备完成的病历/)),!single);
 assert.equal(Boolean(screen.queryByLabelText('全选本页')),!single);
 assert.equal(Boolean(screen.queryByRole('button',{name:/把筛选出来的.*份全部选上/})),!single);
 fireEvent.click(screen.getByLabelText('选择病案号 SYN-0')); fireEvent.click(screen.getByLabelText('选择病案号 SYN-2'));
 assert.equal((screen.getByLabelText('选择病案号 SYN-0') as HTMLInputElement).checked,!single);
 assert.equal((screen.getByLabelText('选择病案号 SYN-2') as HTMLInputElement).checked,true);
 fireEvent.click(screen.getByRole('button',{name:`确定（${single?1:2} 份）`}));
 assert.deepEqual(snapshot.recordsByField.record.map((r:any)=>r.encounter_id),single?['e2']:['e0','e2']);
 assert.equal(calls.filter(c=>['single','batch','table'].includes(c.name)).length,0);
});

test('single record picker also replaces the previous record when choosing an explicit version', async () => {
 let confirmed:any[]=[];
 render(<RecordPicker open skillId="s" max={1} value={[]} onOpenChange={()=>{}} onConfirm={(v:any[])=>{confirmed=v;}}/>);
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 fireEvent.click(screen.getByLabelText('选择病案号 SYN-0'));
 fireEvent.click(screen.getByRole('button',{name:'为病案号 SYN-2换用这份病历的其他版本'}));
 fireEvent.click(await screen.findByRole('button',{name:'选用这份上传'}));
 assert.equal((screen.getByLabelText('选择病案号 SYN-0') as HTMLInputElement).checked,false);
 fireEvent.click(screen.getByRole('button',{name:'确定（1 份）'}));
 assert.deepEqual(confirmed.map(r=>[r.encounter_id,r.version_id]),[['e2','v2']]);
});

test('ids_only selects 300 with truthful counts, summary stays compact, clear is local until confirm',async()=>{
 let selected:any[]=[];
 render(<RecordPicker open skillId="s" value={[]} onOpenChange={()=>{}} onConfirm={(v:any[])=>{selected=v;}}/>);
 await waitFor(()=>assert.ok(screen.getByRole('button',{name:'把筛选出来的 349 份全部选上'})));
 fireEvent.click(screen.getByRole('button',{name:'把筛选出来的 349 份全部选上'}));
 await waitFor(()=>assert.ok(screen.getByRole('button',{name:'确定（300 份）'})));
 assert.match(document.body.textContent||'',/共匹配 349 份，可运行 349 份，接口返回 300 份/);
 assert.ok(calls.some(c=>c.name==='list'&&c.args[1].ids_only===true));
 fireEvent.click(screen.getByRole('button',{name:'确定（300 份）'}));assert.equal(selected.length,300);cleanup();
 const view=render(<RecordSelectionSummary records={selected} onEdit={()=>{}} onClear={()=>{}}/>);
 assert.match(view.container.textContent||'',/等 300 份/);assert.match(view.container.textContent||'',/其中 1 份这个能力已经跑过，会再跑一次/);
 assert.equal(view.container.querySelectorAll('.rounded-full').length,5);assert.ok(view.getByText('病案号 SYN-0'));assert.doesNotMatch(view.container.textContent||'',/合成医院|合成病历/);reset();
});

test('single and 3-record handoffs keep versions, submit once and navigate; refresh update blocks rerun',async()=>{
 await openRun({fixedEncounter:{encounter_id:'e0',version_id:'v0'}});
 await waitFor(()=>assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,false));
 assert.equal(screen.queryByLabelText('输入内容'),null);assert.equal(screen.queryByText('运行前准备'),null);
 fireEvent.click(screen.getByRole('button',{name:'开始运行'}));fireEvent.click(screen.getByRole('button',{name:/正在创建|开始运行/}));
 await waitFor(()=>assert.deepEqual(pushes,['/skill-runs/one']));assert.equal(calls.filter(c=>c.name==='single').length,1);
 assert.deepEqual(calls.find(c=>c.name==='single')!.args[0].general_input,{record:{encounter_id:'e0',version_id:'v0'}});assert.equal(calls.find(c=>c.name==='single')!.args[0].skill_version_id,'sv');reset();
 sessionStorage.setItem('batch-check-selection:handoff',JSON.stringify([0,2,3].map(i=>({encounter_id:`e${i}`,version_id:`v${i}`}))));
 await openRun({batchSelectionKey:'handoff'});await waitFor(()=>assert.ok(screen.getByRole('button',{name:'开始运行（3 份）'})));
 await waitFor(()=>assert.equal((screen.getByRole('button',{name:'开始运行（3 份）'}) as HTMLButtonElement).disabled,false));
 fireEvent.click(screen.getByRole('button',{name:'开始运行（3 份）'}));await waitFor(()=>assert.ok(pushes.includes('/skill-runs/many')));
 assert.equal(calls.filter(c=>c.name==='single').length,0);assert.equal(calls.find(c=>c.name==='batch')!.args[0].encounters.length,3);assert.equal(calls.find(c=>c.name==='batch')!.args[0].skill_version_id,'sv');reset();
 refreshUpdated=true;await openRun({fixedEncounter:{encounter_id:'e0',version_id:'v0'}});await waitFor(()=>assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,false));
 fireEvent.click(screen.getByRole('button',{name:'开始运行'}));await waitFor(()=>assert.match(document.body.textContent||'',/院内数据有更新/));
 assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,true);assert.equal(calls.filter(c=>c.name==='single').length,0);reset();
});

test('batch queues without frontend HIS refresh and retains retry key until success or content change', async()=>{
 sessionStorage.setItem('batch-check-selection:retry',JSON.stringify([0,2].map(i=>({encounter_id:`e${i}`,version_id:`v${i}`}))));
 await openRun({batchSelectionKey:'retry'}, {...base,input_schema:{fields:[...base.input_schema.fields,{key:'focus',label:'关注范围',type:'text'}]}});
 const button=()=>screen.getByTestId('create-run-button') as HTMLButtonElement;
 await waitFor(()=>assert.equal(button().disabled,false));
 batchFailure=true;fireEvent.click(button());
 await waitFor(()=>assert.match(screen.getByRole('alert').textContent||'',/合成网关超时/));
 const first=calls.filter(c=>c.name==='batch')[0].args[0];
 assert.match(first.client_request_id,/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
 assert.equal(calls.filter(c=>c.name==='refresh').length,0);
 fireEvent.click(button());await waitFor(()=>assert.equal(calls.filter(c=>c.name==='batch').length,2));
 await waitFor(()=>assert.equal(button().disabled,false));
 assert.equal(calls.filter(c=>c.name==='batch')[1].args[0].client_request_id,first.client_request_id);
 fireEvent.change(screen.getByLabelText('关注范围'),{target:{value:'修改后的范围'}});
 fireEvent.click(button());await waitFor(()=>assert.equal(calls.filter(c=>c.name==='batch').length,3));
 await waitFor(()=>assert.equal(button().disabled,false));
 const changed=calls.filter(c=>c.name==='batch')[2].args[0];assert.notEqual(changed.client_request_id,first.client_request_id);
 batchFailure=false;fireEvent.click(button());await waitFor(()=>assert.deepEqual(pushes,['/skill-runs/many']));
 assert.equal(calls.filter(c=>c.name==='batch')[3].args[0].client_request_id,changed.client_request_id);
 await waitFor(()=>assert.equal(button().disabled,false));fireEvent.click(button());
 await waitFor(()=>assert.equal(calls.filter(c=>c.name==='batch').length,5));
 assert.notEqual(calls.filter(c=>c.name==='batch')[4].args[0].client_request_id,changed.client_request_id);
 assert.equal(calls.filter(c=>c.name==='refresh').length,0);
});

test('text, field file and workflow own inputs use the existing run API and navigate',async()=>{
 config={...base,input_schema:{fields:[{key:'question',label:'问题',type:'textarea',required:true}]}};
 render(<UnifiedSkillRunPage skillId="s"/>);await waitFor(()=>assert.ok(screen.getByLabelText('问题 *')));
 assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,true);assert.match(document.body.textContent||'',/还缺：问题/);assert.equal(calls.filter(c=>c.name==='single').length,0);
 fireEvent.change(screen.getByLabelText('问题 *'),{target:{value:'合成文字'}});fireEvent.click(screen.getByRole('button',{name:'开始运行'}));await waitFor(()=>assert.deepEqual(pushes,['/skill-runs/one']));assert.deepEqual(calls.find(c=>c.name==='single')!.args[0].general_input,{question:'合成文字'});reset();
 config={...base,workflow_format:'general_workflow_v2',input_schema:{fields:[{key:'doc',label:'材料',type:'file',required:true}]}};
 render(<UnifiedSkillRunPage skillId="s"/>);await waitFor(()=>assert.ok(screen.getByLabelText('材料 *')));
 fireEvent.change(document.getElementById('workflow-file-doc')!,{target:{files:[new File(['synthetic'],'synthetic.txt')]}});fireEvent.click(screen.getByRole('button',{name:'开始运行'}));await waitFor(()=>assert.ok(pushes.includes('/skill-runs/one')));assert.deepEqual(calls.find(c=>c.name==='single')!.args[0].general_input,{doc:'uploaded-file'});reset();
});

test('decision fields render labels, retain false and zero, omit blanks and reach single and batch payloads', async()=>{
 const fields = [
  {key:'request.kind',label:'类别',type:'select',decision_input:'kind',options:[{value:'opt_1',label:'类别甲'}],description:'选择类别'},
  {key:'flag',label:'是否存在',type:'select',decision_input:'flag',options:[{value:'true',label:'是'},{value:'false',label:'否'}]},
  {key:'cost',label:'费用',type:'number',decision_input:'cost',step:'any'},
  {key:'time',label:'时刻',type:'date',format:'datetime-local',decision_input:'time'},
 {key:'blank',label:'未填写',type:'select',decision_input:'blank',options:[{value:'false',label:'否'}]},
  {key:'indication',label:'主要适应证',type:'text',decision_input:'indication',maxLength:500},
  {key:'blank_text',label:'留空说明',type:'text',decision_input:'blank_text',maxLength:500},
 ];
 for (const mode of ['single','batch','wrapper']) {
  config={...base,...(mode==='wrapper'?{workflow_format:'general_workflow_v2'}:{}),input_schema:{fields:[
   ...(mode==='single'?[]:mode==='batch'?base.input_schema.fields:[{key:'encounters',label:'就诊清单',type:'list<encounter>',required:true}]),...fields]}};
  if(mode!=='single') sessionStorage.setItem('batch-check-selection:decision',JSON.stringify([0,2].map(i=>({encounter_id:`e${i}`,version_id:`v${i}`}))));
  render(<UnifiedSkillRunPage skillId="s" versionId="sv" {...(mode==='single'?{}:{batchSelectionKey:'decision'})}/>);
  await waitFor(()=>assert.ok(screen.getByLabelText('类别')));
  assert.equal((screen.getByLabelText('是否存在') as HTMLSelectElement).value,'');
  assert.equal(screen.getByRole('option',{name:'类别甲'}).getAttribute('value'),'opt_1');
  assert.equal(screen.getByLabelText('时刻').getAttribute('type'),'datetime-local');
  assert.equal(screen.getByLabelText('主要适应证').getAttribute('maxlength'),'500');
  fireEvent.change(screen.getByLabelText('主要适应证'),{target:{value:'  原发性高胆固醇血症（高危）  '}});
  fireEvent.change(screen.getByLabelText('留空说明'),{target:{value:'   '}});
  for(const [label,value] of [['类别','opt_1'],['是否存在','false'],['费用','0'],['时刻','2026-10-30T09:15']]) fireEvent.change(screen.getByLabelText(label),{target:{value}});
  await waitFor(()=>assert.equal((screen.getByTestId('create-run-button') as HTMLButtonElement).disabled,false));
  fireEvent.click(screen.getByTestId('create-run-button'));
  await waitFor(()=>assert.equal(pushes.length,1));
  const input=calls.find(c=>c.name===(mode==='batch'?'batch':'single'))!.args[0].general_input;
  assert.equal(input['request.kind'],'opt_1');assert.equal(input.flag,'false');assert.equal(input.cost,'0');assert.equal(input.time,'2026-10-30T09:15');assert.equal('blank' in input,false);
  assert.equal(input.indication,'  原发性高胆固醇血症（高危）  ');assert.equal('blank_text' in input,false);
  reset();
 }
});

test('table child opens its registered wrapper, confirms hash, invalidates after edit and navigates',async()=>{
 config={...base,table_object_skill:true,table_batch_entry:{skill_id:'wrapper',skill_version_id:'wv'},input_schema:{fields:[{key:'text',label:'旧单张文本',type:'textarea'}]}};
 render(<UnifiedSkillRunPage skillId="s" preselectedFileId="attached"/>);
 await waitFor(()=>assert.ok(screen.getByLabelText('用于合并的编号列')));assert.equal(screen.queryByLabelText('旧单张文本'),null);
 assert.deepEqual(calls.find(c=>c.name==='inspect')!.args[0],{skill_id:'wrapper',skill_version_id:'wv',file_id:'attached'});
 fireEvent.click(screen.getByRole('button',{name:'预览审核对象'}));await waitFor(()=>assert.ok(screen.getByLabelText('我已核对列对应、合并方式和每份材料')));
 fireEvent.click(screen.getByLabelText('我已核对列对应、合并方式和每份材料'));
 assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,false);
 fireEvent.change(screen.getByLabelText('用于合并的编号列'),{target:{value:'内容'}});assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,true);
 fireEvent.click(screen.getByRole('button',{name:'预览审核对象'}));await waitFor(()=>assert.ok(screen.getByLabelText('我已核对列对应、合并方式和每份材料')));fireEvent.click(screen.getByLabelText('我已核对列对应、合并方式和每份材料'));fireEvent.click(screen.getByRole('button',{name:'开始运行'}));
 await waitFor(()=>assert.deepEqual(pushes,['/skill-runs/table-run']));const payload=calls.find(c=>c.name==='table')!.args[0];assert.equal(payload.skill_id,'wrapper');assert.equal(payload.skill_version_id,'wv');assert.equal(payload.file_id,'attached');assert.equal(payload.material_hash,'frozen-hash');assert.equal(payload.mapping.group_key_field,'内容');reset();
});

test('published table runs inspect, preview and submit the selected readable library table',async()=>{
 await openRun({}, {...base,table_review_profile:'user_table_review/v1',input_schema:{fields:[]}});
 assert.ok(screen.getByLabelText('上传审核表'));
 fireEvent.click(screen.getByRole('button',{name:'从资料库选择表格'}));
 const csv = await screen.findByRole('button',{name:/library\.csv/});
 assert.equal((screen.getByRole('button',{name:/library\.pdf/}) as HTMLButtonElement).disabled,true);
 assert.ok(calls.filter(c=>c.name==='library').length);
 assert.ok(calls.filter(c=>c.name==='library').every(c=>c.args[0].authoring_bindable_only===true));
 fireEvent.click(csv);
 fireEvent.click(screen.getByRole('button',{name:'确认附加'}));
 await screen.findByText('已选：library.csv');
 async function confirmPreview() {
   fireEvent.click(screen.getByRole('button',{name:'预览审核对象'}));
   fireEvent.click(await screen.findByLabelText('我已核对列对应、合并方式和每份材料'));
   await waitFor(()=>assert.equal((screen.getByTestId('create-run-button') as HTMLButtonElement).disabled,false));
 }
 await confirmPreview();
 fireEvent.click(screen.getByRole('button',{name:'从资料库选择表格'}));
 fireEvent.click(await screen.findByRole('button',{name:/replacement\.csv/}));
 fireEvent.click(screen.getByRole('button',{name:'确认附加'}));
 await screen.findByText('已选：replacement.csv');
 assert.equal((screen.getByTestId('create-run-button') as HTMLButtonElement).disabled,true);
 await confirmPreview();
 fireEvent.click(screen.getByTestId('create-run-button'));
 await waitFor(()=>assert.deepEqual(pushes,['/skill-runs/table-run']));
 for (const name of ['inspect','preview']) {
   assert.deepEqual(calls.filter(c=>c.name===name).map(c=>c.args[0].file_id), ['library.csv','replacement.csv']);
 }
 assert.equal(calls.find(c=>c.name==='table')?.args[0].file_id,'replacement.csv');
 assert.equal(calls.find(c=>c.name==='table')?.args[0].material_hash,'frozen-hash');
 assert.equal(calls.some(c=>c.name==='upload'),false);
});

test('preselection rejects malformed/over-limit input; permission blocks execution',async()=>{
 sessionStorage.setItem('batch-check-selection:bad',JSON.stringify(Array.from({length:301},()=>({encounter_id:'e',version_id:'v'}))));assert.throws(()=>readRunPreselection(null,'bad'),/最多 300/);
 assert.deepEqual(readRunPreselection({encounter_id:'pinned',version_id:'pv'},'bad'),[{encounter_id:'pinned',version_id:'pv'}]);
 actor='viewer';await openRun();assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,true);assert.match(screen.getByRole('alert').textContent||'',/没有运行权限/);reset();
});


test('run-page handoff keeps attached file and exact version; search helper preserves case/default entries',async()=>{
 config={...base,launch_contract:{accepts_file_types:['txt'],requires_upload:false},input_schema:{fields:[{key:'question',label:'问题',type:'textarea',required:true}]}};
 const {runAgainHref}=require('./runResultActions');
 const again=new URL(runAgainHref({run_id:'prior',skill_id:'s',capability_version_id:'sv',material_file_id:'chat-file'}),'http://localhost');
 render(<UnifiedSkillRunPage skillId="s" versionId={again.searchParams.get('skill_version_id')} preselectedFileId={again.searchParams.get('file_id')}/>);
 await waitFor(()=>assert.match(document.body.textContent||'',/chat.txt · 可读取/));
 fireEvent.click(screen.getByRole('button',{name:'开始运行'}));await waitFor(()=>assert.ok(pushes.includes('/skill-runs/one')));
 const payload=calls.find(c=>c.name==='single')!.args[0];assert.deepEqual(payload.input_files,['chat-file']);assert.equal(payload.skill_version_id,'sv');
 const {getCapabilityHref}=require('@/components/search/useUnifiedSearch');
 assert.equal(getCapabilityHref({skill_id:'s',preferred_entry_shell:'chat',launch_contract:{mode:'chat'}}),'/skills/s/run');
 assert.equal(getCapabilityHref({skill_id:'s',preferred_entry_shell:'case_workspace'}),'/skills/s/case');
 assert.equal(getCapabilityHref({skill_id:'platform-default-agent-chat',preferred_entry_shell:'chat'}),'/chat');reset();
});


test('run header and both record dropdowns use the server ordinal, never the technical label', async()=>{
 await openRun();
 assert.ok(screen.getByText(/^第 3 版$/));
 assert.doesNotMatch(document.body.textContent||'',/package-20261024042033/);
 cleanup();
 const {BatchRecordLaunch}=require('../patient-records/BatchRecordLaunch');
 const {RecordRunEntry}=require('../patient-records/RecordRunSection');
 render(<><BatchRecordLaunch resources={[]}/><RecordRunEntry encounterId="e0" versionId="v0" disabled={false}/></>);
 fireEvent.click(screen.getByRole('button',{name:'运行能力'}));
 await waitFor(()=>assert.equal(screen.getAllByRole('option',{name:'合成技能 · 第 3 版'}).length,2));
 assert.doesNotMatch(document.body.textContent||'',/package-20261024042033/);
});

test('record run step uses the pinned writing intent, while checking keeps its own title', async () => {
  await openRun();
  assert.ok(screen.getByText('选择要检查的病历'));
  cleanup();
  await openRun({}, {...base, skill_config_json: {creation_intent: {kind: 'writing'}}});
  assert.ok(screen.getByText('选择要整理的病历'));
  assert.equal(screen.queryByText('选择要检查的病历'), null);
});

test('record batch capability picker has a neutral visible and accessible label', async () => {
  const {BatchRecordLaunch} = require('../patient-records/BatchRecordLaunch');
  render(<BatchRecordLaunch resources={[]} />);
  await screen.findByRole('option', {name: '合成技能 · 第 3 版'});
  assert.ok(screen.getByRole('combobox', {name: '选择已发布的能力'}));
  assert.ok(screen.getByRole('option', {name: '选择已发布的能力'}));
});

test('description renders Markdown, clamps to three lines and expands only when overflowing',async()=>{
 const {RunDescription}=require('./RunDescription');
 const originalScroll=Object.getOwnPropertyDescriptor(HTMLElement.prototype,'scrollHeight');
 const originalClient=Object.getOwnPropertyDescriptor(HTMLElement.prototype,'clientHeight');
 Object.defineProperty(HTMLElement.prototype,'scrollHeight',{configurable:true,get(){return this.textContent?.includes('长说明')?280:28;}});
 Object.defineProperty(HTMLElement.prototype,'clientHeight',{configurable:true,get(){return 84;}});
 try {
  const view=render(<RunDescription description={'# 角色规范\n**长说明**\n'+ '说明内容。'.repeat(100)}/>);
  const paragraph=view.container.querySelector('.line-clamp-3')!;
  assert.ok(paragraph.querySelector('strong'));
  assert.doesNotMatch(paragraph.textContent||'',/#|\*\*/);
  assert.ok(paragraph.classList.contains('line-clamp-3'));
  const expand=screen.getByRole('button',{name:'展开'});
  assert.equal(expand.getAttribute('aria-expanded'),'false');
  assert.equal(expand.getAttribute('aria-controls'),paragraph.id);
  fireEvent.click(expand);assert.equal(paragraph.classList.contains('line-clamp-3'),false);
  fireEvent.click(screen.getByRole('button',{name:'收起'}));assert.ok(paragraph.classList.contains('line-clamp-3'));
  view.rerender(<RunDescription description="# **一句话说明**"/>);
  assert.equal(screen.queryByRole('button',{name:'展开'}),null);
  assert.equal(paragraph.textContent,'一句话说明');
 } finally {
  if(originalScroll)Object.defineProperty(HTMLElement.prototype,'scrollHeight',originalScroll);else delete (HTMLElement.prototype as any).scrollHeight;
  if(originalClient)Object.defineProperty(HTMLElement.prototype,'clientHeight',originalClient);else delete (HTMLElement.prototype as any).clientHeight;
 }
});

test('picker and summary share date normalisation and retain unknown or invalid dates',async()=>{
 const original=rows.slice(0,4).map(row=>row.encounter_time);
 const dates=['2026-05-17  ','2026年01月29日  ','2026/1/20','日期待核对'];
 dates.forEach((value,i)=>{rows[i].encounter_time=value;});
 try {
  render(<RecordPicker open skillId="s" value={[]} onOpenChange={()=>{}} onConfirm={()=>{}}/>);
  await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
  fireEvent.click(screen.getByLabelText('只看能运行的'));
  await waitFor(()=>assert.ok(screen.getByLabelText('病案号 SYN-1 病历还在整理，完成后可运行')));
  const dateColumn=screen.getByRole<HTMLTableCellElement>('columnheader',{name:'就诊时间'}).cellIndex;
  for(const [i,expected] of ['2026-05-17','2026-01-29','2026-01-20','日期待核对'].entries()){
   const row=screen.getByLabelText(i===1?'病案号 SYN-1 病历还在整理，完成后可运行':`选择病案号 SYN-${i}`).closest('tr')!;
   assert.equal(row.cells[dateColumn].textContent,expected);
  }
  cleanup();
  render(<RecordSelectionSummary records={rows.slice(0,3).map(record=>({encounter_id:record.encounter_id,version_id:record.default_readable_version_id,record}))} onEdit={()=>{}} onClear={()=>{}}/>);
  assert.match(document.body.textContent||'',/就诊时间 2026-01-20 至 2026-05-17/);
  const {encounterDate}=require('@/lib/encounter-date');
  for(const raw of ['2026-02-30','2026年13月01日',' 未知时间 ']) assert.equal(encounterDate(raw),raw);
  assert.equal(encounterDate('2024年2月29日 '),'2024-02-29');
 }finally{original.forEach((value,i)=>{rows[i].encounter_time=value;});}
});

test('picker shows imported visit days and uses the pinned version in the summary', async () => {
 const row=rows[0], other=rows[2];
 const original=row.encounter_time, originalOther=other.encounter_time;
 Object.assign(row,{encounter_time:null,default_visit_date:'2026-02-23'});
 Object.assign(other,{encounter_time:null});
 try {
  render(<RecordPicker open skillId="s" value={[]} onOpenChange={()=>{}} onConfirm={()=>{}}/>);
  await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
  const dateColumn=screen.getByRole<HTMLTableCellElement>('columnheader',{name:'就诊时间'}).cellIndex;
  assert.equal(screen.getByLabelText('选择病案号 SYN-0').closest('tr')!.cells[dateColumn].textContent,'2026-02-23');
  assert.equal(screen.getByLabelText('选择病案号 SYN-2').closest('tr')!.cells[dateColumn].textContent,'未提供');
  cleanup();
  const props={onEdit:()=>{},onClear:()=>{}};
  const current={encounter_id:row.encounter_id,version_id:row.default_readable_version_id,record:row};
  render(<RecordSelectionSummary {...props} records={[current]}/>);
  assert.ok(screen.getByText(/就诊时间 2026-02-23/));
  assert.equal(screen.queryByText(/本次按您选定的版本运行/), null);
  cleanup();
  const pinned={...current,version_id:'different',versionVisitDate:'2026-02-21'};
  const view=render(<RecordSelectionSummary {...props} records={[pinned]}/>);
  assert.ok(screen.getByText(/就诊时间 2026-02-21/));
  assert.equal(screen.queryByText(/2026-02-23/),null);
  view.rerender(<RecordSelectionSummary {...props} records={[{...pinned,versionVisitDate:null}]}/>);
  assert.equal(screen.queryByText(/就诊时间/),null);
 } finally{
  row.encounter_time=original;
  other.encounter_time=originalOther;
  Reflect.deleteProperty(row,'default_visit_date');
 }
});

test('outside clicks preserve draft; Cancel, close and Escape confirm dirty selection',async()=>{
 let closed=0;let confirmed=0;
 render(<RecordPicker open skillId="s" value={[]} onOpenChange={(next:boolean)=>{if(!next)closed++;}} onConfirm={()=>{confirmed++;}}/>);
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 fireEvent.click(screen.getByLabelText('选择病案号 SYN-0'));
 // Radix listens for a pointerdown outside; the overlay must not dismiss.
 fireEvent.pointerDown(document.querySelector('[data-slot="dialog-overlay"]')!,{button:0,pointerType:'mouse'});
 assert.equal(closed,0);assert.equal(screen.queryByRole('alertdialog'),null);
 assert.equal((screen.getByLabelText('选择病案号 SYN-0') as HTMLInputElement).checked,true);
 for(const close of [()=>fireEvent.click(screen.getByRole('button',{name:'取消'})),()=>fireEvent.click(screen.getByRole('button',{name:'关闭'})),()=>fireEvent.keyDown(screen.getByRole('dialog'),{key:'Escape'})]){
  close();await waitFor(()=>assert.ok(screen.getByRole('alertdialog',{name:'放弃这次选择？'})));
  assert.equal(closed,0);fireEvent.click(screen.getByRole('button',{name:'继续选择'}));
  await waitFor(()=>assert.equal(screen.queryByRole('alertdialog'),null));
  assert.equal((screen.getByLabelText('选择病案号 SYN-0') as HTMLInputElement).checked,true);
 }
 fireEvent.click(screen.getByRole('button',{name:'取消'}));fireEvent.click(screen.getByRole('button',{name:'放弃选择'}));
 assert.equal(closed,1);assert.equal(confirmed,0);
 cleanup();closed=0;
 render(<RecordPicker open skillId="s" value={[]} onOpenChange={(next:boolean)=>{if(!next)closed++;}} onConfirm={()=>{}}/>);
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-0')));
 fireEvent.click(screen.getByLabelText('选择病案号 SYN-0'));fireEvent.click(screen.getByLabelText('选择病案号 SYN-0'));
 fireEvent.click(screen.getByRole('button',{name:'取消'}));assert.equal(closed,1);assert.equal(screen.queryByRole('alertdialog'),null);
});

test('historical chat route redirects without API calls and keeps exact and repeated query parameters',()=>{
 const Redirect=require('../../app/skills/[skillId]/chat/page').default;
 render(<Redirect params={{skillId:'s/a'}} searchParams={{skill_version_id:'sv/a',file_id:'f',tag:['甲','乙'],empty:'',missing:undefined}}/>);
 assert.equal(pushes.length,1);const url=new URL(pushes[0],'http://127.0.0.1');
 assert.equal(url.pathname,'/skills/s%2Fa/run');assert.equal(url.searchParams.get('skill_version_id'),'sv/a');
 assert.equal(url.searchParams.get('file_id'),'f');assert.deepEqual(url.searchParams.getAll('tag'),['甲','乙']);
 assert.equal(url.searchParams.get('empty'),'');assert.equal(url.searchParams.has('missing'),false);assert.equal(calls.length,0);
 cleanup();pushes.length=0;render(<Redirect params={{skillId:'s'}}/>);assert.deepEqual(pushes,['/skills/s/run']);
});

test('rerun handoff rejects frozen versions that are no longer runnable without substituting current version',async()=>{
 const {hydrateRunPreselection}=require('./run-preselection') as typeof import('./run-preselection');
 const {prepareRunAgain}=require('./runResultActions') as typeof import('./runResultActions');
 const resources=[{encounter_id:'e0',version_id:'retired-frozen-version'},{encounter_id:'e2',version_id:'v2'}];
 prepareRunAgain({run_id:'parent',material_encounters:resources} as any);
 await openRun({batchSelectionKey:'rerun-parent'});
 await screen.findByText(/预选病历暂不可运行：病历还在整理，完成后可运行，请重新选择病历。/);
 assert.equal((screen.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,true);
 assert.equal(calls.filter(c=>['single','batch'].includes(c.name)).length,0);
 await assert.rejects(hydrateRunPreselection(resources,'s'),/预选病历暂不可运行/);
});

test('replacing a single record preserves supplementary files and requires reconfirming patient data', async()=>{
 const {SkillRunMaterialForm}=require('./SkillRunMaterialForm');
 const {newSkillMaterialDraft,validateSkillMaterials}=require('./skill-run-launch');
 const seed={...newSkillMaterialDraft(base),recordsByField:{record:[{encounter_id:'e0',version_id:'v0',record:rows[0],runReady:true}]},supplementary:[{file_id:'supp',name:'已选补充资料',role:'patient_data',association_confirmed:true}]};
 let current=seed;
 function Harness(){const [draft,setDraft]=React.useState(seed);current=draft;return <SkillRunMaterialForm config={base} draft={draft} onChange={setDraft}/>;}
 render(<Harness/>);
 fireEvent.click(screen.getByRole('button',{name:'查看和修改已选的病历'}));
 await waitFor(()=>assert.ok(screen.getByLabelText('选择病案号 SYN-2')));
 fireEvent.click(screen.getByLabelText('选择病案号 SYN-2'));
 fireEvent.click(screen.getByRole('button',{name:'确定（1 份）'}));
 await waitFor(()=>assert.deepEqual(current.recordsByField.record.map((r:{encounter_id:string})=>r.encounter_id),['e2']));
 assert.equal(current.supplementary[0].file_id,'supp');
 assert.equal(current.supplementary[0].association_confirmed,false);
 assert.equal(validateSkillMaterials(base,current).ready,false);
 assert.match(document.body.textContent||'',/确认/);
});
