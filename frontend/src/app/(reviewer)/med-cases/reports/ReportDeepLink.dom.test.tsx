/**
 * 智能体报告页的地址栏同步：?id= 直接打开报告，点「查看」也把报告 id 写进地址栏，
 * 关闭后只清掉报告参数、其余参数（job_id 等）保留。
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://127.0.0.1/med-cases/reports',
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
  usePathname: () => '/med-cases/reports',
});
stub('next/link', {
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>{children}</a>
  ),
});
stub('@/components/layout/header', { Header: () => null });
stub('@/components/layout/main', { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
stub('./report.css', {});

const ReportsPage = require('./page').default as () => React.ReactElement;

const ROW = {
  id: 'r-1', report_kind: 'summary' as const, mcid: 'mc-1', mc_code: 'MC001',
  patient_name: '合成患者', title: '合成综合报告', remark: '',
  agent_id: null, agent_name: null, agent_description: null,
  content_size: 10, status: 0, created_by: 'u-1',
  created_at: '2026-01-01T00:00:00Z', job_id: 'job-9', job_item_id: null, result_id: null,
};
const DETAIL = { ...ROW, content: '报告正文', reviewed_content: null, sources_json: null };

function fetchMock(calls: string[]) {
  return async (input: string | URL | Request) => {
    const url = new URL(String(input), 'http://127.0.0.1');
    calls.push(`${url.pathname}${url.search}`);
    if (url.pathname === '/api/v1/medcase-reports') {
      return Response.json({ success: true, data: { items: [ROW], total: 1 } });
    }
    if (url.pathname === '/api/v1/medcase-reports/r-1') {
      return Response.json({ success: true, data: DETAIL });
    }
    return Response.json({ success: true, data: { items: [], total: 0 } });
  };
}

test('带 ?id 打开时展开该报告，关闭后只清报告参数', async (t) => {
  const { render, screen, waitFor, fireEvent, within, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = 'id=r-1&report_kind=summary&job_id=job-9';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<ReportsPage />);

  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /合成综合报告/));

  const closeButtons = within(screen.getByRole('dialog')).getAllByRole('button', { name: '关闭' });
  fireEvent.click(closeButtons[closeButtons.length - 1]);
  await waitFor(() => assert.deepEqual(replaced, ['/med-cases/reports?job_id=job-9']));
});

test('点击查看也把报告id和类型写进地址栏', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = '';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<ReportsPage />);

  await waitFor(() => assert.ok(screen.getByRole('button', { name: '查看' })));
  fireEvent.click(screen.getByRole('button', { name: '查看' }));

  await waitFor(() => assert.deepEqual(replaced, ['/med-cases/reports?id=r-1&report_kind=summary']));
  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /合成综合报告/));
  // 列表行已经在手上，不再重复请求一次详情
  assert.equal(calls.filter((path) => path.startsWith('/api/v1/medcase-reports/r-1')).length, 1);
});
