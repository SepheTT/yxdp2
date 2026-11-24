import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/chat/existing' });
for (const [key, value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,MutationObserver:dom.window.MutationObserver,
  HTMLTextAreaElement:dom.window.HTMLTextAreaElement,HTMLInputElement:dom.window.HTMLInputElement,
  DocumentFragment:dom.window.DocumentFragment,DOMRect:dom.window.DOMRect,
  getComputedStyle:dom.window.getComputedStyle.bind(dom.window),localStorage:dom.window.localStorage,sessionStorage:dom.window.sessionStorage}))
  Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}},
  requestAnimationFrame:(fn:FrameRequestCallback)=>setTimeout(()=>fn(Date.now()),0),cancelAnimationFrame:clearTimeout});
for(const key of ['scrollIntoView','hasPointerCapture','setPointerCapture','releasePointerCapture'])
  Object.defineProperty(dom.window.HTMLElement.prototype,key,{value(){return false},configurable:true});
Object.defineProperty(dom.window,'matchMedia',{value:()=>({matches:false,addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}})});
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let navigate: (path:string)=>void = ()=>{};
const router={push:(path:string)=>navigate(path),replace:(path:string)=>navigate(path),refresh(){}};
let currentSessionId='synthetic';
let sessionType: 'pinned_skill' | 'chat'='pinned_skill';
const controlRequests: {url:string;body:Record<string,unknown>}[]=[];
mock('next/navigation',{useRouter:()=>router,useParams:()=>({sessionId:currentSessionId}),usePathname:()=>'/chat/'+currentSessionId,useSearchParams:()=>new URLSearchParams()});
mock('../layout/header',{Header:()=>null});
mock('../layout/main',{Main:({children}:React.PropsWithChildren)=> <div>{children}</div>});
mock('./RunHistoryDrawer',{RunHistoryDrawer:()=>null});
mock('../document-distillation/DocumentSetPickerDialog',{DocumentSetPickerDialog:()=>null});
const libraryFile = {
 file_id:'synthetic-reference',doc_id:'11111111-1111-4111-8111-111111111111',original_name:'合成资料.txt',
 is_searchable:true,storage_status:'available',
};
const otherLibraryFile = {...libraryFile,file_id:'other-reference',doc_id:'22222222-2222-4222-8222-222222222222',original_name:'另一份合成资料.txt'};
mock('./ReferencedFilePicker',{ReferencedFilePicker:({open,onConfirm,onClose}: {open:boolean;onConfirm:(files:unknown[])=>void;onClose:()=>void})=>open ?
 <>{[libraryFile,otherLibraryFile].map(file=><button key={file.file_id} onClick={()=>{onConfirm([file]);onClose();}}>选择{file.original_name.replace('.txt','')}</button>)}</> : null});
