import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
import type { AuthorResultView, SkillRunDetail, SkillRunProgressEvent, BatchResultView } from '@/lib/api';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/skill-runs/r'});
for (const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,navigator:dom.window.navigator,
 HTMLInputElement:dom.window.HTMLInputElement,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,DocumentFragment:dom.window.DocumentFragment,
 sessionStorage:dom.window.sessionStorage,MutationObserver:dom.window.MutationObserver,Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,localStorage:dom.window.localStorage,
 getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:(cb:any)=>setTimeout(cb,0),cancelAnimationFrame:clearTimeout,
 ResizeObserver:class {observe(){} unobserve(){} disconnect(){}},React,IS_REACT_ACT_ENVIRONMENT:true})) Object.defineProperty(globalThis,key,{value,configurable:true,writable:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('next/link',{__esModule:true,default:React.forwardRef<HTMLAnchorElement,any>(({href,children,...props},ref)=><a href={href} ref={ref} {...props}>{children}</a>)});
mock('next/navigation',{useRouter:()=>({push(){}})});
mock('@/components/layout/header',{Header:()=> <header>运行记录</header>});
mock('@/components/knowledge-sources/AnswerSourcesWithPreview',{AnswerSourcesWithPreview:()=>null});
mock('@/components/review-detail/PlatformContextSection',{PlatformContextSection:()=>null});
let runRole: 'member' | 'admin' = 'member';
const authForRun=()=>({user:{user_id:'owner',role:runRole}});
mock('@/lib/auth-context',{useAuth:authForRun,useOptionalAuth:authForRun,canExecuteOwnedRun:()=>true});
const downloads:{blob:Blob;name:string}[]=[];
const exportsCalled:string[]=[];
const retries:string[]=[];
const labelReads:string[]=[];
const filters:(string|null)[]=[];
let cancelCount=0;
let progress:SkillRunProgressEvent[]=[];
let detail:SkillRunDetail;
let detailFailure: Error | null = null;
let previewDetail: any = null;
let batch:any;
let rows:BatchResultView;
let author:AuthorResultView;
let currentItemReviews = {total: 0, report_hash: "", items: [] as Record<string, unknown>[]};
let reportState:any={status:'not_supported',can_generate:false};
const api=require('@/lib/api');
mock('@/lib/api',{...api,
 getBatchReport:async()=>({parent_run_id:'batch',...reportState}),
 getLabelLibraryLabel:async(id:string)=>{labelReads.push(id);return {label_id:id,package_version:'pkg-v1',
  sections:[{section:'用法用量',text:'合成原文，说明书完整后文',items:[]}]};},
 getUnifiedSkillRunDetail:async()=>{if(detailFailure)throw detailFailure;return detail;},
 getResultView:async()=>author,
 getItemReviews:async()=>currentItemReviews,
 getSavedVersionPreview:async()=>previewDetail,
 getUnifiedSkillRunProgress:async()=>({events:progress,event_count:progress.length,technical_access:true}),
 getSkillRunControls:async()=>({status:detail.status,can_stop:true,can_rerun:true,stop_requested:false}),
 cancelSkillRun:async()=>{cancelCount++;detail={...detail,status:'cancelled'};},
 downloadResultView:async(id:string)=>{exportsCalled.push(id);return Object.assign(new Blob(['xlsx']),{downloadFilename:'作者.xlsx'});},
 getBatchCheckSummary:async()=>batch,getTableReviewSummary:async()=>batch,
 continueBatchCheck:async(id:string)=>{retries.push(`record:${id}`);},rerunFailedTableGroups:async(id:string)=>{retries.push(`table:${id}`);},
 getResultViewItems:async(_id:string,{display_bucket:display}:any)=>{filters.push(display);const counts=rows.display_counts || rows.counts;return {...rows,display_counts:counts,display_total:rows.total,rows:rows.rows.map(r=>({display_bucket:r.bucket,...r})).filter(r=>!display || r.display_bucket===display),filtered:display?counts[display as keyof typeof counts]:rows.total};},
 editResultView:async(_id:string,body:any)=>{author={...author,revision:1,sections:author.sections.map(s=>({...s,text:body.value}))};return author;},
});
mock('@/lib/artifact-export',{...require('@/lib/artifact-export'),downloadBlob:(blob:Blob,name:string)=>downloads.push({blob,name})});
Object.defineProperty(window,'confirm',{value:()=>true,configurable:true});
const {render,cleanup,fireEvent,screen,within,waitFor}=require('@testing-library/react') as typeof import('@testing-library/react');
const {RunExecutionLog}=require('./RunExecutionLog') as typeof import('./RunExecutionLog');
const {SkillRunDetailPage}=require('./SkillRunDetailPage') as typeof import('./SkillRunDetailPage');
const {AuthorResult}=require('@/components/result-view/AuthorResult') as typeof import('@/components/result-view/AuthorResult');
const {BatchResultTable}=require('@/components/result-view/BatchResultTable') as typeof import('@/components/result-view/BatchResultTable');
const {BatchCheckSummary}=require('./BatchCheckSummary') as typeof import('./BatchCheckSummary');
const {UserTableReviewSummary}=require('./UserTableReviewSummary') as typeof import('./UserTableReviewSummary');
const {pairProcessCalls}=require('./runProcess') as typeof import('./runProcess');
function result():AuthorResultView{return {schema:'result_view/v1',source:'author',kind:'row',show:'problems_only',state:'manual_required',state_label:'待人工判断',
 reasons:['缺出院小结','作者选择待人工判断'],notes:['缺出院小结','第 4 条要人工确认'],
 attention:[{text:'缺出院小结',sources:['coverage','notes','reasons'],group:'coverage'},
  {text:'停止原因：时间到了',sources:['coverage'],group:'coverage'},
  {text:'疗程：缺医嘱；下一步：补材料',sources:['pending'],group:'coverage'},
  {text:'问题 4：出处没对上',sources:['manual'],group:'manual'},
  {text:'第 4 条要人工确认',sources:['notes'],group:'manual'},
  {text:'作者选择待人工判断',sources:['reasons'],group:'manual'}],
 conclusion:{label:'判断结论',options:['合理','不合理'],value:'不合理',display:'待人工判断'},
 fields:[{key:'f1',label:'存在问题',type:'cited_text',options:[],multi:false,value:'第一条\n第二条',sources:['S1'],unverified:true,
 edit:{user_id:'owner',at:'2026-10-27',original:'原值',reason:'药师修改'}}],sections:[],refs:{S1:{source_kind:'receipt',document_name:'指南',page_no:7,quote:'合成原文'}},revision:0,stale_edits:[],editable:true,
 result_completion:{state:'incomplete',label:'未完成检查',coverage_known:true,scope_note:'缺出院小结',expected:3,checked:2,manual_count:1,issue_count:1,
 pending:[{label:'疗程',reason:'缺医嘱',next_step:'补材料'}],manual:[{label:'问题 4',reason:'出处没对上',next_step:'人工核对'}],stop_reasons:['时间到了'],can_claim_clear:false}};}
function run():SkillRunDetail{return {run_id:'r',runner_scope:'general',status:'success',capability_name:'合成能力',capability_skill_id:'single',capability_version_id:'v3',capability_version_number:3,
 capability_version_label:'package-technical',operator_display_name:'合成运行人',object_display_name:'合成病历 · 住院号 SYN-1',material_encounter_id:'e1',material_record_version_id:'rv1',
 started_at:'2026-10-27T01:00:00Z',duration_ms:130000,events:[],analysis_result:{output:'旧结果正文'},result_view:author};}
function event(seq:number,type:string,tool='patient_record_read_original',id?:string):SkillRunProgressEvent{return {run_id:'r',seq,event_type:type,status:type==='tool_call_started'?'running':type==='tool_call_failed'?'failed':'success',category:'tool',group:'tool_activity',title:'工具事件',tool,tool_call_id:id,duration_ms:type==='tool_call_started'?null:1500};}

function openDiagnostics(page: {getByText: (text: string) => HTMLElement}) {
 const details=page.getByText('技术详情').closest('details')!;
 details.open=true;
 fireEvent(details,new window.Event('toggle'));
}

test('unavailable input notice leaves saved output visible',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 render(<RunResultRenderer detail={{run_id:'saved',runner_scope:'general',status:'success',events:[],
   analysis_result:{output:'已保存的运行结论'},warnings:['原始表格文件已不可用']} as SkillRunDetail}/>);
 assert.ok(screen.getByText('已保存的运行结论'));
 assert.ok(screen.getByText('原始表格文件已不可用'));
 assert.ok(!screen.queryByText('你没有权限执行此操作。'));
});

test('a saved check result that failed verification gives one reader explanation',async()=>{
 detailFailure=new api.ApiRequestError(409,'check_items_submission_invalid');
 render(<SkillRunDetailPage runId="r" />);
 assert.ok(await screen.findByText('这次的检查结果无法核对，暂时无法展示。'));
 assert.equal(screen.queryByText('check_items_submission_invalid'),null);
 assert.equal(screen.queryByTestId('run-result-renderer'),null);
});

test('old unshaped results show the reader reference notice',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 const raw='本环境无可读资料；本次运行药品说明书库不可用，不要再调用，相关内容请标为需人工核对。';
 const shown='本次无法查阅药品说明书，涉及这类资料的内容请人工核对。';
 render(<RunResultRenderer detail={{...legacyDownloadDetail(undefined,'保存的文字',true),
   warnings:[raw],reader_warnings:[shown]}}/>);
 assert.ok(screen.getByText(shown));
 assert.equal(screen.queryByText(/不要再调用/),null);
 assert.ok(screen.getByRole('button',{name:'下载原始结果'}));
});
afterEach(()=>{reportState={status:'not_supported',can_generate:false};cleanup();runRole='member';downloads.length=0;exportsCalled.length=0;retries.length=0;labelReads.length=0;filters.length=0;progress=[];cancelCount=0;detailFailure=null;previewDetail=null;currentItemReviews={total:0,report_hash:"",items:[]};});

test('病历准备中断后即使子记录都已排队仍可在原批次继续准备',async()=>{
 rows=batchRows();batch={owner_user_id:'owner',status:'failed',preparation_status:'pending',can_continue:true,
  counts:{total:1},items:[{item_index:0,execution_status:'pending',status:'not_run',retry_available:false,issues:[]}]};
 render(<BatchCheckSummary runId="original-batch"/>);
 const resume=await screen.findByRole('button',{name:'继续准备'});
 assert.equal((resume as HTMLButtonElement).disabled,false);
 fireEvent.click(resume);
 await waitFor(()=>assert.deepEqual(retries,['record:original-batch']));
});

test('院内源更新提示不误称资料太多且不允许继续准备',async()=>{
 rows=batchRows();batch={owner_user_id:'owner',status:'failed',preparation_status:'source_updated',can_continue:false,
  counts:{total:1},items:[{item_index:0,execution_status:'pending',status:'not_run',retry_available:false,
   retry_block_reason:'院内数据有更新，请在病历中心确认新版本后重新创建批次。',issues:[]}]};
 render(<BatchCheckSummary runId="updated-batch"/>);
 await screen.findByText('院内数据有更新，请在病历中心确认新版本后重新创建批次。');
 assert.equal(screen.queryByText(/资料太多/),null);
 assert.equal(screen.queryByRole('button',{name:'继续准备'}),null);
});

