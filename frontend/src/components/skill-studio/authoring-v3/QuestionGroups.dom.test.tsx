import assert from 'node:assert/strict';
import {test,afterEach} from 'node:test';
import React from 'react';
import {webcrypto} from 'node:crypto';
import {readFileSync} from 'node:fs';
import {gunzipSync} from 'node:zlib';
import {JSDOM} from 'jsdom';
import type {AuthoringFormDraft,QuestionGroup,QuestionnaireEdit} from '@/lib/api';

const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create',pretendToBeVisual:true});
for(const key of ['self','window','document','navigator','HTMLElement','HTMLInputElement','HTMLSelectElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent','localStorage'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
Object.defineProperty(globalThis,'crypto',{value:webcrypto,configurable:true});
dom.window.HTMLElement.prototype.scrollIntoView=()=>{};
globalThis.fetch=async()=>{throw new Error('Unexpected model or network call');};
const api=require('@/lib/api') as typeof import('@/lib/api');
function mock(path:string,exports:any){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any;}
mock('@/lib/api',{...api,getLibraryParsedContent:async()=>({source_kind:'generic_kb',source_document_id:'doc',document_id:'doc',parse_run_id:null,document_ir_hash:null,state:'ready',
  items:[{id:'clause',kind:'text',text:'合成实际原文条款。',page_no:1}],next_cursor:null,total:1,capabilities:{},limitations:[]})});
mock('@/components/layout/header',{Header:()=> <header>隔离测试页头</header>});
mock('@/components/layout/main',{Main:({children}:any)=><main>{children}</main>});
const {render,screen,within,cleanup,fireEvent}=require('@testing-library/react') as typeof import('@testing-library/react');
const {QuestionChecklist,QuestionRegistration}=require('./QuestionChecklist') as typeof import('./QuestionChecklist');
const {QuestionCoverageTable}=require('./QuestionCoverageTable') as typeof import('./QuestionCoverageTable');
const {QuestionSource}=require('./QuestionSource') as typeof import('./QuestionSource');
const {blankAnswer}=require('./questionnaire-model') as typeof import('./questionnaire-model');
const {QuestionnaireWorkspace}=require('./QuestionnaireWorkspace') as typeof import('./QuestionnaireWorkspace');
const fixtures:Record<string,AuthoringFormDraft>=JSON.parse(gunzipSync(readFileSync('../tasks/b1-authoring/burden-ui-fixtures.json.gz')).toString());
const clone=<T,>(value:T):T=>JSON.parse(JSON.stringify(value));
let calls:{kind:string;value:any}[]=[];
const noop=()=>{};
async function settle(){await React.act(async()=>{await new Promise(resolve=>setImmediate(resolve));});}
async function click(name:string|RegExp){fireEvent.click(screen.getByRole('button',{name}));await settle();}
async function openGroup(title='没有记载／未读完／看不清') {
  fireEvent.click(screen.getByText('字段与情形缺口',{selector:'summary'}));await settle();
  await click(new RegExp('^'+title+' ·'));
}
function props(draft:AuthoringFormDraft){return {draft,names:{},busy:false,onShape:noop,onDirty:noop,registerSave:noop,actions:{
  editQuestions:async(value:QuestionnaireEdit[])=>{calls.push({kind:'edit',value});return clone(draft);},
  confirmQuestion:async(value:any)=>{calls.push({kind:'single',value});return clone(draft);},
  confirmQuestionGroup:async(value:QuestionGroup)=>{calls.push({kind:'group',value});return clone(draft);}}};}
afterEach(()=>{cleanup();calls=[];Object.defineProperty(globalThis,'crypto',{value:webcrypto,configurable:true});});

test('light output details can be adopted separately from the optional presentation',async()=>{
  const draft=clone(fixtures.ppi_output_ready);draft.questionnaire!.authoring_profile='b1_light/v1';
  render(<QuestionChecklist {...props(draft)} output/>);
  await click('展开本表完整回读与采用名单');
  assert.ok(screen.getByText('本表补充与结果样式分别采用，不增加主要要求的确认数。'));
  await click(/我确认本表所列回答/);
  assert.equal(calls.filter(c=>c.kind==='group').length,1);
  assert.equal(calls.find(c=>c.kind==='group')!.value.group_id,'G8.shape');
});

test('T01 T10: 696 leaves remain, primary navigation has themes, final action needs the rendered complete seven-row list',async()=>{
  const draft=clone(fixtures.ppi_staged);render(<QuestionChecklist {...props(draft)}/>);await openGroup();
  assert.match(screen.getByRole('status').textContent||'',/覆盖项有效 0\/696/);
  assert.equal(screen.queryByRole('button',{name:/我确认本表/}),null);
  await click('展开本表完整回读与采用名单');
  const preview=screen.getByLabelText('本表确认预览');
  const table=within(preview).getByRole('table',{name:'本表完整采用及例外名单'});
  assert.equal(within(table).getAllByRole('row').length,8);
  for(const label of ['合成数量字段','合成速率字段','合成开立时间','合成实际执行时间','合成有效区间'])assert.ok(within(table).getAllByText(new RegExp(label)).length);
  const confirm=within(preview).getByRole('button',{name:/我确认本表.*采用 126 项/});
  assert.equal((confirm as HTMLButtonElement).disabled,false);
  fireEvent.click(confirm);await settle();
  assert.equal(calls.length,1);assert.equal(calls[0].kind,'group');assert.equal(calls[0].value.family_id,'G6.availability');
  assert.equal(calls[0].value.members.length,126);
});

test('T03 T11 T14: range filtering creates an explicit subset and keeps other problem columns separate',async()=>{
  render(<QuestionChecklist {...props(clone(fixtures.ppi_staged))}/>);await openGroup();
  const row=screen.getByRole('textbox',{name:'回答 1 原话'}).closest('tr')!;
  const quantity=fixtures.ppi_staged.registered_items!.find(i=>i.label==='合成数量字段')!;
  const select=within(row).getByRole('listbox',{name:/只列出含以下任一登记项/}) as HTMLSelectElement;
  for(const option of select.options)option.selected=option.value===quantity.id;
  fireEvent.change(select);await settle();
  fireEvent.click(within(row).getByRole('button',{name:/将本回答用于上列当前范围（2 项/}));await settle();
  assert.equal(screen.queryByRole('button',{name:/我确认本表/}),null);
  await click('保存本表候选，生成完整回读');
  const edit=calls.find(c=>c.kind==='edit')!.value[0] as QuestionnaireEdit;
  assert.equal(edit.action,'save_group');assert.equal(edit.group!.members.length,86);
  const missing=edit.decisions!.find(d=>d.template_id==='G6.missing')!;
  assert.equal(edit.group!.members.filter(m=>m.decision_id===missing.decision_id).length,2);
  assert.equal(calls.filter(c=>c.kind==='group').length,0);
});

test('T05 T06: pending independent exception is kept outside bulk adoption and never falls back to the shared answer',async()=>{
  const draft=clone(fixtures.ppi_exception);render(<QuestionChecklist {...props(draft)}/>);await openGroup();
  const pending=draft.questionnaire!.questions.find(q=>q.resolution_kind==='direct'&&q.template_id==='G6.missing')!;
  const row=screen.getByRole('textbox',{name:'回答 1 原话'}).closest('tr')!;
  assert.match(within(row).getByRole('button',{name:/将本回答用于上列当前范围/}).textContent||'',/41 项/);
  assert.equal(pending.decision_ref,null);
  fireEvent.click(screen.getByText('单独例外／先留待定／取消例外再沿用',{selector:'summary'}));
  fireEvent.change(screen.getByRole('combobox',{name:'选择单独处理的覆盖项'}),{target:{value:pending.question_id}});await settle();
  assert.equal((screen.getByLabelText('待定原因') as HTMLTextAreaElement).value,'该字段单独待补，不能回退共用答案。');
  assert.ok(screen.getByText('明确取消这项例外并拟沿用'));
});

test('T09: compression does not invent A-beta or B-alpha and keeps pending distinct',()=>{
  render(<QuestionCoverageTable templateNames={{one:'问题甲',two:'问题乙'}} rows={[
    {label:'A',category:'proposed',status:'open',cells:[{template_id:'one',decision_id:'d',selected:true,pairs:[{question_id:'x',bindings:['A','alpha'],labels:['A','甲']}]}]},
    {label:'B',category:'excluded',status:'pending',cells:[{template_id:'two',decision_id:null,selected:false,pairs:[{question_id:'y',bindings:['B','beta'],labels:['B','乙']}]}]},
  ]}/>);
  assert.match(document.body.textContent||'',/A → 甲/);assert.match(document.body.textContent||'',/B → 乙/);
  assert.doesNotMatch(document.body.textContent||'',/A → 乙|B → 甲/);
  assert.match(document.body.textContent||'',/待补资料/);
});

test('T27: delayed table save and a failed save preserve all newer local text and invalidate the old preview',async()=>{
  let release!:()=>void;const pending=new Promise<void>(resolve=>{release=resolve;});
  const initial=clone(fixtures.ppi_staged);
  let fail=false;
  function Harness(){const [draft,setDraft]=React.useState(initial);const p=props(draft);p.actions.editQuestions=async edits=>{
    calls.push({kind:'edit',value:edits});if(fail)return undefined as any;await pending;setDraft(clone(initial));return clone(initial);};return <QuestionChecklist {...p}/>;}
  render(<Harness/>);await openGroup();
  fireEvent.change(screen.getByRole('textbox',{name:'回答 1 原话'}),{target:{value:'正在保存的候选'}});await settle();
  fireEvent.click(screen.getByRole('button',{name:'保存本表候选，生成完整回读'}));await settle();
  fireEvent.change(screen.getByRole('textbox',{name:'回答 1 原话'}),{target:{value:'保存期间继续写的新输入'}});await settle();
  await React.act(async()=>{release();await pending;});await settle();
  assert.equal((screen.getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'保存期间继续写的新输入');
  assert.equal((screen.getByRole('button',{name:'展开本表完整回读与采用名单'}) as HTMLButtonElement).disabled,true);
  fail=true;await click('保存本表候选，生成完整回读');assert.equal(calls.filter(c=>c.kind==='edit').length,2);
  assert.equal((screen.getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'保存期间继续写的新输入');
});

test('T10 T24: output table remains unapproved until its full preview is opened and is delegated to the shape action',async()=>{
  const draft=clone(fixtures.ppi_output_ready||fixtures.ppi_initial);
  let preview:QuestionGroup|null=null;
  render(<QuestionChecklist {...props(draft)} output onPreview={g=>{preview=g;}}/>);await settle();
  assert.equal(preview,null);assert.equal(screen.queryByRole('button',{name:/我确认本表/}),null);
  if(fixtures.ppi_output_ready){await click('展开本表完整回读与采用名单');assert.ok(preview);assert.equal((preview as unknown as QuestionGroup).members.length,12);
    assert.match(screen.getByLabelText('本表确认预览').textContent||'',/本表回答、名单与下方样式通过同一个最终按钮确认/);}
});

test('source selection in a table saves a candidate with no extra applicability approval checkbox',async()=>{
  let source:any=null;render(<QuestionSource groupMode fileIds={['file']} names={{file:'示意资料'}} onSelect={s=>{source=s;}}/>);
  fireEvent.change(screen.getByLabelText('选择原文资料'),{target:{value:'file'}});await settle();
  fireEvent.click(screen.getByRole('radio'));
  fireEvent.change(screen.getByLabelText('此条款适用于本题的范围和前提'),{target:{value:'本表明确范围'}});await settle();
  assert.equal(screen.queryByText(/我已核对所需前提/),null);
  await click('将原条款放入本题候选');
  await React.act(async()=>{for(let i=0;i<20&&!source;i++)await new Promise(resolve=>setTimeout(resolve,5));});
  assert.equal(source.context_checked,false);assert.equal(source.original_text,'合成实际原文条款。');
});

test('T27: batch registrations are rebased to returned stable IDs when the author continues typing during save',async()=>{
  let release!:()=>void;const pending=new Promise<void>(resolve=>{release=resolve;});
  const draft=clone(fixtures.ppi_initial);
  function Harness(){const [current,setCurrent]=React.useState(draft);const p=props(current);p.actions.editQuestions=async edits=>{
    calls.push({kind:'edit',value:edits});await pending;const sent=edits[0].registration_rows![0];const next=clone(current);
    next.registration_id_map={[sent.id]:'returned-stable'};next.registered_items!.push({...sent,id:'returned-stable'});setCurrent(next);return next;};
    return <QuestionRegistration draft={current} busy={false} actions={p.actions}/>;}
  render(<Harness/>);fireEvent.click(screen.getByText('表格式登记方面、字段与情形',{selector:'summary'}));
  await click('添加空白登记行');fireEvent.change(screen.getByLabelText('登记项名称'),{target:{value:'保存时的名称'}});
  fireEvent.click(screen.getByRole('button',{name:'保存登记表候选并展开'}));await settle();
  fireEvent.change(screen.getByLabelText('登记项名称'),{target:{value:'继续编辑的新名称'}});
  await React.act(async()=>{release();await pending;});await settle();
  assert.equal((screen.getByLabelText('登记项名称') as HTMLInputElement).value,'继续编辑的新名称');
  assert.ok(screen.getByText('修改现有范围的原因'));
  assert.equal((screen.getByRole('button',{name:'保存登记表候选并展开'}) as HTMLButtonElement).disabled,true);
});

test('impact table exposes six distinct content cells and preserves their own exact fragments',async()=>{
  render(<QuestionChecklist {...props(clone(fixtures.ppi_staged))}/>);await openGroup('这些缺口影响哪里');
  fireEvent.change(screen.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'author'}});await settle();
  await click('分别填写六类缺口的不同影响');
  const names=['没有记载','未读完','看不清','记载冲突','记录无效','含义不明'];
  for(const [index,name] of names.entries())fireEvent.change(screen.getByRole('textbox',{name:name+' 的影响'}),{target:{value:`合成独立影响${index}；`}});
  fireEvent.change(screen.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'not_applicable'}});await settle();
  fireEvent.change(screen.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'author'}});await settle();
  for(const [index,name] of names.entries())assert.equal((screen.getByRole('textbox',{name:name+' 的影响'}) as HTMLTextAreaElement).value,`合成独立影响${index}；`);
  fireEvent.change(screen.getByLabelText('适用对象与范围'),{target:{value:'本表明确名单'}});
  fireEvent.change(screen.getByLabelText('适用前提'),{target:{value:'作者已写明前提'}});await settle();
  await click(/将本回答用于上列当前范围（42 项/);
  await click('保存本表候选，生成完整回读');
  const d=(calls.find(c=>c.kind==='edit')!.value[0] as QuestionnaireEdit).decisions![0];
  assert.equal(d.impact_cases.length,6);assert.equal(new Set(d.impact_cases.flatMap(c=>c.gap_types)).size,6);
  assert.equal(d.answer.text,d.impact_cases.map(c=>c.fragment).join(''));
  assert.equal(d.answer.sources.map(s=>s.fragment).join(''),d.answer.text);
});

