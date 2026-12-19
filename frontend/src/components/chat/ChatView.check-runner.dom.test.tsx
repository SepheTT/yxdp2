/**
 * A check report returned by a pinned run reads as a report in Chat, never as raw JSON.
 * Run with: npx tsx src/components/chat/ChatView.check-runner.dom.test.tsx
 */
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
mock('next/navigation',{useRouter:()=>({push(){},replace(){},refresh(){}}),usePathname:()=>'/chat/existing',useSearchParams:()=>new URLSearchParams()});
mock('../../lib/auth-context',{useAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}}), useOptionalAuth:()=>({user:{user_id:'synthetic-user',role:'admin',access_profile:'chat_first'}})});

const ref = {file_id:'input:h1',file_hash:'h1',sheet:'输入文字',row:1};
const report = {
  schema_version:'check_runner/v1', kind:'object',
  binding:{run_id:'synthetic-run',skill_version_id:'v1',table_ref:{item_key:'h1',file_id:'input:h1',file_hash:'h1',sheet:'输入文字',row_indices:[1]},input_hash:'x'},
  group:{group_id:'g1',label:'组1'},
  units:[{unit_id:'u1',text:'合成条目甲',source:ref,scope_ids:['s1'],reason_label:'纳入',reason:'在范围内',status:'decided'}],
  scopes:[{scope_id:'s1',text:'逐项核对',mode:'each',requires:null}],
  checks:[{check_id:'c1',label:'检查一',scope_id:'s1'},{check_id:'c2',label:'检查二',scope_id:'s1'}],
  pair_modules:[],
  cells:[
    {check_id:'c1',target_id:'u1',code:'no_concern',explanation:'合成理由一',unit_ids:['u1'],basis_ids:['b1'],pair_ids:[],origin:'model',gap:null,target_label:'合成条目甲',code_label:'未见可疑',gap_label:''},
    {check_id:'c2',target_id:'u1',code:'not_applicable',explanation:'合成理由二',unit_ids:['u1'],basis_ids:[],pair_ids:[],origin:'model',gap:null,target_label:'合成条目甲',code_label:'不适用',gap_label:''},
  ],
  pairs:[],
  basis:[{basis_id:'b1',kind:'guideline',title:'合成资料一',section:null,page_no:3,text:'合成依据正文',source_ref:'src-1',locator:{provider:'skill_kb'}}],
  basis_gaps:{module_missing:{},no_guideline:[],truncated:[]}, basis_gap_details:[],
  coverage:{total:1,included:1},
  completion:{total:2,counts:{no_concern:1,not_applicable:1},status:'complete',gaps:{},technical_incomplete:false},
  verdict:'合理',
  // The author opted in to list normal items, so the clear check is read in full; not-applicable stays counted.
  display:{shown:['issue','manual_required','not_checked','no_concern'],counts:['not_applicable','out_of_scope']},
};
const rawJson = JSON.stringify(report);
const toolResult = (runId:string) => ({skill_name:'合成检查能力',output:rawJson,output_format:'text',run_id:runId,
  artifacts:[{name:'检查结果.xlsx',path:'检查结果.xlsx',size_bytes:11300}],output_object:{...report,binding:{...report.binding,run_id:runId}}});
const summary = '检查结论：合理（共 1 项：未见可疑 1 项）';

const requests: Record<string,unknown>[]=[];
let controller: ReadableStreamDefaultController<Uint8Array>;
let history: unknown[]=[];
const encoder = new TextEncoder();
globalThis.fetch=async (url,init)=>{
  if(init?.method==='POST'){
    requests.push(JSON.parse(String(init.body)));
    return new Response(new ReadableStream({start(c){controller=c}}),{status:200,headers:{'content-type':'text/plain','x-vercel-ai-data-stream':'v1'}});
  }
  return Response.json({success:true,data:{messages:history,runProgressByToolCall:{},items:[]}});
};

