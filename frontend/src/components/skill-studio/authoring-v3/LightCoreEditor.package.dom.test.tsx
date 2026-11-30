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
function mount(packages: {key: string; label: string; mode_label: string; sections: string[]}[]) {
  const box: {current: CoreAnswer} = {current: {key: 'C3', standards: [], advanced_question_ids: []} as unknown as CoreAnswer};
  function Host() {
    const [answer, setAnswer] = React.useState(box.current);
    return <LightCoreEditor answer={answer} onChange={a => { box.current = a; setAnswer(a); }} aspects={[{id: 'a', label: '方面甲'}]}
      labels={[]} files={[]} confirmedScopes={[]} onGo={noop} onSources={noop} onAdded={noop} errorId="e" packages={packages}/>;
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
