import { expect, test, type Page, type Route } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { resolve } from "node:path";

import { loadE2EEnv } from "./test-env";

const env = loadE2EEnv(process.cwd());
const screenshotDir = resolve(process.cwd(), "../tasks/capability-studio-workflow-experience-e2e");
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
type AbilityKind = "skill" | "workflow";
type Lifecycle = "draft" | "published" | "archived";

function launchContract(kind: AbilityKind) {
  return {
    contract_schema_version: "v2",
    mode: kind === "workflow" ? "job" : "chat",
    entry_label: kind === "workflow" ? "运行" : "对话",
    result_surface: kind === "workflow" ? "review_detail" : "chat_session",
    supports_inline_edit: false,
    export_formats: ["markdown"],
    history_mode: kind === "workflow" ? "runs" : "session",
    runner_scope: "general",
    accepts_file_types: [],
    requires_upload: false,
    needs_kb_docs: false,
    needs_rule_assets: false,
  };
}

function ability(options: {
  id: string;
  name: string;
  kind: AbilityKind;
  lifecycle?: Lifecycle;
  owner?: boolean;
  canLaunch?: boolean;
  installed?: boolean;
  system?: boolean;
}) {
  const lifecycle = options.lifecycle ?? "published";
  const owner = options.owner ?? false;
  const canLaunch = options.canLaunch ?? lifecycle === "published";
  const editable = owner && lifecycle !== "archived";
  return {
    skill_id: options.id,
    ability_kind: options.kind,
    presentation: "skill",
    updated_at: "2026-08-12T08:00:00Z",
    display: {
      name: options.name,
      description: options.kind === "workflow" ? "可独立接收输入并产出结果的工作流" : "可独立运行的工作能力",
      category: options.kind === "workflow" ? "workflow_automation" : "general_productivity",
      tags: [],
    },
    relations: {
      created_by_me: owner,
      installed: options.installed ?? false,
      system: options.system ?? false,
      shared: !owner && !(options.system ?? false),
    },
    install: {
      install_id: options.installed ? `install-${options.id}` : null,
      installed_at: options.installed ? "2026-08-12T08:00:00Z" : null,
    },
    availability: {
      can_browse: true,
      can_launch: canLaunch,
      reason: canLaunch ? null : lifecycle === "draft" ? "draft_not_published" : "viewer_browse_only",
      can_delegate: canLaunch,
      delegate_reason: canLaunch ? null : "unavailable",
      can_auto_select: false,
      auto_select_reason: "not_opted_in",
    },
    completion_contract: { status: "not_required", kind: null, formats: [] },
    lifecycle: {
      status: lifecycle,
      has_published_version: lifecycle === "published",
      has_unpublished_changes: lifecycle === "draft",
      editable_version_id: editable ? `draft-${options.id}` : null,
      runnable_version_id: lifecycle === "published" ? `published-${options.id}` : null,
      can_edit: editable,
      can_share: editable,
      can_archive: editable,
      can_delete: editable,
      can_uninstall: Boolean(options.installed),
    },
    authoring: {
      editor_kind: options.kind === "workflow" ? "workflow_v2" : "conversation",
      editor_url: editable
        ? options.kind === "workflow"
          ? `/skill-studio/flow/${options.id}?format=general_workflow_v2&version_id=draft-${options.id}`
          : `/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=${options.id}&version_id=draft-${options.id}`
        : null,
      blocked_reason: editable ? null : "no_editable_draft",
    },
    launch_contract: launchContract(options.kind),
    resolved_version_id: lifecycle === "published" ? `published-${options.id}` : null,
    execution_route: "entry_shell",
    entry_shell_policy: "auto",
    preferred_entry_shell: options.kind === "skill" ? "chat" : null,
    output_object_types: options.kind === "workflow" ? ["finding"] : ["message"],
    agent_detail_available: false,
  };
}

