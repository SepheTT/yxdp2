/**
 * FileDetailPanel's document-content and document-knowledge boundaries.
 * Run with: npx tsx src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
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
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, {
    value() { return false; },
    configurable: true,
  });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => clearTimeout(handle),
  configurable: true,
});

type Refs = {
  document_knowledge_count: number;
  document_knowledge_document_id: string | null;
  document_knowledge_relationship_status: string | null;
  document_knowledge_run_id: string | null;
  document_knowledge_run_state: string | null;
};

let currentRefs: Refs;
let referencesFailure = false;
let currentRole = "admin";
let parsedTableDetailMode: "empty" | "known_cell" | "unknown_dimensions" = "empty";
const parsedContentUrls: string[] = [];
const structureUrls: string[] = [];
let sectionLabel = "1.1 用药原则";
let rawText = "原文正文";
let identityResponse: Record<string, unknown> = {};
let identityRequests = 0;
let supplementRequests = 0;
const askedFileIds: string[] = [];

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
    if (url.endsWith("/library/files/file-1/download?inline=1")) {
      return new Response(new Blob(["%PDF fixture"], { type: "application/pdf" }));
    }
    if (url.includes("/text-supplements") || url.includes("/body-versions")) supplementRequests += 1;
    if (url.includes("/identity")) {
      identityRequests += 1;
      return { ok: true, status: 200, json: async () => ({ success: true, data: identityResponse, error: null }) } as unknown as Response;
    }
    if (referencesFailure && url.includes("/references")) return { ok: false, status: 403, statusText: "Forbidden", json: async () => ({ detail: "FORBIDDEN" }) } as Response;
    if (url.includes("/parsed-content")) parsedContentUrls.push(url);
    if (url.includes("/document-structure")) structureUrls.push(url);
    const body = url.includes("/document-structure")
      ? {
          source_document_id: "doc-1", parse_run_id: "parse-1", annotation_id: "ann-1", projection_id: "proj-1",
          schema_versions: { document_ir: "document_ir/v3", annotation: "document_structure_annotation/v3", ruleset: "document_structure_rules/v5", projection: "document_retrieval_projection/v3" },
          document_ir_hash: "ir-hash-1", annotation_hash: "ann-hash-1", projection_hash: "proj-hash-1",
          metrics: { structure_resolved_coverage: 0.95, unresolved_unit_count: 3 }, total_nodes: 1, total_units: 4,
          evidence_state: "partial_with_limits",
          projection_summary: { child_chunk_count: 12, semantic_parent_count: 3, returned_unit_count: 3, excluded_unit_count: 1, partial_source_unit_count: 1, chunk_policy: { child_max_tokens: 384 }, lexical_analyzer_version: "cjk_lexical_analyzer/v1" },
          nodes: [{ display_type: "node", structure_node_id: "node-1", node_kind: "section", label: sectionLabel, path: ["1", sectionLabel], eligibility: "parent_expandable", child_count: 0, span_conflicts: [], start_page_no: 2, end_page_no: 2 }],
          units: [{ display_type: "unit", source_unit_id: "block:b1", unit_kind: "block", unit_id: "b1", unit_order: 0, path: ["1", "1.1 用药原则"], resolution_status: "resolved", page_no: 2, source_boundary_status: "verified", source_fragment_coverage_status: "partial", retrieval_status: "returned", retrieval_chunk_count: 2, text_preview: "检索证据正文" }],
          unresolved: [], next_cursor: null, generated_at: "2026-08-16T00:00:00Z",
        }
      : url.includes("/parsed-content/tables/t1")
      ? {
          table_id: "t1", page_no: 2, page_numbers: [2], caption: ["表 1"], footnote: [], headers: [],
          structure_status: "structured",
          row_count: parsedTableDetailMode === "unknown_dimensions" ? null : 2,
          column_count: parsedTableDetailMode === "unknown_dimensions" ? null : 2,
          matrix_status: "untrusted", slot_map_hash: null,
          slot_map_unknown_reasons: parsedTableDetailMode === "unknown_dimensions" ? ["matrix_dimensions_missing"] : ["cell_value_unknown"],
          slot_map: [],
          cells: parsedTableDetailMode === "known_cell"
            ? [{ row_id: "r1", cell_id: "c1", row_index: 1, column_index: 1, rowspan: 1, colspan: 1, is_header: false, header_path: [], cell_value_state: "source_value", text: "已知旧值" }]
            : [],
        }
      : url.includes("/parsed-content/figures/f1") && !url.endsWith("/asset")
        ? {
            figure_id: "f1", page_no: 9, figure_kind: "flowchart",
            bbox: [366, 520, 895, 872], bbox_space: "mineru_normalized_1000",
            parse_run_id: "parse-1", graph_extraction_status: "needs_human_review",
            graph_review_status: "unreviewed", graph_hash: "sha256:graph",
            qa_eligible: false, ambiguities: ["node_touches_crop_edge"],
            nodes: [
              { node_id: "n1", node_kind: "start", text: "起点" },
              { node_id: "n2", node_kind: "terminal", text: "终点" },
            ],
            edges: [{ edge_id: "e1", from_node_id: "n1", to_node_id: "n2", condition_label: "阳性" }],
          }
      : url.includes("/references")
      ? { file_id: "file-1", skill_count: 0, chat_count: 0, review_count: 0, ...currentRefs }
      : url.includes("/folders")
        ? { folders: [] }
        : url.includes("/parsed-content")
          ? {
              source_kind: "canonical_ir",
              source_document_id: "doc-1",
              document_id: "doc-1",
              parse_run_id: "parse-1",
              document_ir_hash: "ir-hash-1",
              state: "ready",
              capabilities: { text: "available", tables: "available_with_limits", figures: "available_with_limits" },
              limitations: ["table_structure_untrusted", "figure_structure_unavailable"],
              total: 3,
              items: [
                { kind: "text", id: "b1", text: rawText, page_no: 1, source_kind: "canonical_ir" },
                {
                  kind: "table", id: "t1", page_no: 2, caption: ["表 1"], structure_status: "structured",
                  footnote: ["注：低危≤7分；肝脏相关疾病包括急性和慢性肝炎。"],
                  matrix_status: "untrusted", row_count: 2, column_count: 2, slot_map_unknown_reasons: ["cell_value_unknown"],
                },
                {
                  kind: "figure", id: "f1", page_no: 9, figure_kind: "flowchart",
                  graph_extraction_status: "needs_human_review", graph_review_status: "unreviewed",
                  graph_hash: "sha256:graph", qa_eligible: false, node_count: 2, edge_count: 1,
                },
              ],
              next_cursor: null,
              generated_at: "2026-08-14T00:00:00Z",
            }
          : {};
    return {
      ok: true,
      status: 200,
      json: async () => ({ success: true, data: body, error: null }),
      blob: async () => new Blob(["png"], { type: "image/png" }),
    };
  },
  configurable: true,
});

const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: currentRole, user_id: "owner-1" } }), useOptionalAuth: () => ({ user: { role: currentRole, user_id: "owner-1" }, loading: false }) },
} as never;

function makeFile(overrides: Record<string, unknown> = {}) {
  return {
    file_id: "file-1",
    original_name: "guideline.pdf",
    file_size_bytes: 100,
    visibility_scope: "user" as const,
    owner_user_id: "owner-1",
    folder_id: null,
    source_channel: "document_distillation",
    lifecycle_status: "active" as const,
    created_at: "2026-07-25T00:00:00Z",
    doc_id: null,
    doc_type: null,
    parse_status: null,
    index_status: null,
    is_searchable: false,
    graph_status: null,
    stored_file_exists: true,
    ...overrides,
  };
}

const NO_KNOWLEDGE: Refs = {
  document_knowledge_count: 0,
  document_knowledge_document_id: null,
  document_knowledge_relationship_status: "unlinked",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

const READY_KNOWLEDGE: Refs = {
  document_knowledge_count: 1,
  document_knowledge_document_id: "doc-1",
  document_knowledge_relationship_status: "ready",
  document_knowledge_run_id: null,
  document_knowledge_run_state: null,
};

async function mount(
  file: ReturnType<typeof makeFile>,
  refs: Refs,
  category = "my_files",
  projection: Record<string, unknown> | null = null,
) {
  const { render, waitFor } = await import("@testing-library/react");
  const { default: FileDetailPanel } = await import("./FileDetailPanel");
  currentRefs = refs;
  const view = render(
    <FileDetailPanel
      file={file as never}
      category={category}
      onClose={() => {}}
      onFileChanged={() => {}}
      onFileUpdated={() => {}}
      onAskDocument={(fileId) => askedFileIds.push(fileId)}
      documentKnowledgeProjection={projection as never}
    />,
  );
  await waitFor(() => assert.ok(view.container.querySelector(".file-detail-panel")));
  return view;
}

async function run() {
  const { cleanup, render, waitFor, fireEvent, within } = await import("@testing-library/react");

  /** Download / 查看系统识别的内容 / 按目标整理 live in the ⋯ menu. */
  function openMenu(view: Awaited<ReturnType<typeof mount>>) {
    if (dom.window.document.querySelector('[role="menu"]')) return;
    fireEvent.keyDown(view.getByRole("button", { name: "更多操作" }), { key: "ArrowDown", code: "ArrowDown" });
  }
  const isDisabled = (el: HTMLElement) => el.getAttribute("aria-disabled") === "true" || el.hasAttribute("data-disabled");
  async function openMaintenance(view: Awaited<ReturnType<typeof mount>>) {
    fireEvent.click(view.getByTestId("file-detail-maintenance-entry"));
    return waitFor(() => view.getByTestId("file-maintenance-drawer"));
  }

  {
    const view = await mount(makeFile({ doc_id: "ocr-doc", availability_state: "processing", parse_status: "running",
      latest_ingest_request_status: "running", latest_ingest_stage: "request_created",
      parse_progress: { total_pages: 24, processed_pages: 8, recognized_pages: 8, failed_pages: 0 } }), NO_KNOWLEDGE);
    assert.equal(view.getByTestId("file-detail-parse-progress").textContent?.trim(), "已识别 8/24 页");
    cleanup();
  }

  // B05: references denial ends loading and can recover without reopening detail.
  {
    referencesFailure = true;
    const view = await mount(makeFile(), NO_KNOWLEDGE);
    await waitFor(() => assert.ok(view.getByText(/加载整理状态失败/)));
    assert.equal(view.queryByText("正在确认整理状态…"), null);
    referencesFailure = false;
    fireEvent.click(view.getByRole("button", { name: "重试" }));
    await waitFor(() => assert.equal(view.queryByText(/加载整理状态失败/), null));
    openMenu(view);
    await waitFor(() => assert.ok(view.getByTestId("document-knowledge-action")));
    assert.equal(view.queryByText(/加载整理状态失败/), null);
    cleanup();
  }

  // The two old user-facing viewers are replaced by exactly one content entry.
  {
    const view = await mount(
      makeFile({
        active_parse_run_id: "parse-1",
        document_knowledge_summary: { availability: "available", chat_status: "ready", document_id: "doc-1" },
        document_source_qa_summary: { state: "available_with_limits", limitations: ["figure_structure_unavailable"], reason: "structure_limits_present" },
        document_identity_conflict: {code:'filename_body_subject_conflict',filename_subject:'主题甲',body_subject:'主题乙',message:'文件名与正文识别出的主体不一致：请核对原件。'},
      }),
      READY_KNOWLEDGE,
      "my_files",
      {
        projection_state: "ready",
        target_summary: {
          running_count: 0, prepared_count: 0, review_pending_count: 0, saved_count: 0,
          stale_count: 0, failed_count: 0, target_count: 0, updated_since_current_count: 0,
          latest_updated_at: null,
        },
        source_task: null,
        latest_target_task: null,
        source_qa: {
          state: "available_with_limits", document_id: "doc-1", source_document_id: "source-1",
          parse_run_id: "parse-1", limitations: ["figure_structure_unavailable"], reason: null,
        },
        organization: {
          headline_state: "not_started",
          current_version_id: null,
          target_summary: {
            running_count: 0, prepared_count: 0, review_pending_count: 0, saved_count: 0,
            stale_count: 0, failed_count: 0, target_count: 0, updated_since_current_count: 0,
            latest_updated_at: null,
          },
        },
      },
    );
    // One plain-word status card: exactly one 能否问答 answer, no second badge.
    assert.equal(view.getAllByTestId("file-availability-badge").length, 1);
    assert.equal(view.getByTestId("file-availability-badge").textContent, "能否问答：能");
    assert.match(view.getByTestId('file-subject-conflict').textContent || '', /主体不一致/);
    assert.equal(view.getByTestId("file-detail-availability-summary").getAttribute("data-tone"), "success");
    assert.doesNotMatch(view.container.textContent || "", /原文问答：|整理结果：/);
    assert.match(view.getByTestId("file-detail-qa-explanation").textContent || "", /部分内容需要对照原件核对/);
    // Nothing organised yet: no 整理成果 row at all.
    assert.equal(view.queryByTestId("file-detail-organization-result"), null);
    assert.doesNotMatch(view.container.textContent || "", /整理成果/);
    assert.equal(view.getByTestId("library-document-ask-primary").textContent?.includes("问原文"), true);
    fireEvent.click(view.getByTestId("library-document-ask-primary"));
    assert.deepEqual(askedFileIds.splice(0), ["file-1"]);

    openMenu(view);
    await waitFor(() => assert.ok(view.getByTestId("document-parsed-content-action")));
    const contentButton = view.getByTestId("document-parsed-content-action");
    assert.equal(contentButton.textContent?.replace(/\s+/g, ""), "查看识别内容");
    assert.equal(view.queryByText("查看资料库索引切片"), null);
    assert.equal(view.queryByText("查看原文切片"), null);
    assert.equal(view.queryByText("查看文档知识"), null);
    assert.ok(view.getByTestId("document-knowledge-new-target"));

    fireEvent.click(contentButton);
    await waitFor(() => assert.ok(view.getByTestId("document-parsed-content-drawer")));
    const chapter = await view.findByRole("treeitem", { name: /1.1 用药原则/ });
    await view.findByText("原文正文");
    assert.ok(view.getByRole("complementary", { name: "目录" }));
    assert.equal(view.queryByTestId("parsed-content-ask-document"), null);
    assert.ok(view.getByRole("button", { name: "查看原件" }));
    assert.ok(view.getByRole("button", { name: "显示页眉页脚" }));
    fireEvent.click(chapter);
    await waitFor(() => assert.ok(parsedContentUrls.some(url => url.includes("page_no=2"))));
    await view.findByRole("heading", { name: "第 2 页", level: 3 });
    const previewTrigger = view.getByRole("button", { name: "查看原件" });
    fireEvent.click(previewTrigger);
    const preview = await view.findByTestId("library-file-preview-dialog");
    await waitFor(() => assert.match(preview.querySelector("iframe")?.getAttribute("src") || "", /#page=2&view=FitH$/));
    fireEvent.click(within(preview).getByRole("button", { name: "关闭" }));
    await waitFor(() => assert.equal(view.queryByTestId("library-file-preview-dialog"), null));
    await waitFor(() => assert.equal(dom.window.document.activeElement, previewTrigger));
    assert.ok(view.getByRole("dialog", { name: /识别内容/ }));
    const tableCard = view.getByTestId("parsed-content-table");
    assert.match(tableCard.textContent || "", /结构不可信/);
    assert.match(tableCard.textContent || "", /表注.*低危≤7分.*急性和慢性肝炎/);
    const matrixStatusButton = view.getByRole("button", { name: "查看表格识别结果" });
    fireEvent.click(matrixStatusButton);
    await waitFor(() => assert.equal(view.getAllByText("[未知]").length, 4));
    assert.match(tableCard.textContent || "", /已展开表格识别结果/);
    assert.match(tableCard.textContent || "", /表注.*低危≤7分.*急性和慢性肝炎/);
    assert.match(parsedContentUrls.at(-1) || "", /\/parsed-content\/tables\/t1$/);
    fireEvent.click(view.getByRole("button", { name: "查看结构状态" }));
    await waitFor(() => assert.ok(view.getByRole("button", { name: "确认无误" })));
    assert.ok(view.getByRole("button", { name: "需要修改" }));
    assert.ok(view.getByText("起点 → [阳性] 终点"));
    assert.ok(view.getByRole("button", { name: "拒绝结构" }));
    cleanup();
  }

  // Legacy cell text remains visible but is explicitly marked unverified;
  // slots without a source value remain unknown.
  {
    parsedTableDetailMode = "known_cell";
    parsedContentUrls.length = 0;
    const view = await mount(makeFile({ active_parse_run_id: "parse-1" }), READY_KNOWLEDGE);
    openMenu(view);
    fireEvent.click(view.getByTestId("document-parsed-content-action"));
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    const tableCard = view.getByTestId("parsed-content-table");
    fireEvent.click(view.getByRole("button", { name: "查看表格识别结果" }));
    await waitFor(() => assert.ok(view.getByText("[未验证] 已知旧值")));
    assert.equal(view.getAllByText("[未知]").length, 3);
    assert.equal(tableCard.querySelectorAll("td").length, 4);
    cleanup();
  }

  // Unknown dimensions produce an explicit limitation instead of an empty
  // table that looks like a successful expansion.
  {
    parsedTableDetailMode = "unknown_dimensions";
    parsedContentUrls.length = 0;
    const view = await mount(makeFile({ active_parse_run_id: "parse-1" }), READY_KNOWLEDGE);
    openMenu(view);
    fireEvent.click(view.getByTestId("document-parsed-content-action"));
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    const tableCard = view.getByTestId("parsed-content-table");
    fireEvent.click(view.getByRole("button", { name: "查看表格识别结果" }));
    await waitFor(() => assert.match(tableCard.textContent || "", /表格行列待核对，可查看原件/));
    assert.doesNotMatch(tableCard.textContent || "", /matrix_dimensions_missing/);
    assert.equal(tableCard.querySelector("table"), null);
    cleanup();
    parsedTableDetailMode = "empty";
  }

  // Generic KB content remains readable through the same entry; raw index data
  // is a separate administrator-only diagnostic action.
  {
    currentRole = "admin";
    const view = await mount(
      makeFile({ source_channel: "library_upload", doc_id: "kb-1", index_status: "success", is_searchable: true, document_source_qa_summary: { state: "available", limitations: [] } }),
      NO_KNOWLEDGE,
    );
    assert.ok(view.getByTestId("library-document-ask-primary"));
    openMenu(view);
    const contentButton = view.getByTestId("document-parsed-content-action");
    assert.ok(!isDisabled(contentButton));
    fireEvent.keyDown(contentButton, { key: "Escape", code: "Escape" });
    const maintenance = await openMaintenance(view);
    assert.ok(maintenance.querySelector('[data-testid="document-index-diagnostics-action"]'));
    assert.equal(view.queryByText("查看资料库索引切片"), null);
    assert.equal(view.queryByText("查看原文切片"), null);
    cleanup();
  }

  // Canonical system-KB files can open source Q&A even though target
  // organization remains limited to the administrator's personal files.
  {
    const view = await mount(
      makeFile({
        source_channel: "system_kb_upload",
        visibility_scope: "system",
        owner_user_id: "system",
        doc_id: "system-doc-1",
        document_source_qa_summary: { state: "available", limitations: [] },
      }),
      NO_KNOWLEDGE,
      "system_knowledge_base",
    );
    assert.ok(view.getByTestId("library-document-ask-primary"));
    assert.equal(view.queryByTestId("document-knowledge-section"), null);
    // Tags under the name: size, who can see it, and where a system file came from.
    const tags = view.getByTestId("file-detail-tags").textContent || "";
    assert.match(tags, /100 B/);
    assert.match(tags, /所有人可见/);
    assert.equal(view.getByTestId("file-detail-source-tag").textContent, "资料库上传");
    fireEvent.click(view.getByTestId("library-document-ask-primary"));
    assert.deepEqual(askedFileIds.splice(0), ["file-1"]);
    cleanup();
  }

  // A file without a document or active parse cannot open an empty drawer.
  {
    const view = await mount(makeFile(), NO_KNOWLEDGE);
    assert.equal(view.getByTestId("file-availability-badge").textContent, "能否问答：不能");
    assert.match(view.getByTestId("file-detail-tags").textContent || "", /仅自己可见/);
    assert.equal(view.queryByTestId("file-detail-source-tag"), null);
    // Normal or archive-only: no extra explanation, no 需要注意 block.
    assert.match(view.getByTestId("file-detail-qa-explanation").textContent || "", /仅供查阅|暂不支持问原文/);
    assert.equal(view.queryByTestId("file-detail-attention"), null);
    openMenu(view);
    assert.equal(view.queryByTestId("document-parsed-content-action"), null);
    cleanup();
  }

  // File read permission is independent from the admin-only organization UI;
  // a member still gets the unified content view when a generic doc exists.
  {
    currentRole = "member";
    supplementRequests = 0;
    const view = await mount(
      makeFile({
        source_channel: "library_upload", doc_id: "kb-1", active_parse_run_id: "parse-1",
        document_source_qa_summary: { state: "available", limitations: [] },
        document_structure_summary: {
          status: "ready", block_count: 25, table_count: 17, table_cell_count: 70,
          untrusted_table_count: 17, warning_count: 0,
        },
      }),
      NO_KNOWLEDGE,
    );
    // Every role that can see the file can ask its 原文.
    fireEvent.click(view.getByTestId("library-document-ask-primary"));
    assert.deepEqual(askedFileIds.splice(0), ["file-1"]);
    assert.equal(view.queryByTestId("file-detail-admin"), null);
    assert.equal(view.queryByText(/管理（仅管理员可见）/), null);
    openMenu(view);
    assert.ok(view.getByTestId("document-parsed-content-action"));
    assert.equal(view.queryByTestId("document-knowledge-action"), null);
    assert.equal(view.queryByTestId("document-knowledge-new-target"), null);
    // Owner of the file: the edit group is offered.
    assert.ok(view.getByRole("menuitem", { name: "重命名…" }));
    assert.match(view.getByTestId("library-document-quality").textContent || "", /17 张表格识别结果尚未核准/);
    fireEvent.click(view.getByTestId("document-parsed-content-action"));
    assert.equal(view.queryByText("显示补录痕迹"), null);
    assert.equal(view.queryByText("正文版本记录"), null);
    assert.equal(view.queryByText("技术详情"), null);
    assert.equal(supplementRequests, 0);
    cleanup();
    currentRole = "admin";
  }

  // A still-open drawer reads the new source from page one, even if only projection changes.
  {
    currentRole = "member";
    const { DocumentParsedContentDrawer } = await import("./DocumentParsedContentDrawer");
    const file = makeFile({ doc_id: "doc-1", active_parse_run_id: "parse-1", active_retrieval_projection_id: "proj-1" });
    const drawer = (parse: string, projection: string) => <DocumentParsedContentDrawer open onOpenChange={() => {}}
      file={{ ...file, active_parse_run_id: parse, active_retrieval_projection_id: projection }} />;
    const view = render(drawer("parse-1", "proj-1"));
    await waitFor(() => assert.ok(view.getByRole("treeitem", { name: /用药原则/ })));
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    for (const [parse, projection, title, text, previousTitle, previousText] of [
      ["parse-1", "proj-2", "新版章节", "新版正文", "用药原则", "原文正文"],
      ["parse-2", "proj-2", "重新识别章节", "重新识别正文", "新版章节", "新版正文"],
    ]) {
      sectionLabel = title;
      rawText = text;
      view.rerender(drawer(parse, projection));
      assert.equal(Boolean(view.queryByText(previousText)), false);
      await waitFor(() => assert.ok(view.getByRole("treeitem", { name: new RegExp(title) })));
      assert.equal(Boolean(view.queryByRole("treeitem", { name: new RegExp(previousTitle) })), false);
      assert.doesNotMatch(structureUrls.at(-1) || "", /cursor=/);
      await waitFor(() => assert.ok(view.getByText(text)));
      assert.doesNotMatch(parsedContentUrls.at(-1) || "", /cursor=/);
    }
    cleanup();
    sectionLabel = "1.1 用药原则";
    rawText = "原文正文";
    currentRole = "admin";
  }

  // Structural statistics expose limitations instead of naming parser vendors.
  {
    const view = await mount(
      makeFile({
        source_channel: "library_upload",
        doc_id: "kb-structure-1",
        document_structure_summary: {
          status: "ready", page_semantics: "logical_partition", block_count: 8,
          table_count: 2, table_cell_count: 18, warning_count: 1,
          matrix_safe_table_count: 0, limited_table_count: 1, untrusted_table_count: 1,
          figure_count: 1, structured_figure_count: 0,
        },
      }),
      NO_KNOWLEDGE,
    );
    await openMaintenance(view);
    const disclosure = Array.from(view.getByTestId("file-maintenance-drawer").querySelectorAll("details"))
      .find(item => item.querySelector("summary")?.textContent === "技术详情")!;
    disclosure.open = true;
    fireEvent(disclosure, new Event("toggle"));
    const summary = await view.findByTestId("document-structure-summary");
    assert.match(summary.textContent || "", /8 个内容块 · 2 张表格 · 18 个单元格/);
    assert.match(summary.textContent || "", /1 张表格需要限制/);
    assert.doesNotMatch(summary.textContent || "", /LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);
    cleanup();
  }

  // A real organisation result gets one 整理成果 row that opens it.
  {
    const target_summary = {
      running_count: 0, prepared_count: 0, review_pending_count: 0, saved_count: 0,
      stale_count: 0, failed_count: 0, target_count: 1, updated_since_current_count: 2,
      latest_updated_at: null,
    };
    const view = await mount(
      makeFile({ active_parse_run_id: "parse-1", document_knowledge_summary: { availability: "available", chat_status: "ready", document_id: "doc-1" } }),
      READY_KNOWLEDGE,
      "my_files",
      {
        projection_state: "ready", target_summary, source_task: null, latest_target_task: null, source_qa: null,
        organization: { headline_state: "published_with_updates", current_version_id: "v1", target_summary },
      },
    );
    await waitFor(() => assert.ok(view.getByTestId("file-detail-organization-result")));
    assert.equal(view.getByTestId("file-detail-organization-result").textContent, "整理成果：已发布 · 有更新待合并");
    cleanup();
  }

  // Identity facts: read once, summarised in 资料信息, flagged in 需要注意, and
  // reachable from the admin rows with their current state.
  {
    const labelCard = {
      schema_version: 1, source_snapshot: {}, proposed_changes: { doc_type: "drug_label", version_label: null, effective_date: null },
      publication_year: null, publisher: null, authority_level: "unknown", applicable_departments: [], diseases: [], drugs: [],
      product: { generic_name: "药片", dosage_form: "片", specifications: ["5mg"], manufacturer: "甲厂",
        approval_number: "示例批准号" }, issues: [], sections: [],
      provenance: { "product.generic_name": [{ page_no: 1 }], "product.specifications": { source: "filename" } },
    };
    identityResponse = {
      doc_id: "kb-label", revision: 3, state: "confirmed", source_snapshot: {}, card: labelCard, draft: null, formal: labelCard.proposed_changes,
      confirmed_by: "admin", confirmed_at: "2026-10-01T00:00:00Z", document_family_key: "family", source_version_state: "superseded",
      replaced_by_doc_id: "next", replacement_file_id: "next-file", replacement_target_doc_id: null, default_retrieval_excluded: true,
      events: [], preferences: { revision: 0, products: {} },
    };
    identityRequests = 0;
    const view = await mount(
      makeFile({ source_channel: "library_upload", doc_id: "kb-label", doc_type: "drug_label", lifecycle_status: "archived" }),
      NO_KNOWLEDGE,
    );
    await waitFor(() => assert.ok(view.getByTestId("file-detail-superseded")));
    const attention = view.getByTestId("file-detail-attention").textContent || "";
    assert.match(attention, /已被新版替代/);
    assert.match(attention, /不参与默认检索/);
    assert.match(attention, /已归档，不出现在默认列表/);
    assert.ok(view.getByRole("button", { name: "恢复" }));
    assert.equal(view.getByRole("link", { name: "查看新版" }).getAttribute("href"), "/library?file_id=next-file");
    const info = view.getByTestId("file-detail-info").textContent || "";
    assert.match(view.getByRole("region", { name: "资料身份" }).textContent || "", /已确认/);
    assert.match(info, /通用名药片剂型/);
    assert.match(info, /剂型片/);
    assert.match(info, /规格5mg 文件名/);
    assert.match(info, /批准文号示例批准号/);
    assert.match(info, /生产厂家甲厂/);
    assert.match(info, /所在目录未归类/);
    assert.match(info, /上传我/);
    assert.match(view.getByTestId("file-detail-identity-entry").textContent || "", /已确认/);
    assert.match(view.getByTestId("file-detail-version-entry").textContent || "", /已被替代/);
    assert.equal(identityRequests, 1, "identity is read once per file");
    const maintenance = await openMaintenance(view);
    assert.doesNotMatch(maintenance.textContent || "", /所有者编号/);
    const technical = Array.from(maintenance.querySelectorAll("details")).find(item => item.querySelector("summary")?.textContent === "技术详情")!;
    technical.open = true;
    fireEvent(technical, new Event("toggle"));
    await waitFor(() => assert.match(maintenance.textContent || "", /所有者编号/));
    assert.doesNotMatch(maintenance.textContent || "", /\bsuccess\b|\bactive\b/);
    cleanup();
    identityResponse = {};
  }

  // A failed file the user may rebuild gets 重新处理 as its primary action.
  {
    currentRole = "member";
    const view = await mount(
      makeFile({ source_channel: "library_upload", doc_id: "kb-failed", availability_state: "failed", index_status: "failed", parse_status: "failed" }),
      NO_KNOWLEDGE,
    );
    assert.equal(view.getByTestId("file-availability-badge").textContent, "能否问答：不能");
    assert.equal(view.getByTestId("file-detail-availability-summary").getAttribute("data-tone"), "danger");
    assert.ok(view.getByTestId("file-detail-reprocess-primary"));
    assert.equal(view.queryByTestId("library-document-ask-primary"), null);
    cleanup();
    currentRole = "admin";
  }

  // A viewer only gets the read-only menu group.
  {
    currentRole = "viewer";
    const view = await mount(makeFile({ source_channel: "library_upload", doc_id: "kb-1" }), NO_KNOWLEDGE);
    openMenu(view);
    assert.ok(view.getByRole("menuitem", { name: "下载原文件" }));
    for (const name of ["重命名…", "移动到…", "归档", "删除…"]) {
      assert.equal(view.queryByRole("menuitem", { name }), null, name);
    }
    cleanup();
    currentRole = "admin";
  }

  console.log("FileDetailPanel document-content DOM test: passed");
}

test("file detail document and knowledge actions", run);

test("file detail shows unconfirmed tables only in the use notice and keeps the missing-page warning", async () => {
  const { cleanup, within } = await import("@testing-library/react");
  try {
    for (const role of ["admin", "member"]) {
      currentRole = role;
      const view = await mount(
        makeFile({
          source_channel: "library_upload", doc_id: "doc-1", active_parse_run_id: "parse-1",
          document_source_qa_summary: { state: "available_with_limits", limitations: [] },
          document_structure_summary: { status: "ready", untrusted_table_count: 4 },
          document_quality: { state: "needs_attention", issues: [
            { code: "missing_body", title: "正文有缺页", description: "使用时请查看原件。", action: "supplement" },
          ] },
        }),
        NO_KNOWLEDGE,
      );
      const notice = /4 张表格识别结果尚未核准/;
      const quality = within(view.getByTestId("library-document-quality"));
      assert.ok(quality.getByText("使用提示"));
      assert.ok(quality.getByText(notice));
      assert.equal(view.getAllByText(notice).length, 1, role);
      assert.match(view.getByTestId("file-detail-qa-explanation").textContent || "", /正文有缺页/);
      cleanup();
    }
  } finally {
    cleanup();
    currentRole = "admin";
  }
});

test("file identity shows members only the reader warning and preserves the admin maintenance card", async () => {
  const { cleanup, within } = await import("@testing-library/react");
  const formal = { doc_type: "drug_label", version_label: null, effective_date: null };
  const card = {
    schema_version: 1, source_snapshot: {}, proposed_changes: formal,
    publication_year: null, publisher: null, authority_level: "unknown",
    applicable_departments: [], diseases: [], drugs: [], sections: [],
    product: { generic_name: "合成测试名称", approval_number: null },
    issues: ["ambiguous_approval_number"],
  };
  const fileFields = { source_channel: "library_upload", doc_id: "doc-1" };
  const file = makeFile({ ...fileFields, doc_type: formal.doc_type });
  const readerNotice = "批准文号尚未确认，请核对原件。";
  try {
    identityResponse = {
      doc_id: "doc-1", revision: 1, source_snapshot: {}, formal, card: null, draft: card,
      state: "needs_review", source_version_state: "current", default_retrieval_excluded: true,
      events: [], preferences: { revision: 0, products: {} },
    };
    currentRole = "admin";
    const adminView = await mount(file, NO_KNOWLEDGE);
    const admin = within(await adminView.findByRole("region", { name: "资料身份" }));
    assert.ok(admin.getByText("待核对"));
    const approvalReason = admin.getByText("有多个候选，需核对").closest("dd")!;
    assert.equal(approvalReason.previousElementSibling?.textContent, "批准文号");
    assert.equal(admin.getAllByText(/有多个候选，需核对/).length, 1);
    cleanup();

    identityResponse = { ...identityResponse, draft: { ...card, issues: [...card.issues, "unknown_reason"] } };
    const warned = await mount(makeFile({ ...fileFields, doc_type: formal.doc_type, document_quality: {
      state: "needs_attention", fingerprint: "test", can_mark_reviewed: false, reviewed_at: null,
      issues: [{ code: "identity", title: "资料身份待核对", description: "请核对原件。",
        action: "identity", reviewable: false }],
    } }), NO_KNOWLEDGE);
    await warned.findByRole("region", { name: "资料身份" });
    assert.equal(warned.getAllByText("资料身份待核对").length, 1);
    assert.equal(warned.queryByText("待核对", { exact: true }), null);
    assert.equal(warned.queryByText("原文需要进一步核对"), null);
    assert.equal(warned.getAllByText("有多个候选，需核对").length, 1);
    cleanup();

    currentRole = "member";
    for (const docType of ["drug_label", "paper"]) {
      identityResponse = { ...identityResponse, formal: { ...formal, doc_type: docType } };
      const memberView = await mount(makeFile({ ...fileFields, doc_type: docType }), NO_KNOWLEDGE);
      await memberView.findByTestId("file-detail-retrieval-excluded");
      const info = memberView.getByTestId("file-detail-info");
      assert.doesNotMatch(info.textContent || "", /资料身份|待核对|有多个候选|合成测试名称/);
      assert.ok(within(info).queryByText(readerNotice), `reader notice when the formal type is ${docType}`);
      cleanup();
    }

    identityResponse = { ...identityResponse, formal, draft: null, state: "confirmed",
      card: { ...card, issues: [], product: { approval_number: "合成测试批准号" } } };
    const confirmedView = await mount(file, NO_KNOWLEDGE);
    await confirmedView.findByTestId("file-detail-retrieval-excluded");
    assert.equal(confirmedView.queryByText(readerNotice), null, "confirmed approval numbers need no warning");
  } finally {
    cleanup();
    identityResponse = {};
    currentRole = "admin";
  }
});

const confirmedProduct = {
  generic_name: "合成资料通用名", dosage_form: "合成剂型", manufacturer: "合成厂家",
  specifications: ["合成规格一", "合成规格二"], approval_number: "合成批准号",
};
const confirmedRows = [
  "通用名：合成资料通用名", "剂型：合成剂型", "生产厂家：合成厂家",
  "规格：合成规格一、合成规格二", "批准文号：合成批准号",
];

for (const sample of [
  { name: "shows all five confirmed values after a reparse of the same file", rows: confirmedRows, reminder: false },
  { name: "shows only the current confirmed fields alongside a reader reminder", partial: true,
    rows: [confirmedRows[0], confirmedRows[1], confirmedRows[3]], reminder: true },
  { name: "hides the former card when confirmation no longer applies", state: "needs_review", rows: [], reminder: true },
  { name: "hides identity for a non-label document", docType: "paper", rows: [], reminder: false },
  { name: "hides another file's identity while switching files", previousDocument: true, rows: [], reminder: false },
]) {
  test(`member file identity ${sample.name}`, async () => {
    const { cleanup, within } = await import("@testing-library/react");
    const formal = { doc_type: sample.docType ?? "drug_label", version_label: null, effective_date: null };
    const source = { source_file_id: "file-1", parse_run_id: "parse-1", file_sha256: "fixture-sha" };
    const card = {
      source_snapshot: source, proposed_changes: formal,
      product: { ...confirmedProduct, manufacturer: sample.partial ? null : confirmedProduct.manufacturer },
      issues: ["label_window_discontinuity"],
      provenance: { "product.generic_name": [{ page_no: 1 }], "product.dosage_form": { manual_basis: "合成核对记录" },
        "product.approval_number": { source: "filename" } },
    };
    try {
      currentRole = "member";
      identityResponse = {
        doc_id: sample.previousDocument ? "other-doc" : "doc-1", state: sample.state ?? "confirmed", formal, card,
        source_snapshot: { ...source, parse_run_id: "parse-2", file_sha256: sample.state ? "new-bytes" : source.file_sha256 },
        draft: sample.partial ? { ...card, product: { generic_name: "草稿候选值" } } : null,
        stale_filename_fields: sample.partial ? ["product.dosage_form"] : [],
        confirmed_stale_filename_fields: sample.partial ? ["product.approval_number"] : [],
        default_retrieval_excluded: true,
      };
      const view = await mount(makeFile({ source_channel: "library_upload", doc_id: "doc-1", doc_type: formal.doc_type }), NO_KNOWLEDGE);
      await view.findByTestId("file-detail-retrieval-excluded");
      const info = view.getByTestId("file-detail-info");
      const region = within(info).queryByRole("region", { name: "资料身份" });
      const rows = Array.from(region?.querySelectorAll("dt") ?? [], (term) =>
        `${term.textContent}：${term.nextElementSibling?.textContent}`);
      assert.deepEqual(rows, sample.rows);
      assert.equal(Boolean(within(info).queryByText("批准文号尚未确认，请核对原件。")), sample.reminder);
      assert.doesNotMatch(info.textContent || "", /依据待核对|人工核对|原文片段不连续|修改中草稿|草稿候选值|到详情校对身份/);
    } finally {
      cleanup();
      identityResponse = {};
      currentRole = "admin";
    }
  });
}