async function main(){
  const {render,fireEvent,screen,waitFor,cleanup,act}=await import('@testing-library/react');
  const {ChatView}=await import('./ChatView');
  const session={session_id:'synthetic-pinned',session_type:'pinned_skill',pinned_skill_id:'synthetic-skill',runtime_kind:'legacy',message_count:0} as never;
  const mount=(initialMessages:unknown[])=>render(<ChatView sessionId="synthetic-pinned" session={session} initialMessages={initialMessages as never} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={()=>{}}/>);
  const assertReadable=async(view:ReturnType<typeof mount>)=>{
    await waitFor(()=>assert.ok(view.container.querySelector('[data-testid="check-runner-report"]'),'report component renders'));
    const text=view.container.textContent||'';
    assert.ok(text.includes(summary),'overall verdict and per-conclusion counts are the visible summary');
    assert.ok(text.includes('检查一 · 合成条目甲 · 未见可疑'),'each check states its conclusion');
    assert.ok(text.includes('不适用/范围外 1 项')&&!text.includes('合成理由二'),'not-applicable is counted, not listed');
    assert.ok(text.includes('合成理由一'),'each check states its reason');
    assert.doesNotMatch(text,/schema_version|check_runner\/v1|"cells"/,'raw report JSON is never the reply body');
    assert.ok(text.includes('检查结果.xlsx'),'the exported workbook stays downloadable');
    fireEvent.click(view.getAllByText('查看出处')[0]);
    await waitFor(()=>assert.ok((view.container.textContent||'').includes('合成依据正文'),'basis expands on demand'));
    assert.ok((view.container.textContent||'').includes('合成资料一 · 第3页'));
  };

  // 1. Reloaded legacy turn: the persisted text is the old raw JSON copy.
  const legacy=mount([
    {id:'u-1',role:'user',content:'合成请求',parts:[{type:'text',text:'合成请求'}]},
    {id:'a-1',role:'assistant',content:rawJson.slice(0,2000),parts:[
      {type:'tool-invocation',toolInvocation:{toolCallId:'pinned-synthet-2',toolName:'run_skill',args:{},state:'result',result:JSON.stringify(toolResult('legacy-run'))}},
      {type:'text',text:rawJson.slice(0,2000)},
    ]},
  ]);
  await assertReadable(legacy);
  cleanup();

  // 2. Live pinned stream: tool result first, then the readable persisted text.
  const live=mount([]);
  const input=screen.getByRole('textbox');fireEvent.change(input,{target:{value:'合成请求'}});
  fireEvent.submit(input.closest('form')!);
  await waitFor(()=>assert.equal(requests.length,1));
  const toolCallId='pinned-synthet-4';
  const persistedText=`${summary}\n其余 1 项未见问题\n- 检查一：未见可疑。合成理由一`;
  history=[{id:'a-live',role:'assistant',content:persistedText,parts:[
    {type:'tool-invocation',toolInvocation:{toolCallId,toolName:'run_skill',args:{},state:'result',result:JSON.stringify(toolResult('live-run'))}},
    {type:'text',text:persistedText},
  ]}];
  await act(async()=>{
    for(const line of [
      '9:'+JSON.stringify({toolCallId,toolName:'run_skill',args:{}}),
      'a:'+JSON.stringify({toolCallId,result:JSON.stringify(toolResult('live-run'))}),
      '0:'+JSON.stringify(persistedText),
      'd:'+JSON.stringify({finishReason:'stop',usage:{promptTokens:0,completionTokens:0}}),
    ]) controller.enqueue(encoder.encode(line+'\n'));
    controller.close();
  });
  await assertReadable(live);
  cleanup();

  // 3. Recovered turn: only the run_skill result exists, no follow-up text.
  const recovered=mount([
    {id:'a-2',role:'assistant',content:'',parts:[
      {type:'tool-invocation',toolInvocation:{toolCallId:'pinned-synthet-6',toolName:'run_skill',args:{},state:'result',result:JSON.stringify(toolResult('recovered-run'))}},
    ]},
  ]);
  await assertReadable(recovered);
  cleanup();

  // F17. An issues-only saved result uses the shared report in Chat, including recovery.
  const issuesReport={...report,display:undefined,result_scope:'issues',cells:[
    {...report.cells[0],code:'issue',code_label:'问题提示',explanation:'合成问题说明'},
    {...report.cells[1],code:'no_concern',code_label:'未见可疑',explanation:'不显示的合成通过理由'},
  ],verdict:'不合理'};
  const issues=mount([{id:'a-issues',role:'assistant',content:'',parts:[
    {type:'tool-invocation',toolInvocation:{toolCallId:'pinned-issues',toolName:'run_skill',args:{},state:'result',
      result:JSON.stringify({...toolResult('issues-run'),output_object:issuesReport})}},
  ]}]);
  await waitFor(()=>assert.ok(issues.container.querySelector('[data-testid="check-runner-report"]')));
  assert.match(issues.container.textContent||'',/合成问题说明/);
  assert.match(issues.container.textContent||'',/未见问题 1 项/);
  assert.doesNotMatch(issues.container.textContent||'',/不显示的合成通过理由|未见可疑|合成理由一/);
  cleanup();

  // 4. A non-report output keeps its ordinary text rendering.
  const plain=mount([
    {id:'a-3',role:'assistant',content:'合成纯文字结果',parts:[
      {type:'tool-invocation',toolInvocation:{toolCallId:'pinned-synthet-8',toolName:'run_skill',args:{},state:'result',result:JSON.stringify({run_id:'text-run',output:'合成纯文字结果',output_format:'text',output_object:{schema_version:'other/v1'}})}},
      {type:'text',text:'合成纯文字结果'},
    ]},
  ]);
  await waitFor(()=>assert.ok((plain.container.textContent||'').includes('合成纯文字结果')));
  assert.equal(plain.container.querySelector('[data-testid="check-runner-report"]'),null);
  cleanup();
  const originalFetch = globalThis.fetch;
  const png = new Blob([new Uint8Array([137,80,78,71])], {type:'image/png'});
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', await png.arrayBuffer())), value => value.toString(16).padStart(2,'0')).join('');
  const paths: string[] = [];
  globalThis.fetch = async (input,init) => {
    const path = String(input);
    if (!path.includes('/citation-visuals')) return originalFetch(input,init);
    paths.push(path);
    return path.endsWith('/citation-visuals') ? Response.json({state:'required',pages:[{image_id:'check-crop',page_no:3,kind:'crop',width:100,height:50,sha256:digest,full_page_allowed:false}]}) : new Response(png);
  };
  const withBasis = {...toolResult('basis-run'),knowledge_grounding:{status:'used',scope:'synthetic',sources:[{source_ref:'src-1',source_kind:'kb',document_id:'doc-one',document_name:'合成资料一',locator_kind:'chunk',page_no:3,usage:'formal_evidence'}]}};
  const basis = mount([{id:'a-basis',role:'assistant',content:summary,parts:[
    {type:'tool-invocation',toolInvocation:{toolCallId:'pinned-basis',toolName:'run_skill',args:{},state:'result',result:JSON.stringify(withBasis)}},
    {type:'text',text:summary},
  ]}]);
  await waitFor(()=>assert.equal(basis.container.querySelectorAll('figure img').length,1));
  const figure = basis.container.querySelector('figure')!;
  assert.ok(figure.closest('[data-testid="check-runner-report"]'));
  assert.ok(figure.closest('article')?.querySelector('details')?.open);
  assert.equal(paths.filter(path=>path.endsWith('/citation-visuals')).length,1);
  assert.ok(paths[0].includes('/skill-runs/basis-run/knowledge-sources/src-1/'));
  cleanup();
  globalThis.fetch = originalFetch;
  console.log('Check runner chat DOM: legacy reload, live stream, recovered result and plain output passed');
}
main().catch(error=>{console.error(error);process.exitCode=1});
