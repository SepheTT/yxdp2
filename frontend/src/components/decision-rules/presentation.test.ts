import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {conditionText,operandText,calculationText,conclusionRuleText,missingText,inputDependencies,findRule,replaceRule,ruleNodes,ruleSummary} from './presentation';
import type {DecisionRules as AuthorRules} from '@/lib/api';
const a=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/a_drug_selection.json','utf8')) as AuthorRules;
const b=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/b_record_quality.json','utf8')) as AuthorRules;
test('one presenter renders ranges, reverse bounds, booleans and choice labels in the same style',()=>{
  const r=structuredClone(a);r.calculations.find(n=>n.id==='total')!.unit='分';
  const text=conditionText({all:[{op:'gte',left:{ref:'total'},right:{literal:60}},{op:'lt',left:{ref:'total'},right:{literal:70}},{op:'eq',left:{ref:'alternative'},right:{literal:false}}]},r);
  assert.match(text,/60 分及以上、不足 70 分，且没有替代药/);
  assert.match(conditionText({op:'lte',left:{literal:60},right:{ref:'total'}},r),/60 分及以上/);
  assert.match(conditionText({op:'lte',left:{ref:'total'},right:{literal:70}},r),/70 分及以下/);
  assert.match(conditionText({op:'gt',left:{ref:'total'},right:{literal:60}},r),/超过 60 分/);
  assert.match(conditionText({op:'eq',left:{ref:'efficacy'},right:{literal:'high'}},r),/显著获益/);
  assert.equal(conditionText(undefined,r),'');assert.equal(operandText({literal:false},r),'没有');
});
test('first match, veto, defaults and dependency descriptions retain all existing result presentation',()=>{
  assert.match(calculationText({...a.calculations[0],mode:'first_match'},a),/首个满足/);
  assert.match(conclusionRuleText(b.conclusion.rows[0],b),/单项否决.*丙级/);
  assert.match(missingText(a.inputs[2]),/按 未见优势 处理/);
  assert.deepEqual(inputDependencies(b.calculations[2],b),['copies']);
  assert.match(ruleSummary(b.calculations[0],b),/入院时间到首次病程完成时间/);
});
test('author card lookup, replacement and summaries share the presenter and leave original rules intact',()=>{
  assert.equal(findRule(a,'efficacy_high')?.value,30);
  assert.equal(findRule(b,'copy_check.hit_count')?.label,'复制雷同的发生次数');
  const row={...findRule(a,'efficacy_high')!,value:29};const changed=replaceRule(a,'efficacy_high',row);
  assert.equal(findRule(changed,'efficacy_high')?.value,29);assert.equal(findRule(a,'efficacy_high')?.value,30);
  assert.equal(ruleNodes(a).at(-1)?.id,'conclusion');assert.match(ruleSummary(row,a),/得 29 分/);
  assert.match(ruleSummary(a.conclusion.rows[0],a),/目录复评/);
});
test('ratio renders named operands, constants, scale, clamps and explicit rounding',()=>{
  const r=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/economy_ratio.json','utf8')) as AuthorRules;
  assert.equal(calculationText(r.calculations[0],r),'最低治疗费用 ÷ 评价药品治疗费用 × 3，最高 3 分，最低 0 分');
  assert.deepEqual(inputDependencies(r.calculations[0],r),['lowest_cost','drug_cost']);
  assert.match(calculationText({...r.calculations[0],numerator:{literal:1},denominator:{literal:8},scale:undefined,round:2},r),/^1 ÷ 8 × 1.*四舍五入保留 2 位小数/);
  assert.match(ruleSummary(r.calculations[0],r),/最低治疗费用 ÷ 评价药品治疗费用 × 3/);
});
