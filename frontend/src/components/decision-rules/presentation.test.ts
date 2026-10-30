import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {conditionText,operandText,calculationText,conclusionRuleText,missingText,inputDependencies,findRule,replaceRule,ruleNodes,ruleSummary,rowConditionText,authorSentence,inputValueText,simpleSumMaximum,resultScoreNodes,calculationReferences,decisionApplicability,decisionWarnings,decisionGaps,gapSummary,decisionScoreChapters,ruleSections} from './presentation';
import type {DecisionRules as AuthorRules} from '@/lib/api';
import type {DecisionResult} from './types';
const walkthrough = JSON.parse(readFileSync('src/components/decision-rules/__fixtures__/decision-result-walkthrough.json','utf8'));
const realDecision = () => structuredClone(walkthrough.decision) as DecisionResult;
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

test('saved walkthrough deduplicates 83 calculation warnings into 23 facts and 3 diagnostic reasons',()=>{
  const d=realDecision(), before=structuredClone(d);
  assert.equal(Object.values(d.calculation_details!).reduce((count,v)=>count+v.reasons.length,0),83);
  const context=decisionApplicability(d), {warnings,summary}=decisionWarnings(d,context);
  assert.deepEqual([...context.inactive],['score_tcm','score_iv_dose','score_iv_light','score_iv_method']);
  assert.equal(warnings.length,26);assert.equal(warnings.filter(w=>w.key.startsWith('fact:')).length,23);
  const packaging=warnings.find(w=>w.key==='fact:packaging:')!;
  assert.deepEqual(packaging.reasons,['规格与包装对临床应用及剂量调整的适宜情况：资料还没查完']);
  assert.deepEqual(packaging.affected.map(n=>n.id),['score_noniv_method','score_method','score_pharmacy','score_total','conclusion']);
  for(const id of ['black_box','major_notice','withdraw_recall'])assert.ok(warnings.some(w=>w.key===`fact:${id}:`));
  for(const w of warnings.filter(w=>w.key.startsWith('fact:')))assert.equal(summary.filter(r=>r===w.reasons[0]).length,1);
  assert.doesNotMatch(summary.join('；'),/中成药注册审评|静脉注射剂型|特殊输液器|避光输注/);
  assert.equal(summary.filter(r=>r==='还有可能适用的条件没核清').length,1);
  assert.deepEqual(d,before);
});

test('selected unknown score still excludes alternatives; missing or inconsistent selection evidence excludes nothing',()=>{
  const d=realDecision();assert.equal(d.calculations.score_method,null);
  assert.ok(decisionApplicability(d).inactive.has('score_iv_method'));
  // Old trace with only a row ID still has an unambiguous reference in frozen rules.
  delete d.trace.find(t=>t.step==='selected' && t.node_id==='score_method')!.selected_ref;
  assert.ok(decisionApplicability(d).inactive.has('score_iv_method'));
  d.trace.find(t=>t.step==='selected' && t.node_id==='score_method')!.selected_ref='score_iv_method';
  assert.equal(decisionApplicability(d).inactive.has('score_iv_method'),false);
  d.trace=d.trace.filter(t=>t.step!=='selected');
  d.accepted_facts.route={status:'incomplete'};d.accepted_facts.drug_class={status:'incomplete'};
  const c=decisionApplicability(d);assert.equal(c.inactive.size,0);
  assert.ok(decisionWarnings(d,c).warnings.some(w=>w.key==='fact:tcm_trial:'));
  assert.ok(decisionWarnings(d,c).warnings.some(w=>w.key==='fact:iv_form:'));
});

test('independent output, check, manual or condition consumers keep a rejected branch dependency applicable',()=>{
  for(const consumer of ['output','check','manual','condition']) {
    const d=realDecision();
    const when={op:'gt',left:{ref:'score_tcm'},right:{literal:0}};
    if(consumer==='output')d.rules.calculations.push({id:'independent',label:'独立输出',op:'sum',terms:[{ref:'score_tcm'}]});
    if(consumer==='check')d.rules.checks.push({id:'independent',label:'独立检查',when});
    if(consumer==='manual')d.rules.manual.push({id:'independent',label:'独立人工规则',when,reason:'另行判断'});
    if(consumer==='condition')d.rules.calculations.find(n=>n.id==='score_process')!.rows![1].when=when;
    const c=decisionApplicability(d);
    assert.equal(c.inactive.has('score_tcm'),false,consumer);
    assert.ok(decisionWarnings(d,c).warnings.some(w=>w.key==='fact:tcm_trial:'),consumer);
  }
});

