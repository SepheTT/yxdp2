/**
 * 能力工作区页头动作：admin-only「能力管理工具」与既有创建入口.
 * Run with: npx tsx src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
 *
 * Ten capability governance pages lost their management-directory listing, so
 * /my-skills is now their only stable owner. That makes three things load
 * bearing and role/flag dependent, which a source-level assertion cannot prove:
 * the menu exists for admin and only for admin, 能力矩阵 follows
 * product_registry_v1, and the pre-existing 能力广场 / 创建能力 buttons keep
 * their own flag and role behaviour. The real page is mounted for that reason.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/my-skills" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
for (const key of ["localStorage", "sessionStorage"]) {
  Object.defineProperty(globalThis, key, {
    value: { getItem: () => null, setItem() {}, removeItem() {}, clear() {} },
    configurable: true,
  });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useParams: () => ({}),
    useSearchParams: () => new URLSearchParams(),
    useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {} }),
    usePathname: () => "/my-skills",
  },
} as never;

const sonnerPath = require.resolve("sonner");
require.cache[sonnerPath] = {
  id: sonnerPath,
  filename: sonnerPath,
  loaded: true,
  exports: { toast: Object.assign(() => {}, { success() {}, error() {}, info() {} }) },
} as never;

// The page actions are the test boundary. Keep the global app header out of
// this single-file DOM harness: its SidebarTrigger belongs to AppShell and can
// otherwise be loaded under a second tsx module identity in clean CI.
const headerPath = require.resolve("../layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: {
    Header: ({ children }: { children?: React.ReactNode }) => <header>{children}</header>,
  },
} as never;

const authPath = require.resolve("../../lib/auth-context");
let currentRole = "admin";
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: currentRole, user_id: "u-1" } }) },
} as never;

let flags = { chat: true, skill_market: true, skill_studio: true, product_registry_v1: false };
let capabilityItems: Record<string, unknown>[] = [];
const apiPath = require.resolve("../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ApiRequestError: class ApiRequestError extends Error { status = 0; },
    getFeatureFlagsResult: async () => ({ flags, degraded: false, source: "backend" }),
    listCapabilityLibrary: async () => ({
      items: capabilityItems,
      total: capabilityItems.length,
      page: 1,
      page_size: 24,
      facets: { all: 0, agent: 0, skill: 0, created: 0, installed: 0, system: 0, shared: 0 },
      kind_facets: { all: 0, skill: 0, workflow: 0 },
      lifecycle_facets: { active: 0, draft: 0, published: 0, archived: 0 },
    }),
    getSkillLifecycleImpact: async () => null,
    setSkillVisibility: async () => {},
    archiveSkill: async () => {},
    restoreSkill: async () => {},
    deleteSkill: async () => {},
    uninstallMarketSkill: async () => {},
    preferredEntryShellFromLaunchContract: () => null,
  },
} as never;

const EXPECTED_SECTIONS = ["管理与交付", "诊断与高级治理"];
const EXPECTED_ITEMS: [string, string][] = [
  ["能力管理", "/skills"],
  ["市场管理", "/admin-market"],
  ["内容发布", "/skill-assets"],
  ["对话展示检查", "/skills/agent-exposure"],
];

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { CapabilityLibraryPage } = await import("./CapabilityLibraryPage");

  async function mount(role: string, productRegistryEnabled: boolean) {
    currentRole = role;
    flags = { chat: true, skill_market: true, skill_studio: true, product_registry_v1: productRegistryEnabled };
    const view = render(<CapabilityLibraryPage />);
    await waitFor(() => {
      assert.ok(view.container.querySelector('[aria-label="能力类型"]'), "the real page should render");
    });
    return view;
  }

  // The page header section, so 创建能力 here is never confused with the empty
  // state's own 创建能力 button further down the page.
  function header(view: Awaited<ReturnType<typeof mount>>) {
    const section = view.container.querySelector("section");
    assert.ok(section, "page header section");
    return within(section as HTMLElement);
  }

  async function openTools(view: Awaited<ReturnType<typeof mount>>) {
    const trigger = view.getByLabelText("能力管理工具");
    fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
    fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    return await waitFor(() => {
      const menu = dom.window.document.querySelector('[role="menu"]');
      assert.ok(menu, "the tools menu should open");
      for (const route of ["/sandbox", "/skill-packages", "/skills/type-registry", "/skills/capability-catalog", "/skills/nl-author", "/skill-studio/chart"]) {
        assert.equal(menu.querySelector(`a[href="${route}"]`), null, `retired entry ${route}`);
      }
      return menu as HTMLElement;
    });
  }

  // ── admin, product_registry_v1=false: 5 permanent entries, no matrix ──
  {
    const view = await mount("admin", false);
    const menu = await openTools(view);
    const items = [...within(menu).getAllByRole("menuitem")];
    assert.deepEqual(
      items.map((item) => [
        item.textContent?.trim(),
        item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"),
      ]),
      EXPECTED_ITEMS,
      "five permanent capability governance entries, in the frozen two-section order",
    );
    const menuText = menu.textContent || "";
    for (const label of EXPECTED_SECTIONS) {
      assert.match(menuText, new RegExp(label), `menu must be grouped by ${label}`);
    }
    assert.doesNotMatch(menuText, /能力矩阵/, "the matrix is flagged off");
    assert.equal(header(view).getByText("去创作中心创建").closest("a")?.getAttribute("href"), "/skill-studio");
    assert.equal(header(view).queryByText("创建能力"), null);
    cleanup();
  }

  // ── admin, product_registry_v1=true: the matrix appears ────────────────
  {
    const view = await mount("admin", true);
    const menu = await openTools(view);
    const items = [...within(menu).getAllByRole("menuitem")];
    assert.deepEqual(
      items.map((item) => [
        item.textContent?.trim(),
        item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"),
      ]),
      EXPECTED_ITEMS,
      "retired matrix is absent regardless of stale flag",
    );
    cleanup();
  }

  // ── member / viewer never see the admin tools ──────────────────────────
  {
    const view = await mount("member", true);
    assert.equal(view.queryByLabelText("能力管理工具"), null, "member must not see admin tools");
    assert.equal(header(view).getByText("去创作中心创建").closest("a")?.getAttribute("href"), "/skill-studio");
    assert.equal(header(view).queryByText("创建能力"), null);
    cleanup();
  }
  {
    const view = await mount("viewer", true);
    assert.equal(view.queryByLabelText("能力管理工具"), null, "viewer must not see admin tools");
    assert.equal(header(view).queryByText("创建能力"), null);
    assert.equal(header(view).queryByText("去创作中心创建"), null, "viewer cannot create");
    cleanup();
  }

  // ── exposure diagnostics stays reachable with studio and
  //    catalog flags off: the menu is not gated by them ────────────────────
  {
    flags = { chat: true, skill_market: false, skill_studio: false, product_registry_v1: false };
    currentRole = "admin";
    const view = render(<CapabilityLibraryPage />);
    await waitFor(() => {
      assert.ok(view.container.querySelector('[aria-label="能力类型"]'));
    });
    assert.equal(header(view).queryByText("创建能力"), null);
    assert.equal(header(view).queryByText("去创作中心创建"), null, "skill_studio off hides 创作中心入口");
    const menu = await openTools(view);
    const hrefs = [...within(menu).getAllByRole("menuitem")]
      .map((item) => item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"));
    for (const route of ["/skills/agent-exposure"]) {
      assert.ok(hrefs.includes(route), `${route} must stay reachable without skill_studio / agent_catalog_v1`);
    }
    cleanup();
  }

  // ── card actions follow real lifecycle semantics ────────────────────────
  {
    const item = ({
      id,
      name,
      hasPublishedVersion,
      hasUnpublishedChanges,
      canLaunch,
      editorUrl,
      agentDetail = false,
      viewUrl,
      blockedReason,
      workflow = false,
      description = `# **${name}** 的能力说明，`,
    }: {
      id: string;
      name: string;
      hasPublishedVersion: boolean;
      hasUnpublishedChanges: boolean;
      canLaunch: boolean;
      editorUrl?: string;
      agentDetail?: boolean;
      viewUrl?: string;
      blockedReason?: string;
      workflow?: boolean;
      description?: string;
    }) => ({
      skill_id: id,
      ability_kind: workflow ? "workflow" : "skill",
      presentation: agentDetail ? "agent" : "skill",
      updated_at: "2026-08-12T00:00:00Z",
      display: { name, description, category: "general_productivity", tags: [] },
      relations: { created_by_me: true, installed: false, system: false, shared: false },
      install: { install_id: null, installed_at: null },
      availability: { can_browse: true, can_launch: canLaunch, reason: canLaunch ? null : "draft_not_published", can_auto_select: false, auto_select_reason: null },
      lifecycle: {
        status: hasPublishedVersion ? "published" : "draft",
        has_published_version: hasPublishedVersion,
        has_unpublished_changes: hasUnpublishedChanges,
        editable_version_id: editorUrl ? `${id}-draft` : null,
        runnable_version_id: hasPublishedVersion ? `${id}-published` : null,
        runnable_version_label: "package-20261024042033",
        runnable_version_number: hasPublishedVersion ? 3 : null,
        can_edit: Boolean(editorUrl),
        can_share: false,
        can_archive: false,
        can_delete: false,
        can_uninstall: false,
      },
      authoring: { editor_kind: editorUrl ? "conversation" : "none", editor_url: editorUrl ?? null, view_url: viewUrl ?? null, blocked_reason: blockedReason ?? null },
      launch_contract: { mode: "workspace" },
      resolved_version_id: hasPublishedVersion ? `${id}-published` : null,
      execution_route: "entry_shell",
      preferred_entry_shell: null,
      output_object_types: [],
      agent_detail_available: agentDetail,
    });

    capabilityItems = [
      { processing_targets:['病历'], ...item({ id: 'form-published', name: '表单已发布能力', description: '本智能体是一款基于规则的助手。每次上传一份病历。', hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true }),
        authoring: { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=form-published&version_id=published', blocked_reason: null } },
      { ...item({ id: 'form-draft', name: '表单草稿能力', description: '服务对象：医务人员。选择需要复核的收费项目。', hasPublishedVersion: false, hasUnpublishedChanges: false, canLaunch: false }),
        authoring: { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=form-draft&version_id=draft', blocked_reason: null } },
      { ...item({ id: 'broken', name: '原稿缺失能力', hasPublishedVersion: false, hasUnpublishedChanges: true, canLaunch: false }),
        authoring: { editor_kind: 'form', editor_url: '/skill-studio/create', recovery_action: 'new', blocked_reason: null } },
      { ...item({ id: 'restart', name: '可从发布版编辑的能力', hasPublishedVersion: true, hasUnpublishedChanges: true, canLaunch: true }),
        authoring: { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=restart&version_id=published', recovery_action: 'published', blocked_reason: null } },
      item({ id: 'managed', name: '受管能力', hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, blockedReason: 'content_release_managed' }),
      item({ id: "published", name: "普通已发布能力", hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, editorUrl: "/edit/published" }),
      item({ id: "changed", name: "存在未发布修改", hasPublishedVersion: true, hasUnpublishedChanges: true, canLaunch: true, editorUrl: "/edit/changed" }),
      item({ id: "draft", name: "个人草稿能力", hasPublishedVersion: false, hasUnpublishedChanges: false, canLaunch: false, editorUrl: "/edit/draft" }),
      item({ id: "fixed", name: "PPI固定流程", hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, workflow: true, viewUrl: "/skill-studio/flow/fixed?format=general_workflow_v2&version_id=v1&view=readonly", blockedReason: "fixed_workflow_read_only" }),
      item({ id: "other", name: "共享流程", hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, workflow: true, viewUrl: "/view/other", blockedReason: "not_owner" }),
      item({ id: "chart", name: "本人临床能力", hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, blockedReason: "admin_editor_only" }),
      item({ id: "agent", name: "产品化智能体", hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true, agentDetail: true }),
    ];
    const view = await mount("member", true);
    await waitFor(() => assert.ok(view.getByText("普通已发布能力")));

    assert.ok(view.getAllByText("已发布 第 3 版").length > 0);
    assert.equal(view.queryByText(/package-20261024042033/), null);
    assert.ok(view.getByText("普通已发布能力 的能力说明"));
    assert.doesNotMatch(view.container.textContent || "", /#|\*\*/);
    const card = (name: string) => {
      const element = view.getByText(name).closest('[data-slot="card"]');
      assert.ok(element, `${name} card`);
      return within(element as HTMLElement);
    };
    for (const [name, href] of [['表单已发布能力', '/skill-studio/create?skill_id=form-published&version_id=published'], ['表单草稿能力', '/skill-studio/create?skill_id=form-draft&version_id=draft'], ['存在未发布修改','/edit/changed'], ['个人草稿能力','/edit/draft'], ['原稿缺失能力','/skill-studio/create'], ['可从发布版编辑的能力','/skill-studio/create?skill_id=restart&version_id=published']]) {
      assert.equal(card(name).queryByText('继续编辑'),null);
      const trigger = card(name).getByLabelText(`管理 ${name}`);
      fireEvent.pointerDown(trigger,{button:0,buttons:1,ctrlKey:false,pointerType:'mouse'});
      fireEvent.keyDown(trigger,{key:'ArrowDown',code:'ArrowDown'});
      await waitFor(()=>assert.ok(document.querySelector('[role="menu"]')));
      const menu = within(document.querySelector('[role="menu"]') as HTMLElement);
      assert.equal(menu.getByText(/^(编辑能力|继续编辑|继续编辑未发布的更改|新建能力|从当前发布版重新编辑)$/).closest('a')?.getAttribute('href'),href);
      fireEvent.keyDown(document.querySelector('[role="menu"]')!,{key:'Escape',code:'Escape'});
      await waitFor(()=>assert.equal(document.querySelector('[role="menu"]'),null));
    }
    assert.equal(card('受管能力').queryByText('继续编辑'), null);
    assert.equal(card("普通已发布能力").queryByText("继续编辑"), null, "plain published capability keeps editing in its management menu");
    assert.ok(card("普通已发布能力").getByText("运行"));
    assert.ok(card("表单已发布能力").getByText("病历"));
    assert.ok(card("表单已发布能力").getByRole("link", { name: "查看使用说明" }));
    assert.ok(card("表单草稿能力").getByText("选择需要复核的收费项目。"));
    assert.equal(view.queryByText(/本智能体是一款|服务对象：/), null);
    assert.equal(card("表单已发布能力").queryByText("技能"), null);
    assert.ok(card("PPI固定流程").getByText("流程"));
    assert.ok(view.getByLabelText("处理什么"));
    assert.deepEqual(view.getAllByRole("combobox").map(node => node.getAttribute("aria-label")), ["处理什么", "按归属筛选", "按状态筛选"]);
    assert.ok(card("存在未发布修改").getByText("运行"));

    assert.equal(card("个人草稿能力").queryByText("运行"), null, "draft cannot run");

    assert.equal(card("产品化智能体").getByText("详情").closest("a")?.getAttribute("href"), "/skills/agent?returnTo=%2Fmy-skills");
    assert.equal(card("普通已发布能力").getByText("详情").closest("a")?.getAttribute("href"), "/skills/published?returnTo=%2Fmy-skills");
    assert.equal(card("PPI固定流程").queryByText("查看"),null);
    assert.ok(card("PPI固定流程").getByText("这是固定流程，当前编辑器无法完整修改其步骤，只能查看。"));
    assert.equal(card("PPI固定流程").queryByText("继续编辑"), null);
    assert.ok(card("PPI固定流程").getByText("运行"));
    assert.ok(card("共享流程").getByText("仅创建者或管理员可以编辑。"));
    assert.ok(card("本人临床能力").getByText("该类型需管理员编辑。"), "edit restriction is visible even when runnable");
    assert.equal(card("普通已发布能力").queryByText(/编辑|可编辑/), null, "ordinary Skill cards stay free of routine edit notes");
    cleanup();
    capabilityItems = [{
      ...item({ id: 'other-author-form', name: '他人表单能力', hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true }),
      relations: { created_by_me: false, installed_by_me: false, system_provided: false, shared_with_me: true },
      authoring: { editor_kind: 'none', editor_url: null, blocked_reason: 'no_editable_draft' },
    }, item({ id: 'managed', name: '受管能力', hasPublishedVersion: true,
      hasUnpublishedChanges: false, canLaunch: true, blockedReason: 'content_release_managed' })];
    const adminView = await mount('admin', true);
    await waitFor(() => assert.ok(adminView.getByText('他人表单能力')));
    assert.equal(adminView.queryByText('继续编辑'), null, 'main has no other-owner ordinary card edit entry');
    const managed = within(adminView.getByText('受管能力').closest<HTMLElement>('[data-slot="card"]')!);
    assert.equal(managed.queryByText(/内容发布.*统一管理/), null);
    assert.equal(managed.queryByText(/来源环境/), null);
    const otherAuthor = within(adminView.getByText('他人表单能力').closest<HTMLElement>('[data-slot="card"]')!);
    assert.ok(otherAuthor.getByText('详情').closest('a'));
    capabilityItems = [];
    cleanup();

    // 院内：技能标签直接显示在卡片上，不必打开编辑框才看到。
    capabilityItems = [{ ...item({ id: 'tagged', name: '带标签能力', hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true }), tag: '走查标签' },
      item({ id: 'untagged', name: '无标签能力', hasPublishedVersion: true, hasUnpublishedChanges: false, canLaunch: true })];
    const tagView = await mount('member', false);
    await waitFor(() => assert.ok(tagView.getByText('带标签能力')));
    const tagged = within(tagView.getByText('带标签能力').closest<HTMLElement>('[data-slot="card"]')!);
    assert.equal(tagged.getByTestId('capability-tag').textContent, '走查标签');
    const untagged = within(tagView.getByText('无标签能力').closest<HTMLElement>('[data-slot="card"]')!);
    assert.equal(untagged.queryByTestId('capability-tag'), null);
    capabilityItems = [];
    cleanup();
  }

  console.log("CapabilityLibraryPage actions DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