test('ordinary fallback label citations use the same source chips and the label original owner',async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 const source={source_kind:'kb' as const,source_ref:'src1-token',document_id:'label:pkg-v1:test:1',
  document_name:'合成说明书',chunk_id:'test:1#用法用量',locator_kind:'chunk' as const,excerpt:'合成原文',usage:'citation' as const};
 render(<RunResultRenderer detail={{run_id:'r',runner_scope:'general',status:'success',events:[],analysis_result:{output:'已核对正文'},
  knowledge_grounding:{status:'used',scope:'skill_kb',sources:[source]}} as SkillRunDetail}/>);
 fireEvent.click(screen.getByTestId('answer-source-chip'));
 fireEvent.click(await screen.findByTestId('answer-source-open'));
 await screen.findByText('，说明书完整后文',{exact:false});
 assert.deepEqual(labelReads,['test:1']);
});

test('single header has capability, object, exact ordinal, runner, exports, pinned material and result/process tabs',async()=>{
 author=result();detail=run();render(<SkillRunDetailPage runId="r"/>);
 await screen.findByRole('heading',{name:'合成能力'});
 const header=screen.getByTestId('run-result-header');
 for(const text of ['合成病历 · 住院号 SYN-1','第 3 版','合成运行人','2 分 10 秒'])assert.ok(header.textContent?.includes(text));
 assert.doesNotMatch(header.textContent||'',/package-technical|工作流运行|Skill/);
 assert.equal(within(header).getByRole('link',{name:'用这份材料再跑一次'}).getAttribute('href'),'/skills/single/run?skill_version_id=v3&rerun=1&encounter_id=e1&record_version_id=rv1');
 assert.ok(screen.getByRole('tab',{name:'结果'}));assert.ok(screen.getByRole('tab',{name:'执行过程'}));
 fireEvent.click(within(header).getByRole('button',{name:'导出 Excel'}));await waitFor(()=>assert.deepEqual(exportsCalled,['r']));
 assert.equal(downloads[0].name,'作者.xlsx');
 assert.equal(screen.queryByRole('button',{name:'重跑'}),null);
});

test('header Word exports current sections and reviews even if the detail loaded an older identity',async()=>{
 const cached: AuthorResultView = {...result(), kind:'sections', item_review_report_hash:'prior',
   sections:[{key:'main',title:'合成章节',text:'页面上的旧正文',sources:[],cited:true,unverified:false}]};
 detail={...run(),item_review_report_hash:'prior',result_view:cached};
 author={...cached,item_review_report_hash:'fresh',
   sections:[{...cached.sections[0],text:'本次导出的正文'}]};
 currentItemReviews={total:1,report_hash:'fresh',items:[
   {scope:{},status:'confirmed',title:'本次人工复核',note:'当前意见'},
 ]};
 render(<SkillRunDetailPage runId="r"/>);
 const header=within(await screen.findByTestId('run-result-header'));
 fireEvent.click(header.getByRole('button',{name:'导出 Word'}));
 await waitFor(()=>assert.equal(downloads.length,1));
 const html=await downloads[0].blob.text();
 assert.match(html,/本次导出的正文/);
 assert.match(html,/本次人工复核.*当前意见/);
 assert.doesNotMatch(html,/页面上的旧正文/);
});

test('old results only replace header; unknown publication number hides technical label and file preselection uses existing contract',async()=>{
 author=result();detail={...run(),result_view:null,capability_version_number:null,material_encounter_id:null,material_record_version_id:null,material_file_id:'file-1'};
 render(<SkillRunDetailPage runId="r"/>);await screen.findByText('旧结果正文');
 assert.equal(screen.queryByRole('button',{name:'导出 Excel'}),null);
 assert.doesNotMatch(screen.getByTestId('run-result-header').textContent||'',/package-technical|能力版本/);
 assert.match(screen.getByRole('link',{name:'用这份材料再跑一次'}).getAttribute('href')||'',/file_id=file-1/);
});

test('formal detail keeps one status and preserves the reason and per-item review on a saved result', async () => {
 const saved = result();
 const coverageReason = '原表有一项没有提供计费依据。';
 const referenceReason = '部分内容未能找到对应的已核实原文，请人工核对。';
 author={...saved,state:'not_checked',
  state_label:'未完成',conclusion:{...saved.conclusion!,label:'结论',display:'未完成'},
  attention:[{text:coverageReason,sources:['pending'],group:'coverage'},
   {text:referenceReason,sources:['reasons'],group:'manual'}]};
 detail={...run(),result_view:author,result_status_facts:{kind:'unknown',state:'unknown'}};
 render(<SkillRunDetailPage runId="r"/>);
 const header = within(await screen.findByTestId('run-result-header'));
 assert.ok(header.getByText('已完成'));
 assert.equal(screen.getAllByText('已完成').length,1);
 assert.equal(screen.queryByText('这次没有记录检查结论'),null);
 const body = within(await screen.findByTestId('author-result'));
 assert.equal(body.queryByText('未完成'),null);
 const attention = within(body.getByRole('region',{name:'需人工核实'}));
 for (const reason of [coverageReason, referenceReason]) {
  assert.ok(attention.getByText(reason));
  assert.equal(screen.getAllByText(reason).length,1);
 }
 const item = body.getByRole('heading',{name:'存在问题'}).closest('section')!;
 assert.ok(within(item).getByText('待核'));
 assert.equal(body.queryByText('这一格未能找到对应的已核实原文，请人工核对。'),null);
});

test('author display hides competing platform labels and keeps the arranged conclusion on a read-only result', () => {
 const saved=result();
 const conclusion={...saved.conclusion!,display:'未发现问题',value:'作者整理出的判断'};
 const view=render(<AuthorResult runId="r" headerStatus="未完成" view={{...saved,state:'done',editable:false,conclusion}} />);
 assert.equal(view.queryByText('未发现问题'),null);
 view.rerender(<AuthorResult runId="r" headerStatus="未完成" view={{
  ...saved, editable:false, state:'not_checked', result_completion:undefined, conclusion:{...conclusion,display:'未完成'},
 }} />);
 assert.equal(view.queryByText('未完成'),null);
 assert.ok(view.getByText('整理时给的：作者整理出的判断'));
});

test('legacy record completion keeps reasons without repeating a contradictory status label', () => {
 const {PatientRecordReport}=require('./PatientRecordReport') as typeof import('./PatientRecordReport');
 const report: import('./PatientRecordReport').PatientRecordReportValue={
  encounter_ref:{encounter_id:'e',version_id:'v'},record_evidence_status:'verified',
  basis_status:'verified',clinical_review_status:'pending',facts:[],issues:[],
  result_completion:{state:'incomplete',label:'未完成',pending:[],manual:[],can_claim_clear:false,
   stop_reasons:['合成材料缺失'],coverage_known:false,expected:null,checked:0,issue_count:0,manual_count:0},
 };
 const view=render(<PatientRecordReport report={report} headerStatus="有问题" />);
 const completion=within(view.getByRole('region',{name:'检查完成情况'}));
 assert.equal(completion.queryByText('未完成'),null);
 assert.ok(completion.getByText('停止原因：合成材料缺失'));
});

test('the question scope notice stays at the top of the author result when its original is opened', () => {
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const scope = '这份结果按本次问题整理，其他资料没有全读，如需核对请查看原文。';
 const attention = {text:scope, group:'coverage' as const, sources:['coverage','runtime_limits']};
 const completion = {state:'coverage_unknown' as const, label:'覆盖待核', pending:[], manual:[], can_claim_clear:false,
   stop_reasons:[], coverage_known:false, expected:null, checked:0, issue_count:0, manual_count:0, scope_note:scope,
   reader_attention:[attention, {text:'另一条原文说明',group:'manual' as const,sources:['manual']}],
   runtime_limits:{message:scope,visibility_version:1 as const,hits:[],frozen_ref:null}};
 const original = {encounter_ref:{encounter_id:'e',version_id:'v'},record_evidence_status:'verified',
   basis_status:'verified',clinical_review_status:'pending',facts:[],issues:[]};
 const saved = {...run(), result_view:{...result(),attention:[attention],result_completion:completion},
   analysis_result:{output_object:original}, result_completion:completion};
 render(<RunResultRenderer detail={saved} statusInHeader />);
 assert.equal(screen.getAllByText(scope).length, 1);
 const disclosure = screen.getByTestId('original-record') as HTMLDetailsElement;
 disclosure.open = true;
 assert.equal(within(disclosure).queryByText(scope), null);
 assert.ok(within(disclosure).getByText('另一条原文说明'));
});

test('table rerun link carries source run, original file and exact capability version', async()=>{
 author=result();rows=batchRows();batch={kind:'user_table_review/v1',owner_user_id:'owner',status:'success',counts:{total:3},items:[]};
 detail={...run(),result_view:null,material_encounter_id:null,material_record_version_id:null,material_file_id:'file-1',analysis_result:{table_review_summary:batch}};
 render(<SkillRunDetailPage runId="r"/>);
 const link=await screen.findByRole('link',{name:'用这份材料再跑一次'});
 const url=new URL(link.getAttribute('href')!,'http://localhost');
 assert.equal(url.pathname,'/skills/single/run');
 assert.equal(url.searchParams.get('skill_version_id'),'v3');
 assert.equal(url.searchParams.get('file_id'),'file-1');
 assert.equal(url.searchParams.get('from_run'),'r');
});

test('one attention box deduplicates exact text while keeping coverage, per-problem manual reasons, unverified and edits',()=>{
 render(<AuthorResult runId="r" view={result()}/>);
 const box=screen.getByRole('region',{name:'需人工核实'});
 assert.equal(within(box).getAllByText('缺出院小结').length,1);
 for(const text of ['作者选择待人工判断','第 4 条要人工确认','停止原因：时间到了','问题 4：出处没对上'])assert.ok(within(box).getByText(text));
 assert.ok(screen.getByText('待核'));
 assert.match(screen.getByText(/已修改 ·/).textContent||'',/原文：原值/);
});

test('one grouped source opens the original on the right',()=>{
 render(<AuthorResult runId="r" view={result()}/>);
 const source=screen.getByRole('button',{name:'指南 第7页'});
 assert.ok(source.closest('section')?.querySelector('h3'));
 assert.equal(screen.getAllByRole('button',{name:'指南 第7页'}).length,1);
 fireEvent.click(source);assert.ok(within(screen.getByRole('complementary',{name:'出处'})).getByText('合成原文'));
});

