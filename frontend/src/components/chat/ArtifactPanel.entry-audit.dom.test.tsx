import assert from 'node:assert/strict';
import React from 'react';
import { mock, notices } from './entry-audit-test-support';
const api=require('../../lib/api');
let versionMode:'denied'|'failed'|'empty'|'ok'='denied';
let versionRequests=0;
mock('../../lib/api',{...api,fetchArtifactContent:async()=>({version_number:1,content_text:'合成结果内容'}),
  fetchArtifactVersions:async()=>{versionRequests++;if(versionMode==='denied')throw new api.ApiRequestError(403,'synthetic denial');
    if(versionMode==='failed')throw new Error('synthetic network failure');
    return {versions:versionMode==='empty'?[]:[{version_number:1,edit_source:'system'}]};},
});
mock('./rich-artifacts',{RichArtifactView:()=> <div>合成富结果</div>});

async function main(){
  const {render,screen,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const {ArtifactPanel}=await import('./ArtifactPanel');
  let passed=0;
  async function test(name:string,fn:()=>Promise<void>){cleanup();notices.length=0;await fn();passed++;console.log(`PASS ${name}`);}
  const data={id:'artifact-synthetic',artifactId:'artifact-synthetic',type:'text' as const,code:'合成结果内容',language:'text',currentVersion:1};
  const openVersions=()=>fireEvent.keyDown(screen.getByRole('button',{name:/v1.*▾/}),{key:'Enter'});
  for(const fail of ['denied','failed'] as const){
    await test(`${fail}版本加载失败可重试，空列表仅在成功返回时出现`,async()=>{
      versionMode=fail;render(<ArtifactPanel data={data} onClose={()=>{}}/>);openVersions();
      await waitFor(()=>assert.ok(screen.getByText('加载结果版本列表失败，请重试')));
      assert.equal(screen.queryByText('暂无历史版本'),null);const before=versionRequests;
      versionMode='empty';fireEvent.click(screen.getByRole('menuitem',{name:'重试加载版本'}));
      await waitFor(()=>assert.ok(screen.getByText('暂无历史版本')));assert.equal(versionRequests,before+1);
      assert.equal(screen.queryByText('加载结果版本列表失败，请重试'),null);
    });
  }
  await test('版本重试成功显示真实版本',async()=>{
    versionMode='denied';render(<ArtifactPanel data={data} onClose={()=>{}}/>);openVersions();
    await waitFor(()=>assert.ok(screen.getByText('加载结果版本列表失败，请重试')));versionMode='ok';
    fireEvent.click(screen.getByRole('menuitem',{name:'重试加载版本'}));await waitFor(()=>assert.ok(screen.getByRole('menuitem',{name:'v1 · 系统生成'})));
  });
  for(const rich of [false,true]){
    await test(`${rich?'富':'普通'}结果clipboard被拒绝明确失败，成功才显示已复制`,async()=>{
      let reject=true;let copied='';Object.defineProperty(navigator,'clipboard',{value:{writeText:async(text:string)=>{
        if(reject)throw new Error('synthetic clipboard denial');copied=text;
      }},configurable:true});
      const richArtifact={id:'rich-synthetic',artifactType:'table',renderer:'table.v1',title:'合成表格',
        capabilities:{copy:'data',download:'none'},source:{kind:'inline_table',spec:{columns:[{key:'name',label:'项目'}],rows:[{name:'合成项'}]}}};
      render(<ArtifactPanel data={{id:'copy',type:'text',code:'合成结果内容',language:'text',...(rich?{richArtifact:richArtifact as never}:{})}} onClose={()=>{}}/>);
      const name=rich?'复制结构化数据':'复制';fireEvent.click(screen.getByRole('button',{name}));
      await waitFor(()=>assert.ok(notices.includes('复制结果失败，请重试或手动选中文字复制')));
      assert.equal(screen.queryByRole('button',{name:'已复制'}),null);reject=false;fireEvent.click(screen.getByRole('button',{name}));
      await waitFor(()=>assert.ok(screen.getByRole('button',{name:'已复制'})));assert.match(copied,rich?/合成项/:/合成结果内容/);
    });
  }
  cleanup();console.log(`ArtifactPanel entry audit: ${passed} passed, 0 failed`);process.exit(0);
}
main().catch(error=>{console.error(error);process.exit(1);});