test('T16: withdrawn source erases cached table input and still permits a fresh author replacement',async()=>{
  const original=clone(fixtures.ppi_confirmed);
  const gid='G6.availability',group=original.questionnaire!.groups!.find(g=>g.group_id===gid)!;
  const decision=group.decisions[0],secret='撤权后不应再显示的合成原文。';
  decision.answer={...decision.answer,requested_disposition:'source',text:secret,sources:[{kind:'source_text',fragment:secret,original_text:secret,applicability:'合成范围'}]};
  original.questionnaire!.shared_decisions![decision.decision_id]=clone(decision);
  const p=props(original);const rendered=render(<QuestionChecklist {...p}/>);await openGroup();
  const row=screen.getByRole('combobox',{name:'回答 1 处理方式'}).closest('tr')!;
  fireEvent.change(within(row).getByLabelText('适用前提'),{target:{value:'保存前的本地改稿'}});await settle();
  const revoked=clone(original),changed=revoked.questionnaire!.groups!.find(g=>g.group_id===gid)!;
  changed.source_unavailable=true;changed.can_confirm=false;changed.body_changes=[];changed.source_contexts={};changed.source_context_by_binding={};
  changed.decisions[0].answer=blankAnswer();changed.decisions[0].source_unavailable=true;
  revoked.questionnaire!.shared_decisions![decision.decision_id]={...clone(changed.decisions[0]),source_unavailable:true};
  for(const q of revoked.questionnaire!.questions)if(q.decision_ref===decision.decision_id)q.source_unavailable=true;
  // Keep the readback hash unchanged to exercise the separate access-state boundary.
  rendered.rerender(<QuestionChecklist {...props(revoked)}/>);await settle();
  assert.doesNotMatch(document.body.textContent||'',new RegExp(secret));
  fireEvent.change(screen.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'author'}});await settle();
  fireEvent.change(screen.getByRole('textbox',{name:'回答 1 原话'}),{target:{value:'撤权后重新填写的作者规定。'}});await settle();
  assert.equal((screen.getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'撤权后重新填写的作者规定。');
  await click('保存本表候选，生成完整回读');
  const replacement=(calls.find(c=>c.kind==='edit')!.value[0] as QuestionnaireEdit).decisions!.find(d=>d.decision_id===decision.decision_id)!;
  assert.equal(replacement.answer.sources[0].kind,'author_text');assert.doesNotMatch(JSON.stringify(replacement),new RegExp(secret));
});