test('Word moves to header, uses current edited sections, and raw model output link is at the bottom',async()=>{
 author={...result(),kind:'sections',item_review_report_hash:null,fields:[],sections:[{key:'s1',title:'正文',text:'合成正文',sources:['S1'],unverified:false,cited:true}]};detail=run();
 render(<SkillRunDetailPage runId="r"/>);await screen.findByText('合成正文');
 assert.equal(screen.getAllByRole('button',{name:'导出 Word'}).length,1);
 assert.ok(within(screen.getByTestId('run-result-header')).getByRole('button',{name:'导出 Word'}));
 fireEvent.click(screen.getByRole('button',{name:'修改此段'}));
 fireEvent.change(screen.getByLabelText('修改内容'),{target:{value:'药师改后的正文'}});fireEvent.click(screen.getByRole('button',{name:'保存'}));
 await screen.findByText('药师改后的正文');fireEvent.click(screen.getByRole('button',{name:'导出 Word'}));
 await waitFor(()=>assert.equal(downloads.length,1));
 const html=await downloads[0].blob.text();assert.match(html,/药师改后的正文/);assert.match(html,/第 4 条要人工确认/);assert.equal((html.match(/缺出院小结/g)||[]).length,1);
 const renderer=screen.getByTestId('run-result-renderer');assert.equal(renderer.lastElementChild?.querySelector('summary')?.textContent,'查看整理前的内容');
});

test('only an authorized administrator can expand paired execution diagnostics',()=>{
 const events=[{...event(1,'tool_call_started',undefined,'a'),args:{page_no:3}},event(2,'tool_call_finished',undefined,'a'),
 {...event(3,'tool_call_started',undefined,'b'),args:{page_no:4}},event(4,'tool_call_failed',undefined,'b'),
 {...event(5,'tool_call_started','patient_record_search','c'),args:{keywords:['甲泼尼龙']}},event(6,'tool_call_finished','patient_record_search','c'),
 {...event(7,'tool_call_started','search_skill_kb','d'),args:{query:'合成指南查询'}},event(8,'tool_call_finished','search_skill_kb','d')];
 const page=render(<RunExecutionLog runId="r" events={events} runStatus="success" technicalAccess/>);
 assert.equal(page.queryByText('技术详情'),null);
 assert.doesNotMatch(page.container.textContent||'',/search_skill_kb|甲泼尼龙|合成指南查询/);
 runRole='admin';
 page.rerender(<RunExecutionLog runId="r" events={events} runStatus="success" />);
 assert.equal(page.queryByText('技术详情'),null);
 page.rerender(<RunExecutionLog runId="r" events={events} runStatus="success" technicalAccess/>);
 assert.equal(page.container.querySelectorAll('[data-testid="process-call"]').length,0);
 openDiagnostics(page);
 assert.equal(page.container.querySelectorAll('[data-testid="process-call"]').length,4);
 assert.match(page.container.textContent||'',/第 3 页/);assert.match(page.container.textContent||'',/第 4 页/);
 assert.match(page.container.textContent||'',/被退回/);assert.match(page.container.textContent||'',/甲泼尼龙|合成指南查询/);
 assert.equal(page.container.querySelectorAll('.animate-spin').length,0);
});

for(const status of ['success','failed','cancelled'])test(`terminal ${status} has no spinner or false completion for unfinished calls`,()=>{
 runRole='admin';
 const events=[event(1,'tool_call_started',undefined,'pending')];const page=render(<RunExecutionLog runId="r" events={events} runStatus={status} technicalAccess/>);
 openDiagnostics(page);
 assert.equal(page.container.querySelectorAll('.animate-spin').length,0);assert.match(page.container.textContent||'',/未确认完成/);assert.equal(page.queryByLabelText('已完成'),null);
});

test('cancelled packet progress counts responses without counting the unsent group', () => {
 const page=render(<RunExecutionLog runId="r" events={[]} runStatus="cancelled" packetProgress={{
   schema_version:'packet-progress/v1',basis:'persisted_execution_ledger',run_status:'cancelled',stage:'stopped',
   label:'本次执行已停止',notice:'',result_saved:true,stages:[
    {code:'judgement',label:'逐项判断',state:'stopped',response_pages:1,pages:{total:3,completed:1,failed:2,running:0,pending:0}},
    {code:'followup',label:'补问缺失项',state:'stopped',requested_pages:1,response_pages:0},
   ]}} />);
 assert.match(page.container.textContent || '', /逐项判断 · 已停止 · 已收到 1 \/ 3 组结果/);
 assert.doesNotMatch(page.container.textContent || '', /已处理 3 \/ 3|补问缺失项 · 已结束/);
});

test('historical pairing is bounded by round and 64 events, ambiguous and orphan ends remain unknown; no page numbers invented',()=>{
 const old=[event(1,'tool_call_started'),event(2,'tool_call_finished')];assert.equal(pairProcessCalls(old,'success').length,1);
 assert.equal(pairProcessCalls(old,'success')[0].state,'done');
 for(const events of [[event(1,'tool_call_started'),event(70,'tool_call_finished')],
 [event(1,'tool_call_started'),{...event(2,'llm_round_started'),category:'llm'},event(3,'tool_call_finished')],
 [event(1,'tool_call_started'),event(2,'tool_call_started'),event(3,'tool_call_finished')],
 [event(1,'tool_call_started'),event(2,'tool_call_finished',undefined,'orphan'),event(3,'tool_call_finished')]])assert.ok(pairProcessCalls(events,'success').every(c=>c.state==='unknown'));
 const page=render(<RunExecutionLog runId="r" events={old} runStatus="success"/>);assert.doesNotMatch(page.container.textContent||'',/第.*页/);
});

test('batch parent only shows batch progress and does not reveal child parameters or thoughts',()=>{
 const events=[{...event(1,'tool_call_started'),args:{keywords:['不得泄漏的子查询词']}},{...event(2,'llm_round_started'),category:'llm',summary:'不得泄漏的思路'},
 {...event(3,'workflow_node_finished'),tool:undefined,category:'workflow',title:'已处理 2 / 3 份'}];
 const page=render(<RunExecutionLog runId="r" events={events} runStatus="success" batchProgress={{completion:'已处理 2 / 3 份'}}/>);
 assert.match(page.container.textContent||'',/已处理 2 \/ 3 份/);assert.doesNotMatch(page.container.textContent||'',/不得泄漏/);assert.equal(page.queryByText(/查看每一步的详细记录/),null);
});

test('running header shows current action, elapsed time, leave notice and stop; cancel stops animation',async()=>{
 author=result();detail={...run(),status:'running',started_at:new Date(Date.now()-100000).toISOString()};progress=[event(1,'tool_call_started',undefined,'open')];
 render(<SkillRunDetailPage runId="r"/>);await screen.findByRole('button',{name:'停止'});
 assert.match(screen.getByTestId('run-result-header').textContent||'',/正在读病历原文.*已用/);
 assert.ok(screen.getByText('可以离开页面，跑完后在运行记录里看'));
 await waitFor(()=>assert.equal((screen.getByRole('button',{name:'停止'}) as HTMLButtonElement).disabled,false));
 fireEvent.click(screen.getByRole('tab',{name:'执行过程'}));assert.equal(document.querySelectorAll('.animate-spin').length,1);
 fireEvent.click(screen.getByRole('button',{name:'停止'}));await waitFor(()=>assert.equal(cancelCount,1));
 await waitFor(()=>assert.ok(screen.getByText('已取消')));assert.equal(document.querySelectorAll('.animate-spin').length,0);assert.match(document.body.textContent||'',/未完成/);
});

for(const [tool, text] of [['patient_record_search','正在查找病历内容'],['unknown_step','正在处理其他步骤']]) test(`running header explains ${tool} without a doubled preposition`,async()=>{
 author=result();detail={...run(),status:'running'};progress=[event(1,'tool_call_started',tool,'open')];
 render(<SkillRunDetailPage runId="r"/>);await screen.findByRole('button',{name:'停止'});
 const header=screen.getByTestId('run-result-header').textContent||'';
 assert.ok(header.includes(text));assert.doesNotMatch(header,/正在在|正在其它|次调用/);
});

function batchRows():BatchResultView{return {schema:'result_view/v1',source:'batch',run_id:'batch',total:3,counts:{problem:1,manual:1,not_finished:1,clear:0},filtered:3,offset:0,unfinished:false,shape:null,
 completion_counts:{total:3,completed:1,manual:1,incomplete:1,processing:0,coverage_unknown:0,label:'合成覆盖计数'},
 rows:[{item_index:0,label:'病历 A',display:'不合理',state:'legacy',bucket:'problem',representative_issue:'主要问题：合成对象·合成方面',child_run_id:null,view:null,duration_ms:130000},
 {item_index:1,label:'病历 B',display:'待人工判断',state:'manual_required',bucket:'manual',child_run_id:null,view:null},
 {item_index:2,label:'病历 C',display:'没查成',state:'not_checked',bucket:'not_finished',child_run_id:null,view:null}]};}
test('batch notice separates manual conclusions from decided objects that still have manual items',async()=>{
 rows=batchRows();rows.completion_counts={...rows.completion_counts!,manual:3,incomplete:0,manual_conclusion:1};
 render(<BatchResultTable runId="batch" legacyDetail={()=>null}/>);await screen.findByText('病历 A');
 assert.equal(screen.getAllByRole('group',{name:'按结果筛选'}).length, 1);
});
test('batch table has server conclusion counts/filtering, separate manual and coverage counts, one problem summary and child timing',async()=>{
 rows=batchRows();rows.rows[0].display='待人工判断';
 rows.rows[0].result_completion={state:'incomplete',manual_count:1,reader_attention:[{group:'manual',text:'仍需核对合成依据'}]} as typeof rows.rows[0]['result_completion'];
 render(<BatchResultTable runId="batch" legacyDetail={()=>null}/>);await screen.findByText('病历 A');
 for(const name of ['有问题 1','需人工核对 1','未完成 1'])assert.ok(screen.getByRole('button',{name}));
 assert.ok(screen.getByRole('columnheader',{name:'结论'}));
 const problemRow=screen.getByText('病历 A').closest('tr')!;
 assert.ok(within(problemRow).getByText('有问题'));
 assert.ok(within(problemRow).getByText('部分未完成、部分需人工核对'));
 assert.ok(within(problemRow).getByText('主要问题：合成对象·合成方面'));
 assert.ok(screen.getByRole('columnheader',{name:'用时'}));assert.ok(screen.getByText('2 分 10 秒'));
 assert.equal(document.querySelectorAll('tbody tr').length,3);
 fireEvent.click(screen.getByRole('button',{name:'需人工核对 1'}));await waitFor(()=>assert.equal(document.querySelectorAll('tbody tr').length,1));assert.equal(filters.at(-1),'manual');
 assert.equal(document.querySelector('tbody tr')?.firstElementChild?.textContent,'病历 B');
 fireEvent.click(screen.getByRole('button',{name:'查看'}));
 const drawer=await screen.findByRole('dialog');
 assert.ok(within(drawer).getByText('需人工核对'));
 assert.equal(within(drawer).queryByText('待人工判断'),null);
});

