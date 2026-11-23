import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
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
 DropdownMenuSeparator:()=>null,
});
// Native select so the test can pick a skill/conclusion; the real Radix select only opens on pointer events.
mock('@/components/ui/select',{
 Select:({value,onValueChange,children}:any)=><select value={value} onChange={(e:any)=>onValueChange(e.target.value)}>{children}</select>,
 SelectTrigger:()=>null,SelectValue:()=>null,SelectContent:({children}:any)=><>{children}</>,
 SelectItem:({value,children}:any)=><option value={value}>{children}</option>,
});
const toastErrors:string[]=[];mock('sonner',{toast:{error:(m:string)=>toastErrors.push(m),success:()=>{}}});
const downloads:string[]=[];mock('@/lib/artifact-export',{downloadBlob:(_blob:Blob,name:string)=>downloads.push(name)});
const realApi=require('@/lib/api');let enabled=true,unknown=false;
const records=['owner','other'].map((operator,index)=>({run_id:`run-${index}`,runner_scope:'general',case_name:`合成运行 ${index}`,patient_id_masked:'',review_types:[],status:'running',final_outcome:index===0?'超常处方':'',edited:index===0,created_at:'2026-10-13T01:00:00Z',operator,duration_ms:index===0?2432800:3725000,display_subtitle:index===0?'病案号 001234-2':'检验记录.xlsx'}));
const listQueries:any[]=[];const exportQueries:any[]=[];let exportStatus=200, exportErrorCode='no_runs_to_export'; let listFailure=false, listHang=false;
let totalOverride:number|undefined;
let pendingList:Promise<void> | undefined;
mock('@/lib/api',{...realApi,
 listSkillRuns:async(q:any,signal?:AbortSignal)=>{listQueries.push(q);
 if(listFailure)throw new Error('HTTP 504');
 if(listHang)return new Promise((_resolve,reject)=>signal?.addEventListener('abort',()=>reject(new Error('aborted'))));
 await pendingList;
 return {items:totalOverride===0?[]:records,total:totalOverride??records.length,page:1,page_size:10,skills:[{skill_id:'skill-a',skill_name:'合成能力甲'}],conclusions:['category:issue','category:manual','category:clear','category:incomplete','category:batch','category:other']};},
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
 getFeatureFlagsResult:async()=>({flags:{scheduler:enabled},statusUnknown:unknown})});
