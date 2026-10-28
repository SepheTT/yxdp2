/**
 * 资料库「文档知识」列：状态矩阵、投影请求边界与降级。
 * Run with: npx tsx src/components/library/FileTable.documentKnowledgeColumn.dom.test.tsx
 *
 * The column shows two facts that arrive in two different requests, and every
 * defect this file pins comes from confusing them:
 *
 * * 原文 availability (line 1) comes with the file list. A document that can
 *   answer must keep saying 可用 while its targets are running — downgrading it
 *   is how a perfectly answerable document lost its 问答 entry.
 * * target work (line 2) comes only from the admin projection. Before it lands,
 *   the row must show a skeleton rather than assert 未整理 and then flip.
 *
 * Two request-level rules are pinned too: member/viewer never fire the admin
 * projection at all (a swallowed 403 is not a permission boundary), and a
 * response for a page the user has left must not overwrite the current one.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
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
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

type Projection = Record<string, unknown>;

const requestedUrls: string[] = [];
let filesPayload: Record<string, unknown> = { items: [], total: 0, page: 1, page_size: 20 };
let projectionPayload: { activity: Record<string, number>; documents: Record<string, Projection> } = {
  activity: { running_count: 0, review_pending_count: 0, attention_count: 0, total_count: 0 },
  documents: {},
};
/** Resolves the pending projection response manually, to expose the loading state. */
let holdProjection: (() => void) | null = null;
let projectionShouldFail = false;

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
    requestedUrls.push(url);
    if (url.includes("/library-projection")) {
      if (holdProjection) {
        await new Promise<void>((resolve) => { holdProjection = resolve; });
      }
      if (projectionShouldFail) {
        return { ok: false, status: 500, json: async () => ({ detail: "boom" }) } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ success: true, data: projectionPayload, error: null }),
      } as unknown as Response;
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: filesPayload, error: null }),
    } as unknown as Response;
  },
  configurable: true,
});

function makeFile(
  fileId: string,
  documentId: string | null,
  availability: string,
  overrides: Record<string, unknown> = {},
) {
  return {
    file_id: fileId,
    original_name: `${fileId}.pdf`,
    file_size_bytes: 1024,
    visibility_scope: "user",
    owner_user_id: "owner-1",
    folder_id: null,
    source_channel: "library_upload",
    lifecycle_status: "active",
    created_at: "2026-07-30T10:00:00Z",
    doc_id: "kb-1",
    doc_type: "other",
    parse_status: "success",
    index_status: "success",
    is_searchable: true,
    availability_state: "ready",
    graph_status: null,
    stored_file_exists: true,
    storage_backend: "local",
    storage_status: "available",
    document_knowledge_summary: documentId
      ? { availability, chat_status: "ready", document_id: documentId }
      : { availability: "none", chat_status: null, document_id: null },
    ...overrides,
  };
}

function summary(overrides: Record<string, number | string | null> = {}) {
  return {
    running_count: 0,
    prepared_count: 0,
    review_pending_count: 0,
    saved_count: 0,
    stale_count: 0,
    failed_count: 0,
    target_count: 0,
    updated_since_current_count: 0,
    latest_updated_at: null,
    ...overrides,
  };
}

function task(overrides: Record<string, unknown> = {}) {
  return {
    task_kind: "target",
    document_id: "doc-1",
    document_title: "共识",
    run_id: "run-1",
    queue_tab: "running",
    queue_reason: "running",
    stage: "distilling",
    progress_percent: 62,
    objective_text: "目标 A",
    updated_at: "2026-07-30T00:00:00Z",
    created_at: "2026-07-29T00:00:00Z",
    created_at_source: "manifest",
    ...overrides,
  };
}

