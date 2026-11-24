import assert from 'node:assert/strict';
import { React, mock } from '../../tests/entry-audit/dom-setup';
let path='/platform-config', flags:Record<string,boolean>={chat:true,scheduler:true}, flagFailure=false;
let account={user_id:'owner',username:'synthetic',role:'member',access_profile:'standard'};
const redirects:string[]=[];
mock('next/navigation',{usePathname:()=>path,useRouter:()=>({replace:(href:string)=>redirects.push(href),push:()=>{}})});
const realApi=require('./api');
mock('@/lib/api',{...realApi,getAuthToken:()=>null,getUserId:()=> 'owner',setUserId:()=>{},
  getFeatureFlagsResult:async()=>{if(flagFailure)throw Error('offline');return {flags};}});
Object.assign(globalThis,{fetch:async()=>({ok:true,json:async()=>({data:account})})});
const {AuthProvider,AuthGuard}=require('./auth-context');
const bucket={items:[],loading:false,error:null};
mock('@/components/search/useUnifiedSearch',{useUnifiedSearch:()=>({featureFlags:flags,chatBucket:bucket,fileBucket:bucket,capabilityBucket:bucket,pageBucket:bucket,totalResults:0,hasLoading:false,hasError:false}),getSearchPageHref:()=>'/search'});
mock('@/components/ui/command',{
  Command:({children}:React.PropsWithChildren)=><div>{children}</div>,
  CommandInput:()=> <input aria-label="搜索"/>, CommandList:({children}:any)=><div>{children}</div>,
  CommandGroup:({children}:any)=><div>{children}</div>,CommandItem:({children,onSelect}:any)=><button onClick={onSelect}>{children}</button>,
  CommandShortcut:({children}:any)=><span>{children}</span>,CommandEmpty:()=>null,CommandSeparator:()=>null,
});
const {GlobalSearchCommand}=require('@/components/search/GlobalSearchCommand');
const {OPEN_GLOBAL_SEARCH_EVENT}=require('@/components/search/global-search-events');
const {render,waitFor,cleanup,act,fireEvent}=require('@testing-library/react') as typeof import('@testing-library/react');
void(async()=>{
  path='/admin-settings';
  const immediateFetch=globalThis.fetch;
  for(const role of ['member','admin']){
    let allowAuth!:()=>void;
    const authPending=new Promise<void>(resolve=>{allowAuth=resolve;});
    globalThis.fetch=async (input, init)=>{
      await authPending;
      return immediateFetch(input,init);
    };
    account={...account,role};
    const settings=render(<AuthProvider><AuthGuard><p>protected settings</p></AuthGuard></AuthProvider>);
    assert.ok(settings.getByRole('heading',{name:'系统设置'}));
    assert.equal(settings.queryByText('protected settings'),null);
    await act(async()=>allowAuth());
    if(role==='member'){
      await waitFor(()=>assert.ok(settings.getByRole('heading',{name:'无权访问'})));
      assert.equal(settings.queryByText('protected settings'),null);
    }else{
      await waitFor(()=>assert.ok(settings.getByText('protected settings')));
    }
    cleanup();
  }
  globalThis.fetch=immediateFetch;
  for(const route of ['/platform-config', '/platform-config/encounter-trials']){
    path=route;
    for(const role of ['member','viewer']){
      account={...account,role};
      const view=render(<AuthProvider><AuthGuard><p>protected content</p></AuthGuard></AuthProvider>);
      await waitFor(()=>assert.ok(view.getByRole('heading',{name:'无权访问'})));
      assert.equal(view.queryByText('protected content'),null);
      assert.equal(view.getByRole('link',{name:'返回首页'}).getAttribute('href'),'/');
      assert.deepEqual(redirects,[]);cleanup();
    }
  }
  path='/skills/sample-skill/trials/sample-run';
  for(const role of ['member','admin','viewer']){
    account={...account,role};
    const view=render(<AuthProvider><AuthGuard><p>试跑报告页面</p></AuthGuard></AuthProvider>);
    if(role==='viewer'){
      await view.findByRole('heading',{name:'无权访问'});
      assert.equal(view.queryByText('试跑报告页面'),null);
    }else{
      await view.findByText('试跑报告页面');
      assert.equal(view.queryByRole('heading',{name:'无权访问'}),null);
    }
    assert.deepEqual(redirects,[]);cleanup();
  }
  console.log('Trial AuthGuard DOM: member/admin admitted, viewer blocked');
  account={...account,role:'member'};
  for(const failure of [false,true]){
    path='/scheduled-tasks';flags={scheduler:false,chat:true};flagFailure=failure;
    const view=render(<AuthProvider><AuthGuard><p>protected content</p></AuthGuard></AuthProvider>);
    await waitFor(()=>assert.ok(view.getByRole('heading',{name:'功能未开启'})));
    assert.equal(view.queryByText('protected content'),null);assert.ok(view.getByRole('link',{name:'返回首页'}));cleanup();
  }
  flagFailure=false;flags={chat:true,scheduler:true};path='/scheduled-tasks';
  const allowed=render(<AuthProvider><AuthGuard><p>allowed content</p></AuthGuard></AuthProvider>);
  await waitFor(()=>assert.ok(allowed.getByText('allowed content')));cleanup();
  account={...account,access_profile:'chat_first'};path='/patient-records/synthetic';
  const patient=render(<AuthProvider><AuthGuard><p>protected content</p></AuthGuard></AuthProvider>);
  await waitFor(()=>assert.ok(patient.getByRole('heading',{name:'无权访问病历'})));assert.deepEqual(redirects,[]);cleanup();
  path='/library';const offChat=render(<AuthProvider><AuthGuard><p>protected content</p></AuthGuard></AuthProvider>);
  await waitFor(()=>assert.ok(offChat.getByRole('link',{name:'返回对话'})));assert.equal(offChat.queryByText('protected content'),null);cleanup();
  flags={chat:false};path='/chat';
  const noReturn=render(<AuthProvider><AuthGuard><p>protected content</p></AuthGuard></AuthProvider>);
  await waitFor(()=>assert.ok(noReturn.getByRole('heading',{name:'功能未开启'})));
  fireEvent.click(noReturn.getByRole('button',{name:'返回登录'}));assert.deepEqual(redirects,['/login']);redirects.length=0;cleanup();
  for(const [profile,chat] of [['standard',false],['chat_first',true],['chat_first',false]] as const){
    account={...account,access_profile:profile};flags={chat};
    const search=render(<AuthProvider><GlobalSearchCommand/></AuthProvider>);
    await act(async()=>{});await act(async()=>window.dispatchEvent(new Event(OPEN_GLOBAL_SEARCH_EVENT)));
    if(profile==='standard'){
      assert.equal(search.queryByRole('button',{name:'新建对话'}),null);
      assert.ok(search.getByRole('button',{name:/打开资料库/}));assert.ok(search.getByRole('button',{name:/打开完整搜索页/}));
    }else{
      assert.equal(search.queryByRole('button',{name:/打开资料库/}),null);
      assert.equal(search.queryByRole('button',{name:/打开完整搜索页/}),null);
      assert.equal(!!search.queryByRole('button',{name:'新建对话'}),chat);
    }
    cleanup();
  }
  console.log('Entry navigation DOM: member/viewer denied, disabled/failed flags, allowed page, chat-first patient exception and filtered shortcuts passed');
})().catch(e=>{cleanup();console.error(e);process.exitCode=1;});
