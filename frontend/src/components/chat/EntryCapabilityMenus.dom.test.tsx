import assert from 'node:assert/strict';
import React from 'react';
import { mock, notices, skill } from './entry-audit-test-support';

const api=require('../../lib/api');
let skillsMode:'ok'|'empty'|'failed'='ok';
let modelFailure=true;
let modelUpdates=0;
let skillsRequests=0;
const session={session_id:'existing',session_type:'chat',runtime_kind:'pi_v1',model_name:'model-a',message_count:1,messages:[]};
mock('../../lib/api',{...api,
  listChatModels:async()=>({models:[{id:'model-a',name:'模型甲',default:true},{id:'model-b',name:'模型乙'}]}),
  listSkills:async()=>{
    skillsRequests++;
    if(skillsMode==='failed') throw new api.ApiRequestError(403,'synthetic denial');
    return skillsMode==='empty'?[]:[skill('skill-one'),skill('skill-two',{owner_user_id:'other',published_version:'v2'}),skill('draft',{status:'draft'}),skill('archived',{archived_at:'2026-10-01'})];
  },
  listDistilledDocuments:async()=>({documents:[]}),getChatSession:async()=>session,
  updateChatSession:async(_id:string,patch:object)=>{modelUpdates++;if(modelFailure)throw new api.ApiRequestError(403,'synthetic denial');return {...session,...patch};},
});
// These side panels are unrelated to capability/model controls.
mock('./SessionFilesPanel',{SessionFilesPanel:()=>null});
mock('./RunHistoryDrawer',{RunHistoryDrawer:()=>null});
mock('../document-distillation/DocumentSetPickerDialog',{DocumentSetPickerDialog:()=>null});