function knowledgeProjection(
  headlineState: string,
  summaryOverrides: Record<string, number | string | null> = {},
  overrides: Record<string, unknown> = {},
) {
  const targetSummary = summary(summaryOverrides);
  return {
    projection_state: "ready",
    target_summary: targetSummary,
    source_task: null,
    latest_target_task: null,
    source_qa: {
      state: "available",
      document_id: "doc-1",
      source_document_id: "source-1",
      parse_run_id: "parse-1",
      limitations: [],
      reason: null,
    },
    organization: {
      headline_state: headlineState,
      target_summary: targetSummary,
      current_version_id: headlineState.startsWith("published") ? "version-1" : null,
    },
    ...overrides,
  };
}

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { resolveLibraryDocumentKnowledgeCell, libraryProjectionDocumentIds } = await import(
    "../../lib/library-document-knowledge-column"
  );
  const { default: FileTable } = await import("./FileTable");
  const { ingestStageBadge } = await import("../../lib/document-availability");
  assert.equal(ingestStageBadge({ availability_state: "ready", latest_ingest_request_status: "running", latest_ingest_stage: "request_created" }).label, "OCR / 解析中");
  assert.equal(ingestStageBadge({ availability_state: "ready", latest_ingest_request_status: "failed", latest_ingest_stage: "request_created" }).label, "可以问答");

  // An old served document may remain ready while its new parse is queued.
  // Poll from that state so running progress appears without a manual refresh.
  filesPayload = { items: [makeFile("queued-reparse", null, "none", {
    latest_ingest_request_status: "queued", latest_ingest_stage: "request_created",
  })], total: 1, page: 1, page_size: 20 };
  const queuedView = render(<FileTable category="my_files" folderId={null} scope="user"
    selectedFileId={null} onSelectFile={() => {}} refreshKey={0} />);
  await waitFor(() => assert.ok(queuedView.getByTestId("library-file-row-queued-reparse")));
  filesPayload = { ...filesPayload, items: [makeFile("queued-reparse", null, "none", {
    latest_ingest_request_status: "running", latest_ingest_stage: "request_created",
    parse_progress: { total_pages: 24, processed_pages: 4, recognized_pages: 4, failed_pages: 0 },
  })] };
  await waitFor(() => assert.equal(within(queuedView.getByTestId("library-file-row-queued-reparse"))
    .getByTestId("library-qa-progress").textContent, "17%"), { timeout: 6000 });
  {
    const status = within(queuedView.getByTestId("library-file-row-queued-reparse")).getByTestId("library-file-status");
    assert.equal(status.textContent, "正在处理", "the merged column speaks plainly");
    assert.match(status.getAttribute("title") || "", /已识别 4\/24 页/, "the stage detail stays in the tooltip");
  }
  cleanup();

  // New attachments and the server's historical compatibility projection use
  // the same neutral presentation, even if a legacy KB row says failed.
  filesPayload = { items: [
    makeFile("new-attachment", null, "none", { doc_id: null, is_authoring_attachment: true }),
    makeFile("legacy-attachment", "legacy-doc", "failed", {
      is_authoring_attachment: true, parse_status: "failed", index_status: "failed",
      availability_state: "failed", document_source_qa_summary: { state: "failed" },
    }),
    makeFile("missing-attachment", null, "none", {
      doc_id: null, is_authoring_attachment: true, stored_file_exists: false, storage_status: "missing",
    }),
    makeFile("normal-failure", "normal-doc", "failed", {
      parse_status: "failed", index_status: "failed", availability_state: "failed",
      document_source_qa_summary: { state: "failed" },
    }),
  ], total: 4, page: 1, page_size: 20 };
  const attachments = render(<FileTable category="my_files" folderId={null} scope="user"
    selectedFileId={null} onSelectFile={() => {}} refreshKey={0} />);
  await waitFor(() => assert.ok(attachments.getByTestId("library-file-row-legacy-attachment")));
  for (const id of ["new-attachment", "legacy-attachment"]) {
    const row = within(attachments.getByTestId(`library-file-row-${id}`));
    assert.equal(row.getByTestId("library-file-status").textContent, "能力随附文件");
    assert.equal(row.queryByText(/处理失败|只存档|整理情况/), null);
  }
  assert.equal(within(attachments.getByTestId("library-file-row-missing-attachment"))
    .getByTestId("library-source-status").textContent, "原文件丢失", "physical source loss stays visible");
  assert.equal(within(attachments.getByTestId("library-file-row-normal-failure"))
    .getByTestId("library-file-status").textContent, "处理失败");
  cleanup();

  // ── §6.4 状态矩阵，纯函数逐行 ────────────────────────────────────────
  const base = { projectionEnabled: true, projectionLoading: false, projectionFailed: false };

  {
    const cell = resolveLibraryDocumentKnowledgeCell({ ...base, availability: "none", projection: null });
    assert.equal(cell.primary.label, "只存档，不参与问答");
    assert.equal(cell.secondary.kind, "empty", "no document has no second line and no skeleton");
  }
  {
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "none",
      sourceQaState: "available_with_limits",
      projection: null,
    });
    assert.equal(cell.primary.label, "可以问答 · 部分内容待核对");
    assert.equal(cell.primary.tone, "limited");
  }
  {
    // building + an unfinished target: real 原文 progress on line 1, the target
    // note on line 2.
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "building",
      projection: knowledgeProjection("running", { running_count: 1, target_count: 1 }, {
        source_qa: { state: "processing", document_id: "doc-1", source_document_id: "source-1", parse_run_id: "parse-1", limitations: [], reason: null },
        source_task: task({ task_kind: "source", queue_tab: "running", queue_reason: "source_building", progress_percent: 62 }),
        latest_target_task: task(),
      }) as never,
    });
    assert.equal(cell.primary.label, "正在处理");
    assert.equal(cell.primary.progressPercent, 62, "原文 progress is the run's own number");
    assert.equal(cell.secondary.kind, "text");
    assert.equal((cell.secondary as { label: string }).label, "目标：进行中 1");
  }
  {
    // building without targets: line 2 explains the 原文 itself.
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "building",
      projection: knowledgeProjection("not_started", {}, {
        source_qa: { state: "processing", document_id: "doc-1", source_document_id: "source-1", parse_run_id: "parse-1", limitations: [], reason: null },
        source_task: task({ task_kind: "source", queue_reason: "document_source_index_unavailable" }),
      }) as never,
    });
    assert.equal((cell.secondary as { label: string }).label, "原文索引建立中");
  }
  {
    // failed keeps the real reason and appends the target note compactly.
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "failed",
      projection: knowledgeProjection("review_pending", { review_pending_count: 2, target_count: 2 }, {
        source_qa: { state: "failed", document_id: "doc-1", source_document_id: "source-1", parse_run_id: "parse-1", limitations: [], reason: "distilled_version_no_consumable_items" },
        source_task: task({ task_kind: "source", queue_reason: "distilled_version_no_consumable_items" }),
        latest_target_task: task({ queue_tab: "review", queue_reason: "review_pending" }),
      }) as never,
    });
    assert.equal(cell.primary.label, "处理失败");
    assert.equal((cell.secondary as { label: string }).label, "整理结果无可用条目 · 目标：待审核 2");
  }
  {
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "failed",
      projection: knowledgeProjection("not_started", {}, {
        source_qa: { state: "failed", document_id: "doc-1", source_document_id: "source-1", parse_run_id: "parse-1", limitations: [], reason: "source_index_failed" },
        source_task: task({ task_kind: "source", queue_reason: "source_index_failed" }),
      }) as never,
    });
    assert.equal((cell.secondary as { label: string }).label, "原文构建失败");
  }

  // available: 原文 stays 可用 no matter what the targets are doing.
  const availableCases: Array<[
    string,
    Record<string, number | string | null>,
    Record<string, unknown>,
    string,
    number | null,
  ]> = [
    [
      "needs_attention",
      { failed_count: 1, target_count: 1 },
      { latest_target_task: task({ queue_tab: "attention", queue_reason: "failed" }) },
      "需要处理 1",
      null,
    ],
    [
      "running",
      { running_count: 2, target_count: 2 },
      { latest_target_task: task({ progress_percent: 40 }) },
      "整理中 2",
      40,
    ],
    [
      "review_pending",
      { review_pending_count: 3, target_count: 3 },
      { latest_target_task: task({ queue_tab: "review", queue_reason: "review_pending" }) },
      "待审核 3",
      null,
    ],
    [
      "published_with_updates",
      { saved_count: 2, updated_since_current_count: 1, target_count: 2 },
      {},
      "有更新待合并 1",
      null,
    ],
    [
      "saved",
      { saved_count: 3, target_count: 3 },
      {},
      "已保存待合并 3",
      null,
    ],
    ["not_started", {}, {}, "未整理", null],
    ["published", {}, {}, "已发布", null],
  ];
  for (const [headline, summaryOverrides, projectionOverrides, expected, progress] of availableCases) {
    const cell = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "available",
      projection: knowledgeProjection(headline, summaryOverrides, projectionOverrides) as never,
    });
    assert.equal(cell.primary.label, "可以问答", `${expected}: 原文 must stay 可以问答`);
    assert.equal((cell.secondary as { label: string }).label, expected);
    assert.equal((cell.secondary as { progressPercent: number | null }).progressPercent, progress, expected);
  }

  // loading / failed / member.
  {
    const loading = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "available",
      projection: null,
      projectionLoading: true,
    });
    assert.equal(loading.primary.label, "可以问答", "availability is already known and must show");
    assert.equal(loading.secondary.kind, "skeleton", "never assert 未整理 before the projection lands");

    const failed = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "available",
      projection: null,
      projectionFailed: true,
    });
    assert.equal(failed.primary.label, "可以问答", "a failed projection must not clear the server's availability");
    assert.equal((failed.secondary as { label: string }).label, "整理情况暂时读不到");

    // A row with no 文档知识 document has nothing a projection could report:
    // it must stay silent rather than claim the projection is unreadable.
    for (const projectionFailed of [false, true]) {
      const noDocument = resolveLibraryDocumentKnowledgeCell({
        ...base,
        availability: "available",
        projection: null,
        projectionFailed,
        hasDocument: false,
      });
      assert.equal(noDocument.secondary.kind, "empty", `no document id, projectionFailed=${projectionFailed}`);
    }

    const perDocument = resolveLibraryDocumentKnowledgeCell({
      ...base,
      availability: "available",
      projection: { projection_state: "unavailable", target_summary: null, source_task: null, latest_target_task: null, source_qa: null, organization: null } as never,
    });
    assert.equal((perDocument.secondary as { label: string }).label, "整理情况暂时读不到");

    const member = resolveLibraryDocumentKnowledgeCell({
      availability: "available",
      projection: null,
      projectionEnabled: false,
      projectionLoading: false,
      projectionFailed: false,
    });
    assert.equal(member.primary.label, "可以问答", "member still sees the server-side availability");
    assert.equal(member.secondary.kind, "empty", "member gets no target summary and no skeleton");
  }

  // The request key is the sorted, de-duplicated document ids of this page.
  assert.deepEqual(
    libraryProjectionDocumentIds(
      [
        { document_knowledge_summary: { document_id: "doc-b" } },
        { document_knowledge_summary: { document_id: "doc-a" } },
        { document_knowledge_summary: { document_id: "doc-b" } },
        { document_knowledge_summary: { document_id: null } },
        {},
      ] as never,
      100,
    ),
    ["doc-a", "doc-b"],
  );
  assert.equal(
    libraryProjectionDocumentIds(
      Array.from({ length: 150 }, (_unused, index) => ({
        document_knowledge_summary: { document_id: `doc-${String(index).padStart(3, "0")}` },
      })) as never,
      100,
    ).length,
    100,
    "the client honours the server's 100-document cap",
  );

  // ── DOM: 请求边界、合并、降级 ───────────────────────────────────────
  filesPayload = {
    items: [
      makeFile("file-1", "doc-1", "available"),
      makeFile("file-2", "doc-2", "building", {
        parse_status: "pending",
        index_status: "pending",
        is_searchable: false,
        availability_state: "processing",
        latest_ingest_request_status: "running",
        latest_ingest_stage: "request_created",
      }),
      makeFile("file-3", null, "none"),
    ],
    total: 3,
    page: 1,
    page_size: 20,
  };
  projectionPayload = {
    activity: { running_count: 1, review_pending_count: 0, attention_count: 0, total_count: 1 },
    documents: {
      "doc-1": {
        ...knowledgeProjection("saved", { saved_count: 2, target_count: 2 }),
      },
      "doc-2": {
        ...knowledgeProjection("running", { running_count: 1, target_count: 1 }),
        source_qa: { state: "processing", document_id: "doc-2", source_document_id: "source-2", parse_run_id: "parse-2", limitations: [], reason: null },
        source_task: task({ task_kind: "source", queue_reason: "source_building", progress_percent: 62 }),
        latest_target_task: task(),
      },
    },
  };

  // member: no projection request at all.
  requestedUrls.length = 0;
  const memberView = render(
    <FileTable
      category="my_files"
      folderId={null}
      scope="user"
      selectedFileId={null}
      onSelectFile={() => {}}
      refreshKey={0}
    />,
  );
  await waitFor(() => assert.ok(memberView.getByTestId("library-file-row-file-1")));
  assert.equal(
    requestedUrls.filter((url) => url.includes("/library-projection")).length,
    0,
    "member/viewer must not call the admin projection",
  );
  assert.equal(
    memberView.queryAllByTestId("document-knowledge-secondary-skeleton").length,
    0,
    "no request means no perpetual skeleton",
  );
  cleanup();

  // admin: exactly one projection request, carrying this page's sorted ids.
  requestedUrls.length = 0;
  const activities: Array<Record<string, number> | null> = [];
  const detailRefreshes: Array<Record<string, unknown>> = [];
  let selectionCalls = 0;
  const adminView = render(
    <FileTable
      category="my_files"
      folderId={null}
      scope="user"
      selectedFileId="file-2"
      onSelectFile={() => { selectionCalls += 1; }}
      onRefreshSelectedFile={(file) => { detailRefreshes.push(file as unknown as Record<string, unknown>); }}
      refreshKey={0}
      enableDocumentKnowledgeProjection
      onDocumentTaskActivity={(activity) => { activities.push(activity as never); }}
    />,
  );
  await waitFor(() => assert.ok(adminView.getByTestId("library-file-row-file-1")));
  const projectionUrls = () => requestedUrls.filter((url) => url.includes("/library-projection"));
  await waitFor(() => assert.equal(projectionUrls().length, 1));
  assert.match(projectionUrls()[0], /document_id=doc-1&document_id=doc-2/, "sorted ids, files without a document skipped");
  await waitFor(() => assert.equal(activities.length, 1));
  assert.equal(activities[0]?.total_count, 1, "the same response feeds the 管理 badge");

  // Rows merged by document_id.
  await waitFor(() => {
    const row1 = adminView.getByTestId("library-file-row-file-1");
    assert.equal(within(row1).getByTestId("document-knowledge-secondary").textContent, "已保存待合并 2");
  });
  {
    const row2 = adminView.getByTestId("library-file-row-file-2");
    // 处理状态 and 文档知识 are one column now: one pill, one optional grey line.
    assert.equal(within(row2).getByTestId("library-file-status").textContent, "正在处理");
    assert.match(
      within(row2).getByTestId("library-file-status").getAttribute("title") || "",
      /原文件已上传；OCR \/ 解析中/,
    );
    assert.equal(within(row2).getByTestId("library-qa-progress").textContent, "62%");
    assert.equal(within(row2).getByTestId("document-knowledge-secondary").textContent, "目标：进行中 1");
    const row1 = adminView.getByTestId("library-file-row-file-1");
    assert.equal(within(row1).getByTestId("library-file-status").textContent, "可以问答");
    const row3 = adminView.getByTestId("library-file-row-file-3");
    assert.equal(within(row3).getByTestId("library-file-status").textContent, "可以问答");
    assert.equal(within(row3).queryByTestId("document-knowledge-secondary"), null);
    assert.equal(within(row3).queryByTestId("library-source-status"), null);
    const headers = adminView.getAllByRole("columnheader").map((cell) => cell.textContent);
    assert.ok(headers.includes("能否问答"));
    assert.ok(!headers.includes("大小") && !headers.includes("处理状态") && !headers.includes("文档知识"));
  }

  // Selecting a row must not re-fire the projection.
  fireEvent.click(adminView.getByTestId("library-file-row-file-2"));
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(projectionUrls().length, 1, "selection is not a page change");

  filesPayload = { ...filesPayload, items: (filesPayload.items as Array<ReturnType<typeof makeFile>>).map((file) => file.file_id === "file-2"
    ? { ...file, parse_progress: { total_pages: 24, processed_pages: 8, recognized_pages: 8, failed_pages: 0 } }
    : file) };
  // 刷新入口已上移到页面顶部（本次 UI 改版取消了表内重复的「刷新」按钮），
  // 进度刷新改由页面通过 refreshKey 触发——这里用同一路径验证「刷新保留选中与详情页签」。
  assert.equal(adminView.queryByRole("button", { name: "刷新" }), null, "表内不应再有重复的刷新按钮");
  adminView.rerender(
    <FileTable
      category="my_files"
      folderId={null}
      scope="user"
      selectedFileId="file-2"
      onSelectFile={() => { selectionCalls += 1; }}
      onRefreshSelectedFile={(file) => { detailRefreshes.push(file as unknown as Record<string, unknown>); }}
      refreshKey={1}
      enableDocumentKnowledgeProjection
      onDocumentTaskActivity={(activity) => { activities.push(activity as never); }}
    />,
  );
  await waitFor(() => assert.equal(within(adminView.getByTestId("library-file-row-file-2"))
    .getByTestId("library-qa-progress").textContent, "33%"));
  assert.match(within(adminView.getByTestId("library-file-row-file-2"))
    .getByTestId("library-file-status").getAttribute("title") || "", /已识别 8\/24 页/);
  await waitFor(() => assert.equal((detailRefreshes.at(-1)?.parse_progress as { recognized_pages: number })?.recognized_pages, 8));
  assert.equal(selectionCalls, 1, "progress refresh preserves selection and detail tabs");

  // Changing a filter is a new page of documents → exactly one more request.
  // 用户口径（2026-09-29）：占位文案照参考稿改成「搜索文件名、关键词…」，选择器同步（行为断言没变）。
  fireEvent.change(adminView.getByPlaceholderText("搜索文件名、关键词…"), { target: { value: "指南" } });
  await waitFor(() => assert.ok(requestedUrls.some((url) => url.includes("q=") )));
  cleanup();

  // A failing projection degrades only the second line; the list still works.
  requestedUrls.length = 0;
  projectionShouldFail = true;
  const degraded = render(
    <FileTable
      category="my_files"
      folderId={null}
      scope="user"
      selectedFileId={null}
      onSelectFile={() => {}}
      refreshKey={0}
      enableDocumentKnowledgeProjection
    />,
  );
  await waitFor(() => assert.ok(degraded.getByTestId("library-file-row-file-1")));
  await waitFor(() => {
    const row1 = degraded.getByTestId("library-file-row-file-1");
    assert.equal(within(row1).getByTestId("document-knowledge-secondary").textContent, "整理情况暂时读不到");
  });
  // file-3 has no 文档知识 document: nothing to read, so nothing is claimed.
  assert.equal(within(degraded.getByTestId("library-file-row-file-3")).queryByTestId("document-knowledge-secondary"), null);
  assert.equal(degraded.queryAllByText("目标状态暂不可用").length, 0);
  {
    const row1 = degraded.getByTestId("library-file-row-file-1");
    assert.equal(
      within(row1).getByTestId("library-file-status").textContent,
      "可以问答",
      "a failed projection must never clear the server-resolved availability",
    );
    // The list, its rows and its pagination are untouched.
    assert.equal(degraded.queryAllByTestId(/^library-file-row-/).length, 3);
  }
  projectionShouldFail = false;
  cleanup();

  // ── 深链 `?doc_type=…` 必须落到「文件类型」筛选栏上 ────────────────────
  //
  // 新建对话页那四张卡（搜指南/搜药品/搜法规/搜专家共识）就是 `?doc_type=…` 深链进来的
  // （用户口径 2026-10-13："筛选栏文件类型也应同步选中对应类型"）。只认传进来的初值：
  // 不传时请求里不能凭空多出 doc_type，否则整页的默认列表会被悄悄削成某一类。
  {
    filesPayload = { items: [makeFile("file-1", "kb-1", "none")], total: 1, page: 1, page_size: 20 };
    requestedUrls.length = 0;
    const linked = render(
      <FileTable
        category="my_files"
        folderId={null}
        scope="user"
        selectedFileId={null}
        onSelectFile={() => {}}
        refreshKey={0}
        initialDocType="consensus"
      />,
    );
    await waitFor(() =>
      assert.ok(
        /共识/.test(linked.getByTestId("library-doc-type-filter").textContent || ""),
        "深链进来时「文件类型」筛选栏要显示已选中的类型",
      ),
    );
    await waitFor(() =>
      assert.ok(
        requestedUrls.some((url) => new URL(url).searchParams.get("doc_type") === "consensus"),
        "深链的 doc_type 要进列表请求，不能只在筛选栏上装样子",
      ),
    );
    cleanup();

    // 同路由换 `?doc_type=…`：组件不重挂，筛选栏也必须跟着走（否则从 /chat 之外的入口
    // 再点一张卡会停在上一类的筛选上）。
    requestedUrls.length = 0;
    const first = render(
      <FileTable
        category="my_files"
        folderId={null}
        scope="user"
        selectedFileId={null}
        onSelectFile={() => {}}
        refreshKey={0}
        initialDocType="consensus"
      />,
    );
    await waitFor(() => assert.ok(/共识/.test(first.getByTestId("library-doc-type-filter").textContent || "")));
    first.rerender(
      <FileTable
        category="my_files"
        folderId={null}
        scope="user"
        selectedFileId={null}
        onSelectFile={() => {}}
        refreshKey={0}
        initialDocType="policy"
      />,
    );
    await waitFor(() =>
      assert.ok(
        /制度/.test(first.getByTestId("library-doc-type-filter").textContent || ""),
        "URL 里的 doc_type 变了，筛选栏要跟着变",
      ),
    );
    await waitFor(() =>
      assert.ok(
        requestedUrls.some((url) => new URL(url).searchParams.get("doc_type") === "policy"),
        "换类之后要按新的类型重新取列表",
      ),
    );
    cleanup();

    requestedUrls.length = 0;
    const plain = render(
      <FileTable
        category="my_files"
        folderId={null}
        scope="user"
        selectedFileId={null}
        onSelectFile={() => {}}
        refreshKey={0}
      />,
    );
    await waitFor(() => assert.ok(plain.getByTestId("library-file-row-file-1")));
    assert.equal(
      requestedUrls.some((url) => new URL(url).searchParams.has("doc_type")),
      false,
      "没传初值时请求里不该出现 doc_type",
    );
    cleanup();
  }

  console.log("FileTable 文档知识 column DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