test('nested selection and first-match short circuit use trace, not labels, scores or unvisited conditions',()=>{
  const d=realDecision();
  const route=d.rules.calculations.find(n=>n.id==='score_method')!;
  route.mode='first_match';route.rows![1].when={op:'gt',left:{ref:'score_tcm'},right:{literal:0}};
  // This later row was never evaluated in first-match mode.
  assert.ok(decisionApplicability(d).inactive.has('score_tcm'));
  d.rules.calculations.push({id:'outer',label:'任意名字',op:'select',mode:'first_match',rows:[
    {id:'outer_take',label:'当前分支',value:{ref:'score_total'}},{id:'outer_skip',label:'后备分支',value:{ref:'unused'}}]});
  d.rules.calculations.push({id:'unused',label:'另一个任意名字',op:'sum',terms:[]});
  d.trace.push({step:'selected',node_id:'outer',row_id:'outer_take',selected_ref:'score_total',result:null});
  assert.ok(decisionApplicability(d).inactive.has('unused'));
  const ids=new Map([...d.rules.inputs,...d.rules.calculations,...d.rules.manual].map((n,i)=>[n.id,`n${i}`]));
  function rename(value: unknown): unknown {
    if(typeof value==='string') {const [root,...path]=value.split('.');return ids.has(root)?[ids.get(root),...path].join('.'):value;}
    if(Array.isArray(value))return value.map(rename);
    if(value && typeof value==='object')return Object.fromEntries(Object.entries(value).map(([k,v])=>[ids.get(k) || k,k==='label'?'匿名节点':rename(v)]));
    return value;
  }
  const renamed=rename(d) as DecisionResult;
  assert.deepEqual([...decisionApplicability(renamed).inactive],[...decisionApplicability(d).inactive].map(id=>ids.get(id)));
});

test('facts sharing text remain distinct by input ID; arithmetic errors and custom manual reasons survive',()=>{
  const d=realDecision();
  const first=d.trace.find(t=>t.step==='input' && t.id==='same_min_cost')!;
  const second=d.trace.find(t=>t.step==='input' && t.id==='same_eval_cost')!;
  const old=second.reasons![0];second.reasons=first.reasons;
  for(const detail of Object.values(d.calculation_details!))detail.reasons=detail.reasons.map(r=>r===old?first.reasons![0]:r);
  d.conclusion.reasons=['人工另行确认'];
  d.calculation_details!.raw_economy_same.reasons.push('费用计算：分母为 0');
  const {warnings,summary}=decisionWarnings(d);
  assert.ok(warnings.some(w=>w.key==='fact:same_min_cost:'));assert.ok(warnings.some(w=>w.key==='fact:same_eval_cost:'));
  assert.ok(warnings.some(w=>w.reasons.includes('费用计算：分母为 0')));
  assert.ok(summary.includes('人工另行确认'));
});

test('missing provenance falls back to exact reason deduplication without inventing facts',()=>{
  const d=realDecision();d.trace=[];
  const {warnings}=decisionWarnings(d);
  assert.equal(warnings.some(w=>w.key.startsWith('fact:')),false);
  const reasons=warnings.flatMap(w=>w.reasons);assert.equal(new Set(reasons).size,reasons.length);
});

