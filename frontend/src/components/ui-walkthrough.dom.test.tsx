import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','localStorage'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('next/link',{__esModule:true,default:React.forwardRef<HTMLAnchorElement,any>(({children,...p},ref)=><a ref={ref} {...p}>{children}</a>)});
const router={push:()=>{},replace:()=>{}};const params=new URLSearchParams();
mock('next/navigation',{useRouter:()=>router,useSearchParams:()=>params});
mock('@/components/layout/header',{Header:({children,breadcrumbs}:any)=><header><nav>{breadcrumbs?.map((b:any,i:number)=><span key={i}>{b.label}</span>)}</nav>{children}</header>});
mock('@/components/layout/main',{Main:({children}:any)=><main>{children}</main>});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'owner',role:'member',access_profile:'standard',is_clinical_reviewer:true}})});
mock('@/app/(admin)/vocabulary/VocabularyWorkspace',{VocabularyWorkspace:()=> <div>合成词库</div>});
mock('@/components/scheduled-tasks/TaskDialog',{TaskDialog:()=>null});
// Exercise the empty change generated during controlled Select registration.
// The real page must reject it before any versions API request.
mock('@/components/ui/select',{
 Select:({children,onValueChange}:any)=>{React.useEffect(()=>{onValueChange?.('');},[]);return <div>{children}</div>;},
 SelectContent:({children}:any)=><div>{children}</div>,SelectTrigger:({children}:any)=><div>{children}</div>,SelectValue:({placeholder}:any)=><span>{placeholder}</span>,SelectItem:({children}:any)=><span>{children}</span>,
});
const api=require('@/lib/api') as typeof import('@/lib/api');
let versions:string[]=[];let errors:string[]=[];let downloads:any[]=[];
mock('sonner',{toast:{error:(s:string)=>errors.push(s),success:()=>{}}});
mock('@/lib/api',{...api,listSkills:async()=>[{skill_id:'synthetic-skill',skill_name:'合成能力'}],listSkillVersions:async(id:string)=>{versions.push(id);return [{skill_version_id:'synthetic-version',skill_id:id,version_label:'1',is_published:false,validation_result:'entry_shell_required',created_at:'2026-10-08T17:26:00Z'}];},getFeatureFlags:async()=>({scheduler:true}),listScheduledTasks:async()=>({items:[],total:0,distinct_skills:[]}),exportVocabulary:async(...args:any[])=>{downloads.push(args);return new Blob(['synthetic-template']);}});
Object.defineProperty(URL,'createObjectURL',{value:()=> 'blob:template',configurable:true});Object.defineProperty(URL,'revokeObjectURL',{value:()=>{},configurable:true});dom.window.HTMLAnchorElement.prototype.click=()=>{};
async function main(){
 const {render,waitFor,fireEvent,cleanup}=await import('@testing-library/react');
 const {default:ReleasesPage}=await import('@/app/(admin)/releases/page');
 let view=render(<ReleasesPage/>);await waitFor(()=>assert.ok(view.getByText('版本编号')));
 await waitFor(()=>assert.ok(versions.length));assert.deepEqual(versions,['synthetic-skill']);assert.deepEqual(errors,[]);
 assert.doesNotMatch(view.container.textContent||'',/Release Center|Version ID|rollback|entry_shell_required|Default Agent|Skill|published|draft/);
 assert.ok(view.getByText('请先补全能力入口'));assert.ok(view.getByText('2026-10-09 01:26'));cleanup();
 const {default:VocabularyPage}=await import('@/app/(admin)/vocabulary/page');view=render(<VocabularyPage/>);
 assert.ok(view.getByRole('heading',{name:'用药写法词库'}));assert.match(view.getByRole('navigation').textContent||'',/用药写法词库/);cleanup();
 const {VocabularyImportExport}=await import('@/app/(admin)/vocabulary/VocabularyImportExport');
 view=render(<VocabularyImportExport detail={{scope_id:'hospital',kind:'hospital',concepts:[]} as never} disabled={false} onSaved={()=>{}}/>);
 fireEvent.click(view.getByRole('button',{name:'导入词库'}));fireEvent.click(view.getByRole('button',{name:'下载导入模板'}));
 await waitFor(()=>assert.deepEqual(downloads,[['hospital','xlsx',true]]));assert.doesNotMatch(view.container.textContent||'',/含义标识决定对应含义/);cleanup();
 const {default:ScheduledTasksPage}=await import('@/app/(reviewer)/scheduled-tasks/page');view=render(<ScheduledTasksPage/>);
 await waitFor(()=>assert.ok(view.getByRole('heading',{name:'定时任务'})));
 assert.ok(view.getAllByRole('button',{name:'新建定时任务'}).length>=1);assert.match(view.container.textContent||'',/全部能力/);assert.doesNotMatch(view.container.textContent||'',/技能|定时执行|计划执行|定时任务中心/);cleanup();
 const {ChatLoadError}=await import('./chat/ChatLoadError');
 for(const status of [403,404]){
  globalThis.fetch=async()=>new Response(JSON.stringify({detail:status===403?'forbidden':'not found'}),{status});
  let error:any;try{await api.getChatSession('synthetic');}catch(e){error=e;}
  assert.equal(error.status,status);assert.match(error.message,status===403?/没有权限/:/不存在或已删除/);
  view=render(<ChatLoadError message={error.message}/>);assert.equal(view.getByRole('link',{name:'返回任务列表'}).getAttribute('href'),'/chat');assert.equal(view.getByRole('link',{name:'新建任务'}).getAttribute('href'),'/chat');cleanup();
 }
 for(const fn of [api.clearChatMessages,api.deleteChatSession,()=>api.updateChatSession('s',{title:'合成标题'}),api.clearChatSessions]){
  globalThis.fetch=async()=>new Response('{}',{status:500});let error:any;try{await (fn as any)('s');}catch(e){error=e;}assert.match(error.message,/[\u3400-\u9fff]/);assert.doesNotMatch(error.message,/Failed/);
 }
 assert.match(new api.ApiRequestError(404,'Not Found').message,/不存在/);
 console.log('UI walkthrough DOM: releases empty selection/copy, vocabulary heading/template, scheduled task copy, 403/404 navigation and API errors passed');
}
main().catch(e=>{console.error(e);process.exitCode=1});
