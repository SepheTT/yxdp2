import assert from 'node:assert/strict';
import {test,afterEach} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {AuthoringFormDraft,DecisionRules,DecisionExamples as Comparison,TrialRun,SavedVersionPreviewDetail} from '@/lib/api';
import type {DecisionResult} from '@/components/decision-rules/types';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
dom.window.HTMLElement.prototype.scrollIntoView=()=>undefined;
globalThis.fetch=async()=>{throw Error('No real network');};
const api=require('@/lib/api');let calls:{name:string;args:any[]}[]=[],fail=false,trialData:any=null,rows:Comparison;
const record=(name:string,args:any[])=>calls.push({name,args});
const fake={...api,
  getSavedVersionPreview:async()=>detail(), listAuthoringExamples:async()=>({examples:[]}), saveTrialRounds:async(...args:any[])=>({assist:{trial_rounds:args[1]}}),
  reviewDecisionTrial:async(...args:any[])=>{record('review',args);if(fail)throw new api.ApiRequestError(409,'changed');return {assist:{trial_rounds:[]}};},
  saveDecisionExample:async(...args:any[])=>{record('save',args);return {};},
  recomputeDecisionExamples:async(...args:any[])=>{record('recompute',args);return structuredClone(rows);},
  archiveAuthoringExample:async(...args:any[])=>{record('archive',args);rows.examples=rows.examples.filter(e=>e.example_id!==args[1]);return {example_id:args[1],archived:true};},
  acceptDecisionExample:async(...args:any[])=>{record('accept',args);if(fail)throw new api.ApiRequestError(409,'changed');rows.examples=rows.examples.map(e=>e.example_id===args[1]?{...e,comparison:{...e.comparison,changed:false}}:e);return {};},
  getDecisionTrialData:async(...args:any[])=>{record('data',args);return {revision:3,trial:trialData};},
  calculateDecisionRules:async(...args:any[])=>{record('calculate',args);return {conclusion:{label:'甲级'},scores:[],explanation:'按已核对数据'};},
};
const ap=require.resolve('@/lib/api');require.cache[ap]={id:ap,filename:ap,loaded:true,exports:fake} as any;
const {render,screen,fireEvent,cleanup,waitFor,within,act}=require('@testing-library/react');
const {TrialRounds}=require('./TrialRounds');const {DecisionTrialReview}=require('./DecisionTrialReview');const {DecisionExamples}=require('./DecisionExamples');const {DecisionCalculator,DecisionRules:RulesView}=require('./DecisionRules');
function rules():DecisionRules {return {schema_version:'decision/v1',title:'病历评分',inputs:[{id:'admission',label:'入院时间',meaning:'入院记录上的入院时间',type:'datetime',instruction:'查找入院时间',precision:'minute'},{id:'first',label:'首次病程记录完成',type:'datetime',instruction:'查找完成时间',precision:'minute'},{id:'alternative',label:'有替代药',type:'boolean',instruction:'查找替代药'}],
  calculations:[{id:'elapsed',label:'首次病程耗时',op:'elapsed',from:{ref:'admission'},to:{ref:'first'},unit:'hours'},{id:'score',label:'暂得分',op:'sum',init:100,terms:[],unit:'分'}],checks:[{id:'late',label:'首次病程记录超时',when:{op:'gt',left:{ref:'elapsed'},right:{literal:8}}}],manual:[],
  conclusion:{label:'等级',mode:'disjoint',unmatched:'manual',options:[{id:'a',label:'甲级'},{id:'b',label:'乙级'}],rows:[{id:'grade',label:'评分等级',result:'a',when:{op:'gte',left:{ref:'score'},right:{literal:90}}}]}};}
