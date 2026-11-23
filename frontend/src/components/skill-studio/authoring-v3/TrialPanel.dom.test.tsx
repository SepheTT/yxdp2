import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/'});
for(const key of ['window','self','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','localStorage'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:(fn:()=>void)=>setTimeout(fn,0),cancelAnimationFrame:clearTimeout});
dom.window.HTMLElement.prototype.focus=()=>undefined;
const api=require('@/lib/api');
let status:any=null, detail:any=null, delayed:any=null, runner:any, prepared:any, published=0, recorded:string[]=[];
let inspectCalls:any[]=[], previewCalls:any[]=[], inspectDelay:any=null;
const inspected=()=>({sheets:['表1'],columns:[{column:'A',label:'名称'}],fields:{名称:'名称'},mapping,scopes:[{scope_id:'s1',text:'所有名称',mode:'each'}],tool_inputs:[{tool:'module1',label:'模块一',inputs:[{key:'name',label:'名称',required:true}]}]});
const mapping={sheet:'表1',header_rows:[1],data_start_row:2,column_mapping:{名称:'A'},mapping_version:'user-table-coordinates/v1'};
function report(stage='list'):any { return {schema_version:'check_runner/v1',kind:'trial',stage,
  coverage:{total:6,included:1,by_scope:{s1:1},reference:3,unassigned:['u5'],scope_pending:['u6'],reason_groups:{'作参考':['u2','u3','u4']}},
  groups:[{group_id:'g1',label:'组1',unit_ids:['u1','u2','u3','u4']}],
  units:Array.from({length:6},(_,i)=>({unit_id:`u${i+1}`,group_id:i<4?'g1':null,text:`名称${i+1}`,fields:{名称:`名称${i+1}`},source:{row:i+2},scope_ids:i===0?['s1']:[],reason_label:'作参考',reason:'说明',status:i===5?'pending':'decided',origin:'model'})),
  objects:[],material:{file_id:'file1',file_hash:'hash1',mapping_hash:'mapping1',scope_decl_hash:'scope1'},list_run_id:'list1'}; }
function snapshot(value=report(), id='list1'):any {return {run_id:id,skill_id:'skill1',skill_version_id:'version1',run_purpose:'studio_eval',status:'success',output_object:value,artifacts:[],warnings:[]};}
const real={...api};
mock('@/lib/api',{...real,getCheckRunnerTrialStatus:async()=> delayed ? delayed : status || {skill_id:'skill1',skill_version_id:'version1',list_run:null,fill_run:null},
  getSavedVersionPreview:async()=>detail || snapshot(), getSkillDetail:async()=>({visibility_scope:'user'}),listSkillVersions:async()=>[],
  publishSkillVersion:async()=>{published++;return {};},
  getDecisionPublishGate:async()=>({ready:true,items:[]}),
  inspectCheckRunnerTrial:async(payload:any)=>{inspectCalls.push(payload);return inspectDelay || inspected();},
  previewCheckRunnerTrial:async(payload:any)=>{previewCalls.push(payload);return {counts:{rows:1,objects:1,missing_group_keys:0},samples:[],ready:true,material_hash:'hash1',mapping_hash:'mapping1',file_hash:'hash1'};}});
