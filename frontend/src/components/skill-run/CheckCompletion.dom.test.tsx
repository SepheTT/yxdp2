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
afterEach(cleanup);

test('同一后端结论用于病历、逐项、作者页面与 Word，不能从 0 问题推导通过', () => {
  for (const sample of cases) {
    const c = sample.completion;
    const Component = sample.report.schema_version === 'check_items/v1' ? CheckItemsReport : PatientRecordReport;
    const page = render(<Component report={{...sample.report,result_completion:c}} />);
    assert.ok(page.getAllByText(c.label).length);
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
  assert.match(page.getByRole('region',{name:'模型分析（待药师审核）'}).textContent || '', /已核实问题仍可见/);
});

test('未完成项显示原因与下一步，缺旧投影也不声称完成', () => {
  const c = cases.find((s: any) => s.name === 'incomplete').completion;
  const page = render(<CheckCompletion value={c} />);
  assert.match(page.container.textContent || '', /未完成/);
  assert.match(page.container.textContent || '', /下一步：重试/);
  cleanup();
  assert.ok(render(<CheckCompletion />).getByText('覆盖未确认/历史结果'));
});