function decision():DecisionResult{return {schema_version:'decision_result/v1',rules:rules(),completed:true,conclusion:{id:'manual',label:'待人工判断',reasons:['查房时间有两处记录不一致，可能影响等级']},confirmed_summary:{confirmed_deductions:16,provisional_score:84,label:'暂得分',message:'另有 1 项尚未核清，可能影响等级，暂不能评定。'},calculations:{score:84,elapsed:12},checks:{late:{hit:true,hit_count:1,unknown_count:0}},trace:[{step:'elapsed',id:'elapsed',operands:['2026-10-03T14:20','2026-10-04T02:20'],result:12}],source_catalog:{doc:[{document_name:'病程记录',page_no:1,excerpt:'首次病程记录原文'}]},accepted_facts:{admission:{status:'value',value:'2026-10-03T14:20',sources:[{source_ref:'doc'}]},first:{status:'value',value:'2026-10-04T02:20',sources:[{source_ref:'doc'}]}}};}
const run:TrialRun={run_id:'run',label:'住院号5512',input:{},verdict:null};
function detail():SavedVersionPreviewDetail{return {run_id:'run',skill_id:'s',skill_version_id:'v',run_purpose:'studio_eval',status:'success',runtime_mode:'deep_agent',output_object:{decision:decision()} as any,artifacts:[],warnings:[]};}
function view(){return render(<DecisionTrialReview formDraftId="d" revision={3} versionId="version-1" run={run} detail={detail()} disabled={false} onAssist={(v:any)=>record('assist',[v])} onGoRule={(id:string)=>record('go',[id])} onExampleSaved={()=>record('saved',[])}/>);}
function examples(){const item=(id:string,comparison:any)=>({example_id:id,skill_id:'s',label:`材料${id}`,input:{input_text:`input: ${id}`},trial_input:{inputs:{input:id},input_files:[]},expected:{conclusion:'甲级',note:''},source_run_id:`run-${id}`,created_at:'',comparison});return {revision:3,version_id:'version-1',rules_hash:'a'.repeat(64),examples:[
  item('changed',{status:'recomputed',changed:true,conclusion_changed:true,previous_conclusion:'甲级',previous_calculations:{score:94},rule_id:'score',reason:'修改了扣分标准。',result:{conclusion:{id:'b',label:'乙级'},calculations:{score:84}}}),
  item('score',{status:'recomputed',changed:true,conclusion_changed:false,previous_conclusion:'甲级',previous_calculations:{score:94},rule_id:'score',reason:'每处扣分增加。',result:{conclusion:{id:'a',label:'甲级'},calculations:{score:92}}}),
  item('same',{status:'recomputed',changed:false}),item('needs',{status:'needs_trial',message:'时间起点含义有变化，需要重新试跑'})]};}
