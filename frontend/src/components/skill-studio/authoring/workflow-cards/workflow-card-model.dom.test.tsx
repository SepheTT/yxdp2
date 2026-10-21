import assert from 'node:assert/strict';
import { JSDOM } from 'jsdom';
import { moveWorkflowCard, workflowCardIssueMessage } from './workflow-card-model';
import type { WorkflowCard, WorkflowCards } from './workflow-card-types';
const step = (id: string): WorkflowCard => ({ step_id:id, description:'步骤原文',
  skill_ref:{skill_id:`child_${id}`,skill_version_id:`old_${id}`}, handling:'all', items_source:null,
  inputs:{context:{source:{scope:'start',output_key:'question',path:[]},encoding:'native'}},
  handoff_text:'交接原文',handoff:[],collect_sources:[] });
const draft: WorkflowCards = {schema_version:'workflow_cards/v1',form_revision:3,start_fields:[],steps:[step('a'),step('b')],output_fields:[]};
const before = structuredClone(draft);
const moved = moveWorkflowCard(draft,'a',1);
assert.deepEqual(moved.steps.map(s=>s.step_id),['b','a']);
assert.deepEqual(draft,before);
assert.equal(moved.steps[1],draft.steps[0]);
assert.equal(moved.steps[1].skill_ref?.skill_version_id,'old_a');
assert.equal(moveWorkflowCard(draft,'deleted',0),draft);
assert.equal(moveWorkflowCard(draft,'a',-1),draft);
assert.equal(moveWorkflowCard(draft,'a',0.5),draft);
const dom = new JSDOM('<!doctype html><body><div role="alert"></div></body>');
const element=dom.window.document.querySelector('[role=alert]')!;
assert.equal(workflowCardIssueMessage({code:'cards_items_source_required',source:'platform',params:{}}),
  '逐个处理需要一个对象列表，请选择列表来源。');
assert.equal(workflowCardIssueMessage({code:'workflow_iteration_input_invalid',source:'platform',params:{}}),
  '所选来源不是对象列表（例如单个文件）。整张表格请建成表格技能，发布后用自动生成的“·表格批量”入口逐张运行。');
for (const [code, text] of Object.entries({cards_skill_missing:'已发布能力', cards_handling_missing:'逐个处理',
  cards_items_source_required:'对象列表', cards_source_not_upstream:'本步之前', cards_encoding_required:'JSON 文本',
  cards_collect_invalid:'不同上游', cards_path_requires_trial:'试跑确认', workflow_skill_input_invalid:'兼容来源',
  cards_graph_limit:'减少步骤', base_version_conflict:'流程已被修改', workflow_v2_proof_required:'测试'})) {
  element.textContent=workflowCardIssueMessage({code,source:'platform',step_id:'private_node_id',field:'input_mapping.secret',params:{message:'/private/secret',label:'secret'}});
  assert.ok(element.textContent.includes(text),`${code}: ${element.textContent}`);
  assert.doesNotMatch(element.textContent,/private|secret|node_id|input_mapping/);
}
element.textContent=workflowCardIssueMessage({code:'unknown_internal_secret',source:'platform',params:{}});
assert.doesNotMatch(element.textContent,/unknown_internal_secret/);
console.log('Workflow card model/copy DOM: 20 checks passed');