const notices: string[]=[];
const sonner=require('sonner');
mock('sonner',{...sonner,toast:{...sonner.toast,error:(message:string)=>notices.push(message)}});
const api=require('../../lib/api');
let sourceQaEnabled=false;
mock('../../lib/api',{...api,listChatModels:async()=>({models:[],selection_locked:false,source_qa_enabled:sourceQaEnabled,source_qa_default_enabled:sourceQaEnabled,label_library_qa_available:true}),getSkillRunConfigV2:async()=>({skill_id:'synthetic-skill',skill_name:'合成能力',selected_version_id:'synthetic-version',selected_version_published:true,skill_scope:'general',input_schema:{fields:[]}}),listSkills:async()=>[{skill_id:'synthetic-skill',skill_name:'合成能力',skill_code:'synthetic',skill_category:'synthetic',status:'published'}],listDistilledDocuments:async()=>({documents:[]})});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}}), useOptionalAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}})});
const requests: {url:string;body:Record<string,unknown>}[]=[];
const dispatchAttempts: Record<string,unknown>[]=[];
let history: unknown[]=[];
let progress: Record<string,unknown>={};
let responseMode: 'success' | 'reject' | 'abort' | 'hold'='success';
let releaseResponse: ((response:Response)=>void) | undefined;
globalThis.fetch=async(url,init)=>{
 const path=String(url);
 if(path.endsWith('/chat/sessions') && init?.method==='POST'){
  controlRequests.push({url:path,body:JSON.parse(String(init.body))});
  return Response.json({session_id:currentSessionId,session_type:sessionType,runtime_kind:sessionType==='chat'?'pi_v1':'legacy'});
 }
 if(path.endsWith('/pinned-sessions/fresh')){
  controlRequests.push({url:path,body:JSON.parse(String(init?.body))});
  return Response.json({success:true,data:{session_id:currentSessionId,navigation_href:'/chat/'+currentSessionId,first_turn:{submissionId:'fresh-first',content:'合成 fresh 指令',requestedSkillId:'synthetic-skill',files:[{fileId:'synthetic-file',displayName:'synthetic.txt'}],referencedFiles:[]}}});
 }
 if(path.includes('/library/files/upload')) return Response.json({success:true,data:{files:[{file_id:'synthetic-file',is_ready:true,progress:100}],skipped:[]}});
 if(init?.method==='POST'){
  const request=JSON.parse(String(init.body));
  dispatchAttempts.push(request);
  if(responseMode==='abort')throw new DOMException('synthetic pre-network interruption','AbortError');
  requests.push({url:path,body:request});
  if(responseMode==='reject')return Response.json({detail:'synthetic-rejection'},{status:400});
  if(responseMode==='hold')return new Promise<Response>(resolve=>{releaseResponse=resolve;});
  if(path.endsWith('/new-scoped-source-qa/messages') && request.source_qa_mode==='source_qa'){
   const toolCallId='default-agent:synthetic-source-qa';
   const sourceQa={version:'source-qa/v2',turn_id:'synthetic-source-qa',status:'success',question:request.content,
    scope:{doc_ids:[libraryFile.doc_id],file_ids:[libraryFile.file_id]}};
   const result=JSON.stringify({sourceQa});
   const stream=[
    '9:'+JSON.stringify({toolCallId,toolName:'default_agent',args:{mode:'source_qa'}}),
    'a:'+JSON.stringify({toolCallId,result}),
    '0:'+JSON.stringify('合成资料回答已完成'),
    'd:{"finishReason":"stop"}',
   ].join('\n')+'\n';
   return new Response(stream,{status:200,headers:{'content-type':'text/plain','x-vercel-ai-data-stream':'v1'}});
  }
  return new Response('0:"合成结果"\nd:{"finishReason":"stop"}\n',{status:200,headers:{'content-type':'text/plain','x-vercel-ai-data-stream':'v1'}});
 }
 return Response.json({session_id:currentSessionId,session_type:sessionType,pinned_skill_id:sessionType==='pinned_skill'?'synthetic-skill':undefined,runtime_kind:sessionType==='chat'?'pi_v1':'legacy',source_qa_enabled:sourceQaEnabled,source_qa_mode:'source_qa',label_library_qa_available:true,message_count:history.length,messages:history,runProgressByToolCall:progress,items:[]});
};
async function main(){
 const {render,fireEvent,screen,waitFor,cleanup,act}=await import('@testing-library/react');
 const {ChatView}=await import('./ChatView');
 const {default:ChatSessionPage}=await import('../../app/(reviewer)/chat/[sessionId]/page');
 function Entry(){return <ChatSessionPage/>;}
 for (const existing of [false,true]) for (const key of [false,true]){
  history=existing ? [{id:'old-user',role:'user',content:'合成历史请求'},{id:'old-assistant',role:'assistant',content:'合成历史结果',parts:[{type:'tool-invocation',toolInvocation:{state:'result',toolName:'run_skill',toolCallId:'old-tool',args:{},result:'{"run_id":"old-run","output":"合成历史结果"}'}},{type:'text',text:'合成历史结果'}]}] : [];
  progress=existing ? {'old-tool':{runId:'old-run',status:'success',events:[{seq:1,event_type:'completed',status:'done',label:'已完成'}]}} : {};
  currentSessionId='first-'+existing+'-'+key;
  const view=render(<React.StrictMode><Entry/></React.StrictMode>);
  await waitFor(()=>assert.ok(screen.getByRole('textbox')));
  await act(async()=>{await new Promise(r=>setTimeout(r,400));});
  fireEvent.change(view.container.querySelector('input[type=file]')!,{target:{files:[new File(['合成材料'],'synthetic.txt',{type:'text/plain'})]}});
  await waitFor(()=>assert.ok(screen.getByText('可读取')));
  const input=screen.getByRole('textbox') as HTMLTextAreaElement;
  fireEvent.change(input,{target:{value:'整理合成材料'}});
  const before=requests.length;
  if(key)fireEvent.keyDown(input,{key:'Enter',code:'Enter'});else fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,before+1));
  assert.equal(requests[before].body.content,'整理合成材料');
  assert.deepEqual(requests[before].body.file_ids,['synthetic-file']);
  await waitFor(()=>assert.equal(input.value,''));
  await waitFor(()=>assert.equal(view.queryByText('synthetic.txt'),null));
  cleanup();
 }
 console.log('First-send entry DOM: existing/new pinned × Enter/click = 4 passed');
 history=[];progress={};
 const mount=()=>render(<ChatView sessionId={'failure-'+responseMode} session={{session_id:'synthetic',session_type:'pinned_skill',runtime_kind:'legacy'} as never} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);
 const upload=async(view:ReturnType<typeof mount>)=>{
  fireEvent.change(view.container.querySelector('input[type=file]')!,{target:{files:[new File(['合成材料'],'synthetic.txt',{type:'text/plain'})]}});
  await waitFor(()=>assert.ok(screen.getByText('可读取')));
 };
 for(const mode of ['hold','reject','abort'] as const){
  responseMode=mode;const view=mount();await upload(view);
  const input=screen.getByRole('textbox') as HTMLTextAreaElement;
  fireEvent.change(input,{target:{value:'应保留的合成指令'}});
  fireEvent.keyDown(input,{key:'Enter',code:'Enter'});
  if(mode==='hold'){
   await waitFor(()=>assert.ok(releaseResponse));
   const heldCount=requests.length;
   fireEvent.keyDown(input,{key:'Enter',code:'Enter'});
   await act(async()=>{});
   assert.equal(requests.length,heldCount,'repeated Enter must not duplicate a pending send');
   assert.equal(input.value,'应保留的合成指令','before HTTP acceptance the draft must be retained');
   assert.ok(view.getByText('synthetic.txt'));
   await act(async()=>releaseResponse!(new Response('0:"合成结果"\nd:{"finishReason":"stop"}\n',{status:200,headers:{'x-vercel-ai-data-stream':'v1'}})));
   await waitFor(()=>assert.equal(input.value,''));
   await waitFor(()=>assert.equal(view.queryByText('synthetic.txt'),null));
  }else{
   await waitFor(()=>assert.ok(view.getByText(/这次没能完成|未发送|网络错误/)));
   assert.equal(input.value,'应保留的合成指令');
   assert.ok(view.getByText('synthetic.txt'));
   await waitFor(()=>assert.equal(view.queryAllByText('应保留的合成指令').filter(element=>element.tagName!=='TEXTAREA').length,0,'unaccepted optimistic message is removed before retry'));
   const failedMessageId=dispatchAttempts[dispatchAttempts.length-1].client_message_id;
   const beforeRetry=requests.length;responseMode='success';
   fireEvent.click(view.getByRole('button',{name:'重试'}));
   await waitFor(()=>assert.equal(requests.length,beforeRetry+1));
   assert.equal(requests[beforeRetry].body.content,'应保留的合成指令');
   assert.equal(requests[beforeRetry].body.client_message_id,failedMessageId,'retry retains the existing client-message idempotency key');
   assert.deepEqual(requests[beforeRetry].body.file_ids,['synthetic-file']);
   await waitFor(()=>assert.equal(input.value,''));
   await waitFor(()=>assert.equal(view.queryByText('synthetic.txt'),null));
  }
  cleanup();
 }
 responseMode='reject';const revised=mount();await upload(revised);
 const revisedInput=screen.getByRole('textbox') as HTMLTextAreaElement;
 fireEvent.change(revisedInput,{target:{value:'原合成草稿'}});fireEvent.keyDown(revisedInput,{key:'Enter',code:'Enter'});
 await waitFor(()=>assert.ok(revised.getByText('这次没能完成，请稍后重试。')));
 const rejectedId=dispatchAttempts[dispatchAttempts.length-1].client_message_id;
 fireEvent.change(revisedInput,{target:{value:'修改后的合成草稿'}});responseMode='success';const beforeRevised=requests.length;
 fireEvent.click(revised.getByRole('button',{name:'重试'}));await waitFor(()=>assert.equal(requests.length,beforeRevised+1));
 assert.equal(requests[beforeRevised].body.content,'修改后的合成草稿');assert.notEqual(requests[beforeRevised].body.client_message_id,rejectedId);
 await waitFor(()=>assert.equal(revisedInput.value,''));cleanup();
 responseMode='success';const attachmentOnly=mount();await upload(attachmentOnly);
 const beforeAttachmentOnly=requests.length;fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
 await waitFor(()=>assert.equal(requests.length,beforeAttachmentOnly+1));
 assert.equal(requests[beforeAttachmentOnly].body.content,'');assert.deepEqual(requests[beforeAttachmentOnly].body.file_ids,['synthetic-file']);
 await waitFor(()=>assert.equal(attachmentOnly.queryByText('synthetic.txt'),null));cleanup();
 // An accepted earlier draft must not erase a newer edit while HTTP was pending.
 responseMode='hold';releaseResponse=undefined;const edited=mount();await upload(edited);
 const editedInput=screen.getByRole('textbox') as HTMLTextAreaElement;
 fireEvent.change(editedInput,{target:{value:'已发送的合成指令'}});
 fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
 await waitFor(()=>assert.ok(releaseResponse));
 fireEvent.change(editedInput,{target:{value:'下一条合成草稿'}});
 await act(async()=>releaseResponse!(new Response('0:"合成结果"\nd:{"finishReason":"stop"}\n',{status:200,headers:{'x-vercel-ai-data-stream':'v1'}})));
 await waitFor(()=>assert.equal(edited.queryByText('synthetic.txt'),null));
 assert.equal(editedInput.value,'下一条合成草稿');cleanup();
 // Unaccepted automatic handoff must not replace a newly typed manual message.
 responseMode='reject';currentSessionId='unaccepted-handoff';
 const blocked=render(<ChatView sessionId={currentSessionId} session={{session_id:currentSessionId,session_type:'pinned_skill',runtime_kind:'legacy'} as never} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}} initialSubmission={{submissionId:'pending-first',content:'尚未接收的首条合成指令',files:[],referencedFiles:[]}}/>);
 await waitFor(()=>assert.ok(blocked.getByText('这次没能完成，请稍后重试。')));await upload(blocked);
 const blockedInput=screen.getByRole('textbox') as HTMLTextAreaElement;
 fireEvent.change(blockedInput,{target:{value:'保留的新合成草稿'}});
 const blockedCount=requests.length;fireEvent.keyDown(blockedInput,{key:'Enter',code:'Enter'});
 await waitFor(()=>assert.ok(blocked.getByText(/首条消息尚未被接收/)));
 assert.equal(requests.length,blockedCount);assert.equal(blockedInput.value,'保留的新合成草稿');assert.ok(blocked.getByText('synthetic.txt'));cleanup();
 console.log('First-send draft DOM: acceptance, rejection, pre-network abort, retry ×2, duplicate guard, newer edit, unaccepted handoff passed');
 // Accepted Pi retries identify the durable source message and use a fresh run key.
 sessionType='chat';responseMode='hold';releaseResponse=undefined;
 const retryView=render(<ChatView sessionId="native-retry" session={{session_id:'native-retry',session_type:'chat',runtime_kind:'pi_v1',source_qa_enabled:true,source_qa_preferences:{default:'source-qa/v2'}} as never}
  initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);
 fireEvent.change(screen.getByRole('textbox'),{target:{value:'都不用，直接处理'}});
 const retryStart=requests.length;
 fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
 await waitFor(()=>assert.ok(releaseResponse));
 await act(async()=>releaseResponse!(new Response('3:"synthetic-generation-error"\nd:{"finishReason":"error"}\n',
  {status:200,headers:{'x-vercel-ai-data-stream':'v1'}})));
 await waitFor(()=>assert.ok(retryView.getByRole('button',{name:'重试'})));
 responseMode='success';fireEvent.click(retryView.getByRole('button',{name:'重试'}));
 await waitFor(()=>assert.equal(requests.length,retryStart+2));
 assert.equal(requests[retryStart+1].body.retry_source_message_id,requests[retryStart].body.client_message_id);
 assert.notEqual(requests[retryStart+1].body.client_message_id,requests[retryStart].body.client_message_id);
 assert.equal(requests[retryStart+1].body.content,'都不用，直接处理');
 assert.equal('source_qa_mode' in requests[retryStart+1].body,false);
 cleanup();
 sessionType='chat';
 const docId='11111111-1111-4111-8111-111111111111';
 const collectionId='22222222-2222-4222-8222-222222222222';
 const sourceQa={version:'source-qa/v2',turn_id:'scoped-reask-turn',status:'success',question:'合成原问题',scope:{doc_ids:[docId],collection_ids:[collectionId]}};
 const replay=()=> <ChatView sessionId="scoped-reask" session={{session_id:'scoped-reask',session_type:'chat',runtime_kind:'pi_v1',source_qa_enabled:true,source_qa_preferences:{default:'source-qa/v2'}} as never}
   initialMessages={[{id:'prior-answer',role:'assistant',content:'合成资料回答',sourceQa} as never]}
   initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}} />;
 const scoped=render(replay());
 try {
  const scopedStart=requests.length;
  fireEvent.click(await scoped.findByRole('button',{name:'尝试再核对'}));
  assert.equal((scoped.getByRole('textbox') as HTMLTextAreaElement).value,'合成原问题');
  assert.ok(scoped.getByText(/已带入原问题和资料范围/));
  assert.equal(requests.length,scopedStart);
  fireEvent.change(scoped.getByRole('textbox'),{target:{value:''}});
  fireEvent.change(scoped.getByRole('textbox'),{target:{value:'放弃重问后输入的新问题'}});
  assert.equal(Boolean(scoped.queryByText(/已带入原问题和资料范围/)),false);
  fireEvent.click(scoped.getByRole('button',{name:'尝试再核对'}));
  fireEvent.click(scoped.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,scopedStart+1));
  const scopedRequest=requests[scopedStart].body;
  assert.equal(scopedRequest.content,'合成原问题');
  assert.equal(scopedRequest.source_qa_mode,'enhanced');
  assert.deepEqual(scopedRequest.selected_document_ids,[docId]);
  assert.deepEqual(scopedRequest.selected_collection_ids,[collectionId]);
  await waitFor(()=>assert.equal((scoped.getByRole('textbox') as HTMLTextAreaElement).value,''));
  assert.equal(Boolean(scoped.queryByText(/已带入原问题和资料范围/)),false);
  fireEvent.change(scoped.getByRole('textbox'),{target:{value:'下一条普通问题'}});
  fireEvent.click(scoped.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,scopedStart+2));
  assert.equal(requests[scopedStart+1].body.selected_document_ids,undefined);
  assert.equal(requests[scopedStart+1].body.selected_collection_ids,undefined);
 } finally {
  cleanup();
 }
 const readOnlyReplay=render(React.cloneElement(replay(),{readOnly:true}));
 assert.equal(readOnlyReplay.queryByRole('button',{name:'尝试再核对'}),null);
 assert.equal(readOnlyReplay.queryByText(/已带入原问题和资料范围/),null);
 cleanup();
 console.log('Scoped enhancement reask DOM: explicit submit keeps original scope, subsequent message and read-only verified');
 responseMode='success';sessionType='chat';
 const {NewTaskComposer}=await import('./NewTaskComposer');
 const {readPendingFirstTurn,writePendingFirstTurn}=await import('./first-turn');
 function NewTaskEntry(){const [entered,setEntered]=React.useState(false);navigate=()=>setEntered(true);return entered?<ChatSessionPage/>:<NewTaskComposer/>;}
 sourceQaEnabled=true;
 for(const mode of ['source_qa','enhanced']){
  currentSessionId='new-source-qa-'+mode;sessionStorage.clear();
  render(<React.StrictMode><NewTaskEntry/></React.StrictMode>);
  await screen.findByRole('button',{name:/^回答方式/});
  assert.equal(screen.queryByRole('checkbox',{name:'药品说明书库'}),null);
  fireEvent.click(screen.getByRole('button',{name:/^回答方式/}));
  fireEvent.click(screen.getByRole('button',{name:mode==='source_qa'?/^直接给出处/:/^尝试再核对/}));
  fireEvent.change(screen.getByRole('textbox'),{target:{value:'甲药片的合成问题'}});
  const before=requests.length;
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,before+1));
  assert.equal(requests[before].body.source_qa_mode,mode);
  assert.deepEqual(Object.keys(requests[before].body).sort(),['client_message_id','composer_skill_mode','content','source_qa_mode']);
  await waitFor(()=>assert.equal(readPendingFirstTurn(sessionStorage,currentSessionId),null));
  assert.equal(screen.queryByRole('checkbox',{name:'药品说明书库'}),null);
  fireEvent.change(screen.getByRole('textbox'),{target:{value:'乙药注射液的合成追问'}});
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,before+2));
  assert.equal(requests[before+1].body.source_qa_mode,mode);
  assert.deepEqual(Object.keys(requests[before+1].body).sort(),['client_message_id','composer_skill_mode','content',
    ...(mode==='source_qa'?['selected_collection_ids','selected_document_ids']:[]),'source_qa_mode']);
  cleanup();
 }
 currentSessionId='new-scoped-source-qa';sessionStorage.clear();
 render(<NewTaskEntry/>);
 const selectLibraryFile=(label:string)=>{
  fireEvent.click(screen.getByRole('button',{name:'添加内容'}));
  fireEvent.click(screen.getByText('从资料库选'));
  fireEvent.click(screen.getByRole('button',{name:label}));
 };
 try {
  fireEvent.click(await screen.findByRole('button',{name:/^回答方式/}));
  fireEvent.click(screen.getByRole('button',{name:/^直接给出处/}));
  selectLibraryFile('选择合成资料');
  assert.equal(screen.queryByRole('checkbox',{name:'药品说明书库'}),null);
  fireEvent.change(screen.getByRole('textbox'),{target:{value:'合成资料问题'}});
  const scopedBefore=requests.length;
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,scopedBefore+1));
  assert.equal(requests[scopedBefore].body.source_qa_mode,'source_qa');
  assert.deepEqual(Object.keys(requests[scopedBefore].body).sort(),['client_message_id','composer_skill_mode','content','referenced_file_ids','source_qa_mode']);
  assert.deepEqual(requests[scopedBefore].body.referenced_file_ids,[libraryFile.file_id]);
  await waitFor(()=>assert.equal(readPendingFirstTurn(sessionStorage,currentSessionId),null));
  await screen.findByText('合成资料回答已完成');
  assert.ok(screen.getByRole('button',{name:'移除引用 合成资料.txt'}));
  await screen.findByRole('button',{name:'尝试再核对'});
  const clickReask=()=>fireEvent.click(screen.getByRole('button',{name:'尝试再核对'}));
  const composer=()=>screen.getByRole('textbox',{name:'消息'}) as HTMLTextAreaElement;
  selectLibraryFile('选择另一份合成资料');
  clickReask();
  assert.match(notices.at(-1) || '',/当前引用的资料和原回答用的不同/);
  assert.equal(composer().value,'');
  assert.equal(requests.length,scopedBefore+1);
  fireEvent.click(screen.getByRole('button',{name:'移除引用 另一份合成资料.txt'}));
  clickReask();
  assert.equal(composer().value,'合成资料问题');
  assert.ok(screen.getByText(/已带入原问题和资料范围/));
  assert.equal(requests.length,scopedBefore+1);
  selectLibraryFile('选择另一份合成资料');
  const noticesBeforeSend=notices.length;
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  assert.equal(notices.length,noticesBeforeSend+1);
  assert.match(notices.at(-1) || '',/当前引用的资料和原回答用的不同/);
  assert.equal(requests.length,scopedBefore+1);
  fireEvent.click(screen.getByRole('button',{name:'移除引用 另一份合成资料.txt'}));
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,scopedBefore+2));
  const assertOriginalScope=(body:Record<string,unknown>)=>{
   assert.equal(body.content,'合成资料问题');
   assert.equal(body.source_qa_mode,'enhanced');
   assert.deepEqual(body.selected_document_ids,[libraryFile.doc_id]);
   assert.deepEqual(body.selected_collection_ids,[]);
   assert.deepEqual(body.referenced_file_ids,[libraryFile.file_id]);
  };
  assertOriginalScope(requests[scopedBefore+1].body);
  await waitFor(()=>assert.equal(composer().value,''));
  await screen.findByRole('button',{name:'尝试再核对'});
  fireEvent.click(screen.getByRole('button',{name:'移除引用 合成资料.txt'}));
  clickReask();
  assert.equal(composer().value,'合成资料问题');
  fireEvent.click(screen.getByRole('button',{name:'发送消息'}));
  await waitFor(()=>assert.equal(requests.length,scopedBefore+3));
  assertOriginalScope(requests[scopedBefore+2].body);
 } finally {
  cleanup();
 }
 console.log('Source QA retained library reference DOM: first answer, matching and conflicting references, scoped reask verified');
 sourceQaEnabled=false;
 console.log('Source QA new task DOM: automatic library scope, both modes first request and follow-up, scoped reference = 3 passed');
 for(const selected of [false,true]){
  sourceQaEnabled=true;
  currentSessionId='new-task-'+selected;sessionStorage.clear();
  const view=render(<React.StrictMode><NewTaskEntry/></React.StrictMode>);
  await upload(view);
  if(selected){
   fireEvent.click(screen.getByRole('button',{name:'能力'}));
   await waitFor(()=>assert.ok(screen.getByText('合成能力')));
   fireEvent.click(screen.getByText('合成能力'));
  }
  const composerText=screen.getByRole('textbox',{name:'消息'});
  fireEvent.change(composerText,{target:{value:'新任务合成指令'}});
  const before=requests.length;
  fireEvent.keyDown(composerText,{key:'Enter',code:'Enter'});
  if(selected){
   await waitFor(()=>assert.ok(screen.getByTestId('skill-run-material-form')));
   assert.equal(screen.queryByRole('button',{name:'打开运行页'}),null);
   assert.equal((screen.getByRole('button',{name:'发送消息'}) as HTMLButtonElement).disabled,true);
   assert.equal(requests.length,before);assert.equal((composerText as HTMLTextAreaElement).value,'新任务合成指令');cleanup();continue;
  }
  await waitFor(()=>assert.equal(requests.length,before+1));
  assert.ok(requests[before].url.endsWith('/'+currentSessionId+'/messages'));
  assert.equal(requests[before].body.content,'新任务合成指令');
  assert.equal(requests[before].body.requested_skill_id,selected?'synthetic-skill':undefined);
  assert.deepEqual(requests[before].body.file_ids,['synthetic-file']);
  assert.equal('source_qa_mode' in requests[before].body,false);
  await waitFor(()=>assert.equal(readPendingFirstTurn(sessionStorage,currentSessionId),null));
  assert.equal(view.queryByText('synthetic.txt'),null);
  cleanup();
 }
 sessionType='pinned_skill';currentSessionId='fresh-pinned';sessionStorage.clear();
 const {createFreshDedicatedSkillTask}=await import('./capabilitySelection');
 const fresh=await createFreshDedicatedSkillTask({skill_id:'synthetic-skill',skill_version_id:'synthetic-version',client_request_id:'synthetic-request',original_request:'合成 fresh 指令',file_ids:['synthetic-file'],referenced_file_ids:[],selected_document_ids:[],selected_collection_ids:[],parent_run_id:'synthetic-parent-run',parent_session_id:'synthetic-parent-session',validated_target:{kind:'pinned_skill_chat'},archive_existing_active:true});
 writePendingFirstTurn(sessionStorage,fresh.session_id,fresh.first_turn);
 const beforeFresh=requests.length;
 render(<React.StrictMode><ChatSessionPage/></React.StrictMode>);
 await waitFor(()=>assert.equal(requests.length,beforeFresh+1));
 assert.equal(requests[beforeFresh].body.content,'合成 fresh 指令');
 assert.deepEqual(requests[beforeFresh].body.file_ids,['synthetic-file']);
 await waitFor(()=>assert.equal(readPendingFirstTurn(sessionStorage,currentSessionId),null));
 cleanup();
 console.log('Other entry DOM: new task selected Skill, ordinary new task, fresh pinned handoff = 3 passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