test('writing batch page filters by writing status and shows a reader summary', async () => {
 const writingView = {...result(), kind: 'sections' as const, conclusion: null, fields: [],
  sections: [{key: 's1', title: '第一节', text: '合成正文。（待核：本句仅导航材料不能作为事实出处）', cited: true, sources: [], unverified: false}],
  writing_metrics: {section_count: 1, character_count: 5, source_count: 0, pending_sentence_count: 1}};
 const writingRows = {...batchRows(), result_kind: 'writing' as const, unfinished: true,
  status_labels: {completed: '完成', running: '进行中', not_finished: '未完成'},
  counts: {clear: 1, running: 1, not_finished: 1}, display_counts: {completed:1,running:1,not_finished:1}, rows: [
   {...batchRows().rows[0], result_kind: 'writing' as const, state: 'done' as const, bucket: 'clear' as const, display_bucket:'completed' as const, display: '完成', summary: '已生成正文。', view: writingView, review_pending_count: 1},
   {...batchRows().rows[1], result_kind: 'writing' as const, state: 'running' as const, bucket: 'running' as const, display: '进行中'},
   {...batchRows().rows[2], result_kind: 'writing' as const, display: '未完成'}]};
 rows = writingRows;
 batch = {owner_user_id: 'owner', kind: 'encounter_batch_summary_v1', status: 'running', counts: {}, items: []};
 detail = {...run(), run_id: 'batch', status: 'running', result_view: null, analysis_result: {batch_check_summary: batch}};
 render(<SkillRunDetailPage runId="batch" />);
 const table = await screen.findByRole('table');
 assert.deepEqual(within(table).getAllByRole('columnheader').map(cell => cell.textContent),
  ['资料', '状态', '结果摘要', '用时', '查看']);
 assert.ok(screen.getByRole('button',{name:'完成 1'}));
 assert.ok(screen.getByRole('button',{name:'未完成 1'}));
 assert.doesNotMatch(document.body.textContent || '', /有问题|需人工|正常|判断结论|未处理|本句仅导航材料|共 1 节|5 字/);
 const completed = within(table).getByRole('row', {name: /病历 A/});
 assert.deepEqual(within(completed).getAllByRole('cell').slice(1, 4).map(cell => cell.textContent),
  ['完成', '已生成正文。', '2 分 10 秒']);
 fireEvent.click(screen.getByRole('button', {name: '进行中 1'}));
 await waitFor(() => assert.equal(within(table).getAllByRole('row').length, 2));
 assert.equal(filters.at(-1), 'running');
 assert.ok(within(table).getByRole('row', {name: /病历 B/}));
});

test('incomplete writing explains capacity once at the top and keeps one short message per empty section', () => {
 const {RunResultRenderer} = require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const writingView = {...result(), kind: 'sections' as const, conclusion: null, fields: [], state: 'not_checked' as const,
  state_label: '未完成', reasons: [], notes: [], writing_metrics: {section_count: 0, character_count: 0, source_count: 0, pending_sentence_count: 0},
  attention: [{text: '有 2 节正文尚未写完。', sources: ['pending'], group: 'coverage' as const}],
  sections: ['第一节', '第二节'].map((title, index) => ({key: String(index), title, text: '本节未生成', cited: true, sources: [], unverified: false}))};
 render(<RunResultRenderer detail={{...run(), status: 'failed', error: 'writing_full_source_too_large', result_view: writingView}} />);
 const cause = screen.getByText('这份病历太长，当前写作方式一次读不完');
 const reason = screen.getByText('有 2 节正文尚未写完。');
 const firstSection = screen.getByRole('heading', {name: '第一节'});
 assert.ok(cause.compareDocumentPosition(firstSection) & Node.DOCUMENT_POSITION_FOLLOWING);
 assert.ok(reason.compareDocumentPosition(firstSection) & Node.DOCUMENT_POSITION_FOLLOWING);
 assert.equal(screen.getAllByText('本节未生成').length, 2);
 assert.doesNotMatch(document.body.textContent || '', /系统错误|本节正文位置尚未核实|章节结果缺失或重复|没查全的地方/);
});

test('the writing batch keeps per-object completion in its result and report', async () => {
 rows = {...batchRows(), result_kind: 'writing', total: 2, filtered: 2, counts: {clear: 1, running: 0, not_finished: 1},
  display_counts: {completed:1, not_finished:1},
  rows: [{...batchRows().rows[0], bucket: 'clear', display_bucket:'completed', display: '已完成'}, {...batchRows().rows[2], display: '未完成'}]};
 batch = {owner_user_id: 'owner', kind: 'encounter_batch_summary_v1', status: 'success', counts: {}, items: [],
  completion_counts: {...rows.completion_counts, total: 2, completed: 0, incomplete: 2, processing: 0}};
 reportState = {status: 'waiting', can_generate: true};
 detail = {...run(), run_id: 'batch', result_view: null, analysis_result: {batch_check_summary: batch},
  result_status_facts: {kind:'other',state:'unknown'}};
 render(<SkillRunDetailPage runId="batch" />);
 const header = await screen.findByTestId('run-result-header');
 assert.match(within(header).getByText('已完成').className,/bg-surface-subtle/);
 assert.equal(within(header).queryByText('这次没有记录检查结论'),null);
 await screen.findByTestId('batch-result-table');
 assert.ok(within(header).getByRole('button',{name:'未完成 1'}));
 assert.ok(within(screen.getByRole('region', {name: '汇总报告'})).getByText('未完成 1 份。请查看逐份结果中的未完成原因。'));
});

for(const kind of ['record','table'])test(`${kind} retry uses server eligibility, never manual/coverage status, and correct existing endpoint`,async()=>{
 rows=batchRows();batch={owner_user_id:'owner',kind:'encounter_batch_summary_v1',status:'success',unfinished:false,counts:{},items:[{item_index:0,execution_status:'success',status:'success',issues:[],row_indices:[2]}],can_continue:false};
 const Component=kind==='record'?BatchCheckSummary:UserTableReviewSummary;
 const page=render(<Component runId="batch"/>);await screen.findByText('病历 A');
 assert.equal(screen.queryByRole('button',{name:/补跑未完成的/}),null);assert.equal(retries.length,0);
 batch={...batch,can_continue:true,items:[...batch.items,
   {item_index:1,status:'not_completed',execution_status:'success',retry_available:true,row_indices:[3],attempt:1},
   {item_index:2,status:'failed',execution_status:'failed',retry_available:true,row_indices:[4],attempt:3}]};
 fireEvent.click(screen.getByRole('button',{name:'刷新结果'}));await waitFor(()=>assert.equal((screen.getByRole('button',{name:/补跑未完成的/}) as HTMLButtonElement).disabled,false));
 assert.ok(screen.getByRole('button',{name:'补跑未完成的（2）'}));
 fireEvent.click(screen.getByRole('button',{name:/补跑未完成的/}));await waitFor(()=>assert.deepEqual(retries,[`${kind}:batch`]));
 page.unmount();
});


test('batch detail uses frozen child header, current-round start, header overview, and refresh preserves conclusion filter',async()=>{
 rows=batchRows();batch={owner_user_id:'owner',status:'success',unfinished:false,counts:{},items:[],can_continue:false};
 author=result();detail={...run(),capability_name:'冻结子能力',wrapper_skill_id:'wrapper',object_display_name:'3 份病历',result_view:null,
 analysis_result:{batch_check_summary:{kind:'encounter_batch_summary_v1'}}};
 render(<SkillRunDetailPage runId="batch"/>);await screen.findByText('病历 A');
 const header=screen.getByTestId('run-result-header');assert.ok(within(header).getByText('本轮开始'));
 assert.ok(within(header).getByText('冻结子能力'));assert.equal(within(header).queryByText('能力版本'),null);assert.ok(within(header).getByRole('button',{name:'有问题 1'}));
 assert.equal(screen.queryAllByRole('button',{name:'导出 Excel'}).length,1);
 fireEvent.click(screen.getByRole('button',{name:'有问题 1'}));
 await waitFor(()=>assert.equal(document.querySelectorAll('tbody tr').length,1));
 fireEvent.click(screen.getByRole('button',{name:'刷新结果'}));
 await screen.findByText('病历 A');await waitFor(()=>assert.ok(screen.getByRole('button',{name:'有问题 1'})));
 assert.equal(document.querySelectorAll('tbody tr').length,1);assert.equal(filters.at(-1),'problem');
});

test('author warnings use backend grouped attention and technical details; legacy warning placement stays',async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const {resultAttention}=require('@/components/result-view/resultAttention') as typeof import('@/components/result-view/resultAttention');
 author={...result(),notes:['没查全的地方：有病历事实没对上原文'],reasons:[],result_completion:undefined,
  attention:[{text:'部分病历内容没能对上原文，已查出的问题仍保留。',sources:['notes','warnings'],group:'coverage'},
   {text:'部分判断缺少已核实的依据，请对照原文核对。',sources:['warnings'],group:'manual'}]};
 const warnings=['patient_record_unreferenced_mentions','平台底线规则变化：缺少本次已核对依据的判断改为需人工。'];
 let page=render(<RunResultRenderer detail={{...run(),warnings}}/>);
 const box=screen.getByRole('region',{name:'需人工核实'});
 assert.ok(within(box).getByText('部分判断缺少已核实的依据，请对照原文核对。'));
 assert.equal(within(box).getAllByText('部分病历内容没能对上原文，已查出的问题仍保留。').length,1);
 assert.equal(screen.queryByRole('heading',{name:'提醒'}),null);assert.equal(screen.queryByText('技术详情'),null);
 assert.doesNotMatch(box.textContent||'',/patient_record_unreferenced_mentions|平台底线规则|下一步：人工核对/);page.unmount();
 author={...author,attention:resultAttention(author,warnings),attention_technical:warnings};
 runRole='admin';
 page=render(<RunResultRenderer detail={{...run(),warnings,technical_access:true}}/>);
 const technical=screen.getByText('技术详情').closest('details')!;
 assert.equal(technical.open,false);
 openDiagnostics(page);
 assert.match(technical.textContent||'',/patient_record_unreferenced_mentions/);
 assert.equal(screen.queryByRole('heading',{name:'提醒'}),null);page.unmount();
 render(<RunResultRenderer detail={{...run(),result_view:null,warnings}}/>);
 assert.ok(screen.getByRole('heading',{name:'提醒'}));assert.equal(screen.queryByRole('region',{name:'需人工核实'}),null);
});

