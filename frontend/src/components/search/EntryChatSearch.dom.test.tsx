import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/chat/synthetic' });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  MutationObserver: dom.window.MutationObserver, getComputedStyle: dom.window.getComputedStyle.bind(dom.window) }))
  Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
function mock(path: string, exports: object) { const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never; }
let mode = 'normal';
const calls: unknown[][] = [], navigations: string[] = [];
const result = { session_id: 'old', title: '历史任务', user_id: 'owner', status: 'active', message_count: 1,
  created_at: '2026-01-01', updated_at: '2026-01-01', matched_message_id: 'hit:1',
  match_snippet: '合成关键词出现在正文 <script>hello</script>', matched_at: '2026-10-14T00:00:00Z' };
const longSnippet = ([...('## 1. 原文说明\n先核对**合成关键词**。' + '逐项查看材料上的记录和时间。'.repeat(20))]
  .slice(0, 200).join(''));
mock('@/lib/api', { listChatSessions: async (...args: unknown[]) => {
  calls.push(args);
  if (mode === 'failure') throw new Error('搜索超时，请使用更具体的关键词');
  if (mode === 'denied') throw new Error('无权访问此会话');
  if (mode === 'network') throw new TypeError('Failed to fetch');
  return { items: mode === 'empty' ? [] : [mode === 'long' ? { ...result, match_snippet: longSnippet } : result], total: 1 };
}, getFeatureFlagsResult: async () => ({ flags: { chat: true } }), listLibraryFiles: async () => ({ items: [] }),
  listCapabilityLibrary: async ({ q }: any) => ({ items: q === 'alias-only' ? [{
    skill_id: 'sample-a', display: { name: '合成能力', category: 'general' }, presentation: 'skill',
  }] : [] }) });
const syntheticUser = { user_id: 'owner', role: 'member', access_profile: 'standard' };
mock('@/lib/auth-context', { useAuth: () => ({ user: syntheticUser }) });
mock('next/navigation', { usePathname: () => '/chat/synthetic', useRouter: () => ({ push: (href: string) => navigations.push(href) }) });
mock('@/components/ui/command', {
  Command: ({ shouldFilter, children }: any) => <div data-filter={String(shouldFilter)}>{children}</div>,
  CommandInput: ({ value, onValueChange }: any) => <input aria-label="搜索" value={value} onChange={e => onValueChange(e.target.value)} />,
  CommandList: ({ children }: any) => <div>{children}</div>, CommandGroup: ({ children }: any) => <div>{children}</div>,
  CommandItem: ({ children, onSelect, disabled }: any) => <button disabled={disabled} onClick={onSelect}>{children}</button>,
  CommandSeparator: () => null, CommandShortcut: ({ children }: any) => <span>{children}</span>,
});
mock('@/components/ui/dialog', {
  Dialog: ({ open, children }: any) => open ? <div>{children}</div> : null,
  DialogContent: ({ children }: any) => <div>{children}</div>,
  DialogTitle: () => null, DialogDescription: () => null,
});
const { render, waitFor, cleanup, fireEvent, act } = require('@testing-library/react') as typeof import('@testing-library/react');
const { useChatSessionSearch } = require('./useChatSessionSearch');
const { useUnifiedSearch } = require('./useUnifiedSearch');
const { ChatSearchMatch, getChatSearchHref, SearchHighlight } = require('./chat-search-result');
const { GlobalSearchCommand } = require('./GlobalSearchCommand');
function SidebarSearchHarness({ query }: { query: string }) {
  const search = useChatSessionSearch(query);
  return <div>{search.loading ? <p>搜索中</p> : search.error ? <p role="alert">{search.error}</p> : search.items.map((item: any) =>
    <a key={item.session_id} href={getChatSearchHref(item)}>{item.title}<ChatSearchMatch session={item} query={query} /></a>)}
    <button onClick={search.retry}>重试</button></div>;
}
function UnifiedHarness() {
  const { chatBucket, firstHref } = useUnifiedSearch('合成关键词', { debounceMs: 0 });
  return <div>{chatBucket.error ? <p role="alert">{chatBucket.error}</p> : chatBucket.items.map((item: any) =>
    <a key={item.session_id} href={firstHref ?? ''}><ChatSearchMatch session={item} query="合成关键词" /></a>)}</div>;
}

