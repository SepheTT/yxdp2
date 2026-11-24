import assert from 'node:assert/strict';
import React from 'react';
import { mock, notices, setRole, skill } from './entry-audit-test-support';

const api=require('../../lib/api');
let skillsMode:'ok'|'empty'|'failed'='ok';
let modelFailure=true;
let modelUpdates=0;
let skillsRequests=0;
let descriptionRequests=0;
const session={session_id:'existing',session_type:'chat',runtime_kind:'pi_v1',model_name:'model-a',message_count:1,messages:[],document_context_json: ''};
mock('../../lib/api',{...api,
  listChatModels:async()=>({models:[{id:'model-a',name:'模型甲',default:true},{id:'model-b',name:'模型乙'}]}),
  getSkillRunConfigV2:async(id:string)=>{descriptionRequests++;return {skill_id:id,selected_version_id:id+'-v1',selected_version_published:true,input_schema:{fields:[]},description:id==='skill-one'?'整理一段文字':'生成一份报告'};},
  listSkills:async(filters:Parameters<typeof import('@/lib/api').listSkills>[0])=>{
    assert.equal(filters?.exclude_batch_wrappers,true,'both chat entries request structural wrapper filtering');
    assert.equal(filters?.include_material_requirements,true,'both entries use the public material projection');
    skillsRequests++;
    if(skillsMode==='failed') throw new api.ApiRequestError(403,'synthetic denial');
    return skillsMode==='empty'?[]:[skill('skill-one',{description:'整理一段文字',material_requirements:{description:'整理一段文字',category:'general',fields:[],file_constraints:{},chat_prepare_supported:true}}),skill('skill-two',{owner_user_id:'other',published_version:'v2',description:'生成一份报告'}),skill('draft',{status:'draft'}),skill('archived',{archived_at:'2026-10-01'})];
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
  const open=async()=>{fireEvent.click(screen.getByRole('button',{name:'能力'}));};
  for(const [name,Component] of [['新任务',NewTaskComposer],['已有对话',ChatSessionPage]] as const){
    await test(`${name}同名能力均可选择且排除未发布/归档`,async()=>{
      skillsMode='ok';render(<Component/>);await waitFor(()=>assert.ok(screen.getByRole('button',{name:'能力'})));await open();
      await waitFor(()=>assert.equal(screen.getAllByText('同名合成能力').length,2));
      await waitFor(()=>assert.ok(screen.getByText('整理一段文字')));
      assert.ok(screen.getByText('生成一份报告'));
      assert.equal(screen.queryByText(/编号：|更新于|我的能力/),null);
      fireEvent.change(screen.getByRole('textbox'),{target:{value:'保留原文'}});
      fireEvent.click(screen.getAllByText('同名合成能力')[1]);
      assert.equal((screen.getByRole('textbox') as HTMLTextAreaElement).value,'保留原文');
      assert.ok(screen.getByTestId('skill-material-checklist'));
      await waitFor(()=>assert.ok(screen.getByTestId('skill-run-material-form')));
      assert.equal(screen.queryByRole('button',{name:'打开运行页'}),null);
      const beforeDescriptions=descriptionRequests;await open();
      assert.equal(descriptionRequests,beforeDescriptions,'opening the menu never fetches a full run-config');
    });
    await test(`${name}403加载失败可重试且成功空列表有独立空态`,async()=>{
      skillsMode='failed';render(<Component/>);await waitFor(()=>assert.ok(screen.getByRole('button',{name:'能力'})));await open();
      await waitFor(()=>assert.ok(screen.getByText('加载能力列表失败，请重试')));
      assert.equal(screen.queryByText('暂无可用能力'),null);
      const before=skillsRequests;skillsMode='empty';fireEvent.click(screen.getByRole('button',{name:'重试加载能力'}));
      await waitFor(()=>assert.ok(screen.getByText('暂无可用能力')));
      assert.equal(skillsRequests,before+1);assert.equal(screen.queryByText('加载能力列表失败，请重试'),null);
    });
  }
  await test('医生试用开关只在单文档验证显示说明，两个角色的普通对话均无横幅', async () => {
    process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED = "true";
    try {
      for (const role of ["admin", "member"]) {
        setRole(role);
        render(<ChatSessionPage />);
        await waitFor(() => assert.ok(screen.getByRole("textbox")));
        assert.equal(screen.queryByTestId("doctor-test-instructions"), null);
        assert.equal(screen.queryByTestId("composable-qfo-instructions"), null);
        cleanup();
      }
      session.document_context_json = JSON.stringify({ context_type: "distilled_document_validation", document_id: "synthetic", document_title: "示例文档", version_number: 1 });
      render(<ChatSessionPage />);
      const notice = await screen.findByTestId("doctor-test-instructions");
      assert.doesNotMatch(notice.textContent || "", /导出|标记回答质量/);
    } finally {
      session.document_context_json = "";
      delete process.env.NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED;
      setRole("admin");
    }
  });
  await test('已有普通对话仅一台模型时没有切换项', async () => {
    render(<ChatView sessionId="existing" session={session as never} initialMessages={[]} initialRunProgressByToolCall={{}}
      models={[{id:"model-a",name:"模型甲",default:true}]} skills={[]} onSessionUpdate={()=>{}} />);
    fireEvent.keyDown(screen.getByRole("button", { name: "会话菜单" }), { key: "Enter" });
    assert.equal(screen.queryByRole("menuitem", { name: "模型甲" }), null);
  });
  await test('已有对话模型PATCH失败保留原模型，重试成功',async()=>{
    modelFailure=true;modelUpdates=0;let updated:unknown;
    render(<ChatView sessionId="existing" session={session as never} initialMessages={[]} initialRunProgressByToolCall={{}}
      models={[{id:'model-a',name:'模型甲',default:true},{id:'model-b',name:'模型乙',default:false}]} skills={[]} onSessionUpdate={s=>{updated=s;}}/>);
    const modelDetails=screen.getByText('技术详情').closest('details')!;
    modelDetails.open=true;
    fireEvent(modelDetails,new window.Event('toggle'));
    fireEvent.change(screen.getByRole('combobox',{name:'对话模型'}),{target:{value:'model-b'}});
    await waitFor(()=>assert.ok(notices.includes('切换模型失败，仍使用当前模型，请重试')));
    assert.equal(updated,undefined);modelFailure=false;
    fireEvent.change(screen.getByRole('combobox',{name:'对话模型'}),{target:{value:'model-b'}});
    await waitFor(()=>assert.equal((updated as {model_name:string}).model_name,'model-b'));assert.equal(modelUpdates,2);
  });
  await test('普通、专属能力和固定资料会话保留管理员锁定模型入口',async()=>{
    const before=modelUpdates;
    const view=(kind:string, fixed=false)=> <ChatView sessionId="existing" session={{...session,session_type:kind} as never}
      initialMessages={[]} initialRunProgressByToolCall={{}} modelSelectionLocked documentInteractionMode={fixed?'multi_document_qa':'none'}
      skills={[skill('other')] as never} skillsError="failed"
      models={[{id:'model-a',name:'模型甲',default:true}]} onSessionUpdate={()=>{}}/>;
    for (const [type, fixed] of [['chat',false],['pinned_skill',false],['chat',true]] as const) {
      setRole('member');
      const rendered=render(view(type,fixed));
      assert.equal(screen.queryByText('技术详情'),null);
      setRole('admin');
      rendered.rerender(view(type,fixed));
      const details=screen.getByText('技术详情').closest('details')!;
      details.open=true;fireEvent(details,new window.Event('toggle'));
      assert.ok(screen.getByText(/模型甲.*本会话已锁定/));
      assert.equal(screen.queryByRole('combobox',{name:'对话模型'}),null);
      if (type==='pinned_skill' || fixed) assert.equal(screen.queryByRole('button',{name:'能力'}),null);
      cleanup();
    }
    assert.equal(modelUpdates,before);
  });
  await test('同名技能点击回传各自ID，菜单不展示内部标识',async()=>{
    const ids:string[]=[];render(<ChatInputArea input="" onInputChange={()=>{}} onSubmit={()=>{}} onKeyDown={()=>{}} onStop={()=>{}}
      status="ready" skills={[skill('one'),skill('two')] as never} onSkillSelect={id=>{ids.push(id);}} attachedFiles={[]}
      onFileSelect={()=>{}} onRemoveFile={()=>{}} fileInputRef={{current:null}} referencedFiles={[]} onOpenReferencePicker={()=>{}}
      onRemoveReference={()=>{}} canSubmit={false} hasUploadingFiles={false}/>);
    await open();fireEvent.click(screen.getAllByText('同名合成能力')[0]);await open();fireEvent.click(screen.getAllByText('同名合成能力')[1]);
    assert.deepEqual(ids,['one','two']);
  });
  await test('回复复制被拒绝明确失败，重试成功才显示已复制',async()=>{
    let reject=true;Object.defineProperty(navigator,'clipboard',{value:{writeText:async()=>{if(reject)throw new Error('synthetic clipboard denial');}},configurable:true});
    render(<ChatView sessionId="existing" session={session as never} initialMessages={[{id:'reply',role:'assistant',content:'合成回复'}] as never}
      initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);
    fireEvent.click(screen.getByRole('button',{name:'复制回复'}));await waitFor(()=>assert.ok(notices.includes('复制回复失败，请重试或手动选中文字复制')));
    assert.equal(screen.queryByRole('button',{name:'已复制回复'}),null);reject=false;fireEvent.click(screen.getByRole('button',{name:'复制回复'}));
    await waitFor(()=>assert.ok(screen.getByRole('button',{name:'已复制回复'})));
  });
  cleanup();console.log(`EntryCapabilityMenus: ${passed} passed, 0 failed`);process.exit(0);
}
main().catch(error=>{console.error(error);process.exit(1);});