function mock(path:string,exports:any){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any;}
mock('next/navigation',{useRouter:()=>({push:()=>{}})});
const {TableReviewPrepare:RealPrepare}=require('@/components/skill-run/TableReviewPrepare');
mock('@/components/skill-run/TableReviewPrepare',{TableReviewPrepare:(props:any)=>{prepared=props;return <button onClick={()=>{props.onInspected?.(inspected());props.onPrepared({fileId:'file1',mapping,materialHash:'hash1'});}}>确认列对应</button>;}});
mock('@/components/skill-editor/TestRunner',{__esModule:true,default:(props:any)=>{runner=props;return null;}});
const {render,fireEvent,cleanup,waitFor,screen:rtlScreen}=require('@testing-library/react');
const screen=()=>rtlScreen;
const {TrialPanel}=require('./TrialPanel');
const form:any={name:'名称',processing:'table',notes:'原说明',assets:[{file_id:'file1',role:'input_sample'}]};
const props:any={version:{skill_id:'skill1',version_id:'version1'},form,files:{file1:{original_name:'样例.csv'}},revision:1,stale:false,disabled:false,previewRunId:null,recordPreview:async(id:string)=>{recorded.push(id);},onNotesChange:()=>{}};
afterEach(()=>{cleanup();status=null;detail=null;delayed=null;published=0;recorded=[];inspectCalls=[];previewCalls=[];inspectDelay=null;});
async function restore(){status={skill_id:'skill1',skill_version_id:'version1',list_run:{run_id:'list1',stage:'list',output_object:report()},fill_run:null};const view=render(<TrialPanel {...props}/>);await view.findByText('6 行都看过了');return view;}
test('restores list totals, original scope text, reason groups, unassigned and pending without running',async()=>{
 const view=await restore(); assert.match(view.container.textContent,/作参考 3 行/);assert.match(view.container.textContent,/没归属 1 行/);assert.match(view.container.textContent,/没判出来 1 行/);
 assert.equal(view.getByText('作参考（3 行）').closest('details').open,true);assert.equal(runner?.autoRunToken || 0,0);
 assert.equal(prepared.preselectedFileId,'file1');
});
test('corrections append one line each to notes and require regeneration',async()=>{
 let notes='';const view=await restore();view.rerender(<TrialPanel {...props} onNotesChange={(value:string)=>notes=value}/>);
 fireEvent.click(view.getAllByText('这里不对')[0]);fireEvent.change(view.getByLabelText('一句话说明'),{target:{value:'请核对名称'}});fireEvent.click(view.getByText('加入批改'));
 assert.ok(view.getByText('批改 1 条'));fireEvent.click(view.getByText('写进“注意事项和举例”'));assert.equal(notes,'原说明\n- 请核对名称');
 assert.ok(view.getByText('说明已修改，请重新生成后试做'));
});
test('revision change marks old and a late recovery cannot overwrite it',async()=>{
 let resolve:any;delayed=new Promise(r=>resolve=r);const view=render(<TrialPanel {...props}/>);view.rerender(<TrialPanel {...props} revision={2}/>);
 await React.act(async()=>resolve({skill_id:'skill1',skill_version_id:'version1',list_run:{run_id:'list1',output_object:report()},fill_run:null}));
 assert.equal(view.queryByText('6 行都看过了'),null);assert.ok(view.getByText('结果是旧的'));
});
test('file and mapping edits mark restored results old',async()=>{
 const view=await restore();fireEvent.click(view.getByText('确认列对应'));await React.act(async()=>prepared.onPrepared(null));assert.ok(view.getByText('结果是旧的'));
});
test('list preview carries typed options and late run callback is discarded after revision change',async()=>{
 const view=render(<TrialPanel {...props}/>);fireEvent.click(await view.findByText('确认列对应'));fireEvent.click(view.getByText('列清单'));
 assert.equal(runner.runtimeOptions.check_runner_trial.stage,'list');assert.equal(runner.runtimeOptions.check_runner_trial.limit,5);assert.deepEqual(runner.runtimeOptions.check_runner_trial.mapping,mapping);
 const old=runner.onSavedVersionRunChange;view.rerender(<TrialPanel {...props} revision={2}/>);await React.act(async()=>old({runId:'list1',running:false,detail:snapshot()}));assert.equal(view.queryByText('6 行都看过了'),null);
});
test('list completion alone cannot publish',async()=>{const view=await restore();assert.equal(view.getByText('发布能力').disabled,true);});
test('no sample can publish with acknowledgement and callback',async()=>{
 let callback='';const view=render(<TrialPanel {...props} form={{...form,assets:[]}} onPublished={async(id:string)=>{callback=id;}}/>);
 assert.ok(view.getByText('未经样例试做'));fireEvent.click(view.getByText('发布能力'));fireEvent.click(view.getByLabelText('我已看过检查项和试跑结果'));await waitFor(()=>assert.equal(view.getByText('确认发布').disabled,false));fireEvent.click(view.getByText('确认发布'));
 await waitFor(()=>assert.equal(published,1));assert.equal(callback,'version1');
});
test('refresh resumes polling the persisted running fill pointer',async()=>{
 detail={...snapshot(null,'fill1'),status:'running'};const view=render(<TrialPanel {...props} previewRunId="fill1"/>);await view.findByText('正在试做…');
 detail=snapshot(report('fill'),'fill1');await view.findByText('试填完成',{}, {timeout:2500});
});