test('sidebar queries server full body and renders escaped highlight, timestamp and message link', async () => {
  mode = 'normal'; calls.length = 0;
  const view = render(<SidebarSearchHarness query="合成关键词" />);
  await waitFor(() => assert.ok(view.getByRole('link')));
  assert.deepEqual(calls[0], [50, 0, '合成关键词']);
  assert.equal(view.getByRole('link').getAttribute('href'), '/chat/old#message-hit%3A1');
  assert.equal(view.container.querySelector('mark')?.textContent, '合成关键词');
  assert.equal(view.container.querySelector('script'), null);
  assert.equal(view.container.querySelector('time')?.getAttribute('datetime'), result.matched_at);
  cleanup();
});

test('sidebar failure and permission denial clear results and retry uses same server scope', async () => {
  for (mode of ['failure', 'denied', 'network']) {
    const view = render(<SidebarSearchHarness query="合成关键词" />);
    await waitFor(() => assert.ok(view.getByRole('alert')));
    assert.equal(view.queryByRole('link'), null);
    mode = 'normal'; fireEvent.click(view.getByRole('button', { name: '重试' }));
    await waitFor(() => assert.ok(view.getByRole('link'))); cleanup();
  }
});

test('sidebar cancels obsolete query and empty input never calls server', async () => {
  mode = 'normal'; calls.length = 0;
  const view = render(<SidebarSearchHarness query="旧词" />);
  view.rerender(<SidebarSearchHarness query="合成关键词" />);
  await waitFor(() => assert.ok(view.getByRole('link')));
  assert.equal(calls.some(args => args[2] === '旧词'), false);
  view.rerender(<SidebarSearchHarness query="" />);
  await waitFor(() => assert.equal(view.queryByRole('link'), null)); cleanup();
});

test('unified search uses server matches outside titles and same locator; shows errors and permission denial', async () => {
  for (mode of ['normal', 'failure', 'denied', 'network']) {
    calls.length = 0; const view = render(<UnifiedHarness />);
    if (mode === 'normal') await waitFor(() => assert.equal(view.getByRole('link').getAttribute('href'), '/chat/old#message-hit%3A1'));
    else await waitFor(() => assert.ok(view.getByRole('alert')));
    assert.deepEqual(calls[0], [5, 0, '合成关键词']); cleanup();
  }
});

test('global command body-only result stays selectable and errors remain visible', async () => {
  for (mode of ['normal', 'failure', 'denied', 'network']) {
    const view = render(<GlobalSearchCommand />);
    act(() => window.dispatchEvent(new window.CustomEvent('yxdp2:open-global-search')));
    // Use the exported event so its existing contract remains authoritative.
    if (!view.queryByLabelText('搜索')) {
      const { OPEN_GLOBAL_SEARCH_EVENT } = require('./global-search-events');
      act(() => window.dispatchEvent(new window.CustomEvent(OPEN_GLOBAL_SEARCH_EVENT)));
    }
    fireEvent.change(view.getByLabelText('搜索'), { target: { value: '合成关键词' } });
    if (mode === 'normal') {
      const button = await view.findByRole('button', { name: /历史任务/ });
      fireEvent.click(button); assert.equal(navigations.at(-1), '/chat/old#message-hit%3A1');
    } else await waitFor(() => assert.ok(view.getByText(mode === 'failure' ? '搜索超时，请使用更具体的关键词' : mode === 'network' ? '搜索失败，请稍后重试' : '无权访问此会话')));
    cleanup();
  }
});

test('alias-only capability leads the dialog results without secondary filtering', async () => {
  mode = 'normal';
  const view = render(<GlobalSearchCommand />);
  const { OPEN_GLOBAL_SEARCH_EVENT } = require('./global-search-events');
  act(() => window.dispatchEvent(new window.CustomEvent(OPEN_GLOBAL_SEARCH_EVENT)));
  fireEvent.change(view.getByLabelText('搜索'), { target: { value: 'alias-only' } });
  const ability = await view.findByRole('button', { name: '合成能力' });
  assert.equal(view.getAllByRole('button')[0], ability);
  assert.equal(view.container.querySelector('[data-filter]')?.getAttribute('data-filter'), 'false');
  assert.equal(view.queryByText('general'), null);
  cleanup();
});