test('template N/A is one explicitly authored statement within one family, without any approval or default',async()=>{
  render(<QuestionChecklist {...props(clone(fixtures.ppi_initial))}/>);
  fireEvent.click(screen.getByText('身份、关联与计算',{selector:'summary'}));await settle();await click(/^计算与转换 ·/);
  const summary=screen.getByText('为本主题明确选择的模板共用一份“不涉及”理由',{selector:'summary'});fireEvent.click(summary);await settle();
  const panel=summary.closest('details')!;
  assert.equal(within(panel).getAllByRole('checkbox').filter(c=>(c as HTMLInputElement).checked).length,0);
  for(const checkbox of within(panel).getAllByRole('checkbox'))fireEvent.click(checkbox);
  fireEvent.change(within(panel).getByLabelText('这份共用声明的不涉及理由'),{target:{value:'合成作者明确本任务没有登记计算。'}});
  fireEvent.change(within(panel).getByLabelText('这份声明的影响范围'),{target:{value:'仅本表四个计算模板，不删除其他任务。'}});
  const select=within(panel).getByRole('listbox') as HTMLSelectElement;
  for(const option of select.options)option.selected=option.value==='calculation';fireEvent.change(select);await settle();
  fireEvent.click(within(panel).getByRole('button',{name:'为选中模板及上列当前成员生成不涉及候选'}));await settle();
  await click('保存本表候选，生成完整回读');
  const edit=(calls.find(c=>c.kind==='edit')!.value[0] as QuestionnaireEdit);
  assert.equal(edit.group!.family_id,'G4.calculations');assert.equal(edit.decisions!.length,4);assert.equal(edit.group!.members.length,4);
  assert.ok(edit.decisions!.every(d=>d.answer.requested_disposition==='not_applicable'&&d.answer.reason==='合成作者明确本任务没有登记计算。'));
  assert.equal(calls.filter(c=>c.kind==='group').length,0);
});

