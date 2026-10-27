/**
 * FileDetailPanel's document-content and document-knowledge boundaries.
 * Run with: npx tsx src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx
 */
import assert from "node:assert/strict";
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
const askedFileIds: string[] = [];

Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
    if (referencesFailure && url.includes("/references")) return { ok: false, status: 403, statusText: "Forbidden", json: async () => ({ detail: "FORBIDDEN" }) } as Response;
    if (url.includes("/parsed-content")) parsedContentUrls.push(url);
    const body = url.includes("/document-structure")
      ? {
          source_document_id: "doc-1", parse_run_id: "parse-1", annotation_id: "ann-1", projection_id: "proj-1",
          schema_versions: { document_ir: "document_ir/v3", annotation: "document_structure_annotation/v3", ruleset: "document_structure_rules/v5", projection: "document_retrieval_projection/v3" },
          document_ir_hash: "ir-hash-1", annotation_hash: "ann-hash-1", projection_hash: "proj-hash-1",
          metrics: { structure_resolved_coverage: 0.95, unresolved_unit_count: 3 }, total_nodes: 1, total_units: 4,
          evidence_state: "partial_with_limits",
          projection_summary: { child_chunk_count: 12, semantic_parent_count: 3, returned_unit_count: 3, excluded_unit_count: 1, partial_source_unit_count: 1, chunk_policy: { child_max_tokens: 384 }, lexical_analyzer_version: "cjk_lexical_analyzer/v1" },
          nodes: [{ display_type: "node", structure_node_id: "node-1", node_kind: "section", label: "1.1 用药原则", path: ["1", "1.1 用药原则"], eligibility: "parent_expandable", child_count: 0, span_conflicts: [], start_page_no: 2, end_page_no: 2 }],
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
                { kind: "text", id: "b1", text: "原文正文", page_no: 1, source_kind: "canonical_ir" },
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
  exports: { useAuth: () => ({ user: { role: currentRole, user_id: "owner-1" } }) },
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

async function run() {
  const { cleanup, render, waitFor, fireEvent } = await import("@testing-library/react");
  const { default: FileDetailPanel } = await import("./FileDetailPanel");

  async function mount(
    file: ReturnType<typeof makeFile>,
    refs: Refs,
    category = "my_files",
    projection: Record<string, unknown> | null = null,
  ) {
    currentRefs = refs;
    const view = render(
      <FileDetailPanel
        file={file as never}
        category={category}
        onClose={() => {}}
        onFileChanged={() => {}}
        onAskDocument={(fileId) => askedFileIds.push(fileId)}
        documentKnowledgeProjection={projection as never}
      />,
    );
    await waitFor(() => assert.ok(view.container.querySelector(".file-detail-panel")));
    return view;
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
    await waitFor(() => assert.ok(view.getByTestId("document-parsed-content-action")));
    const contentButton = view.getByTestId("document-parsed-content-action");
    assert.equal(contentButton.textContent?.replace(/\s+/g, ""), "查看解析内容");
    assert.equal(view.queryByText("查看资料库索引切片"), null);
    assert.equal(view.queryByText("查看原文切片"), null);
    assert.equal(view.queryByText("查看文档知识"), null);
    // One plain-word status, not a second badge repeating it.
    assert.equal(view.getByTestId("file-availability-badge").textContent, "可以问答 · 部分内容待核对");
    assert.equal(view.queryByTestId("file-detail-source-qa-badge"), null);
    assert.match(view.getByTestId("file-detail-qa-explanation").textContent || "", /部分内容（如表格）识别没把握/);
    assert.match(view.getByTestId("file-detail-organization-badge").textContent || "", /整理结果：未开始/);
    assert.equal(view.getByTestId("library-document-ask-primary").textContent?.includes("问原文"), true);
    assert.ok(view.getByTestId("document-knowledge-new-target"));
    fireEvent.click(view.getByTestId("library-document-ask-primary"));
    assert.deepEqual(askedFileIds.splice(0), ["file-1"]);

    fireEvent.click(contentButton);
    await waitFor(() => assert.ok(view.getByTestId("document-parsed-content-drawer")));
    await waitFor(() => assert.ok(view.getAllByText("1.1 用药原则").length >= 2));
    assert.equal(view.getByRole("tab", { name: "文档结构" }).getAttribute("aria-selected"), "true");
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /文档结构概览/);
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /章节结构/);
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /左侧选择章节，右侧查看层级、页码和完整性状态/);
    assert.ok(view.getByText("检索证据正文"));
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /结构覆盖.*95%/);
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /3 处边界限制/);
    assert.equal(parsedContentUrls.length, 0);
    assert.ok(view.getByTestId("parsed-content-ask-document"));
    fireEvent.click(view.getByTestId("parsed-content-ask-document"));
    assert.deepEqual(askedFileIds.splice(0), ["file-1"]);
    const rawTab = view.getByRole("tab", { name: "原文内容" });
    fireEvent.pointerDown(rawTab, { button: 0, ctrlKey: false });
    fireEvent.click(rawTab);
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    assert.equal(rawTab.getAttribute("aria-selected"), "true");
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /原文内容/);
    assert.match(view.getByTestId("document-parsed-content-drawer").textContent || "", /按页查看/);
    assert.ok(view.getByRole("button", { name: "显示页眉页脚" }));
    assert.equal(parsedContentUrls.length, 1);
    assert.match(parsedContentUrls[0], /\/library\/files\/file-1\/parsed-content/);
    const tableCard = view.getByTestId("parsed-content-table");
    assert.match(tableCard.textContent || "", /结构不可信/);
    assert.match(tableCard.textContent || "", /表注.*低危≤7分.*急性和慢性肝炎/);
    const matrixStatusButton = view.getByRole("button", { name: "查看矩阵状态" });
    fireEvent.click(matrixStatusButton);
    await waitFor(() => assert.equal(view.getAllByText("[未知]").length, 4));
    assert.match(tableCard.textContent || "", /已展开矩阵状态/);
    assert.match(tableCard.textContent || "", /表注.*低危≤7分.*急性和慢性肝炎/);
    assert.equal(parsedContentUrls.length, 2);
    assert.match(parsedContentUrls[1], /\/parsed-content\/tables\/t1$/);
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
    fireEvent.click(view.getByTestId("document-parsed-content-action"));
    await waitFor(() => assert.ok(view.getAllByText("1.1 用药原则").length >= 2));
    fireEvent.click(view.getByRole("tab", { name: "原文内容" }));
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    const tableCard = view.getByTestId("parsed-content-table");
    fireEvent.click(view.getByRole("button", { name: "查看矩阵状态" }));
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
    fireEvent.click(view.getByTestId("document-parsed-content-action"));
    await waitFor(() => assert.ok(view.getAllByText("1.1 用药原则").length >= 2));
    fireEvent.click(view.getByRole("tab", { name: "原文内容" }));
    await waitFor(() => assert.ok(view.getByText("原文正文")));
    const tableCard = view.getByTestId("parsed-content-table");
    fireEvent.click(view.getByRole("button", { name: "查看矩阵状态" }));
    await waitFor(() => assert.match(tableCard.textContent || "", /矩阵维度未知.*matrix_dimensions_missing/));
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
    const contentButton = view.getByTestId("document-parsed-content-action");
    assert.ok(!contentButton.hasAttribute("disabled"));
    assert.ok(view.getByTestId("document-index-diagnostics-action"));
    assert.ok(view.getByTestId("library-document-ask-primary"));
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
    assert.ok(view.getByTestId("document-parsed-content-action").hasAttribute("disabled"));
    assert.equal(view.getByTestId("file-availability-badge").textContent, "只存档，不参与问答");
    assert.match(view.getByTestId("file-detail-tags").textContent || "", /仅自己可见/);
    assert.equal(view.queryByTestId("file-detail-source-tag"), null);
    assert.match(view.container.textContent || "", /还没有可读取的活动解析版本/);
    cleanup();
  }

  // File read permission is independent from the admin-only organization UI;
  // a member still gets the unified content view when a generic doc exists.
  {
    currentRole = "member";
    const view = await mount(makeFile({ source_channel: "library_upload", doc_id: "kb-1" }), NO_KNOWLEDGE);
    assert.equal(view.queryByTestId("document-knowledge-section"), null);
    assert.equal(view.queryByTestId("document-index-diagnostics-action"), null);
    assert.ok(view.getByTestId("document-parsed-content-action"));
    cleanup();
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
    const summary = view.getByTestId("document-structure-summary");
    assert.match(summary.textContent || "", /8 个内容块 · 2 张表格 · 18 个单元格/);
    assert.match(summary.textContent || "", /1 张表格需要限制/);
    assert.doesNotMatch(summary.textContent || "", /LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);
    cleanup();
  }

  console.log("FileDetailPanel document-content DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