function exampleView(){return render(<DecisionExamples formDraftId="d" revision={3} versionId="version-1" rules={rules()} rulesHash={'a'.repeat(64)} refresh={0} disabled={false} onGoRule={(id:string)=>record('go',[id])} onRerun={async(r:TrialRun[])=>record('rerun',[r])}/>);}
afterEach(()=>{cleanup();calls=[];fail=false;trialData=null;});
test('rule trial uses the host manual conclusion, confirmed deductions, concrete time meanings and only two item actions',()=>{
  view();assert.ok(screen.getByRole('heading',{name:'待人工判断'}));assert.match(screen.getByLabelText('本次评价结论').textContent,/已确认扣分 16 分，暂得 84 分.*可能影响等级/);
  const check=screen.getByRole('heading',{name:'首次病程记录超时 · 已确认 1 次'}).closest('article');assert.deepEqual(within(check).getAllByRole('button').map((b:HTMLElement)=>b.textContent),['查看原文','有问题']);
  const time=screen.getByLabelText('首次病程耗时');assert.match(time.textContent,/入院时间.*2026-10-03.*首次病程记录完成.*2026-10-04.*相隔：12 小时.*不超过 8 小时/);
  fireEvent.click(within(check).getByRole('button',{name:'查看原文'}));assert.ok(screen.getAllByText(/病程记录/).length);
  assert.equal(screen.queryByRole('button',{name:'对'}),null);
});
test('source, missed and other feedback record the choice without calling a model or navigating',async()=>{
  for(const label of ['原文取错了','漏了内容','其他']){
    const rendered=view();const check=screen.getByRole('heading',{name:'首次病程记录超时 · 已确认 1 次'}).closest('article');fireEvent.click(within(check).getByRole('button',{name:'有问题'}));const dialog=screen.getByRole('dialog',{name:'这一项哪里不对？'});
    assert.equal(within(dialog).getAllByRole('radio').some((e:HTMLInputElement)=>e.checked),false);
    fireEvent.click(within(dialog).getByLabelText(label));fireEvent.click(within(dialog).getByRole('button',{name:'提交'}));await screen.findByText('已记入本次试跑反馈');
    assert.equal(calls.at(-2)?.name,'review');assert.equal(calls.filter(c=>c.name==='go').length,0);rendered.unmount();
  }
  assert.deepEqual(calls.filter(c=>c.name==='review').map(c=>c.args[2].kind),['source','missed','other']);
});
test('standard feedback persists first, then opens the corresponding rule; CAS failure preserves the explanation',async()=>{
  view();const check=screen.getByRole('heading',{name:'首次病程记录超时 · 已确认 1 次'}).closest('article');fireEvent.click(within(check).getByRole('button',{name:'有问题'}));fireEvent.click(screen.getByLabelText('判断标准不对'));fireEvent.change(screen.getByLabelText('正确的应该是（可选）'),{target:{value:'按入院后8小时'}});
  fail=true;fireEvent.click(screen.getByRole('button',{name:'提交'}));await screen.findByRole('alert');assert.equal(calls.some(c=>c.name==='go'),false);assert.equal(screen.getByLabelText('正确的应该是（可选）').value,'按入院后8小时');
  fail=false;fireEvent.click(screen.getByRole('button',{name:'提交'}));await waitFor(()=>assert.equal(calls.find(c=>c.name==='go')?.args[0],'late'));
  const request=calls.find(c=>c.name==='review')!.args[2];assert.equal(request.expected_revision,3);assert.equal(request.version_id,'version-1');assert.equal(request.kind,'standard');assert.equal(request.rule_id,'late');
});
test('standard feedback on the overall conclusion persists first, then opens the conclusion rule',async()=>{
  view();const conclusion=screen.getByText('综合结论的判断依据尚未核清').closest('li');fireEvent.click(within(conclusion).getByRole('button',{name:'有问题'}));
  fireEvent.click(screen.getByLabelText('判断标准不对'));fireEvent.click(screen.getByRole('button',{name:'提交'}));await waitFor(()=>assert.equal(calls.find(c=>c.name==='go')?.args[0],'conclusion'));
  assert.equal(calls.find(c=>c.name==='review')!.args[2].rule_id,'conclusion');assert.deepEqual(calls.map(c=>c.name),['review','assist','go']);
});
test('save example offers author conclusion and optional key score; completion is a separate write',async()=>{
  view();fireEvent.click(screen.getByRole('button',{name:'保存为对照例子'}));assert.equal(screen.getByLabelText('你认定的结论').value,'待人工判断');
  fireEvent.change(screen.getByLabelText('你认定的结论'),{target:{value:'乙级'}});fireEvent.change(screen.getByLabelText('暂得分的认定分数'),{target:{value:'76'}});
  fireEvent.click(screen.getByRole('button',{name:'保存对照例子'}));await screen.findByText('已保存为对照例子');assert.equal(calls.find(c=>c.name==='save')!.args[2].calculations.score,76);assert.equal(calls.some(c=>c.name==='review'),false);
  fireEvent.click(screen.getByRole('button',{name:'核对完成'}));await screen.findByText('本次实际材料试跑已核对完成');assert.equal(calls.find(c=>c.name==='review')!.args[2].action,'complete');
});
test('examples automatically compare with changes and score-only changes visible, unchanged folded and changed inputs rerunnable',async()=>{
  rows=examples();exampleView();await screen.findByText('材料changed · 结果变了');assert.ok(screen.getByText('材料score · 等级没变，分数变了'));
  assert.match(screen.getByLabelText('对照例子').textContent,/重新计算了 3 个对照例子.*没有重新读材料/);
  const fold=screen.getByText('结果没变 1 个').closest('details');assert.equal(fold.open,false);
  fireEvent.click(screen.getAllByRole('button',{name:'规则改错了，回去修改'})[0]);assert.equal(calls.find(c=>c.name==='go')!.args[0],'score');
  fireEvent.click(screen.getByRole('button',{name:'重新试跑这 1 份'}));await waitFor(()=>assert.equal(calls.find(c=>c.name==='rerun')!.args[0][0].label,'材料needs'));
  await waitFor(()=>assert.equal(screen.getAllByRole('button',{name:'确认改用这个结果'})[0].disabled,false));fireEvent.click(screen.getAllByRole('button',{name:'确认改用这个结果'})[0]);await waitFor(()=>assert.equal(!!screen.queryByText('材料changed · 结果变了'),false));
  assert.equal(calls.find(c=>c.name==='accept')!.args[2].expected_rules_hash,'a'.repeat(64));
});
test('an example that can no longer be rerun can be dropped and stops blocking',async()=>{
  rows=examples();exampleView();await screen.findByText('材料needs');
  fireEvent.click(within(screen.getByText('材料needs').closest('p')).getByRole('button',{name:'不要了'}));
  await waitFor(()=>assert.equal(!!screen.queryByText('材料needs'),false));
  assert.deepEqual(calls.find(c=>c.name==='archive')!.args,['d','needs']);assert.equal(!!screen.queryByRole('button',{name:/重新试跑/}),false);
});
test('acceptance conflict leaves the changed example for review',async()=>{
  rows=examples();fail=true;exampleView();await screen.findByText('材料changed · 结果变了');fireEvent.click(screen.getAllByRole('button',{name:'确认改用这个结果'})[0]);await screen.findByRole('alert');assert.ok(screen.getByText('材料changed · 结果变了'));
});
function draft():AuthoringFormDraft{return {form_draft_id:'d',revision:3,state:'editing',schema_version:'authoring_form_v1',created_at:'',updated_at:'',decision_hash:'a'.repeat(64),generation:{apply_result:{version_id:'version-1'}} as any,form:{name:'病历质控',purpose:'',input:'',checks:'',steps:'',output:'',basis:'',notes:'',assets:[],basis_file_ids:[],decision:rules(),questions:[]},decision_validation:{valid:true,errors:[],hints:[]}};}
test('calculator hides prior-material action without a trial; otherwise fills accepted states and values',async()=>{
  let rendered=render(<DecisionCalculator rules={rules()} draft={draft()} disabled={false}/>);fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));await waitFor(()=>assert.equal(calls.filter(c=>c.name==='data').length,1));assert.equal(screen.queryByRole('button',{name:/使用上次试跑/}),null);rendered.unmount();
  trialData={label:'5512',facts:{admission:{status:'conflict'},first:{status:'value',value:'2026-10-04T02:20'},alternative:{status:'value',value:false}}};
  render(<DecisionCalculator rules={rules()} draft={draft()} disabled={false}/>);fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));fireEvent.click(await screen.findByRole('button',{name:'使用上次试跑的数据（5512）'}));
  assert.equal(screen.getByLabelText('入院时间的资料状态').value,'conflict');assert.equal(screen.getByLabelText('首次病程记录完成',{selector:'input'}).value,'2026-10-04T02:20');assert.match(screen.getByText(/当前使用上次试跑/).textContent,/没有重新读材料/);
  fireEvent.click(screen.getByRole('button',{name:'试算'}));await screen.findByText('试算结果 · 甲级');assert.deepEqual(calls.find(c=>c.name==='calculate')!.args[3],trialData.facts);
});
test('calculator has raw text inputs, blank means missing, costs fold and prior text refreshes exactly',async()=>{
  const r=rules();r.inputs.push({id:'indication',label:'主要适应证',instruction:'填写本次明确适应证',type:'text',source:'user_field',max_length:500},
    {id:'amount',label:'比较金额',instruction:'同周期费用',type:'number',source:'user_field',ui_section:'costs'});
  const d=draft();if('decision' in d.form)d.form.decision=r;
  const text='  原发性高胆固醇血症（高危）  ';
  trialData={label:'文字快照',facts:{indication:{status:'value',value:text,sources:[]},alternative:{status:'value',value:false},amount:{status:'value',value:0}}};
  render(<DecisionCalculator rules={r} draft={d} disabled={false}/>);
  fireEvent.click(screen.getByText('用几个数看看怎么算（可选）'));
  const input=screen.getByLabelText('主要适应证') as HTMLInputElement;
  assert.equal(input.type,'text');assert.equal(input.maxLength,500);assert.equal(input.value,'');
  assert.equal(screen.getByText('费用比较（可选）').closest('details').open,false);
  assert.ok(screen.getByText('不填费用可先查看其他章节，暂不形成完整总分。'));
  fireEvent.click(await screen.findByRole('button',{name:'使用上次试跑的数据（文字快照）'}));
  assert.equal(input.value,text);assert.equal(screen.getByRole('combobox',{name:'有替代药'}).value,'false');
  assert.equal(screen.getByLabelText('比较金额',{selector:'input'}).value,'0');
  fireEvent.click(screen.getByRole('button',{name:'试算'}));await waitFor(()=>assert.equal(calls.filter(c=>c.name==='calculate').length,1));
  assert.equal(calls.find(c=>c.name==='calculate')!.args[3].indication.value,text);
  fireEvent.change(input,{target:{value:'   '}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await waitFor(()=>assert.equal(calls.filter(c=>c.name==='calculate').length,2));
  assert.equal(calls.filter(c=>c.name==='calculate')[1].args[3].indication.status,'incomplete');
  fireEvent.change(input,{target:{value:text}});fireEvent.click(screen.getByRole('button',{name:'试算'}));
  await waitFor(()=>assert.equal(calls.filter(c=>c.name==='calculate').length,3));
  assert.deepEqual(calls.filter(c=>c.name==='calculate')[2].args[3].indication,{status:'value',value:text,sources:[]});
});
test('returning from problem feedback opens and locates the corresponding rule card',async()=>{
  render(<RulesView draft={draft()} disabled={false} dirty={false} shapeConfirmed={true} focusRule={{id:'late',seq:1}} onSaved={async()=>{}} onNext={()=>{}}/>);
  assert.ok(screen.getByLabelText('首次病程记录超时的条件'));assert.ok(document.getElementById('decision-late'));assert.ok(screen.getByRole('button',{name:'保存修改'}));await act(async()=>{});
});

test('the existing fourth step selects item review and deterministic examples for rule skills only',async()=>{
  rows=examples();const assist={trial_rounds:[{version_id:'version-1',runs:[run]}]};
  const props={formDraftId:'d',versionId:'version-1',skillId:'s',shape:null,assist,stale:false,disabled:false,onAssist:()=>{},onApplyEdit:()=>false,onRegenerate:async()=>null,onGoReview:()=>{},onGoShape:()=>{},onOpenPicker:()=>{},register:()=>{}};
  const first=render(<TrialRounds {...props} decision={rules()} revision={3} rulesHash={'a'.repeat(64)} onGoRule={()=>{}}/>);
  await screen.findByRole('button',{name:'核对完成'});assert.equal(screen.queryByRole('button',{name:'对'}),null);assert.equal(screen.getAllByLabelText('对照例子').length,1);first.unmount();
  render(<TrialRounds {...props}/>);await screen.findByRole('button',{name:'对'});assert.equal(screen.queryByRole('button',{name:'核对完成'}),null);assert.ok(screen.getByRole('button',{name:'不对'}));
});
