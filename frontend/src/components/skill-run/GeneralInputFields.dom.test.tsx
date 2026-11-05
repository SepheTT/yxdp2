import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React, { useState } from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<html><body></body></html>', { url: 'http://localhost/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'Element', 'Node', 'MutationObserver', 'Event'] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
globalThis.fetch = async () => { throw Error('No real network'); };
const { render, screen, fireEvent, cleanup, within } = require('@testing-library/react') as typeof import('@testing-library/react');
const { GeneralInputFields } = require('./GeneralInputFields') as typeof import('./GeneralInputFields');

const fields = [
  { key: 'a', label: '主要适应证', type: 'text', maxLength: 500, decision_input: 'a', ui_section: 'evaluation' },
  // Names and business chapter labels must not decide UI sections.
  { key: 'cost', label: '药品费用名称', type: 'text', decision_input: 'b', group: '经济性' },
  { key: 'flag', label: '是否存在', type: 'select', decision_input: 'flag', options: [{ value: 'true', label: '是' }, { value: 'false', label: '否' }] },
  { key: 'amount', label: '比较金额', type: 'number', decision_input: 'amount', ui_section: 'costs' },
];
function Form({ initial = {} }: { initial?: Record<string, string | boolean> }) {
  const [values, setValues] = useState(initial);
  return <GeneralInputFields fields={fields} values={values} onChange={(key, value) => setValues(v => ({ ...v, [key]: value }))} />;
}
afterEach(cleanup);

test('text is a bounded textbox; only declared costs are folded and optional', () => {
  render(<Form />);
  const main = screen.getByRole('region', { name: '先填本次评价' });
  const input = within(main).getByRole('textbox', { name: '主要适应证' }) as HTMLInputElement;
  assert.equal(input.type, 'text'); assert.equal(input.maxLength, 500); assert.equal(input.required, false);
  assert.ok(within(main).getByRole('textbox', { name: '药品费用名称' }));
  const details = screen.getByText('费用比较（可选）').closest('details')!;
  assert.equal(details.open, false);
  assert.ok(within(details).getByLabelText('比较金额'));
  assert.equal(within(main).queryByLabelText('比较金额'), null);
  assert.ok(screen.getByText('不填费用可先查看其他章节，暂不形成完整总分。'));
  assert.equal((screen.getByLabelText('是否存在') as HTMLSelectElement).value, '');
});

test('Chinese raw text, blank state, false and zero survive parent save and refresh', () => {
  const text = '  原发性高胆固醇血症（高危）  ';
  let rendered = render(<Form initial={{ flag: false, amount: '0' }} />);
  const input = screen.getByLabelText('主要适应证') as HTMLInputElement;
  fireEvent.change(input, { target: { value: text } }); assert.equal(input.value, text);
  const saved = JSON.parse(JSON.stringify({ a: input.value, flag: false, amount: '0' }));
  rendered.unmount(); rendered = render(<Form initial={saved} />);
  assert.equal((screen.getByLabelText('主要适应证') as HTMLInputElement).value, text);
  assert.equal((screen.getByLabelText('是否存在') as HTMLSelectElement).value, 'false');
  assert.equal((screen.getByLabelText('比较金额') as HTMLInputElement).value, '0');
  fireEvent.change(screen.getByLabelText('主要适应证'), { target: { value: '   ' } });
  assert.equal((screen.getByLabelText('主要适应证') as HTMLInputElement).value, '   ');
});

test('shared scalar controls disable text, enum and numeric inputs together', () => {
  render(<GeneralInputFields fields={fields} values={{ a: '原文字', flag: false, amount: '0' }} disabled onChange={() => { throw Error('disabled'); }} />);
  for (const control of document.querySelectorAll('input,textarea,select')) assert.equal((control as HTMLInputElement).disabled, true);
  assert.equal((screen.getByLabelText('主要适应证') as HTMLInputElement).value, '原文字');
});