test('public execution has one measured total and no estimated per-tool duration',()=>{
 const events=[{...event(1,'tool_call_started',undefined,'a'),created_at:'2026-10-27T00:00:10Z'},
 {...event(2,'tool_call_finished',undefined,'a'),created_at:'2026-10-27T00:00:11Z',duration_ms:1000},
 {...event(3,'tool_call_started',undefined,'b'),created_at:'2026-10-27T00:00:40Z'},
 {...event(4,'tool_call_finished',undefined,'b'),created_at:'2026-10-27T00:00:42Z',duration_ms:2000}];
 let page=render(<RunExecutionLog runId="r" events={events} runStatus="success" durationMs={126000} technicalAccess/>);
 assert.equal(page.getByRole('status').textContent,'共用时 2 分 6 秒，已完成。');
 assert.ok(page.getByText('这次没有保存执行阶段。'));
 assert.doesNotMatch(page.container.textContent||'',/分析和整理约|32 秒|patient_record_read_original/);
 page.rerender(<RunExecutionLog runId="r" events={events} runStatus="success" durationMs={NaN} partialResult/>);
 assert.equal(page.getByRole('status').textContent,'已保存部分结果。');
});

test('both batch summaries explain saved gaps once and put retry scope beside button; zero attention counts hide notice',async()=>{
 for(const Component of [BatchCheckSummary,UserTableReviewSummary]){
   rows=batchRows();batch={owner_user_id:'owner',status:'success',unfinished:false,counts:{},items:[],can_continue:false,completion:{notice:'检查项缺少原文，等待补材料'}};
   let page=render(<Component runId="batch"/>);await screen.findByText('病历 A');
   assert.equal(screen.getAllByTestId('batch-result-overview').length,1);
   assert.equal(screen.getAllByRole('group',{name:'按结果筛选'}).length, 1);
   if(Component===UserTableReviewSummary) assert.equal(screen.queryByText('逐项检查情况'),null);
   assert.equal(screen.queryByRole('button',{name:/补跑未完成的/}),null);
   assert.doesNotMatch(page.container.textContent||'',/临床结论待药师审核|不会自动补跑/);page.unmount();
   rows={...rows,completion_counts:{...rows.completion_counts!,manual:0,incomplete:0,coverage_unknown:0}};
   page=render(<Component runId="batch"/>);await screen.findByText('病历 A');
   assert.equal(screen.queryByText(/请逐份查看原因，补资料或人工核对/),null);page.unmount();
 }
});

test('parent rerun round-trips every frozen encounter through batch_selection; 301 fails existing validation',async()=>{
 const {runAgainHref,prepareRunAgain}=require('./runResultActions') as typeof import('./runResultActions');
 const {readRunPreselection}=require('./run-preselection') as typeof import('./run-preselection');
 const resources=[{encounter_id:'e1',version_id:'frozen-v1'},{encounter_id:'e2',version_id:'frozen-v2'}];
 author=result();detail={...run(),material_encounter_id:null,material_record_version_id:null,material_encounters:resources};
 render(<SkillRunDetailPage runId="r"/>);await screen.findByRole('heading',{name:'合成能力'});
 const link=screen.getByRole('link',{name:'用这份材料再跑一次'});
 assert.equal(link.getAttribute('href'),'/skills/single/run?skill_version_id=v3&rerun=1&batch_selection=rerun-r');
 link.addEventListener('click',e=>e.preventDefault());fireEvent.click(link);
 assert.deepEqual(readRunPreselection(null,'rerun-r'),resources);
 prepareRunAgain({...detail,material_encounters:Array.from({length:300},(_,i)=>({encounter_id:`e${i}`,version_id:`v${i}`}))});
 assert.equal(readRunPreselection(null,'rerun-r').length,300);
 const tooMany={...detail,material_encounters:Array.from({length:301},(_,i)=>({encounter_id:`e${i}`,version_id:`v${i}`}))};
 prepareRunAgain(tooMany);assert.match(runAgainHref(tooMany)||'',/batch_selection=/);
 assert.throws(()=>readRunPreselection(null,'rerun-r'),/最多 300/);
});

test('normal completed coverage is not displayed as an unchecked gap; remaining manual item keeps its own group',()=>{
 const view={...result(),attention:[],state:'done' as const,notes:[],reasons:[],result_completion:{...result().result_completion!,state:'complete' as const,label:'已完成',scope_note:null,pending:[],manual:[],stop_reasons:[]}};
 let page=render(<AuthorResult runId="r" view={view}/>);
 assert.equal(screen.queryByText('第1条：缺少原文'),null);page.unmount();
 render(<AuthorResult runId="r" view={{...view,attention:[{text:'第1条：缺少原文',sources:['manual'],group:'manual'}],result_completion:{...view.result_completion,manual:[{label:'第1条',reason:'缺少原文',next_step:'人工核对'}]}}}/>);
 const box=screen.getByRole('region',{name:'需人工核实'});
 assert.equal(within(box).queryByRole('heading',{name:'没查全的地方（需要人工核对）'}),null);
 assert.ok(within(box).getByText('第1条：缺少原文'));
});


test('trial-style text audit keeps the manual marker in the first cell and reasons in the footer',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 const raw='| 方面 | 评价 |\n|---|---|\n| 【需人工】安全性 | 不合理 |\n\n报告结束';
 const box=render(<RunResultRenderer detail={{run_id:'raw-report',runner_scope:'general',status:'success',events:[],analysis_result:{output:raw,
  output_object:{schema_version:'evidence_floor/v1',needs_manual:true,findings:[{conclusion:'安全性',verdict:'需人工',gap_reasons:['basis_missing'],review_reasons:['没有可核对的原文']}]} }}} />);
 const footer=box.getByRole('region',{name:'需人工核实'});
 const body=box.getByRole('table');
 assert.ok(within(body).getByRole('cell',{name:'【需人工】安全性'}));
 assert.ok(box.getByText('报告结束'));
 assert.equal(body.textContent?.includes('原因：'),false);
 assert.equal((box.container.textContent?.match(/【需人工】/g)||[]).length,1);
 assert.ok(body.compareDocumentPosition(footer)&Node.DOCUMENT_POSITION_FOLLOWING);
 assert.ok(footer.textContent?.includes('安全性'));
 assert.ok(footer.textContent?.includes('没有可核对的原文'));
 assert.ok(box.getByRole('heading',{name:'结果'}));
 assert.equal(box.queryByRole('heading',{name:/结果\s*待人工判断/}),null);
});

test('author sections use arranged prose while the marked output stays in the original record',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 const text='安全性：不合理';
 const view:AuthorResultView={...result(),kind:'sections',conclusion:null,fields:[],reasons:[],notes:[],result_completion:undefined,
  sections:[{key:'s1',title:'安全性',text,sources:[],unverified:true,cited:true}]};
 const box=render(<RunResultRenderer detail={{run_id:'sections-report',runner_scope:'general',status:'success',events:[],result_view:view,
  analysis_result:{output:'【需人工】'+text,evidence_floor:{schema_version:'evidence_floor/v1',needs_manual:true,
   findings:[{conclusion:text,verdict:'需人工',gap_reasons:['basis_missing'],review_reasons:['没有可核对的原文']}]}}}} />);
 const arranged=box.getByTestId('author-result');
 assert.equal(within(arranged).getByText(text).textContent,text);
 assert.equal(arranged.textContent?.includes('【需人工】'),false);
 assert.equal(within(arranged).getAllByRole('region',{name:'需人工核实'}).length,1);
 const original=box.getByTestId('original-record');
 assert.equal(original.hasAttribute('open'),false);
 assert.ok(within(original).getByText('【需人工】'+text));
});

function legacyDownloadDetail(outputObject?: unknown, output?: string, technicalAccess = false): SkillRunDetail {
 return {...run(),run_id:'history-42',technical_access:technicalAccess,result_view:null,result_view_source:'legacy',
   analysis_result:{output,output_object:outputObject}};
}

function legacyStructuredResults() {
 const {report}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 return [
   ['check_items/v1', report('success')],
   ['check_runner/v1', {schema_version:'check_runner/v1',kind:'object',group:{label:'合成组',context:'合成上下文'},
     checks:[],units:[],cells:[],basis:[],pairs:[],completion:{technical_incomplete:false}}],
   ['document_sections/v1', {kind:'document_sections/v1',columns:['结论'],sections:[],
     rows:[{cells:{结论:'合成文档结论'},status:'需人工',review_reasons:['合成待核理由'],
       basis:[{document_name:'合成文档',page_no:2,quote:'合成文档引文'}]}]}],
   ['旧病历报告', legacyPatientReport()],
 ] as const;
}

for (const [schema, object] of legacyStructuredResults()) test(`member legacy structured result hides download for ${schema}`, ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const before=downloads.length;
 render(<RunResultRenderer detail={legacyDownloadDetail(object,'合成结构化报告的文字摘要')}/>);
 assert.ok(!screen.queryByTestId('legacy-run-result'));
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
 assert.equal(downloads.length,before);
});

test('administrator legacy structured download preserves the original JSON for all four report shapes', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 for (const [schema, object] of legacyStructuredResults()) {
   const page=render(<RunResultRenderer detail={legacyDownloadDetail(object,'合成文字摘要',true)}/>);
   const before=downloads.length;
   fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
   assert.equal(downloads.length,before+1,schema);
   const {name,blob}=downloads.at(-1)!;
   assert.equal(name,'原始结果-history-42.json',schema);
   assert.equal(blob.type,'application/json;charset=utf-8',schema);
   assert.equal(await blob.text(),JSON.stringify(object,null,2),schema);
   page.unmount();
 }
});

test('administrator legacy result with a text evidence floor downloads the baseline JSON', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const floor={schema_version:'evidence_floor/v1',findings:[{reason:'合成引文核对提示'}]};
 render(<RunResultRenderer detail={legacyDownloadDetail(floor,'合成已保存正文',true)}/>);
 const before=downloads.length;
 fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
 assert.equal(downloads.length,before+1);
 assert.equal(downloads.at(-1)?.name,'原始结果-history-42.json');
 assert.equal(downloads.at(-1)?.blob.type,'application/json;charset=utf-8');
 assert.equal(await downloads.at(-1)?.blob.text(),JSON.stringify(floor,null,2));
});

test('administrator legacy saved preview displays the reader view and downloads the untouched original', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const {previewRunResultDetail}=require('./runResultDetail') as typeof import('./runResultDetail');
 const view=legacyPatientReport();
 const original={...view,facts:[],issues:[]};
 render(<RunResultRenderer detail={previewRunResultDetail({
   run_id:'saved-preview',skill_id:'s',skill_version_id:'v',status:'success',runtime_mode:'deep_agent',
   run_purpose:'studio_eval',result_view_source:'legacy',technical_access:true,output_object:original,
   patient_record_report_view:view,artifacts:[],warnings:[],
 })}/>);
 assert.ok(screen.getByText('合成事实'));
 fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
 assert.equal(downloads.at(-1)?.name,'原始结果-saved-preview.json');
 assert.equal(await downloads.at(-1)?.blob.text(),JSON.stringify(original,null,2));
});

