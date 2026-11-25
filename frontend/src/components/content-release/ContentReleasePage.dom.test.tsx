import assert from 'node:assert/strict';
import { afterEach,test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for(const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  DocumentFragment:dom.window.DocumentFragment,MutationObserver:dom.window.MutationObserver,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,
  localStorage:dom.window.localStorage,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame:(cb:any)=>dom.window.setTimeout(cb,0),cancelAnimationFrame:(id:number)=>dom.window.clearTimeout(id),React,IS_REACT_ACT_ENVIRONMENT:true}))
  Object.defineProperty(globalThis,key,{value,configurable:true,writable:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('next/navigation',{useRouter:()=>({push:()=>{}})});
mock('@/lib/auth-context',{useOptionalAuth:()=>({user:{role:'admin'},loading:false})});
mock('@/components/layout/header',{Header:()=>null});mock('@/components/layout/main',{Main:({children}:any)=><main>{children}</main>});
mock('sonner',{toast:{success:()=>{},error:()=>{}}});
let activationResponseLost = false;
let candidatesFailure=false;let candidatesEmpty=false;let downloadFailure=false;let restoreAllowed=false;
let readCurrentRelease = async (_signal?: AbortSignal): Promise<any> => ({ status: "empty", target_environment_key: "test" });
let readDeployment = async () => deployment();
let downloadRestore = async () => {};
let phase='installed';let validationMode='success';const calls:any[]=[];let previewStarted=0;
const single=()=>({family:'general_skill',asset_type:'skill',asset_key:'skill:ppi',content_hash:'hash',required:true,
  status:['prepared','ready','activated','batch-failed'].includes(phase)?'validated':'installed',target_refs:{skill_id:'single',skill_version_id:'target-single',
    ...(phase==='prepared'||phase==='ready'||phase==='batch-failed'?{publication:{stage:'published'}}:{}),
    source_payload:{skill:{skill_name:'合成单份能力'},version:{input_schema:{fields:[{key:'input',label:'审核材料',required:true,type:'text'}]}}}},proof_refs:{}});
const batch=()=>({family:'general_workflow_v2',asset_type:'workflow',asset_key:'skill:batch',content_hash:'hash',required:true,
  status:['ready','activated'].includes(phase)?'validated':'installed',target_refs:{source_payload:{},install_stage:phase==='installed'||phase==='single-validated'?'awaiting_single_publish':'content_verified',
    ...(phase==='installed'||phase==='single-validated'?{}:{skill_id:'batch',skill_version_id:'target-batch'})},proof_refs:{}});
function deployment(){const s=single();if(phase==='single-validated')s.status='validated';return {deployment_id:'dep',release_id:'release',status:restoreAllowed?'restore_required':phase==='activated'?'activated':phase==='degraded'?'activated_degraded':phase==='ready'?'ready_to_activate':phase==='publish-failed'||phase==='batch-failed'?'validation_failed':'validation_required',ui_step:restoreAllowed||phase==='activated'||phase==='degraded'?5:4,
  allowed_actions:restoreAllowed?['restore_handoff']:phase==='degraded'?['smoke_retry','restore_handoff']:phase==='activated'?['download_receipt']:phase==='ready'?['activate']:['validate',...(phase==='installed'||phase==='single-validated'||phase==='publish-failed'?['prepare_batch']:[])],
   items:[s,batch(),{family:'uploaded_knowledge',asset_type:'knowledge',asset_key:'kb:doc',status:'validated',target_refs:{kb_doc_id:'target-doc'},proof_refs:{}}],blockers:[],removals:[],target_environment_key:'test',
  error_code:phase==='publish-failed'?'publish_failed':phase==='batch-failed'?'batch_prepare_failed':null,error_detail:phase==='publish-failed'?'正式发布被拒绝':null};}
mock('@/lib/api',{...require('@/lib/api'),
  ApiRequestError:class extends Error {},
  getContentReleaseCandidates:async()=>{if(candidatesFailure)throw new Error('403');if(candidatesEmpty)return {groups:[]};return ({source_environment_key:'source',suggested_target_git_commit:'a'.repeat(40),groups:[{family:'general_skill',label:'普通能力',items:[{family:'general_skill',asset_key:'skill:ppi',label:'PPI通用逐项',detail:'v7',content_hash:'hash',snapshot_digest:'snapshot',selection:{family:'general_skill',skill_id:'source',skill_version_id:'exact',required:true},
    dependencies:[{family:'uploaded_knowledge',asset_key:'kb:doc',label:'所需指南',source_refs:{doc_id:'source-doc'},source_sha256:'doc-hash',content_hash:'hash'},{family:'general_workflow_v2',asset_key:'skill:batch',label:'PPI自动批量',source_refs:{skill_version_id:'source-batch'},content_hash:'batch-hash'}]}]}]});},
  getCurrentContentRelease: (signal?: AbortSignal) => readCurrentRelease(signal),
  getContentDeployment:()=>readDeployment(),uploadContentDeployment:async()=>{calls.push('upload');return {...deployment(),status:'uploaded',ui_step:1,allowed_actions:['preflight']};},
  preflightContentDeployment:async()=>{calls.push('preflight');return {...deployment(),status:'preflight_passed',ui_step:2,allowed_actions:['install']};},
  installContentDeployment:async()=>{calls.push('install');return deployment();},
  createContentRelease:async(p:any)=>{calls.push(p);return {release_id:'release',status:'draft'};},preflightContentRelease:async()=>({release_id:'release',blockers:[]}),exportContentRelease:async()=>({release_id:'release',status:'exported',download_ready:true}),
  downloadContentAsset:async(p:string,_filename:string,method?:string)=>{calls.push(p);if(p.endsWith('/restore-handoff')){assert.equal(method,'POST');await downloadRestore();}if(downloadFailure)throw new Error('403');},
  uploadFiles:async()=>['file'],uploadCaseFiles:async()=>{calls.push('upload-case-files');return ['file'];},inspectTableReview:async()=>({sheets:['CSV'],fields:{编号:'编号'},columns:[{column:'A',label:'编号'}],mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{编号:'A'},group_key_field:null,mapping_version:'user-table-coordinates/v1'}}),
  previewTableReview:async(p:any)=>{calls.push(p);return {counts:{objects:3,rows:3,missing_group_keys:0},ready:true,material_hash:'table-hash',samples:[]};},
  runContentGeneralValidation:async(s:string,v:string,inputs:any,opts:any)=>{calls.push({s,v,inputs,opts});if(!opts.runId){previewStarted++;opts.onRunId('run-'+s);}if(validationMode==='timeout')throw new Error('等待超时，运行编号已保留');return opts.runId||'run-'+s;},
  getSavedVersionPreview:async(id:string)=>({run_id:id,skill_id:id.includes('batch')?'batch':'single',skill_version_id:id.includes('batch')?'target-batch':'target-single',status:validationMode==='timeout'?'running':'success',output:'合成结果',skill_version_snapshot:{reference_basis_hash:'target-basis'}}),
  cancelSavedVersionPreview:async()=>{calls.push('cancel');return {cancelled:false};},
  validateContentDeploymentAsset:async(d:string,key:string,id:string,review:any)=>{calls.push({key,id,review});if(key==='skill:ppi')phase='single-validated';if(key==='skill:batch')phase='ready';return deployment();},
  prepareContentGeneralBatch:async()=>{calls.push('prepare');if(phase!=='publish-failed')phase='prepared';return deployment();},
  activateContentDeployment:async()=>{calls.push('activate');phase='activated';if(activationResponseLost){restoreAllowed=true;throw new Error('未收到启用结果');}return deployment();},
});
const {render,fireEvent,waitFor,cleanup}=require('@testing-library/react');
const Page=require('@/app/(admin)/skill-assets/page').default;
const {ContentGeneralValidation}=require('./ContentGeneralValidation');
afterEach(()=>{activationResponseLost=false;candidatesFailure=candidatesEmpty=downloadFailure=restoreAllowed=false;cleanup();localStorage.clear();phase='installed';validationMode='success';calls.length=0;previewStarted=0;readDeployment=async()=>deployment();downloadRestore=async()=>{};readCurrentRelease=async()=>({status:'empty',target_environment_key:'test'});});
async function load(){localStorage.setItem('yxdp2:last-content-deployment','dep');const view=render(<Page/>);await waitFor(()=>assert.ok(view.getByRole('button',{name:'开始单对象验证'})));fireEvent.click(view.getByRole('button',{name:'院内验证'}));return view;}
async function confirmResult(v:any) {
  await waitFor(()=>assert.ok(v.getByRole('checkbox',{name:'我已核对本次试跑结果，结果正确'})));
  const submit=v.getByRole('button',{name:'确认结果并提交验证'}) as HTMLButtonElement;
  assert.equal(submit.disabled,true);
  fireEvent.click(v.getByRole('checkbox',{name:'我已核对本次试跑结果，结果正确'}));fireEvent.click(submit);
  await waitFor(()=>assert.ok(calls.some(c=>c.review?.result_correct===true)));
}
test("content release explains the next upload action once", async () => {
  const view = render(<Page />);
  await view.findByText("本环境尚无生效发布记录");
  assert.equal(view.getAllByText("请选择从测试平台导出的发布包。").length, 1);
  assert.equal(view.queryByText(/证据要求|业务资产|可执行的下一步/), null);
});

test("content release hides internal item IDs until technical details open", async () => {
  localStorage.setItem("yxdp2:last-content-deployment", "dep");
  const view = render(<Page />);
  fireEvent.click(await view.findByRole("button", {name:"回到当前第 4 步"}));
  const name = await view.findByText("合成单份能力");
  const card = name.parentElement!.parentElement!;
  assert.doesNotMatch(card.textContent ?? "", /skill:ppi|target-single/);
  const disclosure = card.querySelector("details")!;
  disclosure.open = true;
  fireEvent(disclosure, new Event("toggle"));
  await waitFor(() => assert.match(card.textContent ?? "", /内容编号 skill:ppi.*目标版本 target-single/));
});

test('source selection exports the pinned general version with capability and automatic dependency review',async()=>{
  const v=render(<Page/>);fireEvent.click(v.getByRole('button',{name:'测试平台导出'}));fireEvent.change(v.getByLabelText('查找资产'),{target:{value:'PPI'}});
  await waitFor(()=>assert.ok(v.getByText('PPI通用逐项')));fireEvent.click(v.getByRole('checkbox'));assert.match(v.container.textContent,/PPI自动批量/);assert.match(v.container.textContent,/doc-hash/);
  fireEvent.change(v.getByLabelText('院内环境标识'),{target:{value:'verification'}});fireEvent.click(v.getByRole('button',{name:'生成完整发布包'}));
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'ZIP'})));const p=calls.find(c=>c.selections);assert.deepEqual(p.target_schema_capabilities,['content_release_v1','content_release_general_skills_v1']);assert.equal(p.selections[0].skill_version_id,'exact');assert.equal(p.selections.length,1);
});
test('actual page upload, check, install, single, formal batch preparation, mapping, batch and receipt',async()=>{
  const v=render(<Page/>);await waitFor(()=>assert.ok(v.getByRole('button',{name:'上传并登记发布包'})));
  fireEvent.change(v.getByLabelText('内容发布 ZIP'),{target:{files:[new File(['zip'],'release.zip')]}});fireEvent.click(v.getByRole('button',{name:'上传并登记发布包'}));
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'开始自动检查'})));fireEvent.click(v.getByRole('button',{name:'开始自动检查'}));
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'安装到暂存区'})));fireEvent.click(v.getByRole('checkbox'));fireEvent.click(v.getByRole('button',{name:'安装到暂存区'}));
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'开始单对象验证'})));assert.equal(v.queryByRole('button',{name:'正式启用'}),null);
  fireEvent.change(v.getByLabelText('审核材料'),{target:{value:'脱敏单对象'}});fireEvent.click(v.getByRole('button',{name:'开始单对象验证'}));
  await confirmResult(v);
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'发布单对象并准备批量'})));fireEvent.click(v.getByRole('button',{name:'发布单对象并准备批量'}));
  await waitFor(()=>assert.ok(v.getByLabelText('上传审核表')));assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(v.getByLabelText('上传审核表'),{target:{files:[new File(['编号\n1\n2\n3'],'table.csv')]}});await waitFor(()=>assert.ok(v.getByRole('button',{name:'预览审核对象'})));
  fireEvent.click(v.getByRole('button',{name:'预览审核对象'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:'确认测试输入'})));fireEvent.click(v.getByRole('checkbox',{name:'我已核对列对应、合并方式和每份材料'}));fireEvent.click(v.getByRole('button',{name:'确认测试输入'}));
  await waitFor(()=>assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,false));fireEvent.click(v.getByRole('button',{name:'开始批量验证'}));
  await confirmResult(v);
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'正式启用'})));const batchCall=calls.find(c=>c.s==='batch');assert.equal(batchCall.v,'target-batch');assert.equal(batchCall.inputs.file,'file');assert.deepEqual(batchCall.opts.inputFiles,['file']);
  fireEvent.click(v.getByRole('button',{name:'正式启用'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:'下载部署回执'})));fireEvent.click(v.getByRole('button',{name:'下载部署回执'}));assert.ok(calls.some(c=>typeof c==='string'&&c.endsWith('/receipt')));
});
test('timeout survives remount, cancel requests server stop, recovery never starts again',async()=>{
  validationMode='timeout';const v=render(<ContentGeneralValidation deploymentId="dep" item={single()} disabled={false} onChange={()=>{}}/>);
  fireEvent.change(v.getByLabelText('审核材料'),{target:{value:'脱敏'}});fireEvent.click(v.getByRole('button',{name:'开始单对象验证'}));await waitFor(()=>assert.match(v.container.textContent,/等待超时/));
  fireEvent.click(v.getByRole('button',{name:'请求停止试跑'}));await waitFor(()=>assert.ok(calls.includes('cancel')));cleanup();validationMode='success';
  const next=render(<ContentGeneralValidation deploymentId="dep" item={single()} disabled={false} onChange={()=>{}}/>);assert.ok(next.getByRole('button',{name:'继续查询并核对'}));fireEvent.click(next.getByRole('button',{name:'继续查询并核对'}));await confirmResult(next);await waitFor(()=>assert.ok(calls.some(c=>c.id==='run-single')));assert.equal(previewStarted,1);
});
test('publish failure keeps the prepare action and never reports completion or enables activation',async()=>{
  phase='publish-failed';localStorage.setItem('yxdp2:last-content-deployment','dep');const v=render(<Page/>);
  await waitFor(()=>assert.match(v.container.textContent,/正式发布被拒绝/));assert.equal(v.queryByRole('button',{name:'正式启用'}),null);assert.equal(v.queryByText('已正式启用'),null);
});
test('editing batch mapping invalidates prepared inputs and prevents an empty file test',async()=>{
  phase='prepared';const v=render(<ContentGeneralValidation deploymentId="dep" item={batch()} disabled={false} onChange={()=>{}}/>);
  assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,true);fireEvent.change(v.getByLabelText('上传审核表'),{target:{files:[new File(['编号\n1'],'table.csv')]}});
  await waitFor(()=>assert.ok(v.getByRole('button',{name:'预览审核对象'})));fireEvent.click(v.getByRole('button',{name:'预览审核对象'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:'确认测试输入'})));fireEvent.click(v.getByRole('checkbox',{name:'我已核对列对应、合并方式和每份材料'}));fireEvent.click(v.getByRole('button',{name:'确认测试输入'}));
  assert.ok(calls.includes('upload-case-files'));assert.equal(previewStarted,0);
  await waitFor(()=>assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,false));fireEvent.change(v.getByLabelText('数据起始行'),{target:{value:'3'}});assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,true);
  assert.equal(v.queryByRole('checkbox',{name:'我已核对列对应、合并方式和每份材料'}),null);
  fireEvent.click(v.getByRole('button',{name:'开始批量验证'}));assert.equal(previewStarted,0);
  fireEvent.click(v.getByRole('button',{name:'预览审核对象'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:'确认测试输入'})));
  assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(v.getByRole('checkbox',{name:'我已核对列对应、合并方式和每份材料'}));fireEvent.click(v.getByRole('button',{name:'确认测试输入'}));
  await waitFor(()=>assert.equal((v.getByRole('button',{name:'开始批量验证'}) as HTMLButtonElement).disabled,false));
  assert.equal(calls.filter(c=>c.mapping).at(-1).mapping.data_start_row,3);assert.equal(previewStarted,0);
});

