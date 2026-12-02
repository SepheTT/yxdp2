import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { getRunResultStatusKey, type RunResultFacts } from '@/lib/run-result-status';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
 DocumentFragment:dom.window.DocumentFragment,localStorage:dom.window.localStorage,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,
 getComputedStyle:dom.window.getComputedStyle.bind(dom.window)}))Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const navigationListeners=new Set<()=>void>();
function navigate(href:string){window.history.replaceState(null,'',href);navigationListeners.forEach(fn=>fn());}
const router={push:navigate,replace:navigate};
mock('next/navigation',{useRouter:()=>router,usePathname:()=>'/skill-runs',useSearchParams:()=>{
 const search=React.useSyncExternalStore(fn=>{navigationListeners.add(fn);return()=>{navigationListeners.delete(fn);};},()=>window.location.search);
 return new URLSearchParams(search);
}});
mock('next/link',{__esModule:true,default:React.forwardRef(({children,...props}:any,ref:any)=><a ref={ref} {...props}>{children}</a>)});
const {canExecuteOwnedRun}=require('@/lib/auth-context');
let user:any={user_id:'owner',role:'viewer',access_profile:'standard'};
mock('@/lib/auth-context',{useAuth:()=>({user}),canExecuteOwnedRun});
mock('@/components/layout/header',{Header:({children}:any)=><header>{children}</header>});
mock('@/components/layout/main',{Main:({children}:any)=><main>{children}</main>});
mock('@/components/ui/dropdown-menu',{
 DropdownMenu:({children}:any)=><div>{children}</div>,DropdownMenuContent:({children}:any)=><div>{children}</div>,
 DropdownMenuTrigger:({children}:any)=><div>{children}</div>,DropdownMenuItem:({children,disabled,onSelect}:any)=><button disabled={disabled} onClick={onSelect}>{children}</button>,
});
// Native select so the test can pick a skill/conclusion; the real Radix select only opens on pointer events.
mock('@/components/ui/select',{
 Select:({value,onValueChange,children}:any)=><select value={value} onChange={(e:any)=>onValueChange(e.target.value)}>{children}</select>,
 SelectTrigger:()=>null,SelectValue:()=>null,SelectContent:({children}:any)=><>{children}</>,
 SelectItem:({value,children}:any)=><option value={value}>{children}</option>,
});
const toastErrors:string[]=[];mock('sonner',{toast:{error:(m:string)=>toastErrors.push(m),success:()=>{}}});
const downloads:string[]=[];mock('@/lib/artifact-export',{downloadBlob:(_blob:Blob,name:string)=>downloads.push(name)});
const realApi=require('@/lib/api');
const records=['owner','other'].map((operator,index)=>({run_id:`run-${index}`,runner_scope:'general',case_name:`合成运行 ${index}`,patient_id_masked:'',review_types:[],status:'running',final_outcome:index===0?'超常处方':'',edited:index===0,created_at:'2026-10-13T01:00:00Z',operator,duration_ms:index===0?2432800:3725000,display_subtitle:index===0?'病案号 001234-2':'检验记录.xlsx'}));
const listQueries:any[]=[];const exportQueries:any[]=[];let exportStatus=200, exportErrorCode='no_runs_to_export'; let listFailure=false, listHang=false;
let totalOverride:number|undefined;
let pendingList:Promise<void> | undefined;
mock('@/lib/api',{...realApi,
 listSkillRuns:async(q:any,signal?:AbortSignal)=>{listQueries.push(q);
 if(listFailure)throw new Error('HTTP 504');
 if(listHang)return new Promise((_resolve,reject)=>signal?.addEventListener('abort',()=>reject(new Error('aborted'))));
 await pendingList;
 const matching = records.filter(run => {
  if (q.only_mine && run.operator !== user.user_id) return false;
  const key = getRunResultStatusKey(run);
  return !q.result_status || (q.result_status === 'attention' ? key === 'manual' || key === 'unfinished' : key === q.result_status);
 });
 const offset = ((q.page ?? 1) - 1) * (q.page_size ?? 10);
 const items = q.only_mine || q.result_status ? matching.slice(offset, offset+(q.page_size ?? 10)) : matching;
 return {items:totalOverride===0?[]:items,total:totalOverride??matching.length,
  page:1,page_size:10,skills:[{skill_id:'skill-a',skill_name:'合成能力甲'},{skill_id:'skill-old',skill_name:'synthetic-three-part'}],conclusions:['category:issue','category:manual','category:clear','category:incomplete','category:batch','category:other']};},
 getUnifiedSkillRunDetail:async(runId:string)=>{
  const run=records.find(record=>record.run_id===runId);
  assert.ok(run);
  return {...run,capability_name:'合成能力甲',events:[]};
 },
 getUnifiedSkillRunProgress:async()=>({events:[],event_count:0}),
 getSkillRunControls:async()=>({can_stop:false,can_rerun:false,stop_requested:false}),
 downloadSkillRunsExport:async(q:any)=>{
  exportQueries.push(q);
  const originalFetch=globalThis.fetch;
  globalThis.fetch=async(url)=>{
   assert.match(String(url), /\/skill-runs\/export\?/);
   if(exportStatus===404)return Response.json({detail:exportErrorCode},{status:404});
   if(exportStatus!==200)return new Response('Internal Server Error',{status:exportStatus});
   return new Response('xlsx',{headers:{'Content-Disposition':"attachment; filename*=UTF-8''"+encodeURIComponent('合成能力甲.xlsx')}});
  };
  try{return await realApi.downloadSkillRunsExport(q);}finally{globalThis.fetch=originalFetch;}
 },
 getFeatureFlagsResult:async()=>({flags:{}})});