async function main(){
  const {render,screen,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const {NewTaskComposer}=await import('./NewTaskComposer');
  const {default:ChatSessionPage}=await import('../../app/(reviewer)/chat/[sessionId]/page');
  const {ChatView}=await import('./ChatView');
  const {ChatInputArea}=await import('./ChatInputArea');
  const {TooltipProvider}=await import('../ui/tooltip');
  let passed=0;
  async function test(name:string,fn:()=>Promise<void>){cleanup();notices.length=0;await fn();passed++;console.log(`PASS ${name}`);}
  const open=async()=>{fireEvent.click(screen.getByRole('button',{name:'工具'}));};
  for(const [name,Component] of [['新任务',NewTaskComposer],['已有对话',ChatSessionPage]] as const){
    await test(`${name}同名能力均可选择且排除未发布/归档`,async()=>{
      skillsMode='ok';render(<Component/>);await waitFor(()=>assert.ok(screen.getByRole('button',{name:'工具'})));await open();
      await waitFor(()=>assert.equal(screen.getAllByText('同名合成能力').length,2));
      assert.ok(screen.getByText('编号：skill-one'));assert.ok(screen.getByText('编号：skill-two'));
      assert.ok(screen.getByText(/我的能力 · v1/));assert.ok(screen.getByText(/v2 · 更新于/));
      assert.equal(screen.queryByText('编号：draft'),null);assert.equal(screen.queryByText('编号：archived'),null);
      fireEvent.click(screen.getByText('编号：skill-two'));
      assert.match((screen.getByRole('textbox') as HTMLTextAreaElement).value,/使用【同名合成能力】/);
    });
    await test(`${name}403加载失败可重试且成功空列表有独立空态`,async()=>{
      skillsMode='failed';render(<Component/>);await waitFor(()=>assert.ok(screen.getByRole('button',{name:'工具'})));await open();
      await waitFor(()=>assert.ok(screen.getByText('加载能力列表失败，请重试')));
      assert.equal(screen.queryByText('暂无可用能力'),null);
      const before=skillsRequests;skillsMode='empty';fireEvent.click(screen.getByRole('button',{name:'重试加载能力'}));
      await waitFor(()=>assert.ok(screen.getByText('暂无可用能力')));
      assert.equal(skillsRequests,before+1);assert.equal(screen.queryByText('加载能力列表失败，请重试'),null);
    });
  }
  await test('已有对话PATCH失败保留模型和菜单，点击同一模型可重试成功',async()=>{
    modelFailure=true;modelUpdates=0;let updated:unknown;
    render(<ChatView sessionId="existing" session={session as never} initialMessages={[]} initialRunProgressByToolCall={{}}
      models={[{id:'model-a',name:'模型甲',default:true},{id:'model-b',name:'模型乙',default:false}]} skills={[]} onSessionUpdate={(s)=>{updated=s;}}/>);
    await open();fireEvent.click(screen.getByRole('button',{name:'模型乙'}));
    await waitFor(()=>assert.ok(notices.includes('切换模型失败，仍使用当前模型，请重试')));
    assert.equal(updated,undefined);assert.ok(screen.getByRole('button',{name:/模型甲/}).querySelector('[aria-label="当前模型"]'));
    modelFailure=false;fireEvent.click(screen.getByRole('button',{name:'模型乙'}));
    await waitFor(()=>assert.equal((updated as {model_name:string}).model_name,'model-b'));
    assert.equal(modelUpdates,2);await waitFor(()=>assert.equal(screen.queryByRole('button',{name:'模型乙'}),null));
  });
  await test('模型锁定时不能发起PATCH',async()=>{
    const before=modelUpdates;render(<ChatView sessionId="existing" session={session as never} initialMessages={[]}
      initialRunProgressByToolCall={{}} modelSelectionLocked models={[{id:'model-b',name:'模型乙',default:false}]} skills={[]} onSessionUpdate={()=>{}}/>);
    await open();const button=screen.getByRole('button',{name:'模型乙'}) as HTMLButtonElement;
    assert.equal(button.disabled,true);fireEvent.click(button);assert.equal(modelUpdates,before);
  });
  await test('专属对话隐藏全部跨能力选择和失败重试入口',async()=>{
    render(<ChatView sessionId="existing" session={{...session,session_type:'pinned_skill',pinned_skill_id:'fixed'} as never}
      initialMessages={[]} initialRunProgressByToolCall={{}} skills={[skill('other')] as never} skillsError="加载能力列表失败，请重试"
      onRetrySkills={()=>{throw new Error('pinned retry forbidden');}} models={[{id:'model-a',name:'模型甲',default:true}]} onSessionUpdate={()=>{}}/>);
    await open();assert.ok(screen.getByRole('button',{name:/模型甲/}));assert.equal(screen.queryByText('同名合成能力'),null);
    assert.equal(screen.queryByRole('searchbox'),null);assert.equal(screen.queryByText('插入能力提示'),null);
    assert.equal(screen.queryByRole('button',{name:'重试加载能力'}),null);
  });
  await test('同名能力点击回传各自ID',async()=>{
    const ids:string[]=[];render(<TooltipProvider><ChatInputArea input="" onInputChange={()=>{}} onSubmit={()=>{}} onKeyDown={()=>{}} onStop={()=>{}}
      status="ready" models={[]} currentModel="" onModelChange={async()=>{}} skills={[skill('one'),skill('two')] as never}
      onSkillSelect={(_prompt,id)=>ids.push(id)} attachedFiles={[]} onFileSelect={()=>{}} onRemoveFile={()=>{}} fileInputRef={{current:null}}
      referencedFiles={[]} onOpenReferencePicker={()=>{}} onRemoveReference={()=>{}} onClearContext={()=>{}} messagesLength={0} canSubmit={false} hasUploadingFiles={false}/></TooltipProvider>);
    await open();fireEvent.click(screen.getByText('编号：one'));await open();fireEvent.click(screen.getByText('编号：two'));
    assert.deepEqual(ids,['one','two']);
  });
  await test('回复复制被拒绝明确失败，重试成功才显示已复制',async()=>{
    let reject=true;Object.defineProperty(navigator,'clipboard',{value:{writeText:async()=>{if(reject)throw new Error('synthetic clipboard denial');}},configurable:true});
    render(<ChatView sessionId="existing" session={session as never} initialMessages={[{id:'reply',role:'assistant',content:'合成回复'}] as never}
      initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);
    fireEvent.click(screen.getByRole('button',{name:'复制本条回答'}));await waitFor(()=>assert.ok(notices.includes('复制本条回答失败，请重试或手动选中文字复制')));
    assert.equal(screen.queryByRole('button',{name:'已复制本条回答'}),null);reject=false;fireEvent.click(screen.getByRole('button',{name:'复制本条回答'}));
    await waitFor(()=>assert.ok(screen.getByRole('button',{name:'已复制本条回答'})));
  });
  cleanup();console.log(`EntryCapabilityMenus: ${passed} passed, 0 failed`);process.exit(0);
}
main().catch(error=>{console.error(error);process.exit(1);});