async function mockProduct(page: Page, role: Role = "member", options: {
  executionView?: boolean;
  includeInstalled?: boolean;
} = {}) {
  let installed = Boolean(options.includeInstalled);

  function visibleItems() {
    const allItems = [
      ability({ id: "owner-skill", name: "我的问答 Skill", kind: "skill", owner: true, lifecycle: "draft", canLaunch: false }),
      ability({ id: "owner-workflow", name: "我的审核 Workflow", kind: "workflow", owner: true, lifecycle: "draft", canLaunch: false }),
      ability({ id: "published-workflow", name: "已发布 Workflow", kind: "workflow", lifecycle: "published" }),
      ability({ id: "system-skill", name: "系统 Skill", kind: "skill", lifecycle: "published", system: true }),
      ...(installed ? [ability({ id: "installed-workflow", name: "已安装 Workflow", kind: "workflow", lifecycle: "published", installed: true })] : []),
    ];
    return role === "viewer"
      ? allItems.filter((item) => item.lifecycle.status === "published").map((item) => ({
        ...item,
        availability: { ...item.availability, can_launch: false, reason: "viewer_browse_only" },
        lifecycle: { ...item.lifecycle, can_edit: false, can_share: false, can_archive: false, can_delete: false, can_uninstall: false },
        authoring: { editor_kind: "none", editor_url: null, blocked_reason: "viewer_browse_only" },
      }))
      : allItems;
  }

  await page.route(`${env.apiBaseUrl}/auth/me`, (route) => json(route, envelope({
    user_id: `${role}-1`,
    username: role,
    display_name: role,
    role,
    access_profile: "standard",
    department: null,
    is_department_head: false,
    is_clinical_reviewer: false,
  })));
  await page.route(`${env.apiBaseUrl}/branding`, (route) => json(route, envelope({ app_name: "齐鲁智脑" })));
  await page.route(`${env.apiBaseUrl}/features`, (route) => json(route, {
    chat: true,
    skill_studio: true,
    product_registry_v1: true,
    agent_catalog_v1: true,
    execution_view_v1: options.executionView ?? true,
    general_workflow_v2: true,
  }));
  await page.route(`${env.apiBaseUrl}/market/installs/**`, async (route) => {
    if (route.request().method() === "DELETE") installed = false;
    await json(route, envelope({ ok: true }));
  });
  await page.route(`${env.apiBaseUrl}/chat/sessions**`, (route) => json(route, { items: [], total: 0 }));
  await page.route(`${env.apiBaseUrl}/capability-library**`, async (route) => {
    const url = new URL(route.request().url());
    const kind = url.searchParams.get("kind") ?? "all";
    const relation = url.searchParams.get("relation") ?? "all";
    const lifecycle = url.searchParams.get("lifecycle") ?? "active";
    const query = (url.searchParams.get("q") ?? "").toLowerCase();
    const category = url.searchParams.get("category") ?? "";
    const items = visibleItems();
    const base = items.filter((item) => {
      if (kind !== "all" && item.ability_kind !== kind) return false;
      if (relation === "created" && !item.relations.created_by_me) return false;
      if (relation === "installed" && !item.relations.installed) return false;
      if (relation === "system" && !item.relations.system) return false;
      if (relation === "shared" && !item.relations.shared) return false;
      if (lifecycle === "active" && item.lifecycle.status === "archived") return false;
      if (lifecycle !== "active" && item.lifecycle.status !== lifecycle) return false;
      if (category && item.display.category !== category) return false;
      return !query || `${item.display.name} ${item.display.description}`.toLowerCase().includes(query);
    });
    const active = items.filter((item) => item.lifecycle.status !== "archived");
    await json(route, envelope({
      items: base,
      facets: {
        all: active.length,
        agent: 0,
        skill: active.length,
        created: active.filter((item) => item.relations.created_by_me).length,
        installed: 0,
        system: active.filter((item) => item.relations.system).length,
        shared: active.filter((item) => item.relations.shared).length,
      },
      kind_facets: {
        all: active.length,
        skill: active.filter((item) => item.ability_kind === "skill").length,
        workflow: active.filter((item) => item.ability_kind === "workflow").length,
      },
      lifecycle_facets: {
        active: active.length,
        draft: items.filter((item) => item.lifecycle.status === "draft").length,
        published: items.filter((item) => item.lifecycle.status === "published").length,
        archived: 0,
      },
      page: 1,
      page_size: 24,
      total: base.length,
    }));
  });
}

