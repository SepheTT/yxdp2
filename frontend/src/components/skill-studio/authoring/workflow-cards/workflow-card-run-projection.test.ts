import assert from 'node:assert/strict';
import { test } from 'node:test';
import { projectCardRunResults, type WorkflowCardsDisplaySnapshot } from './workflow-card-run-projection';

const step = (id: string, each = false) => ({ step_id: id, label: `业务${id}`, skill_id: 'child', skill_version_id: 'old', skill_name: '能力旧名', version_label: '旧版',
  node_map: { container: each ? id + '-each' : id, skill: id, extracts: [id + '-extract'], merge: id + '-merge' } });
const snapshot: WorkflowCardsDisplaySnapshot = { steps: [step('a'), step('b', true)] };
const entry = (node_id: string, status = 'success', iteration_index?: number) => ({ node_id, status, iteration_index });
const trace = (nodes: any[]) => ({ format: 'general_workflow_v2', nodes });
const project = (nodes: any[], status = 'success', display: unknown = snapshot) => projectCardRunResults(display, trace(nodes), status)!;
test('card success requires merge, skill and extract persisted success', () => {
  assert.equal(project([entry('a'), entry('a-extract')])[0].status, 'not_executed');
  assert.equal(project([entry('a'), entry('a-extract'), entry('a-merge')])[0].status, 'success');
});
test('one failed card leaves downstream unexecuted', () => {
  const result = project([entry('a', 'failed')], 'failed');
  assert.equal(result[0].status, 'failed'); assert.equal(result[1].status, 'not_executed');
});
test('multiple items keep separate node,index and replace only matching retry', () => {
  const result = project([entry('b-merge'), { ...entry('b-each'), item_count: 2 }, entry('b', 'failed', 0), entry('b', 'success', 1), entry('b-extract', 'success', 1), entry('b', 'success', 0), entry('b-extract', 'success', 0)])[1];
  assert.equal(result.status, 'success'); assert.equal(result.items.length, 2);
  assert.deepEqual(result.items.map(i => i.status), ['success', 'success']);
  assert.equal(result.items[0].entries.length, 2);
});
test('container success plus item failure is partial even with downstream success', () => {
  const result = project([entry('b-merge'), { ...entry('b-each'), item_count: 2, item_statuses: [{ index: 0, status: 'success' }, { index: 1, status: 'failed' }] }, entry('b', 'success', 0), entry('b-extract', 'success', 0), entry('b', 'failed', 1)])[1];
  assert.equal(result.status, 'partial'); assert.equal(result.items[1].status, 'failed');
});
test('bounded first20 item statuses do not hide item21 failure in body trace', () => {
  const nodes: any[] = [entry('b-merge'), { ...entry('b-each'), item_count: 25, item_statuses: Array.from({ length: 20 }, (_, index) => ({ index, status: 'success' })) }];
  for (let i = 0; i < 25; i++) nodes.push(entry('b', i === 21 ? 'failed' : 'success', i), ...(i === 21 ? [] : [entry('b-extract', 'success', i)]));
  const result = project(nodes)[1]; assert.equal(result.items.length, 25); assert.equal(result.items[21].status, 'failed'); assert.equal(result.status, 'partial');
});
test('incomplete body trace cannot claim all items complete', () => {
  const result = project([entry('b-merge'), { ...entry('b-each'), item_count: 2, item_statuses: [{ index: 0, status: 'success' }, { index: 1, status: 'success' }] }])[1];
  assert.equal(result.status, 'not_executed'); assert.equal(result.incompleteRange, true);
});
test('empty actual iteration is complete while unknown count is unproven', () => {
  assert.equal(project([entry('b-merge'), { ...entry('b-each'), item_count: 0 }])[1].status, 'success');
  assert.equal(project([entry('b-merge'), entry('b-each')])[1].status, 'not_executed');
});
test('cancellation keeps completed card, cancels activated item, never starts missing card', () => {
  const result = project([entry('a'), entry('a-extract'), entry('a-merge'), entry('b', 'running', 0)], 'cancelled');
  assert.equal(result[0].status, 'success'); assert.equal(result[1].status, 'cancelled');
  assert.equal(project([], 'cancelled')[0].status, 'not_executed');
});
test('waiting/running use trace instead of finished parent outcome', () => {
  assert.equal(project([], 'running')[0].status, 'waiting');
  assert.equal(project([entry('a', 'running')], 'running')[0].status, 'running');
});
test('different run snapshot is never mapped using another version', () => {
  const old = { steps: [{ ...step('old'), skill_version_id: 'v1' }] };
  const result = project([entry('a'), entry('a-extract'), entry('a-merge')], 'success', old);
  assert.equal(result[0].step.skill_version_id, 'v1'); assert.equal(result[0].entries.length, 0);
});
test('legacy/malformed map returns historical fallback', () => {
  for (const value of [undefined, {}, { steps: [{ ...step('a'), node_map: {} }] }, { steps: [step('a'), step('a')] }]) assert.equal(projectCardRunResults(value, trace([entry('a')]), 'success'), null);
});
