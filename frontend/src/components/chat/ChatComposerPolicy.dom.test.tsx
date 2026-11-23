import assert from 'node:assert/strict';
import React from 'react';
import { mock, skill } from './entry-audit-test-support';
import type { ChatSession } from '@/lib/api';

const navigations:string[]=[];
mock('next/navigation',{useRouter:()=>({push:(path:string)=>navigations.push(path),replace(){},refresh(){}}),usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'member',access_profile:'full'}})});
const api=require('../../lib/api');
let creates=0, patches:unknown[]=[];
let models = [{id:"a",name:"模型甲",default:true},{id:"b",name:"模型乙",default:false}];
let releaseCreate:((value:any)=>void)|undefined, rejectCreate:((error:Error)=>void)|undefined;
mock('../../lib/api',{...api,
  listChatModels:async()=>({models,source_qa_enabled:true}),
  listSkills:async()=>[skill('one')],listDistilledDocuments:async()=>({documents:[]}),
  createChatSession:async()=>{creates++;return new Promise((resolve,reject)=>{releaseCreate=resolve;rejectCreate=reject;});},
  uploadChatFiles:async()=>[{file_id:'upload1',is_ready:true}],
  createCurrentDocumentChatSession:async(id:string)=>{patches.push({latest:id});return {session_id:'latest'};},
  createDocumentSetChatSession:async(ids:string[])=>{patches.push({latestSet:ids});return {session_id:'latest-set'};},
  updateSessionDefaultSkill:async(_id:string,id:string|null)=>{patches.push({default:id});return {default_skill_id:id,default_skill_name:id?'同名合成能力':null};},
});
mock('./ReferencedFilePicker',{ReferencedFilePicker:()=>null});
mock('./SessionFilesPanel',{SessionFilesPanel:()=>null});
const requests:unknown[]=[];
const blocked={can_send:false,reason_code:'document_version_superseded',reason:'此会话使用历史资料，不能继续提问。'};
globalThis.fetch=async(_url,init)=>{
  if(init?.method==='POST') { requests.push(JSON.parse(String(init.body)));return Response.json({detail:{code:blocked.reason_code,composer_policy:blocked}},{status:409}); }
  return Response.json({data:{items:[]}});
};
async function main(){
  const {render,screen,fireEvent,waitFor,cleanup,act}=await import('@testing-library/react');
  const {ChatView}=await import('./ChatView');
  const {NewTaskComposer}=await import('./NewTaskComposer');
  const {ChatSessionMenu}=await import('./ChatSessionMenu');
  const base={session_id:'existing',session_type:'chat',runtime_kind:'legacy',message_count:0,document_context_json:JSON.stringify({context_type:'distilled_document_validation',document_id:'d',document_title:'合成指南',version_number:1})} as ChatSession;
  const pending={submissionId:'first',content:'待重放消息',files:[],referencedFiles:[]};
  const mount=(session:ChatSession,extra={})=>render(<ChatView sessionId="existing" session={session} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}} documentInteractionMode="single_document_validation" {...extra}/>);
  for(const extra of [{session:{...base,composer_policy:blocked}},{session:base,readOnly:true}]){
    const view=mount(extra.session,{initialSubmission:pending,...('readOnly' in extra?{readOnly:true}:{})});
    assert.equal(screen.queryByRole('textbox'),null);assert.ok(screen.getByTestId('composer-blocked'));
    await act(async()=>{await new Promise(resolve=>setTimeout(resolve,20));});
    assert.equal(requests.length,0,'blocked first-turn replay must never dispatch');cleanup();
  }
  const latest=mount({...base,composer_policy:{...blocked,latest_target:{kind:'distilled_document',document_id:'d'}}});
  fireEvent.click(screen.getByRole('button',{name:'用最新版本新开对话'}));
  await waitFor(()=>assert.deepEqual(patches,[{latest:'d'}]));assert.equal(navigations.at(-1),'/chat/latest');cleanup();
  const noLatest=mount({...base,composer_policy:blocked});assert.equal((screen.getByRole('button',{name:'用最新版本新开对话'}) as HTMLButtonElement).disabled,true);cleanup();
  function Stateful(){
    const [session,setSession]=React.useState({...base,composer_policy:{can_send:true}} as ChatSession);
    return <ChatView sessionId="existing" session={session} onSessionUpdate={setSession} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} documentInteractionMode="single_document_validation"/>;
  }
  const race=render(<Stateful/>);
  assert.ok(screen.getByText('范围：合成指南 · v1（固定版本）'));
  const input=screen.getByRole('textbox');const form=input.closest('form')!;
  fireEvent.change(input,{target:{value:'页面打开后变更版本'}});fireEvent.keyDown(input,{key:'Enter',code:'Enter'});
  await waitFor(()=>assert.ok(screen.getByTestId('composer-blocked')));
  assert.equal(requests.length,1);assert.equal(screen.queryByRole('textbox'),null);
  const retry=screen.queryByRole('button',{name:'重试'});
  if(retry){assert.equal((retry as HTMLButtonElement).disabled,true);fireEvent.click(retry);}
  fireEvent.keyDown(input,{key:'Enter',code:'Enter'});fireEvent.submit(form);
  await act(async()=>{});assert.equal(requests.length,1,'retry, stale click and Enter cannot bypass updated policy');cleanup();

  for (const count of [0, 1]) {
    models = [{id:"a",name:"模型甲",default:true}].slice(0, count);
    render(<NewTaskComposer/>);
    const answerMethod = await screen.findByText(/回答方式/);
    const disclosure = answerMethod.closest('details')!;
    assert.equal(disclosure.open, false);
    assert.equal(screen.queryByRole('combobox',{name:'对话模型'}), null);
    disclosure.open = true;
    fireEvent.click(screen.getByRole('button',{name:'查资料回答'}));
    assert.equal(screen.getByRole('button',{name:'查资料回答'}).getAttribute('aria-pressed'), 'true');
    cleanup();
  }
  models = [{id:"a",name:"模型甲",default:true},{id:"b",name:"模型乙",default:false}];

  // A slow create disables every control; rejection retains exact draft/selection.
  const fresh=render(<NewTaskComposer/>);
  await waitFor(()=>assert.ok(screen.getByRole('button',{name:'技能'})));
  const text=screen.getByRole('textbox') as HTMLTextAreaElement;
  fireEvent.change(text,{target:{value:'逐字保留的草稿'}});
  fireEvent.click(screen.getByRole('button',{name:'问资料'}));
  assert.equal(text.value,'逐字保留的草稿');
  fireEvent.click(screen.getByRole('button',{name:'技能'}));
  fireEvent.click(screen.getByText('同名合成能力'));assert.equal(text.value,'逐字保留的草稿');
  fireEvent.click(screen.getByRole('button',{name:'取消技能 同名合成能力'}));
  fireEvent.change(fresh.container.querySelector('input[type=file]')!,{target:{files:[new File(['synthetic'],'草稿.txt')]}});
  await waitFor(()=>assert.ok(screen.getByText('可读取')));
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));await waitFor(()=>assert.equal(creates,1));
  assert.equal(text.disabled,true);
  for(const name of ['添加内容','技能','移除附件 草稿.txt','问资料','处理一份病历','处理上传的文件'])assert.equal((screen.getByRole('button',{name}) as HTMLButtonElement).disabled,true,name);
  assert.equal((screen.getByRole('combobox',{name:'对话模型'}) as HTMLSelectElement).disabled,true);
  fireEvent.keyDown(text,{key:'Enter',code:'Enter'});fireEvent.submit(text.closest('form')!);assert.equal(creates,1);
  await act(async()=>rejectCreate!(new Error('constructed create failure')));
  await waitFor(()=>assert.equal(text.disabled,false));assert.equal(text.value,'逐字保留的草稿');
  assert.equal(screen.queryByTestId('skill-material-checklist'),null);assert.ok(screen.getByText('草稿.txt'));cleanup();

  // Default preference reuses PATCH, from a sibling dialog after menu closes.
  function MenuHarness(){
    const [session,setSession]=React.useState<ChatSession>({...base,document_context_json:null});
    return <ChatSessionMenu session={session} skills={[skill('one')] as never} models={[]} currentModel="a" modelLocked
      onModelChange={async()=>{}} canManageDefaultSkill onSessionUpdate={setSession} onClearContext={()=>{}} disabled={false} hasMessages/>;
  }
  render(<MenuHarness/>);
  fireEvent.keyDown(screen.getByRole('button',{name:'会话菜单'}),{key:'Enter'});
  assert.ok(screen.getByText('清空后不可恢复'));
  fireEvent.click(screen.getByRole('menuitem',{name:/本会话默认技能/}));
  await waitFor(()=>assert.ok(screen.getByRole('dialog',{name:'本会话默认技能'})));
  assert.equal(screen.queryByRole('menu'),null);
  fireEvent.click(screen.getByText('同名合成能力'));
  await waitFor(()=>assert.ok(patches.some((p:any)=>p.default==='one')));cleanup();
  const {DocumentSetPickerDialog}=await import('../document-distillation/DocumentSetPickerDialog');
  let failSet:((error:Error)=>void)|undefined;
  render(<DocumentSetPickerDialog open documents={[{document_id:'d1',title:'合成资料',current_version_number:1}] as never}
    onOpenChange={()=>{}} onCreate={()=>new Promise((_resolve,reject)=>{failSet=reject;})}/>);
  fireEvent.click(screen.getByRole('checkbox',{name:'选择 合成资料'}));
  fireEvent.click(screen.getByRole('button',{name:'开始问答'}));
  await waitFor(()=>assert.ok(failSet));
  assert.equal((screen.getByPlaceholderText('搜索文档') as HTMLInputElement).disabled,true);
  assert.equal((screen.getByRole('checkbox',{name:'选择 合成资料'}) as HTMLButtonElement).disabled,true);
  await act(async()=>failSet!(new Error('合成创建失败')));
  await waitFor(()=>assert.ok(screen.getByText('合成创建失败')));
  assert.equal(screen.getByRole('checkbox',{name:'选择 合成资料'}).getAttribute('aria-checked'),'true');cleanup();
  console.log('Chat composer policy/creation/menu DOM: 9 cases passed, 0 failed');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