test('legacy report without gaps renders and downloads the saved 390-byte original', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 // Astra's frozen synthetic legacy result, before computing the display projection.
 const original={
   encounter_ref:{version_id:'v'},
   facts:[{fact_id:'F1',assertion:'年龄：40岁',record_refs:[{source_ref:'R1',excerpt:'合成出处'}]}],
   issues:[{issue_id:'I1',problem:'合成问题',fact_ids:[],basis_refs:[]}],
 };
 const savedBytes=Buffer.from(JSON.stringify(original,null,2));
 assert.equal(savedBytes.length,390);
 render(<RunResultRenderer detail={{
   ...legacyDownloadDetail(original,undefined,true),run_id:'synthetic',
   analysis_result:{output_object:original,patient_record_report_view:{...original,facts:[]}},
 }}/>);
 assert.ok(within(screen.getByTestId('patient-record-report')).getByText('合成问题'));
 fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
 const {name,blob}=downloads.at(-1)!;
 assert.equal(name,'原始结果-synthetic.json');
 assert.equal(blob.type,'application/json;charset=utf-8');
 assert.deepEqual(Buffer.from(await blob.arrayBuffer()),savedBytes);
});

test('legacy report render failure leaves the placeholder and only administrators can download the original', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 for (const original of [
   {schema_version:'check_items/v1',items:[]},
   {schema_version:'check_runner/v1',kind:'object',group:{label:'合成组'}},
 ]) {
   const text='合成结构化报告的文字摘要';
   const admin=render(<RunResultRenderer detail={legacyDownloadDetail(original,text,true)}/>);
   const fallback=screen.getByTestId('legacy-run-result');
   assert.ok(within(fallback).getByText(/这是旧版本的结果/));
   fireEvent.click(within(fallback).getByRole('button',{name:'下载原始结果'}));
   const {name,blob}=downloads.at(-1)!;
   assert.equal(name,'原始结果-history-42.json');
   assert.equal(blob.type,'application/json;charset=utf-8');
   assert.deepEqual(Buffer.from(await blob.arrayBuffer()),Buffer.from(JSON.stringify(original,null,2)));
   admin.unmount();

   const member=render(<RunResultRenderer detail={legacyDownloadDetail(original,text)}/>);
   assert.ok(within(screen.getByTestId('legacy-run-result')).getByText(/这是旧版本的结果/));
   assert.equal(screen.queryByRole('button',{name:'下载原始结果'}),null);
   member.unmount();
 }
 assert.equal(downloads.length,2);
});

test('legacy report render failure keeps independently stored sources visible for both roles', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const source={source_kind:'kb' as const,source_ref:'fallback-src',document_id:'label:pkg-v1:fallback:1',
  document_name:'合成参考资料',chunk_id:'fallback:1#用法用量',locator_kind:'chunk' as const,excerpt:'合成参考原文',usage:'citation' as const};
 for (const original of [
   {schema_version:'check_items/v1',items:[]},
   {schema_version:'check_runner/v1',kind:'object',group:{label:'合成组'}},
 ]) {
   for (const technical of [true, false]) {
     const page=render(<RunResultRenderer detail={{...legacyDownloadDetail(original,'合成摘要',technical),
       knowledge_grounding:{status:'used',scope:'skill_kb',sources:[source]}} as SkillRunDetail}/>);
     assert.ok(screen.getByTestId('legacy-run-result'));
     assert.equal(screen.getAllByTestId('answer-source-chip').length, 1);
     page.unmount();
   }
 }
});

test('member legacy document result shows its result, citation and review reason without download',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const object=legacyStructuredResults()[2][1];
 render(<RunResultRenderer detail={legacyDownloadDetail(object)}/>);
 const results=screen.getByRole('table',{name:'整理结果'});
 for (const text of ['合成文档结论','合成待核理由','《合成文档》第2页：合成文档引文']) assert.ok(within(results).getByText(text));
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
});

test('member legacy text remains downloadable as text with or without a text audit', async()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 for (const object of [undefined,{}, {schema_version:'evidence_floor/v1',findings:[]}]) {
   const output='完整的原始文字';
   const page=render(<RunResultRenderer detail={legacyDownloadDetail(object,output)}/>);
   assert.equal(screen.queryByText(output),null);
   const before=downloads.length;
   fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
   assert.equal(downloads.length,before+1);
   const {name,blob}=downloads.at(-1)!;
   assert.equal(name,'原始结果-history-42.txt');
   assert.equal(blob.type,'text/plain;charset=utf-8');
   assert.equal(await blob.text(),output);
   page.unmount();
 }
 assert.equal(exportsCalled.length,0);
});

test('diagnostics alone cannot produce an empty legacy result download', () => {
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const before=downloads.length;
 render(<RunResultRenderer detail={legacyDownloadDetail({schema_version:'evidence_floor/v1',findings:[]},'')}/>);
 const button=screen.getByRole('button',{name:'下载原始结果'}) as HTMLButtonElement;
 assert.equal(button.disabled,true);
 assert.ok(screen.getByText('这次没有可下载的结果。'));
 fireEvent.click(button);
 assert.equal(downloads.length,before);
});

test('member legacy serialized JSON has no download or text fallback', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const before=downloads.length;
 for (const output of ['{"endpoint_fingerprint":"synthetic-endpoint"}','[{"kind":"structured"}]',
   ' \ufeff {"schema_version":"check_runner/v1"} \n','\ufeff[{"kind":"structured"}]']) {
   const page=render(<RunResultRenderer detail={legacyDownloadDetail(undefined,output)}/>);
   assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
   assert.equal(downloads.length,before);
   page.unmount();
 }
});

function memberEvidenceDetail(outputObject: unknown): SkillRunDetail {
 return {...run(),technical_access:false,result_view:null,result_view_source:'legacy',
   analysis_result:{output_object:outputObject,patient_record_report_view:outputObject}};
}

test('member details use one reminder and keep each affected source marked', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const row=item(1,'issue');
 const packet={...report('success'),encounter_ref:{encounter_id:'test',version_id:'v'},
   items:[{...row,basis:[
   {...row.basis[0],wire_ref:'E1',quote:'合成未逐字找到的引文'},
   {...row.basis[0],source_ref:'R2',wire_ref:'E2',role:'reference_original',quote:'合成其他出处'},
   {...row.basis[0],source_ref:'R4',wire_ref:'E4',role:'reference_original',quote:'合成仅标记待核的出处',record_evidence_status:'unverified'},
 ],evidence_warnings:[{code:'literal_quote_unverified',ref:'E1'},{code:'evidence_bound_to_other_check',ref:'R2'},
   {code:'object_original_basis_missing'}]}]};
 render(<RunResultRenderer detail={memberEvidenceDetail(packet)}/>);
 const right=screen.getByRole('complementary',{name:'原文'});
 const reminders=right.querySelectorAll('p.text-warning-fg');
 assert.equal(reminders.length,1);
 assert.doesNotMatch(reminders[0].textContent || '',/没有引用被检查记录本身/);
 for (const [quote,notice] of [
   ['合成未逐字找到的引文','这段引文没能在原文中逐字找到，请打开原文核对。'],
   ['合成其他出处','这段依据原本用于其他方面的判断，请结合原文核对。'],
   ['合成仅标记待核的出处','这段引用文字尚未与原文对应，请打开原文核对。'],
 ]) {
   const card=screen.getByText(quote).closest<HTMLElement>('section');
   assert.ok(card,quote);
   assert.equal(within(card).getByText('出处待核').getAttribute('title'),notice);
   assert.ok(reminders[0].textContent?.includes(notice.split('，')[0]));
 }
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
});

test('a single source reminder follows the actual disclosure open and closed', async ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const current=item(1,'issue');
 const packet={...report('success'),items:[{...current,basis:[{...current.basis[0],wire_ref:'E1'}],
   evidence_warnings:[{code:'literal_quote_unverified',ref:'E1'}]}]};
 render(<RunResultRenderer detail={memberEvidenceDetail(packet)}/>);
 const right=within(screen.getByRole('complementary',{name:'原文'}));
 const summary=right.getByText('查看原文',{selector:'summary'});
 const disclosure=summary.closest('details')!;
 const reason='这段引文没能在原文中逐字找到，请打开原文核对。';
 assert.equal(disclosure.open,false);
 assert.equal(Boolean(right.getByText(reason).closest('details')),false);
 fireEvent.click(summary);
 await waitFor(()=>assert.equal(right.getByText(reason).closest('details') === disclosure,true));
 assert.equal(disclosure.open,true);
 fireEvent.click(summary);
 await waitFor(()=>assert.equal(Boolean(right.getByText(reason).closest('details')),false));
 assert.equal(disclosure.open,false);
});

test('same-version background excerpts suppress the missing-record sentence only on that record', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support') as typeof import('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const check=item(1,'issue');
 const packet={...report('success'),encounter_ref:{encounter_id:'e',version_id:'v'},
   items:[{...check,basis:[{...check.basis[0],role:'background',quote:'同份文书',locator:{version_id:'v',detail_id:'d',unit_id:'u'}}],
     evidence_warnings:[{code:'object_original_basis_missing'},{code:'literal_claim_unverified'}]}]};
 const page=render(<RunResultRenderer detail={memberEvidenceDetail(packet)}/>);
 assert.equal(screen.queryByText(/没有引用被检查记录本身/),null);
 assert.ok(screen.getByText(/有些说法没能在原文中找到对应文字/));
 packet.items[0].basis[0].locator.version_id='other';
 page.rerender(<RunResultRenderer detail={memberEvidenceDetail({...packet})}/>);
 assert.ok(screen.getByText(/没有引用被检查记录本身/));
});

test('floor markers preserve list items and a covered table row has one body and an evidence entry', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const duplicate = '| **合成评分** | 合成理由<br>补充 |';
 const separate = '| **表外材料** | 原文<br>第二行<img src=x onerror=alert(1)> ![合成图说明](https://example.invalid/pixel.png) |';
 const detail = legacyDownloadDetail({schema_version:'evidence_floor/v1',findings:[
   {conclusion:duplicate,verdict:'已核对依据',basis:[{kind:'kb',document_name:'出典',quote:'合成依据'}]},
   {conclusion:separate,verdict:'已核对依据',basis:[]},
   {conclusion:'1. 合成要点',verdict:'已核对依据',basis:[]},
 ]}, `【需人工】* 药品名称：合成药\r\n【需人工】* 剂型规格：合成规格\r\n\r\n|项目|说明|\r\n|---|---|\r\n${duplicate}\r\n\r\n1. 合成要点`);
 const page=render(<RunResultRenderer detail={{...detail,result_view_source:null}}/>);
 assert.ok(page.container.querySelectorAll('li').length >= 2);
 assert.ok(screen.getByText('药品名称：合成药 （待核）').closest('li'));
 assert.ok(screen.getByText('剂型规格：合成规格 （待核）').closest('li'));
 assert.equal(screen.getAllByText('合成评分').length,1);
 assert.equal(screen.getAllByText('合成要点').length,1);
 assert.ok(screen.getByText('查看要点出处（1 项）'));
 const grouped=screen.getByText('查看表格出处（1 项）').closest('details')!;
 grouped.open=true;
 within(grouped).getByText('第 1 行的出处（1）').closest('details')!.open=true;
 assert.ok(within(grouped).getByText('合成依据'));
 const separateTable=screen.getByText('表外材料').closest('table')!;
 assert.equal(separateTable.querySelectorAll('td br').length,1);
 assert.equal(separateTable.querySelector('img'),null);
 assert.match(separateTable.textContent || '',/合成图说明/);
});