test('G1 group preview displays the actual registration inventory, rather than only a task count',async()=>{
  const draft=clone(fixtures.ppi_output_ready);
  // This fixture has a saved G1 table and its server-produced full inventory readback.
  render(<QuestionChecklist {...props(draft)}/>);await settle();
  const task=screen.getByRole('button',{name:/^任务和单位 ·/});fireEvent.click(task);await settle();
  await click('展开本表完整回读与采用名单');
  const registry=screen.getByRole('table',{name:'本表登记关联回读'});
  assert.equal(within(registry).getAllByRole('row').length,draft.registered_items!.length+1);
  for(const item of draft.registered_items!)assert.ok(within(registry).getAllByText(new RegExp(item.label.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'))).length);
});

test('an incomplete saved scope or N/A impact remains visible on reopen without inventing an answer',async()=>{
  const draft=clone(fixtures.ppi_staged);const group=draft.questionnaire!.groups!.find(g=>g.group_id==='G6.availability')!;
  const d=group.decisions[0];d.answer={...blankAnswer(),scope:'只保存了范围，尚未写回答。',premise:'尚待作者继续填写。'};
  draft.questionnaire!.shared_decisions![d.decision_id]=clone(d);
  render(<QuestionChecklist {...props(draft)}/>);await openGroup();
  const row=screen.getByRole('textbox',{name:'回答 1 原话'}).closest('tr')!;
  assert.equal((within(row).getByLabelText('适用对象与范围') as HTMLTextAreaElement).value,'只保存了范围，尚未写回答。');
  assert.equal((within(row).getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'');
});

test('registered parameter prerequisites remain visible even with a complete empty prose dependency list',async()=>{
  const draft=clone(fixtures.ppi_staged),child=draft.questionnaire!.groups!.find(g=>g.group_id==='G2.conditions')!;
  const parents=draft.questionnaire!.questions.filter(q=>['G7.value','G7.unit','G7.boundary'].includes(q.template_id));
  child.unconfirmed_dependency_question_ids=parents.map(q=>q.question_id);child.can_confirm=false;
  render(<QuestionChecklist {...props(draft)}/>);
  fireEvent.click(screen.getByText('判断所需事实',{selector:'summary'}));await settle();await click(/^条件关系 ·/);
  assert.ok(screen.getByText(/声明依赖完整不能取消登记关联/));
  await click(new RegExp('^先核对：'+parents[0].prompt.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')));
  assert.ok(screen.getByRole('heading',{name:'参数'}));
});

test('a delayed source digest appends to the latest cell without replacing another cell or a newly typed premise',async()=>{
  let release!:()=>void;const pending=new Promise<void>(resolve=>{release=resolve;});
  const delayed={randomUUID:()=>webcrypto.randomUUID(),subtle:{digest:async(algorithm:any,data:any)=>{await pending;return webcrypto.subtle.digest(algorithm,data);}}};
  Object.defineProperty(globalThis,'crypto',{value:delayed,configurable:true});
  const draft=clone(fixtures.ppi_staged);draft.form.basis_file_ids=['file'];render(<QuestionChecklist {...props(draft)}/>);await openGroup();
  fireEvent.change(screen.getByRole('combobox',{name:'回答 1 处理方式'}),{target:{value:'source'}});await settle();
  fireEvent.change(screen.getByLabelText('选择原文资料'),{target:{value:'file'}});await settle();fireEvent.click(screen.getByRole('radio'));
  fireEvent.change(screen.getByLabelText('此条款适用于本题的范围和前提'),{target:{value:'本表明确采用范围'}});await settle();
  fireEvent.click(screen.getByRole('button',{name:'将原条款放入本题候选'}));await settle();
  const row=screen.getByRole('textbox',{name:'回答 1 原话'}).closest('tr')!;
  fireEvent.change(within(row).getByLabelText('适用前提'),{target:{value:'选条款期间继续写的新前提'}});
  fireEvent.change(screen.getByRole('textbox',{name:'回答 2 原话'}),{target:{value:'另外一格的新文字不能被替换。'}});await settle();
  await React.act(async()=>{release();await pending;await new Promise(resolve=>setTimeout(resolve,20));});await settle();
  assert.equal((within(row).getByLabelText('适用前提') as HTMLTextAreaElement).value,'选条款期间继续写的新前提');
  assert.equal((screen.getByRole('textbox',{name:'回答 2 原话'}) as HTMLTextAreaElement).value,'另外一格的新文字不能被替换。');
  assert.equal((screen.getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'合成实际原文条款。');
});

test('loading another draft discards the previous draft table caches and restores that draft requirement',async()=>{
  const first=clone(fixtures.ppi_staged),second=clone(fixtures.ppi_staged);second.form_draft_id='second-draft';
  (second.form as any).authoring_questions.original_requirement='第二份合成草稿的原始需求。';
  function state(draft:AuthoringFormDraft){return {form:draft.form,draft,busy:false,conflict:false,dirty:false,error:null,questionErrorIds:[],
    ...props(draft).actions,save:async()=>draft,completeQuestions:async()=>draft,confirmQuestionShape:async()=>draft,load:async()=>{}} as any;}
  const common={names:{},name:null,processing:null,basis:null,returnTo:'/my-skills',onLoad:noop};
  const view=render(<QuestionnaireWorkspace {...common} state={state(first)}/>);await openGroup();
  fireEvent.change(screen.getByRole('textbox',{name:'回答 1 原话'}),{target:{value:'第一稿未保存文字，不应带到第二稿。'}});await settle();
  view.rerender(<QuestionnaireWorkspace {...common} state={state(second)}/>);await settle();await openGroup();
  assert.notEqual((screen.getByRole('textbox',{name:'回答 1 原话'}) as HTMLTextAreaElement).value,'第一稿未保存文字，不应带到第二稿。');
  assert.equal((screen.getByLabelText('原始需求') as HTMLTextAreaElement).value,'第二份合成草稿的原始需求。');
});