test('ambiguous start survives reload and blocks a second start until exact run reconciliation',async()=>{
  const key='yxdp2:content-proof:dep:skill:ppi:target-single';localStorage.setItem(key+':pending','true');
  const v=render(<ContentGeneralValidation deploymentId="dep" item={single()} disabled={false} onChange={()=>{}}/>);
  assert.equal((v.getByRole('button',{name:'开始单对象验证'}) as HTMLButtonElement).disabled,true);
  assert.ok(v.getByLabelText('恢复运行编号'));assert.equal(previewStarted,0);
});

test('ambiguous repeat cannot leave the previous failed ID as the active proof pointer',async()=>{
  const key='yxdp2:content-proof:dep:skill:ppi:target-single';localStorage.setItem(key,'previous-failed');
  const api=require('@/lib/api');const original=api.runContentGeneralValidation;const originalDetail=api.getSavedVersionPreview;
  api.getSavedVersionPreview=async()=>({status:'failed'});
  api.runContentGeneralValidation=async(s:any,v:any,inputs:any,opts:any)=>{if(opts.runId)throw new Error('终态失败');throw new Error('网络失联');};
  try {
    const v=render(<ContentGeneralValidation deploymentId="dep" item={single()} disabled={false} onChange={()=>{}}/>);
    fireEvent.click(v.getByRole('button',{name:'继续查询并核对'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:'重新试跑'})));
    fireEvent.change(v.getByLabelText('审核材料'),{target:{value:'新的脱敏材料'}});fireEvent.click(v.getByRole('checkbox'));fireEvent.click(v.getByRole('button',{name:'重新试跑'}));
    await waitFor(()=>assert.ok(v.getByLabelText('恢复运行编号')));assert.equal(localStorage.getItem(key),null);assert.equal(localStorage.getItem(key+':previous'),'previous-failed');
    assert.equal((v.getByRole('button',{name:'开始单对象验证'}) as HTMLButtonElement).disabled,true);
  } finally {api.runContentGeneralValidation=original;api.getSavedVersionPreview=originalDetail;}
});


