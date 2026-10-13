import assert from 'node:assert/strict';
import React from 'react';
import { mock, notices, setRole } from './entry-audit-test-support';
const api=require('../../lib/api');
let installFailure=true;
let installsEmpty=true;
let installLoads=0;
let artifactFailure:403|404|500|null=500;
let closes=0;
let views=0;
const run={run_id:'synthetic-run',skill_name:'合成执行',status:'success',session_id:'existing',created_at:'2026-10-12T00:00:00Z',
  artifacts:[{filename:'synthetic.md',downloadable:true}]};
mock('../../lib/api',{...api,getFeatureFlags:async()=>({skill_market:true}),
  listMarketListings:async()=>[{listing_id:'synthetic-listing',skill_name:'合成广场能力',trust_level:'official'}],
  listMyInstalls:async()=>{installLoads++;if(installFailure)throw new api.ApiRequestError(403,'synthetic denial');
    return installsEmpty?[]:[{install_id:'synthetic-install',listing_id:'synthetic-listing',skill_name:'合成已安装能力'}];},
  getSessionRuns:async()=>({runs:[run]}),
  downloadChatArtifact:async()=>{if(artifactFailure)throw new api.ApiRequestError(artifactFailure,'synthetic failure');},
  fetchChatArtifactText:async()=>{if(artifactFailure)throw new api.ApiRequestError(artifactFailure,'synthetic failure');return '合成结果';},
});
mock('../layout/header',{Header:()=>null});mock('../layout/main',{Main:({children}:React.PropsWithChildren)=> <div>{children}</div>});
mock('./useSavedArtifacts',{useSavedArtifacts:()=>({isSaved:()=>false,isSaving:()=>false,saveArtifact:async()=>({})})});

async function main(){
  const {render,screen,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const {default:MarketPage}=await import('../../app/(reviewer)/market/page');
  const {RunHistoryDrawer}=await import('./RunHistoryDrawer');
  let passed=0;
  async function test(name:string,fn:()=>Promise<void>){cleanup();notices.length=0;await fn();passed++;console.log(`PASS ${name}`);}
  for(const empty of [true,false]){
    await test(`安装列表403失败可重试至${empty?'空列表':'已安装列表'}`,async()=>{
      installFailure=true;installsEmpty=empty;render(<MarketPage/>);
      await waitFor(()=>assert.ok(screen.getByText('加载已安装能力列表失败，请重试')));
      await waitFor(()=>assert.ok(screen.getByRole('button',{name:'安装'})));
      assert.equal((screen.getByRole('button',{name:'安装'}) as HTMLButtonElement).disabled,true);
      fireEvent.mouseDown(screen.getByRole('tab',{name:'我的已安装'}),{button:0,ctrlKey:false});
      assert.equal(screen.queryByText('尚未安装任何能力'),null);
      const before=installLoads;installFailure=false;fireEvent.click(screen.getByRole('button',{name:'重试加载已安装能力'}));
      await waitFor(()=>assert.ok(screen.getByText(empty?'尚未安装任何能力':'合成已安装能力')));
      assert.equal(installLoads,before+1);assert.equal(screen.queryByText('加载已安装能力列表失败，请重试'),null);
    });
  }
  for(const status of [500,403,404] as const){
    await test(`产物查看和下载${status}失败显示可操作提示并保留抽屉`,async()=>{
      setRole('viewer');artifactFailure=status;closes=0;views=0;
      const view=render(<RunHistoryDrawer sessionId="existing" scope="session" open onClose={()=>{closes++;}} onOpenArtifact={()=>{views++;}}/>);
      await waitFor(()=>assert.ok(screen.getByTitle('查看')));
      assert.equal(screen.queryByRole('button',{name:'保存'}),null,'viewer does not receive write action');
      setRole('member');
      view.rerender(<RunHistoryDrawer sessionId="existing" scope="session" open onClose={()=>{closes++;}} onOpenArtifact={()=>{views++;}}/>);
      assert.ok(screen.getByRole('button',{name:'保存'}),'member retains the existing save action');
      setRole('viewer');
      view.rerender(<RunHistoryDrawer sessionId="existing" scope="session" open onClose={()=>{closes++;}} onOpenArtifact={()=>{views++;}}/>);
      assert.equal(screen.queryByRole('button',{name:'保存'}),null);
      fireEvent.click(screen.getByTitle('查看'));
      await waitFor(()=>assert.ok(notices.includes(status===403?'无权查看该产物，请联系管理员确认权限':status===404?'该产物不存在，请重新生成':'查看产物失败，请重试')));
      assert.equal(closes,0);assert.equal(views,0);fireEvent.click(screen.getByTitle('下载'));
      await waitFor(()=>assert.ok(notices.includes(status===500?'下载产物失败，请重试':'该产物无法下载或不存在，请检查权限或重新生成')));
      artifactFailure=null;fireEvent.click(screen.getByTitle('查看'));
      await waitFor(()=>assert.equal(views,1));assert.equal(closes,1);
      const before=notices.length;fireEvent.click(screen.getByTitle('下载'));
      await new Promise(resolve=>setTimeout(resolve,0));assert.equal(notices.length,before);
    });
  }
  cleanup();console.log(`Entry market/run history: ${passed} passed, 0 failed`);process.exit(0);
}
main().catch(error=>{console.error(error);process.exit(1);});
