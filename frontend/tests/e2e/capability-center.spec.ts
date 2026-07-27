import { expect, test, type Page, type Route } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { loadE2EEnv } from "./test-env";

const env = loadE2EEnv(process.cwd());
const screenshotDir = resolve(process.cwd(), "../tasks/capability-center-screenshots");
mkdirSync(screenshotDir, { recursive: true });

const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id",
  "Access-Control-Allow-Methods": "GET,POST,PATCH,DELETE,OPTIONS",
};

function envelope<T>(data: T) {
  return { success: true, data, error: null };
}

async function json(route: Route, payload: unknown, status = 200) {
  if (route.request().method() === "OPTIONS") {
    await route.fulfill({ status: 204, headers: corsHeaders });
    return;
  }
  await route.fulfill({
    status,
    headers: { ...corsHeaders, "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

type Role = "admin" | "member" | "viewer";

function launchContract(mode: "chat" | "job", runnerScope: "general" | "case" = "general") {
  return {
    contract_schema_version: "v2",
    mode,
    entry_label: mode === "chat" ? "开始对话" : "开始运行",
    result_surface: mode === "chat" ? "chat_session" : "review_detail",
    supports_inline_edit: false,
    export_formats: ["markdown", "pdf"],
    history_mode: mode === "chat" ? "session" : "runs",
    runner_scope: runnerScope,
    accepts_file_types: ["pdf"],
    requires_upload: mode === "job",
    needs_kb_docs: false,
    needs_rule_assets: false,
  };
}

function libraryItem(options: {
  id: string;
  name: string;
  presentation: "agent" | "skill";
  relation: "installed" | "system" | "shared";
  canLaunch: boolean;
  mode?: "chat" | "job";
}) {
  return {
    skill_id: options.id,
    presentation: options.presentation,
    display: {
      name: options.name,
      description: options.presentation === "agent" ? "用于处方质控的智能体展示" : "无需 Agent Profile 的普通技能",
      category: options.presentation === "agent" ? "clinical_quality" : "general",
      tags: options.presentation === "agent" ? ["质控"] : ["通用"],
    },
    relations: {
      created_by_me: false,
      installed: options.relation === "installed",
      system: options.relation === "system",
      shared: options.relation === "shared",
    },
    install: {
      install_id: options.relation === "installed" ? `install-${options.id}` : null,
      installed_at: options.relation === "installed" ? "2026-07-20T08:00:00Z" : null,
    },
    availability: {
      can_browse: true,
      can_launch: options.canLaunch,
      reason: options.canLaunch ? null : "viewer_browse_only",
    },
    lifecycle: {
      status: "published",
      can_edit: false,
      can_share: false,
      can_archive: false,
      can_delete: false,
      can_uninstall: options.relation === "installed" && options.canLaunch,
    },
    launch_contract: launchContract(options.mode ?? "chat"),
    entry_shell_policy: "auto",
    preferred_entry_shell: options.mode === "job" ? "professional_run" : "skill_chat",
    output_object_types: options.mode === "job" ? ["finding"] : ["message"],
    agent_detail_available: options.presentation === "agent",
  };
}

function ownerLibraryItem() {
  return {
    ...libraryItem({
      id: "owner-skill",
      name: "我的发布技能",
      presentation: "skill",
      relation: "shared",
      canLaunch: true,
      mode: "chat",
    }),
    relations: { created_by_me: true, installed: false, system: false, shared: false },
    lifecycle: {
      status: "published",
      can_edit: true,
      can_share: true,
      can_archive: true,
      can_delete: true,
      can_uninstall: false,
    },
  };
}

function agentDetail(canLaunch: boolean) {
  return {
    agent_key: "agent-skill",
    profile: {
      schema_version: "agent_product_profile_v1",
      agent_enabled: true,
      display_name: "处方质控智能体",
      short_description: "用于处方质控的智能体展示",
      use_cases: ["复核处方问题", "生成可审计结论"],
      product_category: "clinical_quality",
      tags: ["质控", "药师复核"],
    },
    distribution_scope: "user",
    relations: { created_by_me: false, installed: true, system: false, shared: false },
    availability: { can_browse: true, can_launch: canLaunch, mode: canLaunch ? "launch" : "browse_only" },
    launch_contract: launchContract("job"),
    entry_shell_policy: "auto",
    output_object_types: ["finding"],
    operations: { resolved_version_id: "version-agent-1", relationship: "user_install" },
  };
}

async function mockProduct(page: Page, options: {
  role?: Role;
  accessProfile?: "standard" | "chat_first";
  agentFlag?: boolean;
  agentCount?: number;
  includeOwner?: boolean;
} = {}) {
  const role = options.role ?? "member";
  const accessProfile = options.accessProfile ?? "standard";
  const agentFlag = options.agentFlag ?? true;
  let installed = true;

  await page.route(`${env.apiBaseUrl}/auth/me`, (route) => json(route, envelope({
    user_id: `${role}-1`,
    username: role,
    display_name: role === "admin" ? "管理员" : role === "member" ? "药师成员" : "只读用户",
    role,
    access_profile: accessProfile,
    department: null,
    is_department_head: false,
    is_clinical_reviewer: false,
  })));
  await page.route(`${env.apiBaseUrl}/branding`, (route) => json(route, envelope({ app_name: "MedAI OS" })));
  await page.route(`${env.apiBaseUrl}/features`, (route) => json(route, {
    chat: true,
    product_shell_v1: true,
    agent_catalog_v1: agentFlag,
    skill_market: true,
    skill_studio: true,
    product_registry_v1: true,
  }));
  await page.route(`${env.apiBaseUrl}/market/installs/**`, async (route) => {
    if (route.request().method() === "DELETE") installed = false;
    await json(route, envelope({ ok: true }));
  });
  const chatSession = {
    session_id: "chat-first-session",
    title: "新对话",
    message_count: 0,
    created_at: "2026-07-20T08:00:00Z",
    updated_at: "2026-07-20T08:00:00Z",
    default_skill_id: null,
    default_skill_name: null,
    default_skill_status: null,
  };
  await page.route(`${env.apiBaseUrl}/chat/sessions**`, async (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") {
      await json(route, chatSession);
    } else if (pathname.endsWith(chatSession.session_id)) {
      await json(route, { ...chatSession, messages: [], server_now: "2026-07-20T08:00:00Z" });
    } else {
      await json(route, { items: [chatSession], total: 1 });
    }
  });
  await page.route(`${env.apiBaseUrl}/chat/models`, (route) => json(route, []));
  await page.route(`${env.apiBaseUrl}/document-distillation/documents**`, (route) => json(route, envelope({ documents: [] })));
  await page.route(`${env.apiBaseUrl}/agents/agent-skill`, (route) => json(route, envelope(agentDetail(role !== "viewer"))));
  await page.route(`${env.apiBaseUrl}/capability-library**`, async (route) => {
    const requestUrl = new URL(route.request().url());
    const canLaunch = role !== "viewer";
    const items = [
      ...(options.includeOwner && role !== "viewer" ? [ownerLibraryItem()] : []),
      ...(installed && role !== "viewer" && options.agentCount !== 0 ? [libraryItem({
        id: "agent-skill",
        name: "处方质控智能体",
        presentation: "agent",
        relation: "installed",
        canLaunch,
        mode: "job",
      })] : []),
      libraryItem({ id: "shared-skill", name: "共享问答技能", presentation: "skill", relation: "shared", canLaunch, mode: "chat" }),
      libraryItem({ id: "system-skill", name: "系统病例技能", presentation: "skill", relation: "system", canLaunch, mode: "job" }),
    ];
    const q = (requestUrl.searchParams.get("q") ?? "").toLowerCase();
    const presentation = requestUrl.searchParams.get("presentation") ?? "all";
    const relation = requestUrl.searchParams.get("relation") ?? "all";
    const category = requestUrl.searchParams.get("category") ?? "";
    const filtered = items.filter((item) => (
      (presentation === "all" || item.presentation === presentation)
      && (relation === "all" || item.relations[relation === "created" ? "created_by_me" : relation as "installed" | "system" | "shared"])
      && (!category || item.display.category === category)
      && (!q || `${item.display.name} ${item.display.description}`.toLowerCase().includes(q))
    ));
    await json(route, envelope({
      items: filtered,
      facets: {
        all: items.length,
        agent: items.filter((item) => item.presentation === "agent").length,
        skill: items.filter((item) => item.presentation === "skill").length,
        created: items.filter((item) => item.relations.created_by_me).length,
        installed: items.filter((item) => item.relations.installed).length,
        system: items.filter((item) => item.relations.system).length,
        shared: items.filter((item) => item.relations.shared).length,
      },
      page: Number(requestUrl.searchParams.get("page") ?? "1"),
      page_size: 24,
      total: filtered.length,
    }));
  });
}

test("member sees deduplicated Agent and Skill cards and both reuse Skill launch routes", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills");
  await expect(page.getByRole("heading", { name: "我的能力" })).toBeVisible();
  await expect(page.getByText("处方质控智能体", { exact: true })).toHaveCount(1);
  await expect(page.getByText("共享问答技能", { exact: true })).toHaveCount(1);
  await expect(page.getByRole("link", { name: "开始使用" }).nth(0)).toHaveAttribute("href", "/skills/agent-skill/run");
  await expect(page.getByRole("link", { name: "开始使用" }).nth(1)).toHaveAttribute("href", "/skills/shared-skill/chat");
});

test("member keeps create and owner lifecycle entry points in the unified center", async ({ page }) => {
  await mockProduct(page, { includeOwner: true });
  await page.goto("/my-skills?relation=created");
  await expect(page.getByText("我的发布技能", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "创建能力" }).first()).toBeVisible();
  await page.getByRole("button", { name: "管理 我的发布技能" }).click();
  await expect(page.getByRole("menuitem", { name: "编辑" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "分享" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "归档" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "删除" })).toBeVisible();
});

test("Agent zero does not hide ordinary Skills", async ({ page }) => {
  await mockProduct(page, { agentCount: 0 });
  await page.goto("/my-skills");
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await expect(page.getByText("系统病例技能", { exact: true })).toBeVisible();
  await expect(page.getByText("处方质控智能体", { exact: true })).toHaveCount(0);
});

test("presentation, relation, search and category filters are URL-backed", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills?presentation=skill&relation=shared&q=%E5%85%B1%E4%BA%AB&category=general");
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await expect(page.getByText("处方质控智能体", { exact: true })).toHaveCount(0);
  // The duplicated 「按展示类型筛选」 Select was removed; the 全部 / 智能体 / 技能
  // buttons are now the only 展示类型 entry and write the same presentation query.
  await page.getByRole("button", { name: "智能体：1 个能力" }).click();
  await expect(page).toHaveURL(/presentation=agent/);
});

