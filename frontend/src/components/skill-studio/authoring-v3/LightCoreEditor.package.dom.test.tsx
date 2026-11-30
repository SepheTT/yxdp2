import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url: 'http://localhost/', pretendToBeVisual: true});
for (const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent'] as const)
  Object.defineProperty(globalThis, key, {value: dom.window[key], configurable: true});
Object.assign(globalThis, {React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window)});
const {render, screen, fireEvent, cleanup} = require('@testing-library/react') as typeof import('@testing-library/react');
const {LightCoreEditor} = require('./LightCoreEditor') as typeof import('./LightCoreEditor');
import type {CoreAnswer} from '@/lib/authoring-light';
afterEach(cleanup);

const noop = () => undefined;
function mount(packages: {key: string; label: string; mode_label: string; sections: string[]}[], packageWarnings?: Record<string, string>) {
  const box: {current: CoreAnswer} = {current: {key: 'C3', standards: [], advanced_question_ids: []} as unknown as CoreAnswer};
  function Host() {
    const [answer, setAnswer] = React.useState(box.current);
    return <LightCoreEditor answer={answer} onChange={a => { box.current = a; setAnswer(a); }} aspects={[{id: 'a', label: '方面甲'}]}
      labels={[]} files={[]} confirmedScopes={[]} onGo={noop} onSources={noop} onAdded={noop} errorId="e"
      packages={packages} packageWarnings={packageWarnings}/>;
  }
  render(<Host/>);
  return () => box.current;
}

test('the package option appears only when a package is available, using its own wording', () => {
  mount([]);
  assert.equal(screen.queryByText(/查参考数据包|查收费目录/), null);
  cleanup();
  const answer = mount([{key: 'charge-catalog', label: '收费目录', mode_label: '按名称查收费目录', sections: ['限价', '计价单位']}]);
  fireEvent.click(screen.getByLabelText('按名称查收费目录'));
  let value = answer();
  assert.equal(value.key === 'C3' && value.standards[0].mode, 'package');
  assert.deepEqual(value.key === 'C3' && value.standards[0].package, {adapter: 'charge-catalog', sections: []});
  fireEvent.click(screen.getByLabelText('限价'));
  value = answer();
  assert.deepEqual(value.key === 'C3' && value.standards[0].package?.sections, ['限价']);
});

test('the source warning stays beside the package choice and permits editing the standard', () => {
  mount([{key:'standard',label:'参考数据包',mode_label:'按名称查参考数据包',sections:['约定']}],
    {standard:'所选记录不能按名称查这个数据包。请在“标准从哪来”中更改这个方面的标准来源。'});
  fireEvent.click(screen.getByLabelText('按名称查参考数据包'));
  assert.match(screen.getByRole('status').textContent || '', /所选记录不能按名称查这个数据包/);
  assert.equal((screen.getByLabelText('约定') as HTMLInputElement).disabled, false);
  fireEvent.click(screen.getByLabelText('我来写判断标准'));
  assert.equal(screen.queryByRole('status'), null);
});