test('real column UI inspects preselected sample, binds platform columns and uses private preview',async()=>{
 let value:any=null, invalidated=0;
 const view=render(<RealPrepare skillId="skill1" versionId="version1" preselectedFileId="file1" generic trial onMappingChange={()=>invalidated++} onPrepared={(v:any)=>value=v}/>);
 await view.findByLabelText('列对应：名称');assert.equal(inspectCalls[0].file_id,'file1');assert.ok(view.getByText('平台能力需要的列'));
 fireEvent.change(view.getByLabelText('模块一 · 名称'),{target:{value:'名称'}});
 assert.equal(invalidated,1);fireEvent.click(view.getByText('预览审核对象'));
 await view.findByText('审核对象 1 个 · 数据 1 行 · 缺编号 0 行');
 fireEvent.click(view.getByLabelText('我已核对列对应、合并方式和每份材料'));fireEvent.click(view.getByText('确认测试输入'));
 await waitFor(()=>assert.equal(value?.mappingHash,'mapping1'));assert.equal(value.fileId,'file1');assert.equal(previewCalls[0].mapping.tool_inputs.module1.name,'名称');
});
test('late preselected inspection cannot replace the next sample',async()=>{
 let resolve:any;inspectDelay=new Promise(r=>resolve=r);const view=render(<RealPrepare skillId="skill1" versionId="version1" preselectedFileId="file1" generic trial/>);
 inspectDelay=null;view.rerender(<RealPrepare skillId="skill1" versionId="version1" preselectedFileId="file2" generic trial/>);
 await view.findByLabelText('列对应：名称');await React.act(async()=>resolve({...inspected(),fields:{旧名称:'旧名称'}}));assert.equal(view.queryByLabelText('列对应：旧名称'),null);
});
test('fill reuses the formal checklist and unchanged basis title with source text',async()=>{
 const value=report('fill');value.coverage.scope_pending=[];
 value.objects=[{schema_version:'check_runner/v1',kind:'object',binding:{run_id:'fill1',table_ref:{file_id:'file1',file_hash:'hash1',sheet:'表1',row_indices:[2]}},group:{label:'组1'},checks:[{check_id:'c1',label:'检查一'}],
 units:[{unit_id:'u1',text:'名称1',source:{file_id:'file1',file_hash:'hash1',sheet:'表1',row:2},scope_ids:['s1'],status:'decided',reason_label:'已纳入',reason:'说明'}],
 cells:[{check_id:'c1',target_id:'u1',target_label:'名称1',code:'issue',code_label:'问题提示',explanation:'说明',unit_ids:['u1'],basis_ids:['b1'],pair_ids:[]}],
 basis:[{basis_id:'b1',title:'资料一（精确匹配）',text:'依据原文',source_ref:'ref1',locator:{provider:'fixture'}}],pairs:[],completion:{technical_incomplete:false}}];
 status={skill_id:'skill1',skill_version_id:'version1',list_run:{run_id:'list1',output_object:report()},fill_run:{run_id:'fill1',output_object:value}};detail=snapshot(value,'fill1');
 let called='';const view=render(<TrialPanel {...props} onPublished={async(id:string)=>{called=id;}}/>);
 await view.findByText('试填完成');assert.ok(view.getByRole('columnheader',{name:'检查项'}));fireEvent.click(view.getByText('查看出处'));assert.ok(view.getByText('资料一（精确匹配）'));assert.ok(view.getByText('依据原文'));assert.ok(view.getByText('表1 · 第2行'));
 fireEvent.click(view.getByText('发布能力'));fireEvent.click(view.getByLabelText('我已看过检查项和试跑结果'));await waitFor(()=>assert.equal(view.getByText('确认发布').disabled,false));fireEvent.click(view.getByText('确认发布'));await waitFor(()=>assert.equal(called,'version1'));
});
test('fill request refers to the successful list and persists the running pointer',async()=>{
 const value=report();value.coverage.scope_pending=[];const view=await restore();fireEvent.click(view.getByText('确认列对应'));
 fireEvent.click(view.getByText('试填前 5 组'));assert.equal(runner.runtimeOptions.check_runner_trial.list_run_id,'list1');
 await React.act(async()=>runner.onSavedVersionRunChange({runId:'fill1',running:true,detail:null}));assert.deepEqual(recorded,['fill1']);
});
test('switching samples away and back still rejects the original late recovery',async()=>{
 let resolve:any;delayed=new Promise(r=>resolve=r);const view=render(<TrialPanel {...props} form={{...form,assets:[...form.assets,{file_id:'file2',role:'input_sample'}]}}/>);
 fireEvent.change(view.getByLabelText('输入样例文件'),{target:{value:'file2'}});fireEvent.change(view.getByLabelText('输入样例文件'),{target:{value:'file1'}});
 await React.act(async()=>resolve({skill_id:'skill1',skill_version_id:'version1',list_run:{run_id:'list1',output_object:report()},fill_run:null}));
 assert.equal(view.queryByText('6 行都看过了'),null);assert.ok(view.getByText('结果是旧的'));
});
test('an earlier run cannot overwrite a newer run with identical inputs',async()=>{
 const view=render(<TrialPanel {...props}/>);fireEvent.click(await view.findByText('确认列对应'));fireEvent.click(view.getByText('列清单'));const old=runner.onSavedVersionRunChange;
 await React.act(async()=>old({runId:'list1',running:false,detail:snapshot()}));fireEvent.click(view.getByText('列清单'));
 const newer=report();newer.coverage.total=7;await React.act(async()=>runner.onSavedVersionRunChange({runId:'list2',running:false,detail:snapshot(newer,'list2')}));
 await React.act(async()=>old({runId:'list1',running:false,detail:snapshot()}));assert.ok(view.getByText('7 行都看过了'));assert.equal(view.queryByText('6 行都看过了'),null);
});