test("summary filters expose their selected state and a direct return to all capabilities", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills?presentation=skill&relation=shared");
  await expect(page.getByRole("button", { name: "技能：2 个能力" })).toHaveAttribute("aria-pressed", "true");
  // 已共享 is no longer a standalone summary button: it lives in the relation
  // Select, which must still show both the selected value and its facets count.
  await expect(page.getByLabel("按关系筛选")).toContainText("已共享");
  await expect(page.getByLabel("按关系筛选")).toContainText("1");
  await expect(page.getByRole("status", { name: "当前能力筛选" })).toContainText("技能");
  await expect(page.getByRole("status", { name: "当前能力筛选" })).toContainText("已共享");
  await page.screenshot({ path: resolve(screenshotDir, "my-skills-filtered-1280.png"), fullPage: true });
  await page.getByRole("button", { name: "清除筛选，查看全部能力" }).click();
  await expect(page).toHaveURL(/\/my-skills$/);
  await expect(page.getByRole("button", { name: "全部：3 个能力" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("按关系筛选")).toContainText("全部关系");
  await expect(page.getByRole("status", { name: "当前能力筛选" })).toHaveCount(0);
});

test("Agent detail preserves ReturnTo and exposes the same run and history destinations", async ({ page }) => {
  await mockProduct(page, { role: "admin" });
  await page.goto("/my-skills?presentation=agent&relation=installed");
  await page.getByRole("link", { name: "查看详情" }).click();
  await expect(page).toHaveURL(/\/agents\/agent-skill\?returnTo=/);
  await expect(page.getByRole("heading", { name: "适用场景" })).toBeVisible();
  await expect(page.getByRole("link", { name: "开始使用" })).toHaveAttribute("href", "/skills/agent-skill/run");
  await expect(page.getByRole("link", { name: "查看任务记录" })).toHaveAttribute("href", "/skill-runs");
  await expect(page.getByRole("link", { name: "查看曝光诊断" })).toHaveAttribute("href", "/skills/agent-exposure?keyword=agent-skill");
  await page.getByRole("link", { name: "返回能力中心" }).click();
  await expect(page).toHaveURL(/presentation=agent.*relation=installed/);
});

test("compatibility routes redirect and preserve mapped Agent query parameters", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/agents?q=%E8%B4%A8%E6%8E%A7&category=clinical_quality&filter=installed&page=2&ignored=x");
  await expect(page).toHaveURL(/\/my-skills\?presentation=agent&q=%E8%B4%A8%E6%8E%A7&category=clinical_quality&relation=installed&page=2$/);
  await page.goto("/writing");
  await expect(page).toHaveURL(/\/my-skills\?presentation=skill&q=%E5%86%99%E4%BD%9C$/);
});

