import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test, afterEach} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/'});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,cleanup,within} = require('@testing-library/react');
const {PatientRecordReport} = require('./PatientRecordReport');
const {CheckItemsReport} = require('./CheckItemsReport');
const {CheckCompletion} = require('./CheckCompletion');
const {AuthorResult,sectionsWordHtml} = require('../result-view/AuthorResult');
const {resultAttention} = require('../result-view/resultAttention');
const cases = JSON.parse(readFileSync('../backend/tests/fixtures/check_result_completion.json','utf8'));
const history = JSON.parse(readFileSync('../backend/tests/fixtures/runtime_limit_history.json','utf8'));
afterEach(cleanup);

test('不可用资料的原因在试跑详情可见，其他已保存结果仍展示', () => {
  const {RuntimeLimitNotice}=require('./RuntimeLimitNotice');
  const message='资料“说明书.pdf”不可用：没有可读取的激活原文切片；涉及它且缺少其他已核对依据的判断待人工核对。';
  const view=render(<article><p>另一份资料已核对的结果</p><RuntimeLimitNotice value={{
    visibility_version:1,hits:[],frozen_ref:null,message}} /></article>);
  assert.ok(view.getByText('另一份资料已核对的结果'));
  assert.ok(view.getByRole('status').textContent.includes('待人工核对'));
  assert.ok(view.getByRole('status').textContent.includes('说明书.pdf'));
  assert.ok(view.getByRole('status').textContent.includes('激活原文切片'));
});

test('限额投影只有错误回执或技术字段损坏时仍显示原回答与完成状态', () => {
  const {RuntimeLimitNotice}=require('./RuntimeLimitNotice');
  const warnings: unknown[][]=[];
  const original=console.warn;
  console.warn=(...args: unknown[])=>{warnings.push(args);};
  try {
    for (const value of [{runtime_limits_error:{code:'projection_failed',exception_type:'ValueError'}},
      {message:'限额说明',hits:[{code:'input_cap',unfinished:null}]}]) {
      const page=render(<article><p>原回答</p><p>已完成</p><RuntimeLimitNotice value={value} technical/></article>);
      assert.ok(page.getByText('原回答'));
      assert.ok(page.getByText('已完成'));
      assert.equal(page.queryByRole('status'),null);
      page.unmount();
    }
    assert.equal(warnings.length,1);
    assert.deepEqual(warnings[0],[ 'runtime_limits_error',
      {code:'runtime_limit_notice_failed',exception_type:'TypeError'} ]);
  } finally {console.warn=original;}
});

test('当前创建页的试跑适配保留完成摘要并显示相同的一句话', () => {
  const {previewRunResultDetail}=require('./runResultDetail');
  const {RuntimeLimitNotice}=require('./RuntimeLimitNotice');
  for (const sample of history) {
    const completion={...cases.find((s:any)=>s.name==='incomplete').completion,
      runtime_limits:{visibility_version:1,hits:[],message:sample.expected_message}};
    const detail=previewRunResultDetail({run_id:'synthetic-preview',skill_id:'s',skill_version_id:'v',
      status:'success',run_purpose:'studio_eval',runtime_mode:'deep_agent',artifacts:[],warnings:[],result_completion:completion});
    assert.equal(detail.result_completion,completion);
    const view=render(<RuntimeLimitNotice value={detail.result_completion.runtime_limits}/>);
    assert.ok(view.getByText(sample.expected_message));
    view.unmount();
  }
});

test('三条历史运行的一句话与空材料清单可见，缺口不冒充限额命中', () => {
  for (const sample of history) {
    const c={...cases.find((s:any)=>s.name==='incomplete').completion,runtime_limits:{
      visibility_version:1,frozen_ref:null,hits:[],message:sample.expected_message}};
    const page=render(<CheckCompletion value={c} technical/>);
    assert.ok(page.getByText(sample.expected_message));
    assert.equal(page.queryByRole('button',{name:'继续'}),null);
    cleanup();
  }
});

function limitCompletion() {
  return {...cases.find((s: any) => s.name === 'incomplete').completion, runtime_limits: {
    visibility_version: 1, frozen_ref: {run_id:'synthetic', path:'_runtime_limits'},
    message:'部分资料尚未读完，请按未完成范围补查。', hits:[{
      code:'cumulative_input_cap', raw_codes:['cumulative_input_cap'], limit_key:'C', phase:'read',
      effective_value:1080000, used:900000, attempted:100000, reserved:100000, unit:'tokens',
      measurement:'estimated', source:'frozen', origin:'platform_default', enforced:true,
      owner:{run_id:'synthetic'}, constraints:[], effect:'incomplete', evidence_refs:[],
      unfinished:[{kind:'unread', known:false, remaining:null, scope_ref:{document_id:'doc'}}],
      next_step:{action:'manual_review',available:false,text:'请补查原文。'},
    }],
  }};
}