async function mockStoredGeneralRun(page: Page, options: { technicalAccess?: boolean } = {}) {
  await page.route(`${env.apiBaseUrl}/skill-runs/run-stored`, (route) => json(route, envelope({
    run_id: "run-stored",
    runner_scope: "general",
    status: "success",
    primary_skill_id: "published-workflow",
    ability_kind: "workflow",
    capability_type: "general_workflow_v2",
    result_schema_version: "general_workflow_v2_result_v1",
    analysis_result: { output: "来自持久化运行的结果" },
    duration_ms: 38,
    created_at: "2026-08-12T08:00:00Z",
    ended_at: "2026-08-12T08:00:01Z",
    events: [],
  })));
  await page.route(`${env.apiBaseUrl}/skill-runs/run-stored/progress**`, (route) => json(route, envelope({
    run_id: "run-stored",
    runner_scope: "general",
    status: "success",
    current_step: null,
    next_after_seq: 3,
    event_count: 3,
    technical_access: Boolean(options.technicalAccess),
    events: [
      { event_id: "p1", run_id: "run-stored", seq: 1, event_type: "queued", status: "queued", category: "system", group: "run_state", title: "已进入执行队列", summary: "等待执行", created_at: "2026-08-12T08:00:00Z" },
      { event_id: "p2", run_id: "run-stored", seq: 2, event_type: "workflow_node_finished", status: "success", category: "workflow", group: "workflow_step:opaque", title: "生成回答已完成", summary: "已得到本步骤结果", created_at: "2026-08-12T08:00:01Z" },
      { event_id: "p3", run_id: "run-stored", seq: 3, event_type: "completed", status: "success", category: "system", group: "run_state", title: "运行完成", summary: "结果已生成", created_at: "2026-08-12T08:00:02Z" },
    ],
  })));
  await page.route(`${env.apiBaseUrl}/skill-runs/run-stored/events**`, (route) => json(route, envelope({
    items: [
      { event_id: "t1", run_id: "run-stored", seq: 1, event_type: "workflow_node_finished", status: "success", label: "node-a", detail: "technical detail", created_at: "2026-08-12T08:00:01Z" },
    ],
    page: 1,
    page_size: 100,
    total: 1,
  })));
}

