import { expect, test, type Locator, type Page, type Route } from "@playwright/test";
import type {
  LibraryDuplicateGroupsResponse,
  LibraryFile,
  LibraryStorageIntegrityOverview,
} from "../../src/lib/api";
import { loadE2EEnv } from "./test-env";

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: null;
};

const frontendDir = process.cwd();
const env = loadE2EEnv(frontendDir);
const apiBasePath = new URL(env.apiBaseUrl).pathname.replace(/\/$/, "");
const corsHeaders = {
  "Access-Control-Allow-Origin": env.baseUrl,
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id, If-None-Match",
  "Access-Control-Allow-Methods": "GET,POST,PATCH,DELETE,OPTIONS",
  "Access-Control-Expose-Headers": "ETag, Content-Disposition, Cache-Control, Content-Type, Content-Length",
};

function envelope<T>(data: T): ApiEnvelope<T> {
  return {
    success: true,
    data,
    error: null,
  };
}

async function fulfillJson(route: Route, status: number, data: unknown): Promise<void> {
  await route.fulfill({
    status,
    headers: {
      ...corsHeaders,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(data),
  });
}

function apiPathFor(url: string): string {
  const pathname = new URL(url).pathname;
  if (!apiBasePath || apiBasePath === "/") return pathname;
  return pathname.startsWith(apiBasePath) ? pathname.slice(apiBasePath.length) || "/" : pathname;
}

function makeLibraryFile(overrides?: Partial<LibraryFile>): LibraryFile {
  return {
    file_id: "library-text-fixture",
    original_name: "long-clinical-note.txt",
    file_size_bytes: 278_400,
    visibility_scope: "user",
    owner_user_id: env.adminUsername,
    folder_id: null,
    source_channel: "library_upload",
    lifecycle_status: "active",
    created_at: "2026-05-01T10:00:00Z",
    doc_id: "doc-library-text-fixture",
    doc_type: "other",
    parse_status: "success",
    index_status: "success",
    is_searchable: true,
    graph_status: "ready",
    storage_backend: "local",
    storage_key: "library/long-clinical-note.txt",
    storage_status: "available",
    storage_last_checked_at: "2026-05-03T08:00:00Z",
    storage_missing_detected_at: null,
    stored_file_exists: true,
    stored_file_error: null,
    ...overrides,
  };
}

const libraryFile = makeLibraryFile();
const unsupportedLibraryFile = makeLibraryFile({
  file_id: "library-unsupported-fixture",
  original_name: "archive-export.bin",
  file_size_bytes: 42_000,
  doc_id: null,
  is_searchable: false,
  graph_status: null,
  storage_key: "library/archive-export.bin",
});
const libraryFiles = [libraryFile, unsupportedLibraryFile];

const storageOverview: LibraryStorageIntegrityOverview = {
  summary: {
    active_local_files: 14,
    available_files: 12,
    missing_files: 2,
    unknown_files: 0,
    virtual_files: 3,
  },
  latest_scan: {
    scan_run_id: "scan-latest",
    scan_mode: "pre_cutover",
    started_at: "2026-05-03T08:00:00Z",
    ended_at: "2026-05-03T08:01:00Z",
    total_files: 17,
    missing_count: 2,
    newly_missing_count: 1,
    notes: {
      phase: "cutover",
      strict_incompatible_rows: 3,
      skipped_recent_files: 0,
      allowed_residual_missing: 2,
    },
  },
  recent_runs: [
    {
      scan_run_id: "scan-latest",
      scan_mode: "pre_cutover",
      started_at: "2026-05-03T08:00:00Z",
      ended_at: "2026-05-03T08:01:00Z",
      total_files: 17,
      missing_count: 2,
      newly_missing_count: 1,
      notes: {
        phase: "cutover",
        strict_incompatible_rows: 3,
        skipped_recent_files: 0,
        allowed_residual_missing: 2,
      },
    },
    {
      scan_run_id: "scan-baseline",
      scan_mode: "pre_cutover",
      started_at: "2026-05-02T08:00:00Z",
      ended_at: "2026-05-02T08:01:00Z",
      total_files: 16,
      missing_count: 2,
      newly_missing_count: 0,
      notes: {
        phase: "baseline",
        strict_incompatible_rows: 4,
        skipped_recent_files: 0,
        allowed_residual_missing: 2,
      },
    },
  ],
  baseline_scan: null,
  maintenance_in_progress: false,
};

const duplicateGroups: LibraryDuplicateGroupsResponse = {
  total_groups: 1,
  total_files: 3,
  total_duplicate_extras: 2,
  groups: [
    {
      file_sha256: "sha-demo-duplicate-group",
      sha_preview: "sha-demo",
      duplicate_count: 3,
      duplicate_extra_count: 2,
      keeper_file_id: "dup-keep",
      display_name: "重复病例资料.pdf",
      latest_created_at: "2026-05-02T09:30:00Z",
      files: [
        {
          file_id: "dup-keep",
          original_name: "重复病例资料.pdf",
          file_size_bytes: 518_000,
          created_at: "2026-05-02T09:30:00Z",
          source_channel: "library_upload",
          folder_id: null,
          folder_name: "根目录",
          doc_id: "doc-dup-keep",
          index_status: "success",
          is_searchable: true,
          skill_count: 1,
          chat_count: 0,
          review_count: 1,
          reference_count: 2,
          recommended_keep: true,
          stored_file_exists: true,
          stored_file_error: null,
        },
        {
          file_id: "dup-archive-a",
          original_name: "重复病例资料 copy A.pdf",
          file_size_bytes: 518_000,
          created_at: "2026-05-01T09:30:00Z",
          source_channel: "library_upload",
          folder_id: null,
          folder_name: "根目录",
          doc_id: "doc-dup-a",
          index_status: "success",
          is_searchable: true,
          skill_count: 0,
          chat_count: 0,
          review_count: 0,
          reference_count: 0,
          recommended_keep: false,
          stored_file_exists: true,
          stored_file_error: null,
        },
        {
          file_id: "dup-archive-b",
          original_name: "重复病例资料 copy B.pdf",
          file_size_bytes: 518_000,
          created_at: "2026-04-30T09:30:00Z",
          source_channel: "legacy",
          folder_id: null,
          folder_name: "根目录",
          doc_id: null,
          index_status: "failed",
          is_searchable: false,
          skill_count: 0,
          chat_count: 0,
          review_count: 0,
          reference_count: 0,
          recommended_keep: false,
          stored_file_exists: false,
          stored_file_error: "FILE_MISSING",
        },
      ],
    },
  ],
};

const longTextContent = Array.from(
  { length: 180 },
  (_, index) => `第 ${index + 1} 行：这是一段用于验证资料库文件预览内滚动的长文本。`,
).join("\n");

async function mockLibraryApi(page: Page): Promise<void> {
  await page.route(`${env.apiBaseUrl}/**`, async (route) => {
    const request = route.request();
    const apiPath = apiPathFor(request.url());

    if (request.method() === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }

    if (apiPath === "/features") {
      await fulfillJson(route, 200, {
        chat: false,
        chat_artifacts: false,
        mcp: false,
        skill_studio: true,
        studio_max_files: 8,
        scheduler: false,
        system_kb_tab: false,
      });
      return;
    }

    if (apiPath === "/auth/me") {
      await fulfillJson(route, 200, envelope({
        user_id: env.adminUsername,
        username: env.adminUsername,
        display_name: "Playwright Admin",
        role: "admin",
      }));
      return;
    }

    if (apiPath === "/library/storage-integrity" && request.method() === "GET") {
      await fulfillJson(route, 200, envelope(storageOverview));
      return;
    }

    if (apiPath === "/library/duplicates" && request.method() === "GET") {
      await fulfillJson(route, 200, envelope(duplicateGroups));
      return;
    }

    if (apiPath === "/library/folders" && request.method() === "GET") {
      await fulfillJson(route, 200, envelope({ folders: [] }));
      return;
    }

    if (apiPath === "/library/files" && request.method() === "GET") {
      await fulfillJson(route, 200, envelope({
        items: libraryFiles,
        total: libraryFiles.length,
        page: 1,
        page_size: 20,
      }));
      return;
    }

    const fileDetailMatch = apiPath.match(/^\/library\/files\/([^/]+)$/);
    if (fileDetailMatch && request.method() === "GET") {
      const file = libraryFiles.find((item) => item.file_id === fileDetailMatch[1]);
      if (file) {
        await fulfillJson(route, 200, envelope(file));
        return;
      }
    }

    const fileReferencesMatch = apiPath.match(/^\/library\/files\/([^/]+)\/references$/);
    if (fileReferencesMatch && request.method() === "GET") {
      await fulfillJson(route, 200, envelope({
        file_id: fileReferencesMatch[1],
        skill_count: fileReferencesMatch[1] === libraryFile.file_id ? 1 : 0,
        chat_count: 0,
        review_count: fileReferencesMatch[1] === libraryFile.file_id ? 2 : 0,
      }));
      return;
    }

    if (apiPath === `/library/files/${libraryFile.file_id}/text-preview` && request.method() === "GET") {
      await fulfillJson(route, 200, envelope({
        file_id: libraryFile.file_id,
        original_name: libraryFile.original_name,
        content_type: "text/plain",
        content: longTextContent,
        truncated: true,
      }));
      return;
    }

    await fulfillJson(route, 404, envelope({ message: `Unhandled test API route: ${apiPath}` }));
  });
}

async function waitForDialogSettled(dialog: Locator): Promise<void> {
  await expect(dialog).toHaveAttribute("data-state", "open");
  await dialog.page().waitForTimeout(150);
}

async function expectDialogBox(
  dialog: Locator,
  viewport: { width: number; height: number },
  desktopExpected: { width: number; height: number },
): Promise<void> {
  await waitForDialogSettled(dialog);
  const box = await dialog.boundingBox();
  expect(box).not.toBeNull();
  if (viewport.width >= 640) {
    expect(Math.abs((box?.width ?? 0) - desktopExpected.width)).toBeLessThanOrEqual(4);
    expect(Math.abs((box?.height ?? 0) - desktopExpected.height)).toBeLessThanOrEqual(4);
    return;
  }
  expect(box?.width ?? 0).toBeGreaterThanOrEqual(viewport.width - 48);
  expect(box?.width ?? 0).toBeLessThanOrEqual(viewport.width - 16);
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(viewport.height - 56);
  expect(box?.height ?? 0).toBeLessThanOrEqual(viewport.height - 16);
}

async function selectLibraryRow(page: Page, fileName: string): Promise<void> {
  await page
    .getByRole("row", { name: new RegExp(fileName) })
    .evaluate((element) => (element as HTMLElement).click());
}

const libraryOverlayViewports = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
] as const;

