import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { test } from 'node:test';
const dom = new JSDOM('<!doctype html><html><body></body></html>');
for (const [key, value] of Object.entries({window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Node: dom.window.Node})) {
  Object.defineProperty(globalThis, key, {value, configurable: true});
}
Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true, React});
const {render, cleanup} = require('@testing-library/react');
const {RunWarningContent} = require('./RunWarningContent');

test('missing reference notice describes this run and allows the supplied original', () => {
  const view = render(<RunWarningContent warning="tool_runtime_search_skill_kb_no_readable_docs" />);
  assert.match(view.container.textContent || '', /本次运行没有可读取的依据资料/);
  assert.match(view.container.textContent || '', /可核对你提供的材料原文/);
  assert.doesNotMatch(view.container.textContent || '', /当前知识库没有可读取的文档/);
  assert.doesNotMatch(view.container.textContent || '', /tool_runtime_search_skill_kb_no_readable_docs/);
  view.rerender(<RunWarningContent warning="tool_runtime_search_skill_kb_no_readable_docs" technicalAccess />);
  const details = view.container.querySelector('details');
  assert.equal(details?.open, false);
  assert.match(details?.textContent || '', /tool_runtime_search_skill_kb_no_readable_docs/);
  cleanup();
});
