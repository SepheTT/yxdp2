import assert from 'node:assert/strict';
import { test } from 'node:test';
import { changeCardHandling, emptyWorkflowForm, emptyCard } from './workflow-form-model';
import type { CardValueRef } from '../../authoring/workflow-cards/workflow-card-types';

const start: CardValueRef = {scope:'start',output_key:'input',path:['details']};
const result = (key: string, path: Array<string | number> = []): CardValueRef => ({scope:'step',step_id:'first',output_key:key,path});
function fixture() {
  const cards = emptyWorkflowForm().cards;
  cards.steps = [emptyCard('first'), emptyCard('second')];
  cards.steps[0].handling = 'each';
  cards.steps[0].inputs.input = {source:start,encoding:'native'};
  cards.steps[0].handoff = [{key:'out',label:'文字',source:result('text')}];
  cards.steps[1].inputs.items = {source:result('items',[0,'detail']),encoding:'json_text'};
  cards.steps[1].inputs.unrelated = {source:start,encoding:'native',transform:'read_file_text'};
  cards.output_fields = [{key:'main',label:'主要',source:result('items'),primary:true,nullable:false},
    {key:'other',label:'原文',source:start,primary:false,nullable:false}];
  return cards;
}
test('each to all preserves legal binding, encoding, transform, raw fields and handoff; clears removed ports everywhere', () => {
  const cards = fixture(); const original = structuredClone(cards);
  cards.steps[0].inputs.item = {source:{scope:'iteration',output_key:'item',path:[]},encoding:'native'};
  cards.steps[1].items_source = result('items');
  cards.steps[1].collect_sources = [{key:'old',source:result('item_statuses')}];
  cards.steps[1].inputs.combined = {source:{scope:'collect',output_key:'values',path:[]},encoding:'json_text'};
  const next = changeCardHandling(cards,'first','all');
  assert.deepEqual(next.cards.steps[0].handoff, cards.steps[0].handoff);
  assert.deepEqual(next.cards.steps[0].inputs, original.steps[0].inputs);
  assert.deepEqual(next.cards.steps[1].inputs, {unrelated:original.steps[1].inputs.unrelated});
  assert.equal(next.cards.steps[1].items_source, null); assert.deepEqual(next.cards.steps[1].collect_sources, []);
  assert.deepEqual(next.cards.output_fields, [original.output_fields[1]]);
  assert.ok(next.cleared.includes('最终主要结果'));
  assert.equal(cards.steps[0].handling,'each','never mutate caller state');
});
test('all to each keeps child handoff but clears collect-only inputs and old scalar downstream refs', () => {
  const cards = fixture(); cards.steps[0].handling='all';
  cards.steps[0].collect_sources=[{key:'a',source:start},{key:'b',source:start}];
  cards.steps[0].inputs.combined={source:{scope:'collect',output_key:'values',path:[]},encoding:'json_text'};
  cards.steps[1].inputs.items={source:result('text'),encoding:'native'};
  cards.output_fields[0].source=result('text');
  const next=changeCardHandling(cards,'first','each');
  assert.deepEqual(next.cards.steps[0].inputs,{input:cards.steps[0].inputs.input});
  assert.deepEqual(next.cards.steps[0].handoff,cards.steps[0].handoff);
  assert.deepEqual(next.cards.steps[0].collect_sources,[]);
  assert.equal(next.cards.steps[1].inputs.items,undefined);
  assert.ok(next.cleared.some(s=>s.includes('整合来源'))); assert.ok(next.cleared.includes('最终主要结果'));
});
test('unrelated primary result survives both handling changes; extra child outputs are only trimmed for each', () => {
  const cards=fixture();cards.steps[0].handling='all';
  cards.steps[0].handoff.push({key:'extra',label:'数据',source:result('object')});
  cards.output_fields[0].source=start;
  const next=changeCardHandling(cards,'first','each');
  assert.equal(next.cards.steps[0].handoff.length,1);
  assert.deepEqual(next.cards.output_fields,cards.output_fields);
  assert.deepEqual(changeCardHandling(next.cards,'first','all').cards.output_fields,cards.output_fields);
});
test('same handling is a no-op and legal outputs retain explicit paths', () => {
  const cards=fixture();
  assert.equal(changeCardHandling(cards,'first','each').cards,cards);
  cards.steps[0].handling='all';cards.output_fields[0].source=result('text');
  const next=changeCardHandling(cards,'first',null);
  assert.deepEqual(next.cards.steps[0].inputs.input,cards.steps[0].inputs.input);
  assert.deepEqual(next.cards.output_fields[0],cards.output_fields[0]);
});
