import { expect, test, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

const env = loadE2EEnv(process.cwd());
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id",
  "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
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

function agent(canLaunch: boolean) {
  return {
    agent_key: "567b9478-8b4c-493d-80ed-5158c38cfa38",
    profile: {
      schema_version: "agent_product_profile_v1",
      agent_enabled: true,
      display_name: "PPI 表格批量点评",
      short_description: "上传 Excel、XLS 或 CSV 处方表，生成带原表定位和规则依据的批量点评结果，供药师复核。",
      use_cases: ["批量筛查 PPI 处方合理性", "识别适应证、选药及用法用量问题"],
      product_category: "medication_review",
      tags: ["PPI", "处方点评", "表格批量", "药师复核"],
    },
    distribution_scope: "system",
    relations: { created_by_me: false, installed: false, system: true, shared: false },
    availability: { can_browse: true, can_launch: canLaunch, mode: canLaunch ? "launch" : "browse_only" },
    launch_contract: {
      contract_schema_version: "v2",
      mode: "job",
      entry_label: "开始表格规则筛查",
      result_surface: "table_batch_report",
      supports_inline_edit: false,
      export_formats: ["markdown", "pdf"],
      history_mode: "runs",
      runner_scope: "case",
      accepts_file_types: ["xlsx", "xls", "csv"],
      requires_upload: true,
      max_files_per_run: 1,
      max_file_size_mb: 50,
      needs_kb_docs: true,
      needs_rule_assets: true,
    },
    entry_shell_policy: "auto",
    output_object_types: ["finding"],
    operations: { resolved_version_id: "a2595f80-6e1a-4b66-8da3-6113fb1dbe42", relationship: "admin" },
  };
}

async function mockCatalog(page: Page, options: {
  role?: "admin" | "member" | "viewer";
  enabled?: boolean;
  apiDisabled?: boolean;
  apiError?: boolean;
  empty?: boolean;
} = {}) {
  const role = options.role ?? "admin";
  const enabled = options.enabled ?? true;
  await page.route(`${env.apiBaseUrl}/auth/me`, (route) => json(route, envelope({
    user_id: `${role}-1`,
    username: role,
    display_name: role === "admin" ? "管理员" : role === "member" ? "药师成员" : "只读用户",
    role,
    access_profile: "standard",
    department: null,
    is_department_head: false,
    is_clinical_reviewer: false,
  })));
  await page.route(`${env.apiBaseUrl}/branding`, (route) => json(route, envelope({ app_name: "MedAI OS" })));
  await page.route(`${env.apiBaseUrl}/features`, (route) => json(route, {
    chat: true,
    product_shell_v1: true,
    agent_catalog_v1: enabled,
    skill_market: false,
    skill_studio: true,
  }));
  await page.route(`${env.apiBaseUrl}/agents**`, async (route) => {
    if (options.apiDisabled) {
      await json(route, { detail: "agent_catalog_disabled" }, 404);
      return;
    }
    if (options.apiError) {
      await json(route, { detail: "catalog_unavailable" }, 500);
      return;
    }
    const pathname = new URL(route.request().url()).pathname;
    const item = agent(role !== "viewer");
    if (pathname.endsWith(item.agent_key)) {
      await json(route, envelope(item));
      return;
    }
    await json(route, envelope({
      items: options.empty ? [] : [item],
      page: 1,
      page_size: 24,
      total: options.empty ? 0 : 1,
      filter: "all",
    }));
  });
}

test("admin can browse PPI catalog, inspect the detail, and use the existing run route", async ({ page }) => {
  await mockCatalog(page);
  await page.goto("/agents");

  await expect(page.getByRole("heading", { name: "智能体", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "新建对话" })).toBeVisible();
  await expect(page.getByText("PPI 表格批量点评", { exact: true })).toBeVisible();
  await expect(page.getByText("上传 XLSX / XLS / CSV 文件")).toBeVisible();
  await expect(page.getByRole("link", { name: "我的能力" })).toHaveAttribute("href", "/my-skills");
  await expect(page.getByRole("link", { name: "开始使用" })).toHaveAttribute(
    "href",
    "/skills/567b9478-8b4c-493d-80ed-5158c38cfa38/run",
  );

  await page.getByRole("link", { name: "查看详情" }).click();
  await expect(page).toHaveURL(/\/agents\/567b9478/);
  await expect(page.getByRole("heading", { name: "适用场景" })).toBeVisible();
  await expect(page.getByText("解析版本：a2595f80-6e1a-4b66-8da3-6113fb1dbe42")).toBeVisible();
});

test("global new-chat action creates a fresh session", async ({ page }) => {
  await mockCatalog(page);
  await page.route(`${env.apiBaseUrl}/chat/sessions`, (route) => json(route, {
    session_id: "new-header-session",
    title: "",
  }));
  // The CI web server compiles the large Chat route on first request. Production
  // serves a prebuilt route, so warm the dev-only target before timing navigation.
  const warmChatRoute = await page.request.get(`${env.baseUrl}/chat/new-header-session`);
  expect(warmChatRoute.ok()).toBe(true);
  await page.goto("/agents");

  const createResponsePromise = page.waitForResponse((response) => (
    response.url() === `${env.apiBaseUrl}/chat/sessions`
    && response.request().method() === "POST"
  ));
  await page.getByRole("button", { name: "新建对话" }).click();
  const createResponse = await createResponsePromise;
  expect(createResponse.ok()).toBe(true);
  await expect(page).toHaveURL(/\/chat\/new-header-session$/, { timeout: 15_000 });
});

test("viewer gets a truthful browse-only catalog", async ({ page }) => {
  await mockCatalog(page, { role: "viewer" });
  await page.goto("/agents");

  await expect(page.getByText("只读，可浏览")).toBeVisible();
  await expect(page.getByRole("link", { name: "开始使用" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "创建智能体" })).toHaveCount(0);
});

test("catalog flag off returns to the legacy capability page", async ({ page }) => {
  await mockCatalog(page, { enabled: false });
  await page.goto("/agents");
  await expect(page).toHaveURL(/\/my-skills$/);
});

test("server-disabled catalog response returns the list route to my abilities", async ({ page }) => {
  await mockCatalog(page, { apiDisabled: true });
  await page.goto("/agents");
  await expect(page).toHaveURL(/\/my-skills$/);
});

test("server-disabled catalog response returns a deep detail link to my abilities", async ({ page }) => {
  await mockCatalog(page, { apiDisabled: true });
  await page.goto("/agents/567b9478-8b4c-493d-80ed-5158c38cfa38");
  await expect(page).toHaveURL(/\/my-skills$/);
});

test("catalog request errors do not render an empty catalog at the same time", async ({ page }) => {
  await mockCatalog(page, { apiError: true });
  await page.goto("/agents");
  await expect(page.getByText("智能体目录暂时无法加载，请稍后重试。")).toBeVisible();
  await expect(page.getByText("暂时没有可使用的智能体")).toHaveCount(0);
  await expect(page.getByText("没有符合条件的智能体")).toHaveCount(0);
});

test("an empty filtered result is distinct from an empty global catalog", async ({ page }) => {
  await mockCatalog(page, { empty: true });
  await page.goto("/agents");
  await expect(page.getByText("暂时没有可使用的智能体")).toBeVisible();

  await page.getByRole("textbox", { name: "搜索智能体" }).fill("不存在的智能体");
  await page.getByRole("button", { name: "搜索", exact: true }).click();
  await expect(page.getByText("没有符合条件的智能体")).toBeVisible();
  await expect(page.getByText("暂时没有可使用的智能体")).toHaveCount(0);
});

for (const viewport of [
  { name: "mobile", width: 360, height: 800 },
  { name: "tablet", width: 768, height: 900 },
  { name: "desktop", width: 1280, height: 900 },
  { name: "200-percent-equivalent", width: 640, height: 720 },
]) {
  test(`${viewport.name} catalog and detail have no horizontal page overflow`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockCatalog(page, { role: "member" });
    await page.goto("/agents");
    await expect(page.getByText("PPI 表格批量点评", { exact: true })).toBeVisible();
    await expect.poll(() => page.evaluate(() => Math.max(
      document.documentElement.scrollWidth,
      document.body.scrollWidth,
    ) <= window.innerWidth + 1)).toBe(true);

    await page.getByRole("link", { name: "查看详情" }).click();
    await expect(page.getByRole("heading", { name: "PPI 表格批量点评" })).toBeVisible();
    await expect.poll(() => page.evaluate(() => Math.max(
      document.documentElement.scrollWidth,
      document.body.scrollWidth,
    ) <= window.innerWidth + 1)).toBe(true);
  });
}
