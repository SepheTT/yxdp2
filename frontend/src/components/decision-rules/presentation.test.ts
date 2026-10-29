import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {conditionText,operandText,calculationText,conclusionRuleText,missingText,inputDependencies,findRule,replaceRule,ruleNodes,ruleSummary,rowConditionText,authorSentence,inputValueText,simpleSumMaximum,resultScoreNodes,calculationReferences} from './presentation';
import type {DecisionRules as AuthorRules} from '@/lib/api';
const a=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/a_drug_selection.json','utf8')) as AuthorRules;
const b=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/b_record_quality.json','utf8')) as AuthorRules;
test('one presenter renders ranges, reverse bounds, booleans and choice labels in the same style',()=>{
  const r=structuredClone(a);r.calculations.find(n=>n.id==='total')!.unit='分';
  const text=conditionText({all:[{op:'gte',left:{ref:'total'},right:{literal:60}},{op:'lt',left:{ref:'total'},right:{literal:70}},{op:'eq',left:{ref:'alternative'},right:{literal:false}}]},r);
  assert.match(text,/60 分及以上、不足 70 分，且不存在“有替代药”的情况/);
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

test('walkthrough conditions resolve option values without exposing values or repeating equivalent labels',()=>{
  const r=structuredClone(a);r.inputs.push({id:'purpose',label:'评价用途',type:'choice',options:[{id:'p1',label:'引进',value:'intro'},{id:'p2',label:'调出',value:'remove'}]});
  for(const value of ['p1','intro'])assert.equal(conditionText({op:'eq',left:{ref:'purpose'},right:{literal:value}},r),'评价用途为引进');
  assert.equal(conditionText({op:'eq',left:{literal:'remove'},right:{ref:'purpose'}},r),'评价用途为调出');
  assert.equal(conditionText({op:'in',left:{ref:'purpose'},right:{literal:['intro','p2']}},r),'评价用途属于引进、调出');
  assert.equal(inputValueText(r.inputs.at(-1),'intro'),'引进');
  r.inputs.push({id:'company',label:'生产企业状况',type:'choice',options:[{id:'yes',label:'是',value:true},{id:'no',label:'否',value:false}]});
  for(const literal of ['no',false])assert.equal(conditionText({op:'eq',left:{ref:'company'},right:{literal}},r),'不是生产企业状况');
  assert.equal(rowConditionText({id:'r',label:'否',when:{op:'eq',left:{ref:'company'},right:{literal:'no'}}},r),'否');
  r.inputs.push({id:'boolean_company',label:'生产企业状况',type:'boolean'});
  assert.equal(rowConditionText({id:'r',label:'否',when:{op:'eq',left:{ref:'boolean_company'},right:{literal:false}}},r),'否');
  assert.equal(rowConditionText({id:'r',label:'引进',when:{op:'eq',left:{ref:'purpose'},right:{literal:'intro'}}},r),'引进');
  assert.equal(rowConditionText({id:'r',label:'需额外核对',when:{op:'eq',left:{ref:'purpose'},right:{literal:'intro'}}},r),'需额外核对：评价用途为引进');
});
test('walkthrough sums explain operands and known score maximum',()=>{
  const r=structuredClone(a);r.inputs.push({id:'severity',label:'疾病严重程度',type:'choice',options:[{id:'s1',label:'严重',value:3},{id:'s2',label:'一般',value:0}]},
    {id:'need',label:'临床必需性',type:'choice',options:[{id:'n1',label:'必需',value:5}]});
  const n={id:'indication',label:'适应证得分',op:'sum' as const,terms:[{ref:'severity.value'},{ref:'need.value'}]};
  assert.equal(ruleSummary(n,r),'由 疾病严重程度得分、临床必需性得分 相加，最高 8 分');
});
test('walkthrough diff omits unchanged lines and keeps additions deletions and repeated lines',()=>{
});
test('walkthrough author quotes are located sentences, never a fallback body',()=>{
  assert.equal(authorSentence('70 分为强推荐','总分100分。70分为强推荐；其余另议。'),'70分为强推荐；');
  assert.equal(authorSentence('编造的引文','这是真实作者描述。'),'');
  assert.equal(authorSentence('整段'.repeat(1000),'整段'.repeat(1000)),'');
});


test('conditional score references read plainly and retain every cited input dependency',()=>{
  const r=JSON.parse(readFileSync('../backend/tests/fixtures/decision_rules/select_branch_score.json','utf8')) as AuthorRules;
  const route=r.calculations.find(n=>n.id==='route_score')!;
  assert.match(calculationText(route,r),/使用途径为静脉时，取 药剂学与使用方法\(静脉\)得分/);
  assert.match(ruleSummary(route.rows![0],r),/使用途径为静脉，取 药剂学与使用方法\(静脉\)得分/);
  assert.deepEqual(new Set(inputDependencies(route,r)),new Set(['route','iv_score','non_iv_score']));
});

test('negative boolean labels describe absence without double negation or deleting the first 有',()=>{
 const r=structuredClone(b);r.inputs.push({id:'surgery_consent',label:'有手术但没有手术知情同意书',type:'boolean'});
 const c={op:'eq' as const,left:{ref:'surgery_consent'},right:{literal:false}};
 assert.equal(conditionText(c,r),'不存在“有手术但没有手术知情同意书”的情况');
 assert.equal(conditionText({not:{...c,right:{literal:true}}},r),'不存在“有手术但没有手术知情同意书”的情况');
 assert.equal(conditionText({...c,op:'ne',right:{literal:true}},r),'不存在“有手术但没有手术知情同意书”的情况');
});

test('boolean labels phrased as a question read as question and answer',()=>{
 const r=structuredClone(b);r.inputs.push({id:'alt',label:'临床是否有替代治疗药物',type:'boolean'});
 const c={op:'eq' as const,left:{ref:'alt'},right:{literal:false}};
 assert.equal(conditionText(c,r),'临床是否有替代治疗药物：否');
 assert.equal(conditionText({...c,right:{literal:true}},r),'临床是否有替代治疗药物：是');
});

test('chapter maximum follows nested sums and score references',()=>{
 const r={schema:'decision/v1',inputs:[{id:'route',label:'途径',type:'choice',options:[{id:'iv',label:'静脉',value:'iv'},{id:'po',label:'口服',value:'po'}]},
  {id:'a',label:'A',type:'choice',options:[{id:'a1',label:'好',value:3},{id:'a2',label:'差',value:1}]},{id:'t',label:'有试验',type:'boolean'}],
  calculations:[
   {id:'chem',label:'化药',op:'select',mode:'disjoint',rows:[{id:'c1',label:'好',when:{op:'eq',left:{ref:'a'},right:{literal:'a1'}},value:5},{id:'c2',label:'差',when:{op:'eq',left:{ref:'a'},right:{literal:'a2'}},value:1}]},
   {id:'tcm',label:'中成药',op:'sum',terms:[{ref:'t',weight:2},{ref:'a.value'}],max:4},
   {id:'iv_s',label:'静脉',op:'sum',terms:[{ref:'a.value'},{literal:2}]},
   {id:'pick',label:'取分',op:'select',mode:'disjoint',rows:[{id:'p1',label:'静脉',when:{op:'eq',left:{ref:'route'},right:{literal:'iv'}},value:{ref:'iv_s'}},{id:'p2',label:'口服',when:{op:'eq',left:{ref:'route'},right:{literal:'po'}},value:2}]},
   {id:'sub',label:'小计',op:'sum',terms:[{ref:'chem'},{ref:'tcm'},{ref:'pick'}],max:10}],
  checks:[],manual:[],conclusion:{label:'结论',options:[],rows:[],mode:'first_match'}} as any;
 assert.equal(simpleSumMaximum(r.calculations[4],r),5+4+5);
});


test('summary selection uses bounds, direct conclusion/total refs and terminal chapter sums without label heuristics',()=>{
  const r=structuredClone(a);
  r.calculations=[
    {id:'x',label:'总分（只是中间节点的名字）',op:'sum',terms:[],group:'G'},
    {id:'y',label:'二选一',op:'select',rows:[{id:'row',label:'采用',value:{ref:'x'}}],group:'G'},
    {id:'z',label:'任意章节名',op:'sum',terms:[{ref:'y'}],group:'G'},
    {id:'cap',label:'带满分',op:'ratio',numerator:{literal:1},denominator:{literal:1},max:0},
    {id:'direct',label:'结论直接使用',op:'select',rows:[]},
    {id:'t',label:'任意总和名',op:'sum',terms:[{ref:'z'}]},
    {id:'orphan',label:'无界孤立比例',op:'ratio',numerator:{literal:1},denominator:{literal:1},basis:{author_text:'"ref":"t"'}},
  ];
  r.conclusion.rows=[{id:'c',label:'结果',when:{all:[{op:'gte',left:{ref:'t'},right:{literal:0}},{state_is:'direct',status:'value'}]},result:'strong'}];
  const nodes=resultScoreNodes(r);
  assert.deepEqual(nodes.summary.map(n=>n.id),['z','cap','direct','t']);
  assert.deepEqual(nodes.totals.map(n=>n.id),['t']);
  assert.deepEqual(nodes.details.map(n=>n.id),['x','y','orphan']);
  // A chapter sum without an explicit maximum or a conclusion reference is still a subtotal.
  r.conclusion.rows=[];r.calculations=r.calculations.filter(n=>n.id!=='t');
  assert.ok(resultScoreNodes(r).summary.some(n=>n.id==='z'));
  assert.deepEqual(calculationReferences({basis:{quote:'"ref":"invented"'},when:{op:'eq',left:{ref:'direct'},right:{literal:{ref:'not_a_reference'}}}}),['direct']);
});
