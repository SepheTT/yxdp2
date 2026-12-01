/**
 * 智能体组页的地址栏同步：?id= 直接打开该组编辑弹窗，点「编辑」也写回地址栏，
 * 取消/关闭后清掉参数。
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://127.0.0.1/med-cases/agent-groups',
  pretendToBeVisual: true,
});
for (const name of [
  'window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'NodeFilter',
  'DocumentFragment', 'MutationObserver', 'Event', 'MouseEvent', 'KeyboardEvent', 'CustomEvent',
  'HTMLInputElement', 'HTMLSelectElement', 'HTMLTextAreaElement', 'localStorage',
]) {
  Object.defineProperty(globalThis, name, {
    value: name === 'window' ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, {
  React,
  IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
  cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} takeRecords() { return []; } },
});
for (const name of ['scrollIntoView', 'hasPointerCapture', 'setPointerCapture', 'releasePointerCapture']) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value: () => false, configurable: true });
}
Object.defineProperty(dom.window, 'matchMedia', {
  value: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
});
process.env.NEXT_PUBLIC_API_BASE_URL = 'http://127.0.0.1/api/v1';

function stub(name: string, exports: unknown) {
  const path = require.resolve(name);
  require.cache[path] = { id: path, filename: path, loaded: true, exports } as never;
}

let search = '';
const replaced: string[] = [];
stub('next/navigation', {
  useRouter: () => ({ replace: (url: string) => replaced.push(url), push() {}, refresh() {} }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => '/med-cases/agent-groups',
});
stub('next/link', {
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>{children}</a>
  ),
});
stub('@/components/layout/main', { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
const skillLoads: unknown[] = [];
stub('@/components/medcases/my-skills', {
  // 可添加智能体只列已发布、可运行的技能。
  loadMySkills: async (options?: unknown) => { skillLoads.push(options); return []; },
  duplicateNameDetail: () => () => '',
  formatBeijing: () => '-',
});

const AgentGroupsPage = require('./page').default as () => React.ReactElement;

const GROUP = {
  id: 'g-1', name: '合成智能体组', description: '说明', status: 1, type: 1,
  sort_order: 1, member_count: 0, created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z', members: [],
};

function fetchMock(calls: string[]) {
  return async (input: string | URL | Request) => {
    const url = new URL(String(input), 'http://127.0.0.1');
    calls.push(`${url.pathname}${url.search}`);
    if (url.pathname === '/api/v1/agent-groups') {
      return Response.json({ success: true, data: { items: [GROUP], total: 1, last_sort_order: 1 } });
    }
    if (url.pathname === '/api/v1/agent-groups/g-1') {
      return Response.json({ success: true, data: GROUP });
    }
    return Response.json({ success: true, data: { items: [], total: 0 } });
  };
}

test('带 ?id 打开时展开该组编辑弹窗，取消后清掉参数', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = 'id=g-1';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<AgentGroupsPage />);

  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /编辑智能体组/));
  await waitFor(() => assert.ok(screen.getByDisplayValue('合成智能体组')));
  assert.deepEqual(skillLoads.at(-1), { runnableOnly: true });

  fireEvent.click(screen.getByRole('button', { name: '取消' }));
  await waitFor(() => assert.deepEqual(replaced, ['/med-cases/agent-groups']));
});

test('点击编辑也把组id写进地址栏', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = '';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<AgentGroupsPage />);

  await waitFor(() => assert.ok(screen.getByRole('button', { name: '编辑' })));
  fireEvent.click(screen.getByRole('button', { name: '编辑' }));

  await waitFor(() => assert.deepEqual(replaced, ['/med-cases/agent-groups?id=g-1']));
  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /编辑智能体组/));
});