test('结果说明复用已去重的一组原因并保留两份待查内容', () => {
  const message='本次能处理的资料量已用完，部分内容没查完，请人工核对。';
  const attention=[{text:message,sources:['runtime_limits','stop_reasons'],group:'coverage'},
    {text:'费用明细：没找到所需资料',sources:['pending'],group:'coverage'},
    {text:'检查报告：没找到所需资料',sources:['pending'],group:'coverage'}];
  const completion={...limitCompletion(),reader_attention:attention};
  const plain=render(<CheckCompletion value={completion} technical/>);
  for (const {text} of attention) assert.equal(plain.getAllByText(text).length,1);
  assert.equal(plain.queryByText(completion.runtime_limits.message),null);
  assert.ok(plain.getByText('限额技术详情'));
});

test('限额先显示大白话，实际值与预留放技术折叠，未知范围没有假继续按钮', () => {
  const page = render(<CheckCompletion value={limitCompletion()} technical />);
  const notice = page.getByRole('region', {name:'运行限额说明'});
  assert.ok(within(notice).getByText('部分资料尚未读完，请按未完成范围补查。'));
  const details = notice.querySelector('details')!;
  assert.equal(details.open, false);
  assert.match(details.textContent || '', /1080000.*900000.*100000/);
  assert.match(details.textContent || '', /本次运行冻结值.*平台规则/);
  assert.match(details.textContent || '', /范围尚未确定/);
  assert.equal(within(notice).queryByRole('button', {name:/继续/}), null);
});

test('60次门禁显示实际值、来源、未完成范围与下一步', () => {
  const c=limitCompletion();
  c.runtime_limits.message='本次检查的处理次数上限为60次（平台规则），剩余次数不足以继续；尚有8条材料未完成；请缩小范围重新运行。';
  Object.assign(c.runtime_limits.hits[0],{code:'model_attempt_cap',raw_codes:['model_attempt_cap'],
    limit_key:'max_attempts',effective_value:60,unit:'calls',source:'platform_default'});
  const page=render(<CheckCompletion value={c} technical/>);
  const notice=page.getByRole('region',{name:'运行限额说明'});
  assert.match(within(notice).getByRole('status').textContent || '',/60次.*平台规则.*8条材料.*缩小范围/);
  assert.match(notice.querySelector('details')!.textContent || '',/实际上限：60 次/);
});

test('全文退回章节和抽样范围显示宿主说明，缺失的真实上限保持未知', () => {
  const c=limitCompletion();
  c.runtime_limits.message='目标资料全文超过本次容量，已退回相关章节读取；全文尚未完整交付，请按未读范围拆分提问或核对原文。';
  Object.assign(c.runtime_limits.hits[0], {code:'read_total_cap',limit_key:'source_qa.whole_document.max_units',
    effective_value:null,used:0,attempted:601,unit:'units',source:'unknown',effect:'unknown'});
  const page=render(<CheckCompletion value={c} technical/>);
  const notice=page.getByRole('region',{name:'运行限额说明'});
  assert.match(within(notice).getByRole('status').textContent || '',/退回相关章节.*尚未完整交付/);
  assert.match(notice.querySelector('details')!.textContent || '',/实际上限：未知 单元/);
  assert.equal(notice.querySelector('details')!.open,false);
  assert.equal(within(notice).queryByRole('button',{name:/继续/}),null);
});

test('新摘要覆盖逐项结果时不再重复渲染旧停止原因', () => {
  const sample=cases.find((s:any)=>s.name==='incomplete');
  const c=limitCompletion();
  const report={...sample.report,completion:{...sample.report.completion,stop_reason:'input_cap'},result_completion:c};
  const page=render(<CheckItemsReport report={report}/>);
  const notice=page.getAllByRole('region',{name:'运行限额说明'});
  assert.equal(notice.length,1);
  assert.equal(page.getAllByText(c.runtime_limits.message).length,1);
  assert.equal(page.queryByText('资料太多，超出一次能处理的量'),null);
  assert.equal(page.queryByText(/^停止原因：/),null);
});