function legacyPatientReport() {
 const statuses={record_evidence_status:'partial',basis_status:'unverified',clinical_review_status:'pending_pharmacist_review'};
 return {...statuses,encounter_ref:{encounter_id:'synthetic-e',version_id:'synthetic-v'},
   facts:[{...statuses,fact_id:'F1',dimension:'合成方面',assertion:'合成事实',raw_fields:{},
     record_evidence_status:'verified',model_text_status:'unverified',
     record_refs:[{source_ref:'R4',document_name:'合成记录',excerpt:'系统补齐的合成原文',page_no:3,unit_id:'u4'}]}],
   gaps:[],issues:[{...statuses,issue_id:'I1',problem:'合成问题',trigger:'合成条件',reasoning:'合成原因',
     recommendation:'请核对',fact_ids:[],basis_refs:[],unreferenced_mentions:[],evidence_floor_verdict:'需人工',
     evidence_floor_reasons:['本条需核对原页摘录。'],
     display_fields:{problem:'合成问题',trigger:'合成条件',reasoning:'合成原因',recommendation:'请核对',
       original_sources:[{source_ref:'R3',document_name:'合成记录',excerpt:'只存在于展示字段中的待核原文',
         record_evidence_status:'unverified',page_no:2,unit_id:'u3'}]}}]};
}

test('member legacy patient result shows pending issue excerpts and the notice for a source restored from the material', ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 render(<RunResultRenderer detail={memberEvidenceDetail(legacyPatientReport())}/>);
 const issue=screen.getByRole('region',{name:'需人工'});
 fireEvent.click(within(issue).getByText('查看出处'));
 fireEvent.click(within(issue).getByText('原文出处（1）'));
 const source=within(issue).getByTitle('R3');
 assert.ok(within(source).getByText('只存在于展示字段中的待核原文'));
 assert.ok(within(source).getByText('此出处未通过核实'));
 assert.ok(within(issue).getByText(/本条需核对原页摘录/));
 const facts=screen.getByText('查看出处（已核实原文事实 1 项）');
 fireEvent.click(facts);
 const fact=screen.getByText('合成事实').closest('article');
 assert.ok(fact);
 assert.ok(within(fact).getByText('系统补齐的合成原文'));
 assert.ok(within(fact).getByText('回答中所写的原文未能核实；这里展示从材料中补齐的原文。'));
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
});

test('failed legacy record shows one run notice and groups warnings while retaining specific gaps', async ()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const rule='平台底线规则变化：缺少本次已核对依据的判断改为需人工。';
 const generic='部分内容没查完，请人工核对。';
 const report={...legacyPatientReport(),facts:[],issues:[],
   gaps:[{code:'coverage_incomplete',detail:'存在未交付原文、未完成检查或预算收尾，需人工复核。',fact_ids:[]},
     {code:'coverage_incomplete',detail:'合成范围还有一项没查',fact_ids:[]}],
   result_completion:{state:'incomplete',label:'未完成',coverage_known:false,expected:null,checked:0,
     manual_count:0,issue_count:0,pending:[],manual:[],stop_reasons:[],can_claim_clear:false,
     reader_attention:[{text:generic,sources:['coverage_gap'],group:'coverage'},
       {text:'本次没查完，已核结果保留。',sources:['coverage'],group:'coverage'},
       {text:'合成具体范围仍需核对。',sources:['pending'],group:'coverage'}]}};
 const warnings=['synthetic_unknown_alpha','synthetic_unknown_beta',rule];
 const detail={...memberEvidenceDetail(report),status:'failed',error:'synthetic_execution_error',error_stage:'execution',warnings,
   answer_diagnostics:['synthetic_answer_diagnostic']};
 const page=render(<RunResultRenderer detail={detail}/>);
 assert.equal(screen.getAllByText('运行遇到系统错误，请稍后重新运行。').length,1);
 assert.equal(screen.queryByText('本次还有内容需要核对。'),null);
 assert.ok(screen.getByText('合成具体范围仍需核对。'));
 assert.ok(screen.getByText('信息缺口：合成范围还有一项没查'));
 assert.doesNotMatch(page.container.textContent || '',/部分内容没查完|本次没查完|存在未交付原文|待人工审核|暂无待人工|病历引用：|平台底线规则变化|synthetic_unknown/);
 assert.equal(page.container.querySelectorAll('summary').length,0);
 page.rerender(<RunResultRenderer detail={{...detail,technical_access:true}}/>);
 assert.equal(page.container.querySelectorAll('summary').length,0);
 assert.equal(screen.queryByText('synthetic_answer_diagnostic'),null);
 page.unmount();

 runRole='admin';
 const admin=render(<RunResultRenderer detail={{...detail,technical_access:true}}/>);
 const summary=screen.getByText('技术详情',{selector:'summary'});
 assert.equal(admin.container.querySelectorAll('summary').length,1);
 const disclosure=summary.closest('details')!;
 fireEvent.click(summary);
 await waitFor(()=>assert.match(disclosure.textContent || '',/synthetic_unknown_alpha\s+synthetic_unknown_beta/));
 for (const text of [rule,'synthetic_answer_diagnostic','synthetic_execution_error','病历原文：']) {
   assert.ok(disclosure.textContent?.includes(text));
 }
 admin.rerender(<RunResultRenderer detail={{...detail,technical_access:true, error:'execution: 这份材料没有可核对的页。'}}/>);
 assert.ok(screen.getByText('这份材料没有可核对的页。'));
 assert.doesNotMatch(disclosure.textContent || '',/execution:|查看错误原文/);
 assert.equal(admin.container.querySelectorAll('summary').length,1);
 admin.rerender(<RunResultRenderer detail={{...detail,technical_access:true, error:'Sheet1：缺少金额列'}}/>);
 assert.ok(screen.getByText('Sheet1：缺少金额列'));
 assert.equal(screen.queryByText('缺少金额列'),null);
 admin.rerender(<RunResultRenderer detail={{...detail,technical_access:true, error:'RuntimeError: 合成技术信息'}}/>);
 assert.ok(screen.getByText('运行遇到系统错误，请稍后重新运行。'));
 assert.ok(within(disclosure).getByText(/RuntimeError: 合成技术信息/));
});

for (const kind of ['user_table_review/v1','encounter_batch_summary_v1']) {
 test(`failed ${kind} shows saved objects and one parent diagnosis for admins only`, async ()=>{
  const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
  rows=batchRows();
  batch={owner_user_id:'owner',status:'failed',counts:{total:1,success:1},
    items:[{...rows.rows[0],status:'success',execution_status:'success',row_indices:[2]}]};
  const key=kind==='user_table_review/v1' ? 'table_review_summary' : 'batch_check_summary';
  const detail={...run(),status:'failed',result_view:null,technical_access:true,analysis_result:{[key]:{kind}},
    warnings:['unknown_parent_warning'],error:'parent_execution_failure',error_stage:'execution',answer_diagnostics:['parent_answer_diagnostic']};
  runRole='member';
  const member=render(<RunResultRenderer detail={detail}/>);
  await screen.findByText(rows.rows[0].label);
  assert.equal(member.queryByText(/已检查的对象/),null);
  assert.equal(member.queryByText('技术详情'),null);
  assert.doesNotMatch(member.container.textContent || '',/unknown_parent_warning|parent_answer_diagnostic|parent_execution_failure/);
  member.unmount();
  runRole='admin';
  const admin=render(<RunResultRenderer detail={detail}/>);
  await screen.findByText(rows.rows[0].label);
  assert.equal(admin.getAllByText('技术详情').length,1);
  openDiagnostics(admin);
  const diagnostics=admin.getByText('技术详情').closest('details')!;
  for (const raw of ['unknown_parent_warning','parent_answer_diagnostic','parent_execution_failure']) {
    assert.ok(diagnostics.textContent?.includes(raw));
  }
 });

 test(`failed ${kind} retains an unchanged Chinese parent error in admin diagnostics`, async ()=>{
  const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
  rows=batchRows();
  const recordBatch=kind==='encounter_batch_summary_v1';
  batch={owner_user_id:'owner',status:'failed',counts:{total:1,success:1,
    ...(recordBatch ? {checked_object_count:1,scope_unconfirmed_count:2} : {})},
    items:[{...rows.rows[0],status:'success',execution_status:'success',row_indices:[2]}]};
  const key=recordBatch ? 'batch_check_summary' : 'table_review_summary';
  const error='这份材料缺少金额列。';
  const detail={...run(),status:'failed',result_view:null,technical_access:true,analysis_result:{[key]:{kind}},error};
  runRole='admin';
  const admin=render(<RunResultRenderer detail={detail}/>);
  await admin.findByText(rows.rows[0].label);
  if (recordBatch) assert.ok(admin.getByText('已检查的对象 1 · 范围待确认 2 · 范围未全确定'));
  assert.equal(admin.getAllByText('技术详情').length,1);
  assert.equal(admin.queryByText(error),null);
  openDiagnostics(admin);
  const diagnostics=admin.getByText('技术详情').closest('details')!;
  assert.equal(diagnostics.querySelector('pre')?.textContent,error);
 });
}

test('successful result without an author view keeps raw attachment warnings for admins',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const warning='runtime_file_skipped:synthetic-file(missing)';
 const message='有一份附件未能读取，请检查后重新上传。';
 const detail={...run(),result_view:null,technical_access:true,warnings:[warning],reader_warnings:[message]};
 const member=render(<RunResultRenderer detail={detail}/>);
 assert.ok(member.getByText(message));
 assert.equal(member.queryByText('技术详情'),null);
 assert.equal(member.queryByText(warning),null);
 member.unmount();
 runRole='admin';
 const admin=render(<RunResultRenderer detail={detail}/>);
 assert.ok(admin.getByText(message));
 assert.equal(admin.queryByText(warning),null);
 openDiagnostics(admin);
 const diagnostics=admin.getByText('技术详情').closest('details')!;
 assert.equal(diagnostics.querySelector('pre')?.textContent,warning);
});

test('member legacy unknown result uses the existing placeholder',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 const detail=legacyDownloadDetail({kind:'synthetic-unknown',value:'合成不支持的对象'});
 render(<RunResultRenderer detail={{...detail,analysis_result:{...detail.analysis_result,patient_record_report:{step:'analysis'}}}}/>);
 assert.ok(screen.getByTestId('legacy-run-result'));
 assert.ok(!screen.queryByText('合成不支持的对象'));
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
});

test('missing view, running, failed, and failed author organization are never inferred as history',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 author=result();
 for(const value of [
   {...run(),result_view:null,result_view_source:null},
   {...run(),status:'running',result_view:null,result_view_source:null,analysis_result:{}},
   {...run(),status:'failed',result_view:null,result_view_source:null,error:'调用失败'},
   {...run(),result_view:{...author,organized:false},result_view_source:'author'},
 ] as SkillRunDetail[]){
   const page=render(<RunResultRenderer detail={value}/>);assert.equal(screen.queryByTestId('legacy-run-result'),null);
   if(value.result_view?.organized===false) assert.ok(screen.getByText('这次没能整理成报告，下面是整理前的内容'));
   page.unmount();
 }
});