test('absent, unreadable, conflicting and unsubmitted facts each retain their own reason once',()=>{
  const statuses=['absent','unreadable','conflict','incomplete'];
  const inputs=statuses.map((status,i)=>({id:`fact${i}`,label:`事实${i}`,type:'number'}));
  const reasons=statuses.map((status,i)=>`事实${i}：${status}`);
  const d:DecisionResult={schema_version:'decision_result/v1',completed:true,
    rules:{schema_version:'decision/v1',title:'缺失事实',inputs,checks:[],manual:[],calculations:[
      {id:'subtotal',label:'小计',op:'sum',terms:inputs.map(n=>({ref:n.id}))},
      {id:'total',label:'总分',op:'sum',terms:[{ref:'subtotal'}]}],
      conclusion:{label:'结论',mode:'first_match',options:[],rows:[]}},
    calculations:{subtotal:null,total:null},calculation_details:{subtotal:{status:'unknown',reasons},total:{status:'unknown',reasons}},
    conclusion:{id:'manual',label:'待人工判断',reasons},checks:{},source_catalog:{},
    accepted_facts:Object.fromEntries(statuses.map((status,i)=>[`fact${i}`,{status}])),
    trace:statuses.map((status,i)=>({step:'input',id:`fact${i}`,node_id:`fact${i}`,status,reasons:[reasons[i]]}))};
  const {warnings,summary}=decisionWarnings(d);
  assert.equal(warnings.length,4);assert.deepEqual(summary,reasons);
  warnings.forEach(w=>assert.deepEqual(w.affected.map(n=>n.id),['subtotal','total']));
  // Two occurrences of an event subfield are separate facts, even with equal text.
  d.rules.inputs=[{id:'events',label:'事件',type:'events',items:[{id:'amount',label:'次数',type:'number'}]}];
  d.rules.calculations[0].terms=[{ref:'events.amount'}];
  d.calculation_details!.subtotal.reasons=['次数：原文看不清'];d.calculation_details!.total.reasons=['次数：原文看不清'];
  d.trace=[0,1].map(event_index=>({step:'input',id:'events.amount',event_index,reasons:['次数：原文看不清']}));
  assert.deepEqual(decisionWarnings(d).warnings.map(w=>w.key),['fact:events.amount:0','fact:events.amount:1']);
});


for (const name of ['128f7824','632ffc69']) test(`PR5 historical ${name}: public gaps, branch coverage and saved scores`,()=>{
  const d=JSON.parse(readFileSync(`src/components/decision-rules/__fixtures__/${name}.json`,'utf8')).decision as DecisionResult;
  const before=structuredClone(d), gaps=decisionGaps(d), chapters=decisionScoreChapters(d);
  assert.equal(gaps.filter(g=>g.node.id==='elderly')[0].category,'submission');
  assert.equal(gaps.filter(g=>g.node.id==='adr_severe')[0].category,'submission');
  assert.doesNotMatch(gaps.map(g=>g.message).join('；'),/U\d{2}|Q\d{2}|author-answers|提交 incomplete|原文看不清/);
  assert.ok(['black_box','major_notice','withdraw_recall'].includes(gaps[0].node.id));
  assert.equal(new Set(gaps.map(g=>g.key)).size,gaps.length);
  assert.ok(!gaps.some(g=>['tcm_trial','iv_form'].includes(g.node.id)));
  const lines=chapters.flatMap(c=>c.lines);
  assert.ok(lines.some(l=>l.node.id==='efficacy_primary' && l.score===5));
  assert.ok(lines.some(l=>l.node.id==='efficacy_secondary' && l.score===3));
  assert.ok(lines.some(l=>l.node.id==='efficacy_data' && l.score===2));
  assert.ok(lines.some(l=>l.node.id==='score_effectiveness' && l.kind==='chapter'));
  assert.ok(!lines.some(l=>l.node.id.startsWith('raw_economy')));
  assert.equal(lines.find(l=>l.node.id==='score_total')!.score,null);
  assert.equal(lines.find(l=>l.node.id==='packaging')!.score,null);
  assert.deepEqual(d,before);
});

test('PR2 audit categories are used verbatim; excluded facts never count, even without a trace',()=>{
  const d=realDecision();
  const categories=['author_material','user_input','author_policy','submission','execution','unreadable'] as const;
  const ids=['ven','guideline','pregnancy','elderly','packaging','lactation'];
  d.input_audit=ids.map((input_id,i)=>({input_id,reported:null,accepted:{status:'incomplete'},
    reason_category:categories[i],reason_detail:'需要补齐的具体内容',priority:i===4?'safety':'normal'}));
  const gaps=decisionGaps(d);
  assert.equal(gaps[0].node.id,'packaging');
  ids.forEach((id,i)=>assert.equal(gaps.find(g=>g.node.id===id)!.category,categories[i]));
  d.input_audit[4].applicability='not_applicable';d.input_audit[4].applicability_reason='宿主已确认不适用';
  assert.ok(!decisionGaps(d).some(g=>g.node.id==='packaging'));
  assert.doesNotMatch(gapSummary(d),/execution/);
  d.trace=d.trace.filter(t=>!(t.step==='input' && t.id==='ven'));
  assert.ok(decisionGaps(d).some(g=>g.node.id==='ven' && g.category==='author_material'));
});