test('作者行和章节结果同时保留宿主限额提示与原来已保存的内容', () => {
  const completion = limitCompletion();
  for (const kind of ['row', 'sections']) {
    const view = {source:'author',schema:'result_view/v1',kind,show:'all',state:'done',
      state_label:'',reasons:[],notes:[],conclusion:null,fields:[],
      sections:[{key:'s',title:'合成结果',text:'已保存内容',sources:[]}],refs:{},
      revision:0,stale_edits:[],editable:false,result_completion:completion};
    const page = render(<AuthorResult runId="synthetic" view={view} />);
    const reminders = page.getByRole('region', {name:'需人工核实'});
    assert.ok(within(reminders).getByText(completion.runtime_limits.message));
    assert.equal(page.getAllByText(completion.runtime_limits.message).length, 1);
    assert.ok(page.getByText('已保存内容'));
    cleanup();
  }
});

test('同一后端结论用于病历、逐项、作者页面与 Word，不能从 0 问题推导通过', () => {
  for (const sample of cases) {
    const c = sample.completion;
    const items = sample.report.schema_version === 'check_items/v1';
    const Component = items ? CheckItemsReport : PatientRecordReport;
    const page = render(<Component report={{...sample.report,result_completion:c}} />);
    if (items) {
      if (c.manual_count) {
        assert.ok(page.getByRole('heading',{level:2,name:'未发现问题，2 项需人工确认'}));
        assert.doesNotMatch(page.container.textContent || '',/检查未完成/);
      } else if (c.state === 'incomplete') {
        assert.ok(page.getByRole('heading',{name:'未完成的检查'}));
        assert.doesNotMatch(page.container.textContent || '',/全部已检查|未发现问题/);
      } else assert.ok(page.getByRole('heading',{name:'未发现问题'}));
    } else assert.ok(page.getAllByText(c.label).length);
    if (sample.name === 'question_completed') {
      assert.doesNotMatch(page.container.textContent || '', /未见问题|通过|全部检查完成/);
    }
    cleanup();
    const view = {source:'author',schema:'result_view/v1',kind:'sections',show:'all',state:'done',
      state_label:'',reasons:[],notes:[],conclusion:{label:'总体结论',value:'原结论',display:c.label,options:[]},
      fields:[],sections:[{key:'s',title:'检查说明',text:'保留的已核实问题',sources:[]}],refs:{},
      revision:0,stale_edits:[],editable:false,result_completion:c};
    const author = render(<AuthorResult runId="synthetic" view={view} />);
    assert.ok(author.getAllByText(c.label).length);
    const word = sectionsWordHtml(view);
    for (const message of resultAttention(view)) assert.ok(word.includes(message.text), 'Word uses every same reason and next step after display deduplication');
    cleanup();
  }
});

test('#1150 保留的问题和来源进入待人工区域，未完成不隐藏已核实问题', () => {
  const c = cases.find((s: any) => s.name === 'incomplete').completion;
  const issue = {issue_id:'I1',problem:'合成已保留问题',trigger:'合成条件',reasoning:'合成原因',recommendation:'人工核对',
    fact_ids:[],basis_refs:[{source_ref:'synthetic',document_name:'合成依据',page_no:1,excerpt:'合成来源摘录'}],
    unreferenced_mentions:[],record_evidence_status:'partial',basis_status:'verified',evidence_floor_verdict:'需人工',
    evidence_floor_reasons:['已剔除无原文来源的事实'],clinical_review_status:'pending_pharmacist_review'};
  const report = {...cases.find((s: any) => s.name === 'question_completed').report,result_completion:c,
    issues:[issue,{...issue,issue_id:'I2',problem:'已核实问题仍可见',evidence_floor_verdict:'已核对依据',record_evidence_status:'verified'}]};
  const page = render(<PatientRecordReport report={report} />);
  const manual = page.getByRole('region',{name:'待人工核对的问题'});
  assert.ok(within(manual).getByText('合成来源摘录',{exact:false}));
  assert.ok(within(manual).getByText('问题点：',{exact:false}));
  assert.match(manual.textContent || '', /合成已保留问题/);
  assert.match(page.getByRole('region',{name:'分析结果（待人工审核）'}).textContent || '', /已核实问题仍可见/);
});

test('未完成项显示原因与下一步，缺旧投影也不声称完成', () => {
  const c = cases.find((s: any) => s.name === 'incomplete').completion;
  const page = render(<CheckCompletion value={c} />);
  assert.match(page.container.textContent || '', /未完成/);
  assert.match(page.container.textContent || '', /下一步：重试/);
  cleanup();
  assert.ok(render(<CheckCompletion />).getByText('检查范围待核对'));
});
