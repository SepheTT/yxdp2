import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {BridgeMaterialCardProps,BridgeMaterialEntry} from './BridgeMaterialCard';
import {bridgeMaterialView} from './bridge-model';
import {materialBridge} from './bridge-fixtures.test-support';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/skill-studio/create'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','MouseEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
const {render,screen,fireEvent,cleanup}=require('@testing-library/react') as typeof import('@testing-library/react');
const {BridgeMaterialCard}=require('./BridgeMaterialCard') as typeof import('./BridgeMaterialCard');
afterEach(cleanup);
function entry():BridgeMaterialEntry{return {
  id:'private-classification',kind:'classification',title:'合成类别甲',definition:'只按作者已写明的范围。',
  aspects:['检查方面乙'],sources:['参考记录丙'],
  originals:[{text:'这是作者逐字写下的原要求。',label:'判断方法',editKey:'C3'}],
  references:[{title:'合成来源说明',location:'第 2 页 · 原始定义',text:'这是已选资料的完整定义片段。'}],
};}
function props(overrides:Partial<BridgeMaterialCardProps>={}):BridgeMaterialCardProps{return {
  status:'suggested',entries:[entry()],originals:[],gaps:[],selectedIds:['private-classification'],hasChoice:true,disabled:false,suggesting:false,
  onSuggest:async()=>{},onUse:()=>{},onRemove:()=>{},onClear:()=>{},onEdit:()=>{},...overrides,
};}
test('material card displays source definitions, actual aspect labels and full original sources without per-item confirmation',()=>{
  render(<BridgeMaterialCard {...props()}/>);
  assert.ok(screen.getByRole('heading',{name:'要识别的类别'}));
  assert.equal(screen.getAllByText('检查方面乙').length,1);assert.equal(screen.queryByText('检查方面甲'),null);
  assert.equal(screen.getAllByText('这是作者逐字写下的原要求。').length,1);
  assert.equal(screen.getAllByText('这是已选资料的完整定义片段。').length,1);
  assert.equal(screen.getAllByText('这是已选资料的完整定义片段。')[0].closest('details')!.open,false);
  fireEvent.click(screen.getAllByText('展开原文与出处')[0]);
  assert.equal(screen.getAllByText('这是已选资料的完整定义片段。')[0].closest('details')!.open,true);
  assert.equal(screen.queryByRole('button',{name:/确认/}),null);assert.equal(screen.queryByText(/private-classification|private-relation/),null);
});
test('shared exact author spans mark every category and survive selection of only one proposal item',()=>{
  const data=materialBridge();const proposal=data.material_proposal!;
  const span={key:'C3.aspect:1.method',text_hash:'3'.repeat(64),quote:'作者类别甲只在条件甲满足时纳入；作者类别乙的明确例外不纳入。'};
  proposal.items.forEach(item=>{item.author_spans=[{...span}];item.definition=span.quote;});
  const value={...data.confirmation!,material_selection:{proposal_hash:proposal.proposal_hash!,selected_ids:proposal.items.map(i=>i.id)}};
  const view=bridgeMaterialView(data,value)!;
  render(<BridgeMaterialCard {...props({...view})}/>);
  assert.equal(screen.getAllByText('共同出处原句').length,2);
  assert.ok(screen.getAllByText('共同出处原句').every(label=>!label.closest('details')));
  for(const item of proposal.items){assert.ok(screen.getByRole('heading',{name:item.class_name}));assert.ok(screen.getByText(item.source_labels[0]));}
  assert.equal(screen.getAllByText(span.quote).length,5);
  assert.equal(screen.getAllByText('参考资料中已确认的完整原文，不能用建议代替。').length,2);
  cleanup();value.material_selection.selected_ids=[proposal.items[1].id];
  render(<BridgeMaterialCard {...props({...bridgeMaterialView(data,value)!})}/>);
  assert.equal(screen.getAllByText('共同出处原句').length,1);
  assert.ok(screen.getByRole('heading',{name:proposal.items[1].class_name}));
});
test('equal quote text at different source keys or hashes and repeated spans within one item are not shared',()=>{
  for(const difference of ['key','text_hash','same_item'] as const){
    const data=materialBridge();const items=data.material_proposal!.items;
    items[1].author_spans=[{...items[0].author_spans[0]}];
    if(difference==='same_item'){items[0].author_spans.push({...items[0].author_spans[0]});items.splice(1);}
    else items[1].author_spans[0][difference]+='different';
    render(<BridgeMaterialCard {...props({...bridgeMaterialView(data,data.confirmation!)!})}/>);
    assert.equal(screen.queryByText('共同出处原句'),null);cleanup();
  }
});
test('removal, original editing and organizing are explicit actions carrying stable selected entry and source question',()=>{
  const removed:string[]=[],edited:(string|undefined)[]=[];let suggestions=0;
  render(<BridgeMaterialCard {...props({onRemove:id=>removed.push(id),onEdit:key=>edited.push(key),onSuggest:async()=>{suggestions++;}})}/>);
  assert.equal(suggestions,0);
  fireEvent.click(screen.getByRole('button',{name:'移除合成类别甲'}));assert.deepEqual(removed,['private-classification']);
  fireEvent.click(screen.getAllByRole('button',{name:'返回原要求修改'})[0]);assert.deepEqual(edited,['C3']);
  fireEvent.click(screen.getByRole('button',{name:'重新整理类别建议'}));assert.equal(suggestions,1);
});
test('outdated suggestions remain visibly invalid with an explicit discard action and no per-entry adoption',()=>{
  let cleared=0;
  render(<BridgeMaterialCard {...props({status:'outdated',onClear:()=>{cleared++;}})}/>);
  assert.ok(screen.getByText(/旧建议已失效/));
  assert.equal((screen.getByRole('button',{name:'移除合成类别甲'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(screen.getByRole('button',{name:'移除本次类别建议'}));assert.equal(cleared,1);
  assert.equal(screen.queryByRole('button',{name:/采用/}),null);
});
test('unexpressible requirements show the exact gap and original question without inventing mapping conditions',()=>{
  const edited:(string|undefined)[]=[];
  render(<BridgeMaterialCard {...props({entries:[],selectedIds:[],gaps:[{id:'gap-private',message:'没有写明类别定义，无法准确识别。',originals:[{text:'请识别作者明确要求的类别。',label:'所用记录',editKey:'C4'}]}],onEdit:key=>edited.push(key)})}/>);
  assert.ok(screen.getByText('没有写明类别定义，无法准确识别。'));
  assert.ok(screen.getByText('请识别作者明确要求的类别。'));
  fireEvent.click(screen.getByRole('button',{name:'返回原要求修改'}));assert.deepEqual(edited,['C4']);
  assert.equal(screen.queryByText(/左行执行日期/),null);
});
test('an empty optional card never organizes automatically and retains the direct generation path',()=>{
  let suggestions=0;
  render(<BridgeMaterialCard {...props({status:'not_suggested',entries:[],selectedIds:[],hasChoice:false,onSuggest:async()=>{suggestions++;}})}/>);
  assert.ok(screen.getByText(/没有这类要求时可以直接生成/));assert.equal(suggestions,0);
  assert.equal(screen.queryByRole('button',{name:'移除本次类别建议'}),null);
});


test('target-purpose category keeps shared source originals and shows its explicit scope use',()=>{
  const data=materialBridge(),items=data.material_proposal!.items;items[0].purpose='target';
  const span={key:'C2.range',text_hash:'4'.repeat(64),quote:'作者明确要求的合成类别范围。'};items.forEach(item=>item.author_spans=[{...span}]);
  const view=bridgeMaterialView(data,data.confirmation!)!;render(<BridgeMaterialCard {...props({...view})}/>);
  const target=screen.getByRole('heading',{name:items[0].class_name}).closest('article')!;
  const background=screen.getByRole('heading',{name:items[1].class_name}).closest('article')!;
  assert.ok(target.textContent?.includes('用于检查范围'));assert.equal(background.textContent?.includes('用于检查范围'),false);
  assert.equal(screen.getAllByText('共同出处原句').length,2);assert.ok(target.textContent?.includes('检查记录'));assert.ok(background.textContent?.includes('参考记录'));
  assert.ok(screen.getByText('类别用于你确认的检查范围或参考记录；每条记录的检查结论仍按你写的要求判断。拿不准的记录会保留。'));assert.equal(Boolean(screen.queryByText(/类别只帮助识别参考记录/)),false);
  cleanup();delete items[0].purpose;render(<BridgeMaterialCard {...props({...bridgeMaterialView(data,data.confirmation!)!})}/>);assert.ok(screen.getByText('类别只帮助识别参考记录；每条记录的检查结论仍按你写的要求判断。不能确定的内容保留无法确定及原因。'));
});

test('a binding diagnostic beside a verified target for the same exact original stays explanatory',()=>{
  const data=materialBridge();
  const proposal=data.material_proposal!;
  const span={key:'C2.range',text_hash:'4'.repeat(64),quote:'所有合成甲类原始记录。'};
  proposal.items=[{...proposal.items[0],purpose:'target',author_spans:[span]}];
  proposal.gaps=[{id:'rejected-candidate',message:'适用检查方面未与作者原句正确对应，请重新整理。',author_spans:[{...span}]}];
  const value={...data.confirmation!,material_selection:{proposal_hash:proposal.proposal_hash,selected_ids:[proposal.items[0].id]}};
  render(<BridgeMaterialCard {...props({...bridgeMaterialView(data,value)!})}/>);
  assert.ok(screen.getByText('已备好'));
  assert.ok(screen.getByText('查看同一原话中未采用的候选').closest('details'));
  assert.equal(screen.queryByRole('heading',{name:'这条要求还不能准确整理'}),null);
});

test('a binding diagnostic for different exact text still asks the author for a concrete fix',()=>{
  const data=materialBridge();
  const proposal=data.material_proposal!;
  const span={key:'C2.range',text_hash:'4'.repeat(64),quote:'所有合成甲类原始记录。'};
  proposal.items=[{...proposal.items[0],purpose:'target',author_spans:[span]}];
  proposal.gaps=[{id:'unresolved',message:'适用检查方面未与作者原句正确对应，请重新整理。',author_spans:[{...span,text_hash:'5'.repeat(64),quote:'同时使用合成乙类核查。'}]}];
  render(<BridgeMaterialCard {...props({...bridgeMaterialView(data,data.confirmation!)!})}/>);
  assert.ok(screen.getByRole('heading',{name:'这条要求还不能准确整理'}));
  assert.ok(screen.getByText('请在相关检查方面的判断方法中写明这个类别，再重新整理建议。'));
});