test('B09 candidate denial is visible and refresh recovers, without pretending nothing was selected',async()=>{
  candidatesFailure=true;const v=render(<Page/>);fireEvent.click(v.getByRole('button',{name:'测试平台导出'}));
  await waitFor(()=>assert.ok(v.getByText(/加载资产候选失败/)));
  assert.equal((v.getByRole('button',{name:'生成完整发布包'}) as HTMLButtonElement).disabled,true);
  assert.equal(v.queryByText('请至少选择一项要发布的资产'),null);
  candidatesFailure=false;fireEvent.click(v.getByRole('button',{name:'刷新资产候选'}));
  await waitFor(()=>assert.equal(v.queryByText(/加载资产候选失败/),null));
  assert.equal((v.getByRole('button',{name:'生成完整发布包'}) as HTMLButtonElement).disabled,false);
});
test('B09 valid empty candidates have a normal empty state',async()=>{
  candidatesEmpty=true;const v=render(<Page/>);fireEvent.click(v.getByRole('button',{name:'测试平台导出'}));
  await waitFor(()=>assert.ok(v.getByText('没有符合发布条件的资产。')));
  assert.equal(v.queryByText(/加载资产候选失败/),null);
});
for(const label of ['ZIP','SHA256'])test(`B08 ${label} denial reaches existing error region and original button retries`,async()=>{
  const v=render(<Page/>);fireEvent.click(v.getByRole('button',{name:'测试平台导出'}));fireEvent.change(v.getByLabelText('查找资产'),{target:{value:'PPI'}});
  await waitFor(()=>assert.ok(v.getByText('PPI通用逐项')));fireEvent.click(v.getByRole('checkbox'));
  fireEvent.change(v.getByLabelText('院内环境标识'),{target:{value:'verification'}});fireEvent.click(v.getByRole('button',{name:'生成完整发布包'}));
  await waitFor(()=>assert.ok(v.getByRole('button',{name:label})));downloadFailure=true;fireEvent.click(v.getByRole('button',{name:label}));
  await waitFor(()=>assert.ok(v.getByText(/下载文件失败/)));downloadFailure=false;fireEvent.click(v.getByRole('button',{name:label}));
  await waitFor(()=>assert.equal(v.queryByText(/下载文件失败/),null));
});
for(const label of ['下载部署回执','下载增量备份锚点','下载恢复交接文件'])test(`B08 ${label} failure is visible and can retry`,async()=>{
  phase='activated';restoreAllowed=label==='下载恢复交接文件';localStorage.setItem('yxdp2:last-content-deployment','dep');
  const v=render(<Page/>);await waitFor(()=>assert.ok(v.getByRole('button',{name:'回到当前第 5 步'})));fireEvent.click(v.getByRole('button',{name:'回到当前第 5 步'}));await waitFor(()=>assert.ok(v.getByRole('button',{name:label})));
  downloadFailure=true;fireEvent.click(v.getByRole('button',{name:label}));await waitFor(()=>assert.ok(v.getByText(/下载文件失败/)));
  downloadFailure=false;fireEvent.click(v.getByRole('button',{name:label}));await waitFor(()=>assert.equal(v.queryByText(/下载文件失败/),null));
});