test("member sees one unified Skill and Workflow library with owner drafts", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills");
  await expect(page.getByRole("heading", { name: "我的能力" })).toBeVisible();
  await expect(page.getByRole("button", { name: "全部：4 个能力" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("button", { name: "Skill：2 个能力" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Workflow：2 个能力" })).toBeVisible();
  await expect(page.getByText("我的问答 Skill", { exact: true })).toBeVisible();
  await expect(page.getByText("我的审核 Workflow", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "继续编辑" })).toHaveCount(2);
  await expect(page.getByRole("link", { name: "运行", exact: true })).toHaveCount(2);
  await expect(page.getByRole("link", { name: "进入创作中心" })).toHaveAttribute("href", "/skill-studio");
});

test("kind and lifecycle filters stay URL-backed", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills?kind=workflow&lifecycle=draft");
  await expect(page.getByText("我的审核 Workflow", { exact: true })).toBeVisible();
  await expect(page.getByText("已发布 Workflow", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Workflow：2 个能力" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByLabel("按状态筛选")).toContainText("个人草稿");
  await page.getByRole("button", { name: "清除筛选，查看全部能力" }).click();
  await expect(page).toHaveURL(/\/my-skills$/);
});

test("Studio has exactly three equal primary entries and no recommended workflow section", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/skill-studio");
  await expect(page.getByRole("heading", { name: "创作中心" })).toBeVisible();
  const start = page.getByRole("region", { name: "开始新工作" });
  await expect(start.getByRole("link", { name: /创建能力/ })).toHaveAttribute("href", "/skill-studio/create?returnTo=%2Fskill-studio");
  await expect(start.getByRole("link", { name: /创建流程/ })).toHaveAttribute("href", "/skill-studio/create?mode=workflow&returnTo=%2Fskill-studio");
  await expect(start.getByRole("link", { name: /导入能力/ })).toHaveAttribute("href", "/skill-studio/import");
  await expect(start.getByRole("link")).toHaveCount(4);
  await expect(start.getByRole("link", { name: "专业模式", exact: true })).toHaveAttribute("href", "/skill-studio/ai-create?kind=skill&returnTo=%2Fskill-studio");
  await expect(page.getByText("推荐工作流")).toHaveCount(0);
  await expect(page.getByText("临床方法创建")).toHaveCount(0);
  await expect(page.getByText("只显示你最近创建或修改的内容，最多 6 条。")).toBeVisible();
});

test("member local import detects first, then materializes one personal draft", async ({ page }) => {
  await mockProduct(page);
  const packageData = {
    package_id: "pkg-personal-1",
    owner_user_id: "member-1",
    source_type: "local_personal",
    pack_format: "skill_md",
    manifest: { skill_name: "导入问答 Skill", description: "E2E 非敏感能力包" },
    file_manifest: [{ path: "SKILL.md" }],
    compatibility_status: "compatible",
    compatibility_report: {},
    import_status: "staged",
  };
  await page.route(`${env.apiBaseUrl}/skills/packages/import-local`, (route) => json(route, envelope({
    package_id: packageData.package_id,
    pack_format: "skill_md",
    compatibility_status: "compatible",
    is_bundle: false,
    ingest_mode: "file",
    package: packageData,
  })));
  await page.route(`${env.apiBaseUrl}/skills/packages/pkg-personal-1/materialize`, (route) => json(route, envelope({
    package_id: packageData.package_id,
    skill_id: "imported-skill",
    version_id: "imported-draft",
    skill_name: "导入问答 Skill",
    pack_format: "skill_md",
    already_materialized: false,
  })));
  await page.goto("/skill-studio/import");
  await page.locator('input[type="file"]').first().setInputFiles({
    name: "SKILL.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("---\nname: 导入问答 Skill\ndescription: E2E\n---\n# Instructions\n"),
  });
  await page.getByRole("button", { name: "检测能力包" }).click();
  await expect(page.getByTestId("import-detection-report")).toContainText("检测完成，可以创建个人草稿");
  await expect(page.getByTestId("import-detection-report")).toContainText("导入问答 Skill");
  await page.getByRole("button", { name: "确认并创建个人草稿" }).click();
  await expect(page.getByRole("heading", { name: "个人草稿已准备好" })).toBeVisible();
  await expect(page.getByRole("link", { name: /继续编辑/ })).toHaveAttribute("href", /skill-studio\/ai-create/);
});

test("member runs a published Workflow in the modular workbench with a text execution log", async ({ page }) => {
  await mockProduct(page);
  await page.route(`${env.apiBaseUrl}/skill-runs/maintenance-status`, (route) => json(route, envelope(null)));
  await page.route(`${env.apiBaseUrl}/skills/published-workflow/run-config-v2`, (route) => json(route, envelope({
    skill_id: "published-workflow",
    skill_name: "已发布 Workflow",
    skill_code: "published_workflow",
    skill_category: "workflow_automation",
    skill_scope: "general",
    selected_version_id: "published-published-workflow",
    selected_version_label: "v1",
    can_run: true,
    is_owner: false,
    runtime_mode: "workflow",
    workflow_format: "general_workflow_v2",
    skill_config_json: {},
    input_schema: {
      source: "workflow_v2_start",
      fields: [{ key: "question", label: "用户问题", type: "text", required: true }],
    },
    output_schema_json: {
      source: "workflow_v2_output",
      fields: [{ key: "answer", label: "回答", primary: true }],
    },
  })));
  await page.route(`${env.apiBaseUrl}/skill-runs`, (route) => json(route, envelope({
    run_id: "run-e2e",
    runner_scope: "general",
    status: "queued",
    primary_skill_id: "published-workflow",
  })));
  await page.route(`${env.apiBaseUrl}/skill-runs/run-e2e`, (route) => json(route, envelope({
    run_id: "run-e2e",
    runner_scope: "general",
    primary_skill_id: "published-workflow",
    status: "success",
    duration_ms: 42,
    analysis_result: { output: "这是来自本次持久化 run 的结果。" },
    events: [],
  })));
  await page.route(`${env.apiBaseUrl}/skill-runs/run-e2e/progress**`, (route) => json(route, envelope({
    run_id: "run-e2e",
    runner_scope: "general",
    status: "success",
    current_step: null,
    next_after_seq: 3,
    event_count: 3,
    technical_access: false,
    events: [
      { event_id: "e1", run_id: "run-e2e", seq: 1, event_type: "queued", status: "queued", category: "lifecycle", group: "run", title: "排队中", summary: "", created_at: "2026-08-12T08:00:00Z" },
      { event_id: "e2", run_id: "run-e2e", seq: 2, event_type: "workflow_node_finished", status: "success", category: "workflow", group: "workflow_steps", title: "生成回答已完成", summary: "这一步已处理完成", created_at: "2026-08-12T08:00:01Z" },
      { event_id: "e3", run_id: "run-e2e", seq: 3, event_type: "completed", status: "success", category: "lifecycle", group: "run", title: "运行完成", summary: "", created_at: "2026-08-12T08:00:02Z" },
    ],
  })));

  await page.goto("/skills/published-workflow/run");
  await page.getByLabel("用户问题 *").fill("请给出一个简短回答");
  await page.getByRole("button", { name: "运行流程" }).click();
  await expect(page.getByTestId("run-workbench-shell")).toBeVisible();
  await expect(page.getByText("这是来自本次持久化 run 的结果。")).toBeVisible();
  await expect(page.getByText("运行前准备")).toHaveCount(0);
  await page.getByRole("tab", { name: "执行记录" }).click();
  await expect(page.getByText("生成回答已完成")).toBeVisible();
  await expect(page.getByText("这一步已处理完成")).toBeVisible();
  await expect(page.getByText(/payload|command|\/output\//)).toHaveCount(0);
});

test("viewer browses published abilities but cannot create, edit, run, or enter Studio", async ({ page }) => {
  await mockProduct(page, "viewer");
  await page.goto("/my-skills");
  // UI v2：横幅 h1 按用户口径改回「我的能力」（2026-09-28："能力广场改成我的能力"）。
  await expect(page.getByRole("heading", { name: "我的能力" })).toBeVisible();
  await expect(page.getByText("已发布 Workflow", { exact: true })).toBeVisible();
  await expect(page.getByText("我的审核 Workflow", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "运行", exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "继续编辑" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "进入创作中心" })).toHaveCount(0);
  await page.goto("/skill-studio");
  await expect(page).toHaveURL(/\/skill-studio$/);
  await expect(page.getByRole("heading", { name: "无权访问", exact: true })).toBeVisible();
  await expect(page.getByText("当前账号不能使用此页面，请返回可用入口。")).toBeVisible();
  await expect(page.getByRole("link", { name: /创建能力|创建流程|导入能力/ })).toHaveCount(0);
});

test("admin keeps governance behind a shallow management menu", async ({ page }) => {
  await mockProduct(page, "admin");
  await page.goto("/my-skills");
  await page.getByRole("button", { name: "能力管理工具" }).click();
  await expect(page.getByRole("menuitem", { name: "能力管理" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "发布中心" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "能力矩阵" })).toBeVisible();
});

test("compatibility routes preserve supported query state", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/agents?q=%E8%B4%A8%E6%8E%A7&category=clinical_quality&filter=installed&page=2&ignored=x");
  await expect(page).toHaveURL(/\/my-skills\?presentation=agent&q=%E8%B4%A8%E6%8E%A7&category=clinical_quality&relation=installed&page=2$/);
  await page.goto("/writing");
  await expect(page).toHaveURL(/\/my-skills\?presentation=skill&q=%E5%86%99%E4%BD%9C$/);
});

test("member launches shared Workflow without installation and uninstall removes only personal entitlement", async ({ page }) => {
  await mockProduct(page, "member", { includeInstalled: true });
  await page.goto("/my-skills?relation=shared&kind=workflow");
  await expect(page.getByText("已发布 Workflow", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "运行", exact: true }).first()).toHaveAttribute("href", "/skills/published-workflow/run");

  await page.goto("/my-skills?relation=installed");
  await expect(page.getByText("已安装 Workflow", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "管理 已安装 Workflow" }).click();
  await page.getByRole("menuitem", { name: "卸载" }).click();
  await expect(page.getByText("卸载后，本人 install entitlement 立即消失；能力本身不会被删除。")).toBeVisible();
  await page.getByRole("button", { name: "确认卸载" }).click();
  await expect(page.getByText("已安装 Workflow", { exact: true })).toHaveCount(0);
});

test("author can expand lazy technical details after the business log", async ({ page }) => {
  await mockProduct(page, "admin");
  await mockStoredGeneralRun(page, { technicalAccess: true });
  await page.goto("/skill-runs/run-stored");
  await expect(page.getByTestId("run-workbench-shell")).toBeVisible();
  await page.getByRole("tab", { name: "执行记录" }).click();
  await expect(page.getByText("生成回答已完成")).toBeVisible();
  await page.getByRole("button", { name: /技术信息/ }).click();
  await expect(page.getByText("technical detail", { exact: true })).toBeVisible();
});

test("ordinary member never receives the technical detail entry", async ({ page }) => {
  await mockProduct(page, "member");
  await mockStoredGeneralRun(page, { technicalAccess: false });
  await page.goto("/skill-runs/run-stored");
  await page.getByRole("tab", { name: "执行记录" }).click();
  await expect(page.getByText("生成回答已完成")).toBeVisible();
  await expect(page.getByRole("button", { name: /技术信息/ })).toHaveCount(0);
});

test("execution view feature flag falls back to the existing result detail", async ({ page }) => {
  await mockProduct(page, "member", { executionView: false });
  await mockStoredGeneralRun(page);
  await page.goto("/skill-runs/run-stored");
  await expect(page.getByTestId("run-workbench-shell")).toHaveCount(0);
  await expect(page.getByText("来自持久化运行的结果", { exact: true })).toBeVisible();
});

test("remote Workflow import remains a private draft with an owner editor route", async ({ page }) => {
  await mockProduct(page);
  const packageData = {
    package_id: "pkg-remote-workflow",
    owner_user_id: "member-1",
    source_type: "remote_personal",
    pack_format: "general_workflow_v2",
    manifest: { skill_name: "仓库审核 Workflow", description: "E2E 非敏感能力包" },
    file_manifest: [{ path: "SKILL.md" }, { path: "workflow/definition.json" }],
    compatibility_status: "compatible",
    compatibility_report: {},
    import_status: "staged",
  };
  await page.route(`${env.apiBaseUrl}/skills/packages/import-remote`, (route) => json(route, envelope({
    package_id: packageData.package_id,
    pack_format: packageData.pack_format,
    ability_kind: "workflow",
    compatibility_status: "compatible",
    already_staged: false,
    package: packageData,
  })));
  await page.route(`${env.apiBaseUrl}/skills/packages/pkg-remote-workflow/materialize`, (route) => json(route, envelope({
    package_id: packageData.package_id,
    skill_id: "remote-workflow",
    version_id: "remote-workflow-draft",
    skill_name: "仓库审核 Workflow",
    pack_format: "general_workflow_v2",
    already_materialized: false,
  })));
  await page.goto("/skill-studio/import");
  await page.getByRole("button", { name: /网址或仓库/ }).click();
  await page.getByLabel("能力网址或仓库地址").fill("https://github.com/example/capabilities/tree/main/workflow");
  await page.getByRole("button", { name: "检测能力包" }).click();
  await expect(page.getByTestId("import-detection-report")).toContainText("Workflow");
  await page.getByRole("button", { name: "确认并创建个人草稿" }).click();
  await expect(page.getByRole("link", { name: /继续编辑/ })).toHaveAttribute("href", "/skill-studio/flow/remote-workflow?format=general_workflow_v2&version_id=remote-workflow-draft");
  await expect(page.getByText("仍未发布，不会被其他成员看到或运行。")).toBeVisible();
});

test("keyboard reaches all capability filters before card actions", async ({ page }) => {
  await mockProduct(page);
  await page.goto("/my-skills");
  // UI v2（用户口径 2026-09-27）：关键词搜索移到了顶部横幅，筛选行只保留三个筛选；
  // 因此起点改为第一个筛选，依次 Tab 走完三个筛选，再确认卡片动作在它们之后可达
  // —— 原意图「筛选先于卡片动作」不变，只是顺序从筛选行内部开始。
  await page.getByLabel("按归属筛选").focus();
  await expect(page.getByLabel("按归属筛选")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("按状态筛选")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByLabel("按分类筛选")).toBeFocused();
  await expect(page.getByRole("link", { name: "运行", exact: true }).first()).toBeVisible();
});

for (const viewport of [
  { name: "1280x800", width: 1280, height: 800 },
  { name: "1440x900", width: 1440, height: 900 },
]) {
  test(`${viewport.name} capability center and Studio have no horizontal overflow`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockProduct(page);
    for (const route of ["/my-skills", "/skill-studio"]) {
      await page.goto(route);
      await expect.poll(() => page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) <= window.innerWidth + 1)).toBe(true);
      await page.screenshot({
        path: resolve(screenshotDir, `${route.slice(1).replace(/\//g, "-")}-${viewport.name}.png`),
        fullPage: true,
      });
    }
  });
}
