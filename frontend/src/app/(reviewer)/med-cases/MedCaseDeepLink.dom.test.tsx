/**
 * ?id=<病案id> 深链：打开病历管理页后直接展开该病案的详情。
 * 只替换与本功能无关的取数与环境模块，其余渲染真实组件。
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {
  url: 'http://127.0.0.1/med-cases',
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
  usePathname: () => '/med-cases',
});
stub('next/link', {
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>{children}</a>
  ),
});
stub('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'u-1', role: 'member' } }) });
stub('@/components/layout/header', { Header: () => null });
stub('@/components/layout/main', { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
stub('@/components/medcases/MedcaseCategoryTree', {
  MedcaseCategoryTree: () => null,
  MedcaseCategorySelector: () => null,
});
stub('@/components/medcases/MedcaseAutoRead', {
  MedcaseReadStatus: () => null,
  medcaseReadError: () => '读入失败',
  medcaseReadFailure: () => '读入失败',
});
stub('@/components/medcases/BatchJobSubmitDialog', { BatchJobSubmitDialog: () => null });
stub('@/hooks/useMedcaseCategories', {
  useMedcaseCategories: () => ({ categories: [], loading: false, error: '', reload: () => {} }),
});

const ROW = {
  id: 'mc-1', userid: 'u-1', platform_user_id: null, instid: null,
  patient_code: 'P001', patient_name: '合成患者', visit_type: 1, visit_number: 'V1',
  visit_date: '2026-01-01', mc_code: 'MC001', note: null,
  created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
  can_edit: true, can_delete: true, category_ids: [],
  gender: '男', age: 40, department: '内科', diagnosis: '高血压',
  read_state: null,
};

const MedCasesPage = require('./page').default as () => React.ReactElement;

function fetchMock(calls: string[]) {
  return async (input: string | URL | Request) => {
    const url = new URL(String(input), 'http://127.0.0.1');
    calls.push(url.pathname);
    if (url.pathname === '/api/v1/medcases') {
      return Response.json({ success: true, data: { items: [ROW], total: 1 } });
    }
    if (url.pathname === '/api/v1/medcases/mc-1/workspace') {
      return Response.json({
        success: true,
        data: { medcase: ROW, summary: null, categories: [], record: { version_id: null, encounter_id: null, last_read_at: null } },
      });
    }
    if (url.pathname === '/api/v1/medcases/mc-1/clinical-details') {
      return Response.json({ success: true, data: { items: [], total: 0 } });
    }
    return Response.json({ success: true, data: { items: [], total: 0 } });
  };
}

test('带 ?id 打开时展开该病案详情，关闭后清掉参数', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = 'id=mc-1';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<MedCasesPage />);

  await waitFor(() => assert.ok(screen.getByText('合成患者')));
  await waitFor(() => assert.ok(calls.includes('/api/v1/medcases/mc-1/workspace')));
  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /病历详情/));
  assert.match(screen.getByRole('dialog').textContent ?? '', /合成患者/);

  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  await waitFor(() => assert.deepEqual(replaced, ['/med-cases']));
  await waitFor(() => assert.equal(screen.queryByRole('dialog'), null));
});

test('不带 ?id 时不额外拉取病案详情', async (t) => {
  const { render, screen, waitFor, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = '';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<MedCasesPage />);

  await waitFor(() => assert.ok(screen.getByText('合成患者')));
  assert.equal(calls.some((path) => path.endsWith('/workspace')), false);
  assert.equal(screen.queryByRole('dialog'), null);
});

test('点击详情也把病案id写进地址栏', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = '';
  replaced.length = 0;
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  render(<MedCasesPage />);

  await waitFor(() => assert.ok(screen.getByText('合成患者')));
  fireEvent.click(screen.getByRole('button', { name: '详情' }));

  await waitFor(() => assert.deepEqual(replaced, ['/med-cases?id=mc-1']));
  await waitFor(() => assert.match(screen.getByRole('dialog').textContent ?? '', /病历详情/));
  // 已有列表行就不再多拉一次详情
  assert.equal(calls.some((path) => path.endsWith('/workspace')), false);
});

test('换搜索条件后之前的勾选仍保留', async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  t.after(cleanup);
  search = '';
  const calls: string[] = [];
  t.mock.method(globalThis, 'fetch', fetchMock(calls));

  const view = render(<MedCasesPage />);
  await waitFor(() => assert.ok(screen.getByText('合成患者')));
  fireEvent.click(screen.getByRole('checkbox', { name: '选择病案 MC001' }));
  await waitFor(() => assert.ok(screen.getByText(/已选 1 个病案/)));
  const before = calls.filter((path) => path === '/api/v1/medcases').length;
  fireEvent.change(screen.getByPlaceholderText('请输入病案编码'), { target: { value: 'MC999' } });
  fireEvent.submit(view.container.querySelector('form')!);
  await waitFor(() => assert.ok(calls.filter((path) => path === '/api/v1/medcases').length > before));
  assert.ok(screen.getByText(/已选 1 个病案/), 'selection survives a new search');
});