test("current release comes from the environment and never upgrades old evidence to success", async () => {
  let state = "restore_required";
  const old = { receipt_kind: "activated", release_id: "previous-confirmed", activated_at: "2026-11-22T04:12:00+08:00" };
  readCurrentRelease = async () => state === "restore_required"
    ? { status: state, target_environment_key: "verification-machine", last_confirmed_release: old }
    : { status: state, target_environment_key: "verification-machine", release: { ...old, receipt_kind: "restored", restored_at: "2026-11-22T09:34:00+08:00" } };
  const v = render(<Page />);
  const card = v.getByRole("region", { name: "当前生效发布" });
  await waitFor(() => assert.match(card.textContent || "", /验证机.*需要恢复.*上次确认的发布时间/));
  assert.doesNotMatch(card.textContent || "", /已生效|verification-machine|previous-confirmed/);
  const disclosure = card.querySelector("details")!;
  disclosure.open = true;
  fireEvent(disclosure, new Event("toggle"));
  await waitFor(() => assert.match(card.textContent || "", /环境标识 verification-machine.*发布编号 previous-confirmed/));
  state = "confirmed";
  fireEvent.click(v.getByRole("button", { name: "刷新生效发布" }));
  await waitFor(() => assert.match(card.textContent || "", /已恢复并生效.*生效时间/));
  assert.doesNotMatch(card.textContent || "", /previous-confirmed/);
});

