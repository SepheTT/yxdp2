import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {SkillRunDetail} from '@/lib/api';
import type {KnowledgeGroundingSource} from '@/lib/knowledge-grounding';
import type {KnowledgeSourceOwner} from '@/lib/knowledge-source-preview';
import type {ReportBlueprintView} from '@/lib/report-blueprint';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/skill-runs/r'});
for (const [key, value] of Object.entries({window:dom.window, document:dom.window.document, navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement, HTMLInputElement:dom.window.HTMLInputElement, Element:dom.window.Element,
  Node:dom.window.Node, NodeFilter:dom.window.NodeFilter, DocumentFragment:dom.window.DocumentFragment,
  MutationObserver:dom.window.MutationObserver, Event:dom.window.Event, CustomEvent:dom.window.CustomEvent,
  localStorage:dom.window.localStorage, getComputedStyle:dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame:(cb:any)=>setTimeout(cb,0), cancelAnimationFrame:clearTimeout,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}}, React, IS_REACT_ACT_ENVIRONMENT:true})) {
  Object.defineProperty(globalThis,key,{value, configurable:true, writable:true});
}
function mock(path:string, exports:object) {const id=require.resolve(path); require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let role: 'member' | 'admin' = 'member';
mock('@/lib/auth-context', {...require('@/lib/auth-context'), useOptionalAuth: () => ({user: {role}, loading: false})});
// Keep the real PDF preview dialog and its page controls. Only replace PDF drawing.
mock('next/dynamic',{__esModule:true,default:()=>function PdfDrawing({pageNumber,onDocumentLoadSuccess}:any) {
  React.useEffect(()=>{onDocumentLoadSuccess?.(9);},[]);
  return <div data-testid="pdf-drawing">PDF page {pageNumber}</div>;
}});
const sections=['用法用量','注意事项','禁忌','药物相互作用'];
const reads:unknown[][]=[];
let allowed = true;
const downloads:Blob[]=[];
mock('@/lib/artifact-export',{...require('@/lib/artifact-export'), downloadBlob:(blob:Blob)=>{downloads.push(blob);}});
const api=require('@/lib/api');
mock('@/lib/api',{...api,
  getLabelLibraryLabel:async(id:string)=>{reads.push(['label',id]);return {label_id:'test:1',package_version:'pkg-v1',
    sections:sections.map((section,i)=>({section,text:`原文${i+1}，完整章节${i+1}`,items:[]}))};},
  getSkillRunKnowledgeSourceMeta:async(...args:unknown[])=>{reads.push(['pdf-meta',...args]);return {preview_supported:'pdf',original_name:'合成指南.pdf'};},
  getGeneralRunKnowledgeSourceMeta:async(...args:unknown[])=>{
    reads.push(['preview-meta',...args]);
    if (!allowed) throw new api.ApiRequestError(404,'source unavailable');
    return {preview_supported:'pdf',original_name:'合成指南.pdf'};
  },
  getGeneralRunKnowledgeSourceDownloadUrl:()=>'/synthetic.pdf', getSkillRunKnowledgeSourceDownloadUrl:()=>'/synthetic.pdf', userHeaders:()=>({}),
});
const {render,cleanup,fireEvent,screen,waitFor}=require('@testing-library/react') as typeof import('@testing-library/react');
const {RunResultRenderer}=require('./RunResultRenderer');
const {previewRunResultDetail}=require('./runResultDetail') as typeof import('./runResultDetail');
const labels:KnowledgeGroundingSource[]=sections.map((section,i)=>({source_ref:`src${i+1}-token`,source_kind:'kb',
  document_id:'label:pkg-v1:test:1',document_name:'合成说明书',chunk_id:`test:1#${section}`,locator_kind:'chunk',
  excerpt:`原文${i+1}`,usage:'citation'}));
const pdfs:KnowledgeGroundingSource[]=[2,7].map((page,i)=>({source_ref:`src${i+5}-token`,source_kind:'kb',
  document_id:'pdf-doc',document_name:'合成指南',chunk_id:`chunk${i}`,page_no:page,locator_kind:'chunk',excerpt:'指南原文',usage:'citation'}));
function show(sources:KnowledgeGroundingSource[]) {return render(<RunResultRenderer detail={{run_id:'r',runner_scope:'general',
  status:'success',events:[],analysis_result:{output:'已核对正文'},knowledge_grounding:{status:'used',scope:'skill_kb',sources}} as SkillRunDetail}/>);}
async function openDocument(index:number) {fireEvent.click(screen.getAllByTestId('answer-source-chip')[index]);
  fireEvent.click(await screen.findByTestId('answer-source-open'));}
afterEach(()=>{cleanup();reads.length=0;downloads.length=0;role='member';allowed=true;});

test('single report places the ledger judgment and warning beside the conflicting sentence', () => {
  const view: ReportBlueprintView = {schema_version:'report_blueprint/v1', blueprint_hash:'synthetic', blocks:[
    {id:'summary', title:'说明', kind:'prose', sentences:[
      {checks:['合成检查：问题'], text:'该项未见问题。', refs:['可核对的原文'], note:'段落判定与台账不一致，以台账为准'},
      {text:'建议保留原始记录。', refs:[]},
    ]},
  ]};
  render(<RunResultRenderer detail={{run_id:'r', runner_scope:'general', status:'success', events:[],
    report_blueprint_view:view}}/>);
  const sentence = screen.getByText('该项未见问题。').parentElement!;
  assert.match(sentence.textContent || '', /段落判定与台账不一致/);
  assert.match(sentence.textContent || '', /合成检查：问题/);
  assert.match(sentence.textContent || '', /可核对的原文/);
  assert.equal(screen.getByText('建议保留原始记录。').parentElement?.textContent, '建议保留原始记录。');
});

test('the single report page shows zero and false as source table cell text', () => {
  const view: ReportBlueprintView = {schema_version:'report_blueprint/v1', blueprint_hash:'synthetic', blocks:[
    {id:'original', title:'原始资料', kind:'source_table', columns:['零值','布尔值','空文字','缺值'],
      rows:[['0','False','','待核对']]},
  ]};
  render(<RunResultRenderer detail={{run_id:'r', runner_scope:'general', status:'success', events:[],
    report_blueprint_view:view}}/>);
  assert.deepEqual(screen.getAllByRole('cell').map(cell => cell.textContent), ['0','False','','待核对']);
});

test('one label document opens all four adopted chapters',async()=>{
  show(labels);assert.equal(screen.getAllByTestId('answer-source-chip').length,1);
  await openDocument(0);
  for(let i=1;i<=4;i++) await screen.findByText(`，完整章节${i}`,{exact:false});
  assert.equal(reads.some(r=>r[0]==='pdf-meta'),false);
});

test('a mixed label and PDF result keeps the real PDF dialog and access to another adopted page',async()=>{
  show([...labels,...pdfs]);
  // The source card names every adopted page, so the reader knows page 7 is also cited.
  fireEvent.click(screen.getAllByTestId('answer-source-chip')[1]);
  const detail = await screen.findByTestId('answer-source-detail');
  assert.match(detail.textContent || '', /第 2 页/);
  assert.match(detail.textContent || '', /第 7 页/);
  fireEvent.click(await screen.findByTestId('answer-source-open'));
  await screen.findByTestId('knowledge-source-preview-dialog');
  // Opens on the first adopted page; paging to any other page is left to the PDF reader itself (one pager, not two).
  await screen.findByText('PDF page 2');
  assert.equal(screen.queryByRole('textbox',{name:'跳转页码'}), null);
  assert.equal(screen.queryByRole('button',{name:'上一页'}), null);
  assert.deepEqual(reads,[['pdf-meta','r','src5-token']]);
});

test('adopted screenshots open at a bound finding once and cover the remaining PDFs on reload', async()=>{
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2T0AAAAASUVORK5CYII=','base64');
  const sha256 = createHash('sha256').update(png).digest('hex');
  const paths: string[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async input => {
    const path = String(input);
    paths.push(path);
    if (path.endsWith('/citation-visuals')) {
      const bound = !path.includes('src6-token');
      return Response.json({state:'required',text:'指南原文',pages:[{image_id:bound?'bound':'remaining',page_no:bound?2:7,
        width:100,height:50,kind:'crop',sha256,full_page_allowed:false}]});
    }
    return new Response(new Blob([new Uint8Array(png)],{type:'image/png'}));
  };
  try {
    const duplicate = {...pdfs[0],source_ref:'same-frame-token'};
    const basis = [pdfs[0],duplicate].map(s=>({kind:'kb',document_name:s.document_name,page_no:s.page_no,quote:s.excerpt,source_ref:s.source_ref}));
    const detail = {run_id:'r',runner_scope:'general',status:'success',events:[],analysis_result:{output:'已核对正文',
      evidence_floor:{schema_version:'evidence_floor/v1',findings:[{conclusion:'待核内容',verdict:'需人工',basis}]}},
      knowledge_grounding:{status:'used',scope:'skill_kb',sources:[...labels,...pdfs,duplicate]}} as SkillRunDetail;
    for (let reload=0; reload<2; reload++) {
      paths.length=0;
      const view=render(<RunResultRenderer detail={detail}/>);
      await waitFor(()=>assert.equal(view.container.querySelectorAll('figure img').length,2));
      const finding = screen.getByLabelText('需人工核实');
      assert.equal(finding.querySelector('details')?.open,true);
      assert.equal(finding.querySelectorAll('figure img').length,1);
      assert.match(finding.querySelector('figcaption')?.textContent || '',/出处 5.*出处 7/);
      assert.equal(paths.filter(p=>p.endsWith('/citation-visuals')).length,3);
      assert.equal(paths.filter(p=>!p.endsWith('/citation-visuals')).length,2);
      assert.equal(paths.some(p=>/src[1-4]-token/.test(p)),false);
      assert.equal(paths.filter(p=>p.includes('src5-token') && p.endsWith('/citation-visuals')).length,1);
      view.unmount();
    }
  } finally {globalThis.fetch = originalFetch;}
});

test('formal and saved preview show the same Markdown, reader reason and authorized source', async()=>{
  const output = '## 检索情况说明\n\n**条件已核对。**\n\n下一步使用 `search_skill_kb` 示例。';
  const answer_notice = '附加资料没能核对，可稍后重试。';
  const grounding = {status:'used',scope:'skill_kb',sources:pdfs} as const;
  const knowledge_grounding = {...grounding,sources:[...grounding.sources]};
  const common = {run_id:'r',status:'success',answer_notice,knowledge_grounding} as const;
  const formal: SkillRunDetail = {...common,runner_scope:'general',events:[],analysis_result:{output}};
  const trial = previewRunResultDetail({...common,skill_id:'s',skill_version_id:'v',runtime_mode:'default',
    run_purpose:'studio_eval',output,artifacts:[],warnings:[]});
  const previewOwner: KnowledgeSourceOwner = {runtime:'general_run',runId:'r'};
  assert.equal(Object.prototype.hasOwnProperty.call(trial,'output'),false);
  for (const detail of [formal, trial]) {
    const page = render(<RunResultRenderer detail={detail} sourceOwner={detail === trial ? previewOwner : undefined} />);
    assert.ok(screen.getByRole('heading',{name:'检索情况说明'}));
    assert.equal(screen.getByText('条件已核对。').tagName,'STRONG');
    assert.equal(screen.getByText('search_skill_kb').tagName,'CODE');
    assert.equal(screen.queryByText(/retrieval_deadline_exceeded/),null);
    assert.equal(screen.getAllByText(answer_notice).length,1);
    await openDocument(0);
    await screen.findByText('PDF page 2');
    page.unmount();
  }
  assert.deepEqual(reads,[['pdf-meta','r','src5-token'],['preview-meta','r','src5-token']]);
  allowed = false;
  render(<RunResultRenderer detail={trial} sourceOwner={previewOwner} />);
  await openDocument(0);
  await screen.findByText('原文已不可用');
  assert.equal(screen.queryByTestId('pdf-drawing'),null);
  assert.ok(screen.getByText('条件已核对。'));
});

test('the exact diagnostic opens only when both the run and the administrator session authorize it',async()=>{
  const diagnostic = '调用工具：search_skill_kb · retrieval_deadline_exceeded';
  const detail: SkillRunDetail = {run_id:'r',runner_scope:'general',status:'success',events:[],
    technical_access:true,answer_diagnostics:[diagnostic],analysis_result:{output:'已经核对的答复。'}};
  const page = render(<RunResultRenderer detail={detail} />);
  assert.equal(screen.queryByText('技术详情'),null);
  role='admin';
  page.rerender(<RunResultRenderer detail={{...detail,technical_access:false}} />);
  assert.equal(screen.queryByText('技术详情'),null);
  page.rerender(<RunResultRenderer detail={detail} />);
  const summary = screen.getByText('技术详情');
  assert.equal(screen.queryByText(diagnostic),null);
  const disclosure = summary.closest('details')!;
  disclosure.open = true;
  fireEvent(disclosure,new Event('toggle'));
  assert.ok(await screen.findByText(diagnostic));
});

test('legacy text download reads the same public answer and a diagnostic-only answer has one reason',async()=>{
  const output = '**已核对的正文。**';
  const diagnostic = '调用工具：search_skill_kb · retrieval_deadline_exceeded';
  const detail: SkillRunDetail = {run_id:'r',runner_scope:'general',status:'success',events:[],
    result_view_source:'legacy',technical_access:true,answer_diagnostics:[diagnostic],analysis_result:{output}};
  role='admin';
  const page = render(<RunResultRenderer detail={detail} />);
  fireEvent.click(screen.getByRole('button',{name:'下载原始结果'}));
  assert.equal(await downloads[0].text(),output);
  const notice = '这次没有可查看的答复，请核对任务要求后重试。';
  role='member';
  page.rerender(<RunResultRenderer detail={{...detail,status:'failed',error:'synthetic_error',answer_notice:notice,analysis_result:{output:null}}} />);
  assert.equal(screen.getAllByText(notice).length,1);
  assert.equal(screen.queryByText(diagnostic),null);
  assert.equal(screen.queryByText('查看错误原文'),null);
  assert.equal(screen.queryByText('运行结果将在完成后显示在这里。'),null);
});

test('failed draft shows the specific business reason and keeps the tool diagnostic folded for admins', async()=>{
  const business = '缺少签章页，无法核对这份申请。';
  const diagnostic = '调用工具：search_skill_kb · retrieval_deadline_exceeded';
  const detail: SkillRunDetail = {run_id:'r',runner_scope:'general',status:'failed',events:[],
    error:business,answer_notice:'这次没有可查看的答复，请核对任务要求后重试。',
    analysis_result:{output:null}};
  const page = render(<RunResultRenderer detail={detail} />);
  assert.equal(screen.getAllByText(business).length,1);
  assert.equal(screen.queryByText(detail.answer_notice!),null);
  assert.equal(screen.queryByText(diagnostic),null);
  role='admin';
  page.rerender(<RunResultRenderer detail={{...detail,technical_access:true,answer_diagnostics:[diagnostic]}} />);
  assert.equal(screen.getAllByText(business).length,1);
  assert.equal(screen.queryByText(diagnostic),null);
  const disclosure = screen.getByText('技术详情').closest('details')!;
  disclosure.open = true;
  fireEvent(disclosure,new Event('toggle'));
  assert.ok(await screen.findByText(diagnostic));
});

test('the result page displays every named required field in the projected failure',()=>{
  const reason = '答复缺少必填内容：summary、decision_items。';
  render(<RunResultRenderer detail={{run_id:'r',runner_scope:'general',status:'failed',events:[],
    technical_access:false,error:reason,analysis_result:{output:null}}} />);
  assert.ok(screen.getByText(reason));
  assert.equal(screen.queryByText(/运行遇到系统错误/),null);
});

test('a host-arranged single-file result never shows its sealed report as text', () => {
  const sealed = {schema_version:'ordinary_file_result/v1', units:[]};
  render(<RunResultRenderer detail={{run_id:'r', runner_scope:'general', status:'success', events:[],
    analysis_result:{output:JSON.stringify(sealed), output_object:sealed},
    result_view:{schema:'result_view/v1', source:'author', kind:'row', show:'all', state:'done', organized:true,
      fields:[], sections:[], refs:{}, revision:0, stale_edits:[], editable:false,
      table_rows:[{id:'row', values:{f1:'合成原文'}, sources:[], state:'done'}]}} as unknown as SkillRunDetail}/>);
  assert.equal(document.body.textContent?.includes('schema_version'), false);
  assert.ok(screen.getByText('查看原文出处'));
});