test('search strips formatting and citation runs while preserving verification notices and literal codes', () => {
  const snippet = '**1. 检查说明**\n维生素 B1 与第 11 条。[S1][S2]';
  const view = render(<ChatSearchMatch session={{...result,match_snippet:snippet}} query="B1" />);
  assert.match(view.container.textContent!, /检查说明.*维生素 B1 与第 11 条/);
  assert.doesNotMatch(view.container.textContent!, /\*\*|1\. 检查|\[S1\]/);
  assert.equal(view.container.querySelector('mark')?.textContent,'B1');
  view.rerender(<ChatSearchMatch session={{...result,match_snippet:'【未经核实：不能发布这句话'}} query="内容" />);
  assert.ok(view.getByText('部分内容需核对，打开对话查看原因。'));
  assert.doesNotMatch(view.container.textContent!, /不能发布/);
  view.rerender(<ChatSearchMatch session={{...result,match_snippet:'条款代号 [S1] 与 `[S1][S2]`'}} query="代号" />);
  assert.match(view.container.textContent!, /条款代号 \[S1\] 与 \[S1\]\[S2\]/);
  cleanup();
});

test('200-character body windows keep readable Markdown text and highlights across search surfaces', async () => {
  mode = 'long';
  assert.equal([...longSnippet].length, 200);
  try {
    for (const surface of [<SidebarSearchHarness query="合成关键词" />, <UnifiedHarness />, <GlobalSearchCommand />]) {
      const view = render(surface);
      if (surface.type === GlobalSearchCommand) {
        const { OPEN_GLOBAL_SEARCH_EVENT } = require('./global-search-events');
        act(() => window.dispatchEvent(new window.CustomEvent(OPEN_GLOBAL_SEARCH_EVENT)));
        fireEvent.change(view.getByLabelText('搜索'), { target: { value: '合成关键词' } });
      }
      await waitFor(() => assert.equal(view.container.querySelector('mark')?.textContent, '合成关键词'));
      assert.match(view.container.textContent!, /原文说明 先核对合成关键词。逐项查看材料/);
      assert.doesNotMatch(view.container.textContent!, /##|\*\*|1\. 原文说明|打开对话查看原文/);
      cleanup();
    }
  } finally {
    cleanup();
    mode = 'normal';
  }
});

test('search offers the original for clipped references, warning boundaries and empty excerpts', () => {
  const view = render(<ChatSearchMatch session={result} query="材料" />);
  try {
    for (const snippet of ['材料说明 [S', '材料说明 [S12', 'S12] 材料说明', '说明【部分内容未经', '---']) {
      view.rerender(<ChatSearchMatch session={{ ...result, match_snippet: snippet }} query="材料" />);
      assert.ok(view.getByText('打开对话查看原文。'), snippet);
      assert.equal(view.container.querySelector('mark'), null);
    }
    view.rerender(<ChatSearchMatch session={{ ...result, match_snippet: '[S1][S2]' }} query="S1" />);
    assert.ok(view.getByText('打开对话查看出处。'));
  } finally {
    cleanup();
  }
});

test('literal search highlighting handles regex characters, repeated case and safe fallback href', () => {
  const view = render(<SearchHighlight text="A_B a_b .* <b>" query="a_b" />);
  assert.equal(view.container.querySelectorAll('mark').length, 2);
  assert.equal(getChatSearchHref({ ...result, matched_message_id: null }), '/chat/old'); cleanup();
});


test('search refreshes on existing session update and invalidation events instead of keeping deleted hits', async () => {
  mode = 'normal'; calls.length = 0;
  const view = render(<SidebarSearchHarness query="合成关键词" />);
  await waitFor(() => assert.ok(view.getByRole('link')));
  const { CHAT_SESSION_LIST_INVALIDATED_EVENT, CHAT_SESSION_UPDATED_EVENT } = require('@/components/chat/chat-session-events');
  mode = 'empty';
  act(() => window.dispatchEvent(new window.Event(CHAT_SESSION_LIST_INVALIDATED_EVENT)));
  await waitFor(() => assert.ok(calls.length >= 2));
  await waitFor(() => assert.equal(view.queryByRole('link'), null));
  mode = 'normal';
  act(() => window.dispatchEvent(new window.Event(CHAT_SESSION_UPDATED_EVENT)));
  await waitFor(() => assert.ok(view.getByRole('link')));
  cleanup();
});