test("activation rereads the current release despite an unfinished earlier read", async () => {
  let resolveOld!: (value: unknown) => void;
  const readSignals: (AbortSignal | undefined)[] = [];
  readCurrentRelease = (signal) => {
    readSignals.push(signal);
    return readSignals.length === 1 ? new Promise(resolve => { resolveOld = resolve; }) : Promise.resolve({
      status: "confirmed", target_environment_key: "test",
      release: { receipt_kind: "activated", release_id: "new-release", activated_at: "2026-11-22T04:12:00+08:00" },
    });
  };
  phase = "ready";
  localStorage.setItem("yxdp2:last-content-deployment", "old-cached-deployment");
  const v = render(<Page />);
  fireEvent.click(await v.findByRole("button", { name: "回到当前第 4 步" }));
  await waitFor(() => assert.ok(v.getByRole("button", { name: "正式启用" })));
  fireEvent.click(v.getByRole("button", { name: "正式启用" }));
  const card = v.getByRole("region", { name: "当前生效发布" });
  await waitFor(() => assert.match(card.textContent || "", /已生效.*生效时间/));
  assert.equal(readSignals[0]?.aborted, true);
  const {act} = require("@testing-library/react");
  await act(async () => resolveOld({ status: "restore_required", target_environment_key: "old" }));
  assert.match(card.textContent || "", /已生效.*生效时间/);
});


