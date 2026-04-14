import path from "node:path";
import { expect, test, type Page, type Route } from "@playwright/test";
import { loadE2EEnv } from "./test-env";

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: null;
};

type DocumentAccessAuditFixture = {
  access_id: string;
  run_id: string;
  user_id: string;
  user_display_name?: string | null;
  client_ip?: string | null;
  user_agent?: string | null;
  evidence_id?: string | null;
  source_kind: "kb" | "case";
  source_id: string;
  source_chunk_id?: string | null;
  requested_page_no?: number | null;
  access_type: "kb_chunk" | "meta" | "download";
  created_at: string;
  run_status?: string | null;
  case_id?: string | null;
  source_name?: string | null;
  source_file_size_bytes?: number | null;
};

const frontendDir = path.resolve(__dirname, "../..");
const env = loadE2EEnv(frontendDir);
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id, If-None-Match",
  "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
  "Access-Control-Expose-Headers": "ETag, Content-Disposition, Cache-Control, Content-Type, Content-Length",
};

function envelope<T>(data: T): ApiEnvelope<T> {
  return {
    success: true,
    data,
    error: null,
  };
}

async function fulfillJson(route: Route, status: number, payload: unknown): Promise<void> {
  await route.fulfill({
    status,
    contentType: "application/json",
    headers: corsHeaders,
    body: JSON.stringify(payload),
  });
}

async function mockApiCors(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/**`, async (route) => {
    if (route.request().method() !== "OPTIONS") {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 204,
      headers: corsHeaders,
    });
  });
}

async function mockAuthMe(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/auth/me`, async (route) => {
    await fulfillJson(route, 200, envelope({
      user_id: env.adminUsername,
      username: env.adminUsername,
      display_name: "Playwright Admin",
      role: "admin",
    }));
  });
}

test.describe("admin document access audits", () => {
  test("filters and renders document access audit entries", async ({ page }) => {
    const targetRunId = "run-doc-audit-1";
    let sawFilteredRequest = false;

    const fixture: DocumentAccessAuditFixture = {
      access_id: "acc-1",
      run_id: targetRunId,
      user_id: "admin",
      user_display_name: "Playwright Admin",
      client_ip: "127.0.0.1",
      user_agent: "Playwright Chromium",
      evidence_id: "ev-1",
      source_kind: "kb",
      source_id: "kb-doc-1",
      source_chunk_id: "chunk-9",
      requested_page_no: null,
      access_type: "download",
      created_at: "2026-04-14T18:00:00Z",
      run_status: "success",
      case_id: "case-1",
      source_name: "围手术期抗栓指南.pdf",
      source_file_size_bytes: 4096,
    };

    await mockApiCors(page);
    await mockAuthMe(page);

    await page.route(`${env.apiBaseUrl}/skills*`, async (route) => {
      await fulfillJson(route, 200, envelope([]));
    });
    await page.route(`${env.apiBaseUrl}/audits*`, async (route) => {
      const requestUrl = new URL(route.request().url());
      if (!requestUrl.pathname.endsWith("/audits")) {
        await route.fallback();
        return;
      }
      await fulfillJson(route, 200, envelope({
        items: [],
        total: 0,
        page: 1,
        page_size: 30,
      }));
    });
    await page.route(`${env.apiBaseUrl}/audits/mcp*`, async (route) => {
      await fulfillJson(route, 200, envelope({
        items: [],
        total: 0,
        page: 1,
        page_size: 30,
      }));
    });
    await page.route(`${env.apiBaseUrl}/audits/general-tasks*`, async (route) => {
      await fulfillJson(route, 200, envelope({
        items: [],
        total: 0,
        page: 1,
        page_size: 30,
      }));
    });
    await page.route(`${env.apiBaseUrl}/audits/document-access*`, async (route) => {
      const requestUrl = new URL(route.request().url());
      const runId = requestUrl.searchParams.get("run_id");
      if (runId === targetRunId) {
        sawFilteredRequest = true;
        await fulfillJson(route, 200, envelope({
          items: [fixture],
          total: 1,
          page: 1,
          page_size: 30,
        }));
        return;
      }
      await fulfillJson(route, 200, envelope({
        items: [],
        total: 0,
        page: 1,
        page_size: 30,
      }));
    });

    await page.goto(`${env.baseUrl}/audits`);

    await page.getByTestId("document-access-tab-trigger").click();
    await expect(page.getByTestId("document-access-audit-tab")).toBeVisible();
    await expect(page.getByText("暂无原文访问记录")).toBeVisible();

    await page.getByTestId("document-access-run-id-input").fill(targetRunId);
    await page.getByTestId("document-access-query-button").click();

    await expect(page.getByTestId("document-access-audit-table")).toContainText("围手术期抗栓指南.pdf");
    await expect(page.getByTestId("document-access-audit-table")).toContainText("KB 文档");
    await expect(page.getByTestId("document-access-audit-table")).toContainText("原文下载/预览");
    await expect(page.getByTestId("document-access-audit-table")).toContainText("Playwright Admin");
    await expect(page.locator(`a[href="/reviews/${targetRunId}"]`)).toBeVisible();
    expect(sawFilteredRequest).toBe(true);
  });
});