const {SkillRunsBoardPage}=require('./SkillRunsBoardPage');
const {render,waitFor,cleanup,fireEvent}=require('@testing-library/react') as typeof import('@testing-library/react');
void(async()=>{
 {
  let release!:()=>void;
  totalOverride=0;
  pendingList=new Promise<void>(resolve=>{release=resolve;});
  const view=render(<SkillRunsBoardPage/>);
  assert.equal(view.queryByText('共 0 条'),null);
  assert.equal(view.queryByText('尚无分析任务'),null);
  release();
  await waitFor(()=>assert.ok(view.getByText('共 0 条')));
  cleanup();pendingList=undefined;totalOverride=undefined;
 }
 for(const role of ['viewer','member','admin']){
  user={...user,role};const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
   assert.equal(view.getAllByText('耗时 40 分 33 秒',{exact:false}).length,2);
   assert.equal(view.getAllByText('耗时 1 小时 2 分',{exact:false}).length,2);
   assert.equal(view.getAllByText('病案号 001234-2',{exact:false}).length,2);
   assert.equal(view.queryByRole('button',{name:'导出完整报告'}),null);
  assert.equal(view.queryByText('分析类型'),null);
  assert.equal(Boolean(view.queryByText('运行中遇到的限制')),role==='admin');
  assert.equal(Boolean(view.queryByRole('option',{name:'全部限制'})),role==='admin');
  assert.equal(!!view.queryByRole('link',{name:'定时任务'}),role!=='viewer');
  assert.equal(view.queryAllByRole('button',{name:'取消运行'}).length,role==='viewer'?0:role==='member'?2:4);
  assert.equal(view.queryAllByRole('button',{name:'重跑'}).length,0);
  assert.ok(view.getAllByRole('link',{name:'查看'}).length);cleanup();
 }
 for(const unavailable of ['disabled','unknown']){
  user={...user,role:'member'};enabled=unavailable!=='disabled';unknown=unavailable==='unknown';
  const view=render(<SkillRunsBoardPage/>);await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
   assert.equal(view.queryByRole('button',{name:'导出完整报告'}),null);
  assert.equal(view.queryByRole('link',{name:'定时任务'}),null);cleanup();
 }
 {
  user={...user,role:'member'};const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  // Conclusion text in the 结果 cell (mobile card + table), 已修改 only for the edited run, — for the empty one.
  assert.equal(view.getAllByText('超常处方').filter((el:Element)=>el.tagName!=='OPTION').length,2);
  assert.equal(view.getAllByText('已修改').length,2);
  assert.ok(view.getAllByText('—').length>=2);
  const exportButton=()=>view.getByRole('button',{name:/导出这个能力的结果（Excel）/}) as HTMLButtonElement;
  assert.equal(exportButton().disabled,true);
  const selects=Array.from(document.querySelectorAll('select')) as HTMLSelectElement[];
  const skillSelect=selects.find((el)=>el.textContent?.includes('全部能力'))!;
  const conclusionSelect=selects.find((el)=>el.textContent?.includes('全部结论'))!;
  const completionSelect=selects.find((el)=>el.textContent?.includes('已结束但有未完成项'))!;
  assert.deepEqual(Array.from(conclusionSelect.options).map((o)=>o.textContent),['全部结论','有问题','需人工','未见问题','未完成','批量','其他结论']);
  fireEvent.change(conclusionSelect,{target:{value:'category:issue'}});
  fireEvent.change(skillSelect,{target:{value:'skill-a'}});
  assert.equal(conclusionSelect.value,'__all__','choosing a skill resets the conclusion choice');
  fireEvent.change(conclusionSelect,{target:{value:'category:clear'}});
  fireEvent.change(completionSelect,{target:{value:'success_incomplete'}});
  fireEvent.click(view.getByRole('checkbox'));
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
  assert.deepEqual(downloads,['合成能力甲.xlsx']);
  exportStatus=500;await waitFor(()=>assert.equal(exportButton().disabled,false));fireEvent.click(exportButton());
  await waitFor(()=>assert.equal(toastErrors.at(-1),'导出失败，请稍后重试'));
  fireEvent.click(view.getByRole('button',{name:/重置/}));
  await waitFor(()=>assert.equal(exportButton().disabled,true));
  const cleared=listQueries.at(-1);
  assert.equal(cleared.skill_id,undefined);assert.equal(cleared.conclusion,undefined);assert.equal(cleared.edited,undefined);
  assert.equal(cleared.completion,undefined);assert.equal(completionSelect.value,'__all__');
  assert.equal(skillSelect.value,'__all__');assert.equal(view.getByRole('checkbox').getAttribute('aria-checked'),'false');
  cleanup();exportStatus=200;
 }
 records.splice(0,records.length,{...records[0],runner_scope:'general',status:'success'});enabled=true;unknown=false;user={...user,role:'member'};
 Object.assign(records[0],{result_completion:{state:'incomplete',label:'还有内容未完成'}});
 const successful=render(<SkillRunsBoardPage/>);await waitFor(()=>assert.ok(successful.getAllByRole('link',{name:'查看'}).length));
 assert.equal(successful.queryAllByText('成功').filter(el=>el.tagName!=='OPTION').length,0);
 assert.equal(successful.getAllByText('还有内容未完成').length,2);
 assert.equal(successful.queryByText('点击名称查看运行详情'),null);
 assert.equal(successful.queryByRole('button',{name:'更多操作'}),null);assert.equal(successful.queryByRole('button',{name:'查看详情'}),null);cleanup();
 {
  const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
  const completion=Array.from(document.querySelectorAll('select')).find(el=>el.textContent?.includes('已结束但有未完成项'))!;
  fireEvent.change(completion,{target:{value:'incomplete'}});
  listFailure=true;fireEvent.click(view.getByRole('button',{name:/查询/}));
  await waitFor(()=>assert.match(view.getByRole('alert').textContent!,/504.*已保留筛选条件/));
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
  assert.equal(view.getByRole('checkbox').getAttribute('aria-checked'),'true');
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
  fireEvent.click(view.getByRole('button',{name:/重置/}));
  await waitFor(()=>assert.deepEqual(Object.fromEntries(new URLSearchParams(window.location.search)),{from:'shared',page_size:'20'}));
  assert.deepEqual(listQueries.at(-1),{page:1,page_size:20});assert.equal(keyword().value,'');
  cleanup();navigate('/skill-runs?status=bad&completion=bad&limit_code=bad&page=-2&page_size=10000&date_from=bad');
  view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.deepEqual(listQueries.at(-1),{page:1,page_size:10}));
  cleanup();navigate('/skill-runs');totalOverride=undefined;
 }
 console.log('Run board DOM: viewer/owner/non-owner/admin mutation entries, preserved read and retired export absent, disabled/unknown scheduler, conclusion/edited marker, skill/conclusion/edited filters and per-skill export passed');
})().catch(e=>{cleanup();console.error(e);process.exitCode=1;});