test("activation with a lost response rereads the server and shows the required recovery", async () => {
  activationResponseLost = true;
  readCurrentRelease = async () => ({
    status: phase === "activated" ? "restore_required" : "empty",
    target_environment_key: "test",
  });
  let deploymentReads = 0;
  readDeployment = async () => {
    deploymentReads++;
    if (deploymentReads === 2) throw new Error("未读到部署详情");
    return deployment();
  };
  phase = "ready";
  localStorage.setItem("yxdp2:last-content-deployment", "dep");
  const v = render(<Page />);
  fireEvent.click(await v.findByRole("button", { name: "回到当前第 4 步" }));
  fireEvent.click(v.getByRole("button", { name: "正式启用" }));
  const card = v.getByRole("region", { name: "当前生效发布" });
  await waitFor(() => assert.match(card.textContent || "", /需要恢复/));
  assert.ok(v.getByText("未收到启用结果"));
  assert.equal(deploymentReads, 2);
  const stale = v.queryByRole("button", { name: "正式启用" }) as HTMLButtonElement | null;
  assert.ok(!stale || stale.disabled);
  fireEvent.click(v.getByRole("button", { name: "刷新", exact: true }));
  await v.findByRole("button", { name: "下载恢复交接文件" });
  assert.equal(v.queryByRole("button", { name: "正式启用" }), null);
  assert.ok(v.getByText("未收到启用结果"));
});