test.describe("library content overlays", () => {
  for (const viewport of libraryOverlayViewports) {
    test(`keeps manager and file preview dialogs in fixed frames on ${viewport.name}`, async ({ page }) => {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await mockLibraryApi(page);
    await page.goto("/library", { waitUntil: "networkidle" });

    await expect(page.getByRole("heading", { name: "文件库" })).toBeVisible();
    await expect(page.getByText(libraryFile.original_name)).toBeVisible();

    await page.getByRole("button", { name: "存储完整性" }).click();
    const storageDialog = page.getByTestId("storage-integrity-manager-dialog");
    await expect(storageDialog.getByText("最近扫描").first()).toBeVisible();
    await expect(storageDialog.locator(".animate-spin")).toHaveCount(0);
    await expectDialogBox(storageDialog, viewport, { width: 980, height: 756 });
    await page.keyboard.press("Escape");
    await expect(storageDialog).not.toBeVisible();

    await page.getByRole("button", { name: "重复文件管理" }).click();
    const duplicateDialog = page.getByTestId("duplicate-file-manager-dialog");
    await expect(duplicateDialog.getByText("重复病例资料.pdf").first()).toBeVisible();
    await expect(duplicateDialog.locator(".animate-spin")).toHaveCount(0);
    await expectDialogBox(duplicateDialog, viewport, { width: 1100, height: 780 });
    await page.keyboard.press("Escape");
    await expect(duplicateDialog).not.toBeVisible();

    await selectLibraryRow(page, libraryFile.original_name);
    await expect(page.getByText("引用统计")).toBeVisible();
    await page.getByRole("button", { name: /^预览$/ }).click();
    const previewDialog = page.getByTestId("library-file-preview-dialog");
    await expect(previewDialog.getByText("文本较长，当前仅显示前 200 KB。")).toBeVisible();
    await expect(previewDialog.locator(".animate-spin")).toHaveCount(0);
    await expectDialogBox(previewDialog, viewport, { width: 1200, height: 792 });

    const textPanelScrollable = await previewDialog.locator("pre").evaluate((node) => {
      const container = node.parentElement;
      return Boolean(container && container.scrollHeight > container.clientHeight);
    });
    expect(textPanelScrollable).toBe(true);

    await page.keyboard.press("Escape");
    await expect(previewDialog).not.toBeVisible();
    await page.getByLabel("关闭详情").click();

    await selectLibraryRow(page, unsupportedLibraryFile.original_name);
    await expect(page.getByText("该文件还没有可用的切片结果")).toBeVisible();
    await page.getByRole("button", { name: /^预览$/ }).click();
    await expect(previewDialog.getByText("当前文件类型暂不支持在线预览")).toBeVisible();
    await expectDialogBox(previewDialog, viewport, { width: 1200, height: 792 });
  });
  }
});
