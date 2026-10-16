import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
 DocumentFragment:dom.window.DocumentFragment, HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,
 getComputedStyle:dom.window.getComputedStyle.bind(dom.window)}))Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
mock('next/navigation',{useRouter:()=>({push:()=>{}})});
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
const realApi=require('@/lib/api');let enabled=true,unknown=false;
const records=['owner','other'].map((operator,index)=>({run_id:`run-${index}`,runner_scope:'general',case_name:`合成运行 ${index}`,patient_id_masked:'',review_types:[],status:'running',final_outcome:'',created_at:'2026-10-13T01:00:00Z',operator}));
mock('@/lib/api',{...realApi,listSkillRuns:async()=>({items:records,total:2,page:1,page_size:10}),getFeatureFlagsResult:async()=>({flags:{scheduler:enabled},statusUnknown:unknown})});
const {SkillRunsBoardPage}=require('./SkillRunsBoardPage');
const {render,waitFor,cleanup}=require('@testing-library/react') as typeof import('@testing-library/react');
void(async()=>{
 for(const role of ['viewer','member','admin']){
  user={...user,role};const view=render(<SkillRunsBoardPage/>);
  await waitFor(()=>assert.ok(view.getAllByRole('link',{name:'查看'}).length));
   assert.equal(view.queryByRole('button',{name:'导出完整报告'}),null);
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
 records.splice(0,records.length,{...records[0],runner_scope:'general',status:'success'});enabled=true;unknown=false;user={...user,role:'member'};
 const successful=render(<SkillRunsBoardPage/>);await waitFor(()=>assert.ok(successful.getAllByRole('link',{name:'查看'}).length));
 assert.equal(successful.queryByRole('button',{name:'更多操作'}),null);assert.equal(successful.queryByRole('button',{name:'查看详情'}),null);cleanup();
 console.log('Run board DOM: viewer/owner/non-owner/admin mutation entries, preserved read and retired export absent and disabled/unknown scheduler passed');
})().catch(e=>{cleanup();console.error(e);process.exitCode=1;});