const grouped={...mapping,group_key_field:'名称',group_continuation:'previous',tool_inputs:{module1:{name:'名称'}}};
test('reload continues from the latest list mapping: unchanged it can fill, edited it turns old',async()=>{
 const value=report();value.coverage.scope_pending=[];
 status={skill_id:'skill1',skill_version_id:'version1',list_run:{run_id:'list1',stage:'list',output_object:value,mapping:grouped},fill_run:null};
 const view=render(<TrialPanel {...props} form={{...form,assets:[{file_id:'file2',role:'input_sample'},...form.assets]}} files={{...props.files,file2:{original_name:'其他.csv'}}}/>);
 await view.findByText('6 行都看过了');await view.findByText('确认列对应');
 assert.equal((view.getByLabelText('输入样例文件') as HTMLSelectElement).value,'file1');
 assert.equal(prepared.preselectedFileId,'file1');assert.deepEqual(prepared.restoredMapping,grouped);
 assert.equal(view.queryByText('结果是旧的'),null);
 const fill=view.getByText('试填前 5 组') as HTMLButtonElement;assert.equal(fill.disabled,false);
 fireEvent.click(fill);assert.deepEqual(runner.runtimeOptions.check_runner_trial.mapping,grouped);assert.equal(runner.runtimeOptions.check_runner_trial.list_run_id,'list1');
 cleanup();
 render(<TrialPanel {...props}/>);await screen().findByText('确认列对应');
 await React.act(async()=>{prepared.onMappingChange();prepared.onPrepared(null);});
 assert.ok(screen().getByText('结果是旧的'));assert.equal((screen().getByText('试填前 5 组') as HTMLButtonElement).disabled,true);
});
test('real column UI shows the restored grouping, continuation and module columns without invalidating them',async()=>{
 const values:any[]=[];let invalidated=0;
 const view=render(<RealPrepare skillId="skill1" versionId="version1" preselectedFileId="file1" generic trial restoredMapping={grouped} onMappingChange={()=>invalidated++} onPrepared={(v:any)=>values.push(v)}/>);
 await view.findByLabelText('列对应：名称');assert.equal(inspectCalls[0].sheet,'表1');
 assert.equal((view.getByLabelText('用于合并的编号列') as HTMLSelectElement).value,'名称');
 assert.equal((view.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked,true);
 assert.equal((view.getByLabelText('模块一 · 名称') as HTMLSelectElement).value,'名称');
 assert.ok(view.getByText(/已沿用最近一次试做的列对应/));assert.deepEqual(values,[]);
 fireEvent.change(view.getByLabelText('用于合并的编号列'),{target:{value:''}});
 assert.equal(invalidated,1);assert.deepEqual(values,[null]);assert.equal(view.queryByText(/已沿用最近一次试做的列对应/),null);
});