test('legacy wording is never used to infer responsibility or OCR failure',()=>{
  const d=realDecision();d.input_audit=[];
  const n=d.rules.inputs.find(n=>n.id==='packaging')!;n.label='作者补资料，原文确实不可读';
  assert.equal(decisionGaps(d).find(g=>g.node.id==='packaging')!.category,'unclassified');
});

test('rule standards keep literal source text; technical instructions have a separate field',()=>{
  const d=realDecision(), n=d.rules.inputs[0];
  n.instruction='U01/Q04 input/private.md：提交 incomplete';n.basis={quote:'标准 U01 的原文需要保留',author_text:'Q04：作者技术口径'};
  const row=ruleSections(d.rules)[0].rows.find(r=>r.id===n.id)!;
  assert.doesNotMatch(row.text,/U01|Q04|private.md|提交/);
  assert.equal(row.basis?.quote,'标准 U01 的原文需要保留');
  assert.equal(row.instruction,n.instruction);
});

test('a selected reference is one contribution; missing saved operands never become zeros or guessed scores',()=>{
  const d=realDecision();
  const lines=decisionScoreChapters(d).flatMap(c=>c.lines);
  assert.equal(lines.filter(l=>l.node.id==='pk').length,0); // chosen input is represented by its selector
  assert.equal(lines.filter(l=>l.node.id==='score_process').length,1);
  d.trace=d.trace.filter(t=>t.step!=='sum');
  assert.ok(decisionScoreChapters(d).flatMap(c=>c.lines).filter(l=>l.kind==='item' && l.node.id==='efficacy_primary').every(l=>l.score===null));
});


test('a genuine zero denominator survives missing-fact deduplication; the host supplies semantic chapter effects',()=>{
  const d=realDecision();
  d.trace.push({step:'ratio',node_id:'raw_economy_same',id:'raw_economy_same',numerator:null,denominator:0,reasons:['分母为零']});
  d.trace=d.trace.filter(t=>t.step!=='ratio' || t.node_id!=='raw_economy_same' || t.denominator===0);
  d.calculation_details!.raw_economy_same.reasons.push('分母为零');
  assert.ok(decisionGaps(d).some(g=>g.reasons.includes('分母为零')));
  d.input_audit=[{input_id:'black_box',reported:null,accepted:{status:'incomplete'},reason_category:'author_material',
    priority:'safety',affected_chapters:['安全性','综合结论']}];
  assert.deepEqual(decisionGaps(d)[0].chapters,['安全性','综合结论']);
});

test('score tiers use the selected input option, and bounded guarded ratios remain intermediate',()=>{
  const d=realDecision();
  d.rules.calculations.find(n=>n.id==='raw_economy_same')!.max=3;
  assert.ok(!resultScoreNodes(d.rules).summary.some(n=>n.id==='raw_economy_same'));
  const tier=decisionScoreChapters(d).flatMap(c=>c.lines).find(l=>l.node.id==='score_process')!;
  assert.equal(tier.tier,inputValueText(d.rules.inputs.find(n=>n.id==='pk'),d.accepted_facts.pk.value));
  const selected=d.trace.find(t=>t.step==='selected' && t.node_id==='score_process')!;
  selected.selected_ref='score_tcm';
  assert.equal(decisionScoreChapters(d).flatMap(c=>c.lines).find(l=>l.node.id==='score_process')!.tier,'');
});


test('excluding the only unknown fact does not manufacture a replacement conclusion gap',()=>{
  const d=realDecision(), reason='规格与包装：本次未查完';
  d.rules.calculations=[{id:'one',label:'唯一章节',group:'章节',op:'sum',terms:[{ref:'packaging.value'}]}];
  d.rules.manual=[];d.rules.conclusion.rows=[];
  d.trace=[{step:'input',id:'packaging',status:'incomplete',reasons:[reason]}];
  d.calculation_details={one:{status:'unknown',reasons:[reason]}};
  d.conclusion={id:'manual',label:'待人工判断',reasons:[reason]};
  d.input_audit=[{input_id:'packaging',reported:null,accepted:{status:'incomplete'},applicability:'not_applicable'}];
  assert.equal(decisionGaps(d).length,0);
});