test("restore handoff rereads both views and disables the old operation until deployment is confirmed", async () => {
  phase = "degraded";
  let detailReads = 0;
  let summaryReads = 0;
  let confirmDetail: () => void = () => assert.fail("deployment reread has not started");
  readDeployment = async () => {
    if (++detailReads > 1) await new Promise<void>((resolve) => { confirmDetail = resolve; });
    return deployment();
  };
  readCurrentRelease = async () => {
    summaryReads++;
    return { status:"restore_required",target_environment_key:"test" };
  };
  downloadRestore = async () => {
    restoreAllowed = true;
    throw new Error("下载响应丢失");
  };
  localStorage.setItem("yxdp2:last-content-deployment","dep");
  const v = render(<Page />);
  fireEvent.click(await v.findByRole("button",{name:"回到当前第 5 步"}));
  const handoff = v.getByRole("button",{name:"下载恢复交接文件"}) as HTMLButtonElement;
  fireEvent.click(handoff);
  await waitFor(() => { assert.equal(detailReads,2); assert.equal(summaryReads,2); });
  assert.equal(handoff.disabled,true);
  assert.equal((v.getByRole("button",{name:"重试启用后检查"}) as HTMLButtonElement).disabled,true);
  const {act} = require("@testing-library/react") as typeof import("@testing-library/react");
  await act(async () => confirmDetail());
  await v.findByText("恢复后对账");
  assert.equal(v.queryByRole("button",{name:"重试启用后检查"}),null);
  assert.equal((v.getByRole("button",{name:"下载恢复交接文件"}) as HTMLButtonElement).disabled,false);
  assert.ok(v.getByText(/下载文件失败/));
});
