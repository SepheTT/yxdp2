import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for (const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,
  navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,localStorage:dom.window.localStorage,React,IS_REACT_ACT_ENVIRONMENT:true}))
  Object.defineProperty(globalThis,key,{value,writable:true,configurable:true});
const hash='a'.repeat(64), calls:any[]=[];
function initial(editable=true):any {return {report_hash:hash,editable,total:1,pending_count:1,items:[{item_key:'items/0',item_hash:'b'.repeat(64),
  title:'合成检查',conclusion:'有问题',reason:'合成原因',status:'pending',note:'',revision:0,user_label:null,updated_at:null,history:[]}]};}
let value=initial(),fail=false,reads=0,role='admin';
const authPath=require.resolve('@/lib/auth-context');
require.cache[authPath]={id:authPath,filename:authPath,loaded:true,exports:{...require(authPath),
  useOptionalAuth:()=>({user:{role},loading:false}),
}} as never;
const realApi=require('@/lib/api'),resolved=require.resolve('@/lib/api');
require.cache[resolved]={id:resolved,filename:resolved,loaded:true,exports:{...realApi,
  getItemReviews:async()=>{reads++;return JSON.parse(JSON.stringify(value));},
  saveItemReview:async(runId:string,body:any)=>{calls.push({runId,body});if(fail)throw new realApi.ApiRequestError(409,'conflict');
    value={...value,pending_count:body.status==='pending'?1:0,items:[{...value.items[0],status:body.status,note:body.note,
      revision:1,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',
      ...(value.items[0].scope && body.status==='confirmed' ? {review_notice:'已人工确认属于检查范围，本次未对其执行检查'} : {}),
      history:[{status:body.status,note:body.note,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',current_result:true}]}]};return value;},
}} as never;
const {render,screen,fireEvent,cleanup,act}=require('@testing-library/react');
const {ItemReviewProvider,ItemReviewControl}=require('./ItemReviews');
afterEach(()=>{cleanup();value=initial();calls.length=0;fail=false;reads=0;role='admin';});
async function mount(reportHash=hash) {await act(async()=>render(<ItemReviewProvider runId="r" reportHash={reportHash}><p>原检查结论和出处</p><ItemReviewControl path="items/0"/></ItemReviewProvider>));}

test('saves a handling decision with the visible result hash and shows durable receipt/history',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox',{name:'处理状态'}),{target:{value:'resolved'}});
  fireEvent.change(screen.getByRole('textbox',{name:'处理说明'}),{target:{value:'已核对并补全说明'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.deepEqual(calls[0],{runId:'r',body:{item_key:'items/0',item_hash:'b'.repeat(64),expected_revision:0,status:'resolved',note:'已核对并补全说明',item_index:undefined}});
  assert.ok(screen.getByText('待处理 0 条 / 共 1 条'));
  assert.match(screen.getByRole('region',{name:'复核处理：合成检查'}).textContent,/演示复核人.*已保存/);
  assert.ok(screen.getByText('处理记录（1）'));
  assert.ok(screen.getByText('原检查结论和出处'));
});
test('read-only readers see state and history, without editing controls',async()=>{
  value=initial(false);await mount();assert.equal(screen.queryByRole('combobox'),null);assert.equal(screen.queryByRole('textbox'),null);
  assert.ok(screen.getByText('待处理'));assert.ok(screen.getByText('当前账号只能查看复核记录。'));
});

test('a legacy review shows a repeated title and conclusion once without exposing its issue id',async()=>{
  const copy = '【需人工】I1: 合成疑点';
  value={...initial(),items:[{...initial().items[0],title:copy,conclusion:copy}]};
  await act(async()=>render(<ItemReviewProvider runId="r" reportHash={hash} fallback><div/></ItemReviewProvider>));
  const region=screen.getByRole('region',{name:'逐条复核'});
  assert.equal((region.textContent?.match(/合成疑点/g) || []).length,1);
  assert.doesNotMatch(region.textContent || '',/I1:/);
  assert.ok(screen.getByRole('button',{name:'保存处理'}));
});
test('fresh review metadata cannot authorize an old displayed report',async()=>{
  await mount('c'.repeat(64));assert.equal(screen.queryByRole('combobox'),null);
  assert.ok(screen.getByRole('alert').textContent.includes('刷新整个结果页'));assert.equal(calls.length,0);
});
test('a failed save keeps the unsaved choice visible and does not count it as handled',async()=>{
  await mount();fail=true;fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.ok(screen.getByRole('alert'));assert.ok(screen.getByText('待处理 1 条 / 共 1 条'));
  assert.equal(screen.getByRole('combobox').value,'dismissed');
});

test('empty reports have no review progress bar or refresh action',async()=>{
  value={...initial(),total:0,pending_count:0,items:[]};await mount();
  assert.ok(!screen.queryByRole('region',{name:'复核进度'}));
  assert.ok(!screen.queryByRole('button',{name:'刷新复核状态'}));
});
test('writing reports cannot enable the check review wrapper',()=>{
  const {hasReviewableReport}=require('./ItemReviews');
  assert.equal(hasReviewableReport({encounter_ref:{version_id:'v'},issues:[],record_writing:{}}),false);
  assert.equal(hasReviewableReport({schema_version:'check_items/v1',items:[]}),true);
});

test('frozen scope group shows one editor and all original rows, then persists scope-specific copy', async()=>{
  const {CheckItemsReport}=require('@/components/skill-run/CheckItemsReport');
  const {report}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const saved=report('success');
  saved.items=[];
  saved.coverage_snapshot.objects=[1,2].map(n=>({object_id:`o-${n}`,name:'合成药',members:[{raw_fields:{content:`原行 ${n}`}}]}));
  saved.preparation_coverage={target_selection:{schema_version:'target-selection/v2',decisions:[1,2].map(n=>({object_id:`o-${n}`,state:'unknown',reason:'没有说明书'}))}};
  const review={...value.items[0],item_key:'scope/identity/a',title:'合成药',scope:{rows:['o-1:0','o-2:0'],action:'upload',search:'合成药'}};
  value={...value,items:[review]};
  const mountScope = <ItemReviewProvider runId="r" reportHash={hash}><CheckItemsReport report={saved}/></ItemReviewProvider>;
  await act(async()=>render(mountScope));
  assert.equal(screen.getAllByRole('combobox').length,1);
  assert.deepEqual(screen.getAllByRole('option').map((node:HTMLOptionElement)=>node.textContent),
    ['未复核','属于检查范围','不属于检查范围','暂不确定']);
  assert.ok((screen.getAllByRole('option')[0] as HTMLOptionElement).disabled);
  assert.equal(screen.getByText('查看 2 条原始记录').closest('details')?.open,false);
  assert.equal(screen.getByText('原行 1').closest('details'),screen.getByText('原行 2').closest('details'));
  assert.equal(new URL(screen.getByRole('link',{name:'上传说明书'}).href).searchParams.get('q'),'合成药');
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'confirmed'}});
  fireEvent.change(screen.getByRole('textbox',{name:'处理说明'}),{target:{value:'核对 <原文>'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.equal(calls[0].body.item_key, 'scope/identity/a');
  assert.ok(screen.getByText('已人工确认属于检查范围，本次未对其执行检查'));
  assert.ok(screen.getByText(/演示复核人.*已保存/));
  const {scopeReviewsWordHtml}=require('./AuthorResult');
  assert.match(scopeReviewsWordHtml(value.items),/属于检查范围.*核对 &lt;原文&gt;.*演示复核人.*2026/);
  for (const [nextRole,action,link] of [['member','confirm',null],['viewer','upload',null],
    ['member','upload','上传说明书'],['admin','confirm','去确认对应说明书'],
    ['member','search','去说明书库核对'],['admin','search','去说明书库核对'],['viewer','search',null]] as const) {
    cleanup();role=nextRole;
    value={...value,editable:false,items:[{...value.items[0],scope:{...review.scope,action}}]};
    await act(async()=>render(mountScope));
    assert.equal(screen.queryByRole('combobox'),null);
    assert.ok(screen.getByText('已人工确认属于检查范围，本次未对其执行检查'));
    if (link) {
      const url = new URL(screen.getByRole('link',{name:link}).href);
      assert.equal(url.pathname, '/library');
      assert.equal(url.searchParams.get('label_action'), action);
      assert.equal(url.searchParams.get('q'), '合成药');
    }
    else assert.ok(screen.getByText('请联系管理员在说明书库处理'));
  }
});

test('page and downloaded single Word distinguish opposite reviews for the same name', async(t)=>{
  const {CheckItemsReport}=require('@/components/skill-run/CheckItemsReport');
  const {report}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const {downloadSectionsWord}=require('./AuthorResult') as typeof import('./AuthorResult');
  const saved=report('success');
  saved.items=[];
  const products = [
    {id:'a', title:'合成药 · 规格 5 mg', status:'confirmed', label:'属于检查范围'},
    {id:'b', title:'合成药 · 规格 10 mg', status:'dismissed', label:'不属于检查范围'},
  ];
  saved.coverage_snapshot.objects=products.map(({id})=>({object_id:id,name:'合成药'}));
  saved.preparation_coverage={target_selection:{schema_version:'target-selection/v2',
    decisions:products.map(({id})=>({object_id:id,state:'unknown',reason:'示例原因'}))}};
  value={...initial(false),total:2,pending_count:0,items:products.map(({id,title,status})=>({...initial().items[0],
    item_key:`scope/identity/${id}`,title,status,scope:{rows:[`${id}:0`],action:null,search:null}}))};
  await act(async()=>render(<ItemReviewProvider runId="r" reportHash={hash}><CheckItemsReport report={saved}/></ItemReviewProvider>));
  for (const {title,label} of products) {
    const heading: HTMLElement = screen.getByRole('heading',{name:title});
    const group = heading.closest('li');
    assert.ok(group);
    assert.ok(Array.from(group.querySelectorAll('span')).some(span=>span.textContent===label));
  }
  const createUrl=t.mock.method(URL,'createObjectURL',(_blob: Blob)=> 'blob:synthetic');
  t.mock.method(dom.window.HTMLAnchorElement.prototype,'click',()=>{});
  await downloadSectionsWord({schema:'result_view/v1',source:'author',kind:'sections',show:'problems_only',state:'done',
    state_label:'',reasons:[],notes:[],conclusion:null,fields:[],sections:[],refs:{},revision:0,stale_edits:[],editable:false,item_review_report_hash:hash},'r');
  const file=createUrl.mock.calls[0].arguments[0] as Blob;
  const word=new JSDOM(await file.text()).window.document;
  assert.deepEqual(Array.from(word.querySelectorAll('li'),li=>li.textContent),
    products.map(({title,label})=>`${title} · ${label}`));
});

test('merged report reviews keep each original array index and retain export without repeating totals',async()=>{
  const {CheckItemsReport}=require('@/components/skill-run/CheckItemsReport');
  const {report,item}=require('@/components/skill-studio/authoring-v3/bridge-fixtures.test-support');
  const saved={...report('success'),items:[item(3,'no_concern'),...[1,2].map(n=>({...item(n,'issue'),object_name:'合成名称'}))]};
  value={...initial(),total:2,pending_count:2,items:[
    {...initial().items[0],item_key:'items/1'},
    {...initial().items[0],item_key:'items/2',item_hash:'c'.repeat(64),revision:3},
  ]};
  await act(async()=>render(<ItemReviewProvider runId="r" reportHash={hash} hidePendingCount>
    <CheckItemsReport report={saved}/>
  </ItemReviewProvider>));
  const controls=screen.getAllByRole('combobox');
  assert.equal(controls.length,2);
  assert.equal(controls.some((control:HTMLElement)=>control.closest('details')),false);
  assert.ok(screen.getByRole('button',{name:'导出含复核状态的 Excel'}));
  assert.equal(screen.queryByText(/待处理 .*共/),null);
  fireEvent.change(controls[1],{target:{value:'confirmed'}});
  await act(async()=>fireEvent.click(screen.getAllByRole('button',{name:'保存处理'})[1]));
  assert.deepEqual(calls[0],{runId:'r',body:{item_key:'items/2',item_hash:'c'.repeat(64),expected_revision:3,status:'confirmed',note:'',item_index:undefined}});
});
test('a save conflict rereads current handling state and asks for a new decision without retrying save',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  value={...value,pending_count:0,items:[{...value.items[0],revision:2,status:'confirmed'}]};fail=true;
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.equal(reads,2);assert.equal(calls.length,1);
  assert.equal(screen.getByRole('combobox').value,'confirmed');
  assert.match(screen.getByRole('alert').textContent,/本次修改未保存/);
});
test('a save conflict with a changed report keeps the full-page refresh instruction visible',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  value={...value,report_hash:'c'.repeat(64)};fail=true;
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.ok(!screen.queryByRole('combobox'));
  assert.match(screen.getByRole('alert').textContent,/本次修改未保存.*刷新整个结果页/);
  assert.equal(calls.length,1);
});
