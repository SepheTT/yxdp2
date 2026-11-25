import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { test } from 'node:test';
import { runWarningPresentation } from '@/lib/run-warning-presentation';
const dom = new JSDOM('<!doctype html><html><body></body></html>');
for (const [key, value] of Object.entries({window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Node: dom.window.Node})) {
  Object.defineProperty(globalThis, key, {value, configurable: true});
}
Object.assign(globalThis, {IS_REACT_ACT_ENVIRONMENT: true, React});
let role: "admin" | "member" = "member";
const authId = require.resolve("@/lib/auth-context");
require.cache[authId] = {id: authId, filename: authId, loaded: true, exports: {
  useOptionalAuth: () => ({user: {role}, loading: false}),
}} as never;
const {render, cleanup} = require('@testing-library/react');
const {RunWarningContent} = require('./RunWarningContent');
const warningProps = (warning: unknown) => { const { message, technical } = runWarningPresentation(warning); return { message, originals: technical && technical !== message ? [technical] : [] }; };

test('missing reference notice describes this run without directing the reader to configure the skill', () => {
  const view = render(<RunWarningContent {...warningProps("tool_runtime_search_skill_kb_no_readable_docs")} />);
  assert.equal(view.container.textContent, '本次没有可读取的参考资料，未进行参考资料检索。');
  assert.doesNotMatch(view.container.textContent || '', /当前知识库没有可读取的文档/);
  assert.doesNotMatch(view.container.textContent || '', /tool_runtime_search_skill_kb_no_readable_docs/);
  role = "admin";
  view.rerender(<RunWarningContent {...warningProps("tool_runtime_search_skill_kb_no_readable_docs")} technicalAccess />);
  const details = view.container.querySelector('details');
  assert.equal(details?.open, false);
  assert.doesNotMatch(details?.textContent || '', /tool_runtime_search_skill_kb_no_readable_docs/);
  details!.open = true;
  require('@testing-library/react').fireEvent(details!, new window.Event('toggle'));
  assert.match(details?.textContent || '', /tool_runtime_search_skill_kb_no_readable_docs/);
  cleanup();
});