test('a run with no usable result keeps the unverified model output collapsed and says one plain sentence',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer') as typeof import('./RunResultRenderer');
 author=result();
 const noResult='这次没能生成结果，请稍后重新运行';
 for(const reason of ['report_format_invalid','zero_verified_facts']){
   const completion={state:'incomplete',label:'未完成',coverage_known:false,scope_note:null,expected:null,checked:0,manual_count:0,issue_count:0,
     pending:[{label:'本次运行',reason:noResult,next_step:'重新运行'}],manual:[],stop_reasons:[],can_claim_clear:false,no_usable_result:true,
     runtime_limits:{visibility_version:1,frozen_ref:null,hits:[],message:'合成限额原文 cumulative_input_cap'}} as never;
   const value={...run(),analysis_result:{output:'模型说明：事实 f1 的病历原文引用未通过核对（original_navigation_only）'},
     result_completion:completion,
     result_view:{...author,organized:false,state:'not_checked',reasons:[noResult],notes:[],fields:[],
       attention:[{text:noResult,sources:['pending','reasons'],group:'coverage'}],result_completion:completion},result_view_source:'author'} as SkillRunDetail;
   const page=render(<RunResultRenderer detail={value}/>);
   const panel=page.getByTestId('original-record') as HTMLDetailsElement;
   assert.equal(panel.open,false,reason);
   assert.ok(page.getByText('模型原始输出（未核实，仅供排查）'));
   assert.equal(page.queryByText('这次没能整理成报告，下面是整理前的内容'),null);
   assert.ok(page.getAllByText(noResult).length>=1);
   assert.equal(page.queryByText(/合成限额原文/),null);
   page.unmount();
 }
});

test('legacy member batch drawer hides the structured child download without invoking old detail',async()=>{
 rows=batchRows();rows.rows=[{...rows.rows[0],child_run_id:'old-child'}];rows.total=1;
 const result=legacyStructuredResults()[0][1];
 detail={...legacyDownloadDetail(result,'合成结构化子运行摘要'),run_id:'old-child'};
 let legacyCalls=0;
 render(<BatchResultTable runId="batch" legacyDetail={()=>{legacyCalls++;return <p>旧报告不应显示</p>;}}/>);
 const before=downloads.length;
 fireEvent.click(await screen.findByText('病历 A'));
 await screen.findByTestId('packet-check-items-report');
 assert.equal(legacyCalls,0);
 assert.ok(!screen.queryByRole('button',{name:'下载原始结果'}));
 assert.equal(downloads.length,before);
});

test('batch trial child uses the existing authorized Studio detail after production returns 404', async()=>{
 rows=batchRows();rows.rows=[{...rows.rows[0],child_run_id:'trial-child'}];rows.total=1;
 detailFailure=new api.ApiRequestError(404,'not_found');
 previewDetail={run_id:'trial-child',status:'success',run_purpose:'studio_eval',result_view_source:'legacy',output:'试跑原始内容',artifacts:[]};
 render(<BatchResultTable runId="batch" legacyDetail={()=>null}/>);fireEvent.click(await screen.findByText('病历 A'));
 await screen.findByTestId('legacy-run-result');fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
 assert.equal(downloads.at(-1)?.name,'原始结果-trial-child.txt');assert.equal(await downloads.at(-1)!.blob.text(),'试跑原始内容');
});

for(const Component of [BatchCheckSummary,UserTableReviewSummary])test(`${Component.name} excludes capacity failures and explains adjustment beside retry`,async()=>{
 rows=batchRows();batch={owner_user_id:'owner',status:'success',counts:{},items:[{item_index:0,execution_status:'success',status:'not_completed',retry_block_reason:'资料太多',row_indices:[2]}],can_continue:false};
 const page=render(<Component runId="batch"/>);await screen.findByText('病历 A');
 assert.equal(screen.queryByRole('button',{name:/补跑未完成的/}),null);
 assert.ok(screen.getByText('另有 1 份资料太多，补跑也无法完成，需要缩小技能里的资料范围后重新生成版本。'));
 batch={...batch,can_continue:true,items:[...batch.items,{item_index:1,execution_status:'failed',retry_available:true,row_indices:[3]}]};
 fireEvent.click(screen.getByRole('button',{name:'刷新结果'}));await screen.findByRole('button',{name:'补跑未完成的（1）'});
 assert.ok(screen.getByText(/另有 1 份资料太多/));page.unmount();
});

// Verification-machine reproduction, with synthetic labels and no network/model calls.
for (const kind of ['record', 'table'] as const) test(`${kind} ended batch shows seven unfinished objects and points to the existing retry`, async () => {
 author=result(); rows={...batchRows(),total:10,filtered:10,counts:{problem:1,manual:2,not_finished:7,clear:0,running:0},
  completion_counts:{total:10,completed:3,manual:2,incomplete:7,processing:0,coverage_unknown:0,label:'合成完成度'},
  rows:Array.from({length:10},(_,i)=>({item_index:i,label:`合成资料 ${i+1}`,child_run_id:null,
   state:i<3?'done':'not_checked',bucket:i===0?'problem':i<3?'manual':'not_finished',display:i<3?'检查已结束':i<9?'已取消':'运行失败',view:null}))};
 batch={kind:kind==='record'?'encounter_batch_summary_v1':'user_table_review/v1',owner_user_id:'owner',status:'success',
  unfinished:false,can_continue:true,counts:{total:10},completion_counts:rows.completion_counts,
  items:rows.rows.map((row,i)=>({...row,status:i<3?'success':'not_completed',execution_status:i<3?'success':i<9?'cancelled':'failed',
   retry_available:i>=3,row_indices:[i+2],issues:[]}))};
 reportState={status:'failed',can_generate:true,failure_code:'batch_report_children_running',reason:'还有检查正在结束，请稍后重新生成汇总报告。'};
 detail={...run(),run_id:'batch',result_view:null,analysis_result:kind==='record'?{batch_check_summary:batch}:{table_review_summary:{kind:batch.kind}},
  result_status_facts:{kind:'unknown',state:'unknown'}};
 render(<SkillRunDetailPage runId="batch"/>); await screen.findByText('合成资料 1');
 const header=within(screen.getByTestId('run-result-header'));
 assert.match(header.getByText('已完成').className,/bg-surface-subtle/);
 assert.equal(header.queryByText('这次没有记录检查结论'),null);
 const card=screen.getByRole('region',{name:'汇总报告'});
 assert.match(card.textContent||'',/有 7 份未完成（按执行状态：已取消 6 份、失败 1 份）/);
 assert.match(card.textContent||'',/点击“补跑未完成的”/);
 assert.doesNotMatch(card.textContent||'',/还有检查正在结束|仍有.*检查在运行/);
 assert.equal((screen.getByRole('button',{name:'补跑未完成的（7）'}) as HTMLButtonElement).disabled,false);
 if(process.env.BATCHCOPY_SNAPSHOT_DIR){
  const fs=require('node:fs'),path=require('node:path');
  fs.mkdirSync(process.env.BATCHCOPY_SNAPSHOT_DIR,{recursive:true});
  fs.writeFileSync(path.join(process.env.BATCHCOPY_SNAPSHOT_DIR,`${kind}-partial.html`),document.body.innerHTML);
 }
 // Refresh still updates the detailed advice without turning the parent badge into a check conclusion.
 batch={...batch,completion_counts:{...rows.completion_counts,completed:10,incomplete:0},can_continue:false,
  items:batch.items.map((item:any)=>({...item,status:'success',execution_status:'success',retry_available:false}))};
 fireEvent.click(screen.getByRole('button',{name:'刷新结果'}));
 await waitFor(()=>assert.match(screen.getByRole('region',{name:'汇总报告'}).textContent||'',/检查已结束，可重新生成汇总报告/));
 assert.match(header.getByText('已完成').className,/bg-surface-subtle/);
});

test('an organized check-items run uses the one existing original disclosure with sources',()=>{
 const {RunResultRenderer}=require('./RunResultRenderer');
 const {report}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
 const source={source_kind:'kb' as const,source_ref:'check-source',document_id:'label:pkg-v1:check:1',
  document_name:'合成参考资料',chunk_id:'check:1#依据',locator_kind:'chunk' as const,excerpt:'合成参考原文',usage:'citation' as const};
 const detail:SkillRunDetail={...run(),item_review_report_hash:'r-hash',result_view:{...result(),organized:true},
  analysis_result:{output_object:report('success')},knowledge_grounding:{status:'used',scope:'skill_kb',sources:[source]}};
 const view=render(<RunResultRenderer detail={detail}/>);
 const original=view.getByTestId('original-record');
 assert.equal(original.hasAttribute('open'),false);
 assert.match(original.querySelector('summary')?.textContent || '',/查看逐项检查与原文.*含逐条复核/);
 assert.equal(view.container.querySelectorAll('table[aria-label="本次检查的对象"]').length,1);
 assert.equal(within(original).getAllByTestId('answer-source-chip').length,1);
 view.rerender(<RunResultRenderer detail={{...detail,result_view:{...detail.result_view,organized:false}}}/>);
 assert.equal(original.hasAttribute('open'),true);
 assert.equal(view.container.querySelectorAll('table[aria-label="本次检查的对象"]').length,1);
});

test('table object diagnostics require both the administrator role and technical access', async () => {
  for (const [role, authorized] of [['member', true], ['admin', false], ['admin', true]] as const) {
    runRole = role;
    rows = batchRows();
    rows = {...rows, rows: rows.rows.map((row, index) => index === 0 ? {...row, review_scope:'table_item'} : row)};
    batch = {status:'success', counts:{}, owner_user_id:'owner', items:[{
      item_index:rows.rows[0].item_index, row_indices:[3], status:'success', result:{findings:[]},
      error_code:'sensitive-synthetic-error', tool_calls:['sensitive-synthetic-tool'],
      child_run:{run_id:'sensitive-synthetic-child', skill_version_id:'sensitive-synthetic-version'},
    }]};
    const page = render(<UserTableReviewSummary runId="batch" technicalAccess={authorized} />);
    const row = (await screen.findByText(rows.rows[0].label)).closest('tr')!;
    fireEvent.click(within(row).getByRole('button', {name:'查看'}));
    const drawer = screen.getByRole('dialog');
    assert.doesNotMatch(drawer.textContent || '', /sensitive-synthetic-/);
    const disclosure = within(drawer).queryByText('技术详情（排查用）')?.closest('details');
    assert.equal(!!disclosure, role === 'admin' && authorized);
    if (disclosure) {
      disclosure.open = true;
      fireEvent(disclosure, new window.Event('toggle'));
      assert.match(disclosure.textContent || '', /sensitive-synthetic-tool/);
    }
    page.unmount();
  }
});