const {SkillRunsBoardPage}=require('./SkillRunsBoardPage');
const {SkillRunDetailPage}=require('./SkillRunDetailPage');
const {render,waitFor,cleanup,fireEvent,within}=require('@testing-library/react') as typeof import('@testing-library/react');
const HomePage=require('../../app/page').default;
void(async()=>{
 {
  let release!:()=>void;
  totalOverride=0;
  pendingList=new Promise<void>(resolve=>{release=resolve;});
  const view=render(<SkillRunsBoardPage/>);
  assert.equal(view.queryByText('共 0 条'),null);
  assert.equal(view.queryByText('还没有运行记录'),null);
  release();
  await waitFor(()=>assert.ok(view.getByText('还没有运行记录')));
  cleanup();pendingList=undefined;totalOverride=undefined;
 }
 for(const role of ['viewer','member','admin']){
  user={...user,role};const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
   assert.equal(view.getAllByText('耗时 40 分 33 秒',{exact:false}).length,1);
   assert.equal(view.getAllByText('耗时 1 小时 2 分',{exact:false}).length,1);
   assert.equal(view.getAllByText('病案号 001234-2',{exact:false}).length,1);
   assert.equal(view.queryByRole('button',{name:'导出完整报告'}),null);
  assert.equal(view.queryByText('分析类型'),null);
  assert.equal(view.queryByText('运行中遇到的限制'),null);
  fireEvent.click(view.getByRole('button',{name:/更多筛选/}));
  assert.equal(Boolean(view.queryByText('运行中遇到的限制')),role==='admin');
  assert.equal(Boolean(view.queryByRole('option',{name:'全部限制'})),role==='admin');
  assert.equal(!!view.queryByRole('link',{name:'定时任务'}),false);
  assert.equal(view.queryAllByRole('button',{name:'取消运行'}).length,role==='viewer'?0:role==='member'?1:2);
  assert.equal(view.queryAllByRole('button',{name:'重跑'}).length,0);
  assert.ok(view.getAllByRole('link',{name:'查看'}).length);cleanup();
 }
 {
  user={...user,role:'member'};const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  assert.equal(view.queryByText('超常处方'),null);
  assert.equal(view.getAllByText('已修改').length,1);
  assert.equal(within(view.getByRole('table')).getAllByText('进行中').length,2);
  assert.ok(view.getByRole('columnheader',{name:'问题摘要'}));
  assert.ok(view.getByRole('columnheader',{name:'结论'}));
  assert.equal(view.queryByRole('columnheader',{name:'结果'}),null);
  fireEvent.click(view.getByRole('button',{name:/更多筛选/}));
  const exportButton=()=>view.getByRole('button',{name:/导出能力结果/}) as HTMLButtonElement;
  assert.equal(exportButton().disabled,true);
  const selects=Array.from(document.querySelectorAll('select')) as HTMLSelectElement[];
  const skillSelect=selects.find((el)=>el.textContent?.includes('全部能力'))!;
  const conclusionSelect=selects.find((el)=>el.textContent?.includes('全部结论'))!;
  const completionSelect=selects.find((el)=>el.textContent?.includes('已结束但有未完成项'))!;
  assert.equal(skillSelect.querySelector('option[value="skill-old"]')?.textContent,'未命名能力');
  assert.equal(completionSelect.querySelector('option[value="incomplete"]')?.textContent,'未完成');
  assert.deepEqual(Array.from(conclusionSelect.options).map((o)=>o.textContent),['全部结论','有问题','需人工核对','未见问题','未完成','其他结论']);
  fireEvent.change(conclusionSelect,{target:{value:'category:issue'}});
  fireEvent.change(skillSelect,{target:{value:'skill-a'}});
  assert.equal(conclusionSelect.value,'__all__','choosing a skill resets the conclusion choice');
  fireEvent.click(view.getByRole('checkbox',{name:'只看批量'}));
  assert.equal(conclusionSelect.value,'__all__');
  fireEvent.click(view.getByRole('button',{name:/查询/}));
  await waitFor(()=>assert.equal(listQueries.at(-1).conclusion,'category:batch'));
  fireEvent.change(conclusionSelect,{target:{value:'category:clear'}});
  assert.equal(view.getByRole('checkbox',{name:'只看批量'}).getAttribute('aria-checked'),'false');
  fireEvent.change(completionSelect,{target:{value:'success_incomplete'}});
  fireEvent.click(view.getByRole('checkbox',{name:'只看改过的'}));
  fireEvent.change(document.querySelector('input[type=date]')!,{target:{value:'2026-10-01'}});
  fireEvent.click(view.getByRole('button',{name:/查询/}));
  await waitFor(()=>assert.equal(exportButton().disabled,false));
  const applied=listQueries.at(-1);
  assert.equal(applied.skill_id,'skill-a');assert.equal(applied.conclusion,'category:clear');assert.equal(applied.edited,true);assert.equal(applied.date_from,'2026-10-01');
  assert.equal(applied.completion,'success_incomplete');
  assert.equal('review_type' in applied,false);
  fireEvent.click(exportButton());
  await waitFor(()=>assert.deepEqual(downloads,['合成能力甲.xlsx']));
  assert.deepEqual(exportQueries.at(-1),{skill_id:'skill-a',date_from:'2026-10-01',date_to:undefined});
  exportStatus=404;fireEvent.click(exportButton());
  await waitFor(()=>assert.deepEqual(toastErrors,['这个能力在所选时间内没有可导出的结果']));
  exportErrorCode='no_author_results_to_export';
  await waitFor(()=>assert.equal(exportButton().disabled,false));fireEvent.click(exportButton());
  await waitFor(()=>assert.equal(toastErrors.at(-1),'这个能力的结果暂不支持按能力汇总导出，请在每次运行的结果页导出 Excel'));
  exportErrorCode='export_runs_not_readable';
  await waitFor(()=>assert.equal(exportButton().disabled,false));fireEvent.click(exportButton());
  await waitFor(()=>assert.equal(toastErrors.at(-1),'这些运行引用的技能已不可用，结果暂不能导出；请重新运行后再导出'));
  assert.deepEqual(downloads,['合成能力甲.xlsx']);
  exportStatus=500;await waitFor(()=>assert.equal(exportButton().disabled,false));fireEvent.click(exportButton());
  await waitFor(()=>assert.equal(toastErrors.at(-1),'导出失败，请稍后重试'));
  fireEvent.click(view.getByRole('button',{name:/清空筛选/}));
  await waitFor(()=>assert.equal(exportButton().disabled,true));
  const cleared=listQueries.at(-1);
  assert.equal(cleared.skill_id,undefined);assert.equal(cleared.conclusion,undefined);assert.equal(cleared.edited,undefined);
  assert.equal(cleared.completion,undefined);assert.equal(completionSelect.value,'__all__');
  assert.equal(skillSelect.value,'__all__');assert.equal(view.getByRole('checkbox',{name:'只看改过的'}).getAttribute('aria-checked'),'false');
  cleanup();exportStatus=200;
 }
 {
  const saved = [...records];
  Object.assign(records[0], {status:'success', result_status_facts:{kind:'check',state:'incomplete',has_issues:true,summary:'合成药品 · 给药途径'}});
  Object.assign(records[1], {status:'success', result_status_facts:{kind:'check',state:'coverage_unknown',summary:'合成检验 · 采样时间'}});
  user={...user,role:'viewer'};
  const home=render(<HomePage/>);
  await waitFor(()=>assert.ok(home.getByText('有问题')));
  assert.equal(listQueries.at(-1).only_mine,true);
  assert.equal(home.queryByText('合成运行 1'),null);
  assert.equal(new URL(home.getByRole('link',{name:/接着查看/}).getAttribute('href')!,'http://localhost').searchParams.get('returnTo'),'/');
  assert.equal(home.queryByText('常用入口'),null);
  cleanup();
  const unknown={...records[0],run_id:'run-unknown',case_name:'状态未知',operator:'legacy',status:'not_a_known_state',result_status_facts:undefined};
  const missing={...unknown,run_id:'run-missing',case_name:'缺少状态'};
  Object.assign(missing,{status:undefined});
  records.splice(0,records.length,unknown,missing,records[1],records[0]);
  user={...user,user_id:'legacy'};
  const unknownHome=render(<HomePage/>);
  const resume=await unknownHome.findByRole('link',{name:/状态未知.*接着查看/});
  assert.doesNotMatch(resume.textContent ?? '',/not_a_known_state|进行中|未完成|已完成/);
  assert.ok(unknownHome.getByText('暂无待处理的运行。'));
  cleanup();
  const knownList=render(<SkillRunsBoardPage/>);
  const issueLink=await knownList.findByRole('link',{name:'合成药品 · 给药途径'});
  assert.ok(within(issueLink.closest('tr')!).getByText('有问题'));
  assert.ok(within(knownList.getByRole('link',{name:'合成检验 · 采样时间'}).closest('tr')!).getByText('需人工核对'));
  const orderedNames=()=>Array.from(knownList.container.querySelectorAll('tbody tr'),row=>row.querySelector('td')?.textContent);
  assert.deepEqual(orderedNames(),['状态未知','缺少状态','合成运行 1','合成运行 0']);
  for (const name of ['状态未知','缺少状态']) {
   const cells=within(knownList.getByRole('link',{name}).closest('tr')!).getAllByRole('cell');
   assert.deepEqual(cells.slice(2,4).map(cell=>cell.textContent),['','']);
  }
  fireEvent.click(knownList.getByRole('button',{name:/结论/}));
  assert.deepEqual(orderedNames(),['合成运行 0','合成运行 1','状态未知','缺少状态']);
  fireEvent.click(knownList.getByRole('button',{name:/结论/}));
  assert.deepEqual(orderedNames(),['合成运行 1','合成运行 0','状态未知','缺少状态']);
  cleanup();
  records.splice(0,records.length,...saved);
  user={...user,user_id:'other'};
  const pending=render(<HomePage/>);
  assert.ok(await pending.findByRole('link',{name:/合成运行 1.*接着查看/}));
  assert.ok(pending.getByRole('link',{name:/合成运行 1.*查看结果/}));
  assert.equal(pending.queryByText('合成运行 0'),null);
  cleanup();
  user={...user,user_id:'third'};
  const noOwn=render(<HomePage/>);
  await waitFor(()=>assert.ok(noOwn.getByText('暂无你发起的运行可以查看。')));
  assert.ok(noOwn.getByRole('link',{name:'查看全部运行记录'}));
  cleanup();
  totalOverride=0;
  const empty=render(<HomePage/>);
  await waitFor(()=>assert.ok(empty.getByText('暂无你发起的运行可以查看。')));
  cleanup();
  totalOverride=undefined;
  listFailure=true;
  const failure=render(<HomePage/>);
  await waitFor(()=>assert.ok(failure.getByText('暂时无法读取最近运行。')));
  assert.ok(failure.getByText('暂时无法读取待处理运行。'));
  listFailure=false;
  fireEvent.click(failure.getAllByRole('button',{name:'重试'})[0]);
  await waitFor(()=>assert.ok(failure.getByText('暂无你发起的运行可以查看。')));
  cleanup();
  for(const row of saved) Object.assign(row,{status:'running',result_status_facts:undefined});
  user={...user,user_id:'owner'};
 }
 {
  const saved={...records[0]};
  user={...user,role:'member'};
  const scenarios: Array<{ status:string; facts:RunResultFacts; label:string }> = [
   {status:'success',facts:{kind:'check',state:'incomplete',has_issues:true,needs_manual:true},label:'有问题'},
   {status:'success',facts:{kind:'check',state:'coverage_unknown'},label:'需人工核对'},
   {status:'success',facts:{kind:'check',state:'complete',can_claim_clear:true},label:'未见问题'},
   {status:'success',facts:{kind:'other',state:'complete'},label:'已完成'},
   {status:'success',facts:{kind:'other',state:'complete',needs_manual:true,status_key:'manual'},label:'需人工核对'},
   {status:'failed',facts:{kind:'other',state:'incomplete'},label:'未完成'},
  ];
  for (const {status,facts,label} of scenarios) {
   const run=Object.assign(records[0],{status,result_status_facts:facts});
   const home=render(<HomePage/>);
   const resume=await home.findByRole('link',{name:/合成运行 0.*接着查看/});
   if (label === '需人工核对' || label === '未完成') {
     assert.ok(await home.findByRole('link',{name:new RegExp(`合成运行 0.*${label==='未完成'?'查看未完成原因':'查看结果'}`)}));
   }
   const homeBadge=within(resume).getByText(label);
   const badgeClass=homeBadge.className;
   assert.equal(new URL(resume.getAttribute('href')!,window.location.href).pathname,`/skill-runs/${run.run_id}`);
   cleanup();
   const list=render(<SkillRunsBoardPage/>);
   const runLink=await list.findByRole('link',{name:'合成运行 0'});
   assert.equal(within(runLink.closest('tr')!).getByText(label).className,badgeClass);
   if (facts.kind === 'other' && facts.needs_manual) {
     assert.equal(within(runLink.closest('tr')!).queryByText(/项需要核对/), null);
   }
   cleanup();
   const detail=render(<SkillRunDetailPage runId={run.run_id}/>);
   const detailHeader=within(await detail.findByTestId('run-result-header'));
   assert.equal(detailHeader.getByText(label).className,badgeClass);
   if (facts.has_issues) assert.ok(detailHeader.getByText('部分未完成、部分需人工核对。'));
   if (facts.kind==='other') assert.equal(detailHeader.queryByText('这次没有记录检查结论'),null);
   cleanup();
  }
  records[0]=saved;
  {
   const backup=[...records];
   const newer = Array.from({length:6}, (_,i)=>({...backup[0],run_id:`recent-${i}`,case_name:`较新运行 ${i}`,operator:'owner',status:'success'}));
   const pending = Array.from({length:26}, (_,i)=>({...backup[0],run_id:`attention-${i}`,case_name:`待核运行 ${i}`,operator:'owner',status:'success',
     result_status_facts:{kind:'other',state:'complete',needs_manual:true,status_key:'manual'}}));
   records.splice(0,records.length,...newer,...pending);
   const home=render(<HomePage/>);
   await home.findByRole('link',{name:/较新运行 0.*接着查看/});
   assert.equal(home.getAllByRole('link',{name:/待核运行 .*查看结果/}).length,5);
   const all=home.getByRole('link',{name:'查看全部 26 条'});
   assert.equal(all.getAttribute('href'),'/skill-runs?result_status=attention&only_mine=true');
   assert.deepEqual(listQueries.at(-2),{page_size:1,page:1,only_mine:true,include_filter_choices:false});
   assert.deepEqual(listQueries.at(-1),{page_size:5,result_status:'attention',page:1,only_mine:true,include_filter_choices:false});
   cleanup();
   navigate(all.getAttribute('href')!);
   const board=render(<SkillRunsBoardPage/>);
   await board.findByRole('link',{name:'待核运行 0'});
   assert.equal(listQueries.at(-1).result_status,'attention');
   assert.equal(listQueries.at(-1).only_mine,true);
   const state=board.getByRole('option',{name:'待处理'}).closest('select')!;
   fireEvent.change(state,{target:{value:'manual'}});
   fireEvent.click(board.getByRole('button',{name:'查询'}));
   await waitFor(()=>assert.equal(listQueries.at(-1).result_status,'manual'));
   cleanup();
   navigate('/skill-runs');
   records.splice(0,records.length,...backup);
  }
  console.log('PASS same run on home, run board and detail: 有问题 / 需人工 / 未见问题 / 已完成 / 未完成');
 }
 records.splice(0,records.length,{...records[0],runner_scope:'general',status:'success'});user={...user,role:'member'};
 Object.assign(records[0],{result_completion:{state:'incomplete',label:'还有内容未完成'}});
 const successful=render(<SkillRunsBoardPage/>);await waitFor(()=>assert.ok(successful.getAllByRole('link',{name:'查看'}).length));
 assert.equal(successful.queryAllByText('成功').filter(el=>el.tagName!=='OPTION').length,0);
 assert.equal(successful.queryByText('还有内容未完成'),null);
 assert.equal(successful.queryByRole('link',{name:'查看未完成原因'}),null);
 assert.ok(successful.getByRole('cell',{name:'已完成'}));
 assert.equal(successful.queryByText('点击名称查看运行详情'),null);
 assert.equal(successful.queryByRole('button',{name:'更多操作'}),null);assert.equal(successful.queryByRole('button',{name:'查看详情'}),null);cleanup();
 {
  const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  fireEvent.click(view.getByRole('button',{name:/更多筛选/}));
  const completion=Array.from(document.querySelectorAll('select')).find(el=>el.textContent?.includes('已结束但有未完成项'))!;
  fireEvent.change(completion,{target:{value:'incomplete'}});
  listFailure=true;fireEvent.click(view.getByRole('button',{name:/查询/}));
  await waitFor(()=>assert.match(view.getByRole('alert').textContent!,/暂时无法读取运行记录.*已保留筛选条件/));
  assert.equal(completion.value,'incomplete');assert.equal(view.queryByText('正在刷新'),null);
  assert.ok(view.getAllByRole('link',{name:'查看'}).length);
  listFailure=false;fireEvent.click(view.getByRole('button',{name:'重试筛选'}));
  await waitFor(()=>assert.equal(view.queryByRole('alert'),null));
  assert.equal(listQueries.at(-1).completion,'incomplete');
  const originalTimeout=globalThis.setTimeout;
  globalThis.setTimeout=((fn:any,ms?:number,...args:any[])=>originalTimeout(fn,ms===30_000?5:ms,...args)) as typeof setTimeout;
  try {
   listHang=true;fireEvent.click(view.getByRole('button',{name:/刷新/}));
   await waitFor(()=>assert.match(view.getByRole('alert').textContent!,/超时/));
   assert.equal(view.queryByText('正在刷新'),null);assert.equal(completion.value,'incomplete');
  } finally {globalThis.setTimeout=originalTimeout;listHang=false;cleanup();}
 }
 {
  // A shared URL is the initial request, with every existing filter and pagination restored.
  const expected={keyword:'合成上传.xlsx',status:'success',completion:'incomplete',limit_code:'time_cap',
   skill_id:'skill-a',conclusion:'合理',edited:true,date_from:'2026-10-01',date_to:'2026-10-31',page:2,page_size:20};
  const params=new URLSearchParams(Object.entries(expected).map(([key,value])=>[key,String(value)]));
  params.set('from','shared');navigate(`/skill-runs?${params}`);
  totalOverride=100;
  const before=listQueries.length;let view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(listQueries.length>before));
  const {limit_code: _technicalFilter, ...publicFilters}=expected;
  assert.deepEqual(listQueries[before],publicFilters,'member keeps business filters but drops technical filters');
  const keyword=()=>view.getByPlaceholderText(/文件名/) as HTMLInputElement;
  const select=(label:string)=>Array.from(document.querySelectorAll('select')).find(el=>el.textContent?.includes(label))!;
  assert.equal(keyword().value,expected.keyword);assert.equal(select('全部状态').value,'success');
  assert.equal(select('全部能力').value,'skill-a');assert.equal(select('全部结论').value,'合理');
  assert.equal(select('全部完成情况').value,'incomplete');assert.equal(select('全部限制'),undefined);
  assert.equal(view.getByRole('checkbox',{name:'只看改过的'}).getAttribute('aria-checked'),'true');
  assert.deepEqual(Array.from(document.querySelectorAll('input[type=date]')).map((el:any)=>el.value),['2026-10-01','2026-10-31']);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  const detailHref=view.getAllByRole('link',{name:'查看'})[0].getAttribute('href')!;
  const returnTo=new URL(detailHref,'http://localhost').searchParams.get('returnTo')!;
  params.delete("limit_code");
  assert.equal(returnTo,`/skill-runs?${params}`);
  // Refresh and the existing detail breadcrumb both remount using the same complete filter URL.
  cleanup();navigate(detailHref);navigate(returnTo);view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.equal(keyword().value,expected.keyword));
  assert.deepEqual(listQueries.at(-1),publicFilters);
  fireEvent.change(keyword(),{target:{value:'  下一份.pdf  '}});fireEvent.click(view.getByRole('button',{name:/查询/}));
  await waitFor(()=>assert.equal(new URLSearchParams(window.location.search).get('keyword'),'下一份.pdf'));
  assert.equal(new URLSearchParams(window.location.search).get('page'),null,'query resets to the default first page');
  assert.equal(new URLSearchParams(window.location.search).get('from'),'shared','unrelated parameters survive');
  assert.equal(listQueries.at(-1).keyword,'下一份.pdf');
  // Pagination writes the URL too, using the real pagination callbacks.
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  const paging=view.getByText('1 / 5').parentElement!;
  fireEvent.click(paging.querySelectorAll('button')[2]);
  await waitFor(()=>assert.equal(new URLSearchParams(window.location.search).get('page'),'2'));
  assert.equal(listQueries.at(-1).page,2);
  assert.equal(listQueries.at(-1).keyword,'下一份.pdf');
  fireEvent.change(select('50'),{target:{value:'50'}});
  await waitFor(()=>assert.equal(new URLSearchParams(window.location.search).get('page_size'),'50'));
  assert.equal(listQueries.at(-1).page,1);
  // Back/forward provides an earlier URL without remounting the board.
  const {act}=require('@testing-library/react');
  await act(async()=>navigate(returnTo));
  await waitFor(()=>assert.equal(keyword().value,expected.keyword));
  assert.deepEqual(listQueries.at(-1),publicFilters);
  if(process.env.RUNSBOARD_EVIDENCE_DIR){
   const snapshot=document.documentElement.cloneNode(true) as HTMLElement;
   const liveOptions=document.querySelectorAll('option');
   snapshot.querySelectorAll('option').forEach((option,index)=>option.toggleAttribute('selected',liveOptions[index].selected));
   require('node:fs').writeFileSync(`${process.env.RUNSBOARD_EVIDENCE_DIR}/filters-restored.dom.html`,snapshot.outerHTML);
  }
  fireEvent.click(view.getByRole('button',{name:/清空筛选/}));
  await waitFor(()=>assert.deepEqual(Object.fromEntries(new URLSearchParams(window.location.search)),{from:'shared',page_size:'20'}));
  assert.deepEqual(listQueries.at(-1),{page:1,page_size:20});assert.equal(keyword().value,'');
  cleanup();navigate('/skill-runs?status=bad&completion=bad&limit_code=bad&page=-2&page_size=10000&date_from=bad');
  view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.deepEqual(listQueries.at(-1),{page:1,page_size:10}));
  cleanup();navigate('/skill-runs');totalOverride=undefined;
 }
 console.log('Run board DOM: viewer/owner/non-owner/admin mutation entries, preserved read and retired export absent, no duplicate scheduler entry, conclusion/edited marker, skill/conclusion/edited filters and per-skill export passed');
})().catch(e=>{cleanup();console.error(e);process.exitCode=1;});