test("viewer can browse shared and system capabilities but has no launch, install or create controls", async ({ page }) => {
  await mockProduct(page, { role: "viewer" });
  await page.goto("/my-skills");
  await expect(page.getByRole("heading", { name: "可用能力" })).toBeVisible();
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await expect(page.getByText("只读，可浏览").first()).toBeVisible();
  await expect(page.getByRole("link", { name: "开始使用" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "能力广场" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "创建能力" })).toHaveCount(0);
});

test("member launches shared distribution without install and uninstall removes personal install entitlement", async ({ page }) => {
  await mockProduct(page, { role: "member" });
  await page.goto("/my-skills?relation=shared");
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "开始使用" })).toHaveAttribute("href", "/skills/shared-skill/chat");

  await page.goto("/my-skills?relation=installed");
  await expect(page.getByText("处方质控智能体", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "管理 处方质控智能体" }).click();
  await page.getByRole("menuitem", { name: "卸载" }).click();
  await expect(page.getByText("卸载后，本人 install entitlement 立即消失；能力本身不会被删除。")).toBeVisible();
  await page.getByRole("button", { name: "确认卸载" }).click();
  await expect(page.getByText("处方质控智能体", { exact: true })).toHaveCount(0);
});

test("Agent catalog flag off keeps ordinary Skills discoverable and launchable", async ({ page }) => {
  await mockProduct(page, { agentFlag: false });
  await page.goto("/my-skills?presentation=skill");
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "开始使用" }).first()).toHaveAttribute("href", /\/skills\//);
  // The sidebar no longer exposes 智能体 / 技能 as separate nav links. The real
  // 展示类型 entry is the type button row on /my-skills, which must keep the
  // Skill selection and its facets count while agent_catalog_v1 is off.
  await expect(page.getByRole("button", { name: "技能：2 个能力" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("button", { name: "智能体：1 个能力" })).toBeVisible();
  await expect(page.getByText("处方质控智能体", { exact: true })).toHaveCount(0);
});

test("admin management center exposes all governance domains", async ({ page }) => {
  await mockProduct(page, { role: "admin" });
  await page.goto("/my-skills");
  // 管理中心 is a sidebar navigation link now, not a popover button; it leads to
  // the /platform-config directory that owns the governance domains.
  await page.getByRole("link", { name: "管理中心" }).click();
  await expect(page).toHaveURL(/\/platform-config$/);
  for (const label of ["人员与权限", "平台与集成", "运维与审计", "业务治理"]) {
    await expect(page.getByRole("region", { name: label })).toBeVisible();
  }
  // 能力治理 / 知识治理 keep their own workspaces but stay reachable from here.
  for (const label of ["能力治理", "知识治理"]) {
    await expect(page.getByRole("link", { name: new RegExp(`^${label}`) })).toBeVisible();
  }
});

test("chat-first profile keeps the dedicated Chat shell without a writing entry", async ({ page }) => {
  await mockProduct(page, { role: "member", accessProfile: "chat_first" });
  await page.goto("/my-skills");
  // chat_first lands on the Chat shell: /chat itself is the legitimate target,
  // and /chat/<sessionId> stays acceptable when a session is resumed.
  await expect(page).toHaveURL(/\/chat(\/|$)/);
  // Chat shell landing heading: /chat no longer eagerly opens a session, so the
  // shell's own new-task heading is the current stable anchor.
  await expect(page.getByRole("heading", { name: "开始一个新任务" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "任务导航" })).toBeVisible();
  await expect(page.getByRole("link", { name: /AI 写作/ })).toHaveCount(0);
});

for (const viewport of [
  { name: "360", width: 360, height: 800 },
  { name: "640", width: 640, height: 800 },
  { name: "768", width: 768, height: 900 },
  { name: "1280", width: 1280, height: 900 },
]) {
  test(`${viewport.name}px capability center has no horizontal overflow and records evidence`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockProduct(page);
    await page.goto("/my-skills");
    await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
    await expect.poll(() => page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) <= window.innerWidth + 1)).toBe(true);
    if (viewport.width < 768) await expect(page.getByRole("navigation", { name: "主要导航" }).getByText("能力")).toBeVisible();
    await page.screenshot({ path: resolve(screenshotDir, `my-skills-${viewport.name}.png`), fullPage: true });
  });
}

test("keyboard reaches the capability filters and primary action", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills");
  await expect(page.getByText("共享问答技能", { exact: true })).toBeVisible();
  await page.getByLabel("搜索能力").focus();
  // Real tab order after the duplicated 展示类型 Select was removed.
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("按关系筛选")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("按分类筛选")).toBeFocused();
  await expect(page.getByRole("link", { name: "开始使用" }).first()).toBeVisible();
});
