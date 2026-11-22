import assert from "node:assert/strict";
import { createHash } from "node:crypto";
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
  HTMLTextAreaElement: dom.window.HTMLTextAreaElement,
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
  React,
}))
  Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, {
  IS_REACT_ACT_ENVIRONMENT: true,
  ResizeObserver: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => null, setItem() {}, removeItem() {} },
  configurable: true,
});
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
});
for (const method of [
  "scrollIntoView",
  "hasPointerCapture",
  "setPointerCapture",
  "releasePointerCapture",
])
  Object.defineProperty(dom.window.HTMLElement.prototype, method, {
    value() {
      return false;
    },
    configurable: true,
  });
Object.defineProperty(globalThis.URL, "createObjectURL", {
  value: () => "blob:test-page",
  configurable: true,
});
Object.defineProperty(globalThis.URL, "revokeObjectURL", { value() {}, configurable: true });
const imageHash = createHash("sha256").update("png").digest("hex");
const base = {
  file_id: "f",
  source_file_sha256: "sha",
  base_parse_run_id: "p",
  base_projection_id: "v",
  base_document_ir_hash: "ir",
  raw_artifact_hash: "raw",
};
const payload = {
  base,
  page_no: 1,
  operation_kind: "insert_missing_lines",
  text: "原图漏字",
  anchor: {
    relation: "after",
    anchor_unit_id: "a",
    anchor_hash: "ah",
    next_unit_id: null,
    next_unit_hash: null,
    sequence: 0,
  },
  ranges: [],
  comparison_regions: [{ bbox: [1, 1, 100, 100] }],
  bbox_space: "page_image_normalized_1000/v1",
  small_scope_ack: false,
  draft_source_note: "",
};
const draft = {
  draft_id: "d",
  revision: 1,
  payload_hash: "payload",
  payload,
  ui_state: "pending",
  ui_state_label: "待确认",
  can_edit: true,
  can_confirm: true,
  can_apply: false,
  can_retry: false,
  can_revert: false,
  read_only: false,
  created_by: "opaque-owner-id",
  created_by_name: "王药师",
  created_at: "2026-11-04",
};
const counts = {
  pending: 1,
  confirmed: 0,
  applying: 0,
  active: 0,
  failed: 0,
  needs_reanchor: 0,
  superseded: 0,
  rejected: 0,
};
let writable = true,
  confirmCalls = 0,
  traceCalls = 0,
  savedText = "";
const summary = () => ({
  counts,
  effective_count: 0,
  can_write: writable,
  actionable_pending_count: writable ? 1 : 0,
});
const limits = {
  schema_version: "text-supplement-limits/v1",
  max_operation_codepoints: { soft: 80, hard: 256 },
  max_effective_operations_per_document: { soft: 6, hard: 20 },
  max_operation_bbox_ratio: { soft: 0.03, hard: 0.1 },
  max_page_bbox_union_ratio: { hard: 0.2 },
};
const readSavedPayload = () => savedPayload;
let imageCalls = 0,
  editorCalls = 0,
  listingCalls = 0,
  applying = false,
  superseded = false,
  writeDenied = false,
  traceDenied = false;
let originalMissing = false;
let includeFigure = false;
let sourceText = "原文😀",
  activeVersion = "v",
  changedCalls = 0;
let scenarioDrafts: any[] | null = null,
  traceItems: any[] = [];
let queueParams: URLSearchParams | null = null;
let includePrunedVersion = false;
const confirmation = {
  render_id: "img",
  confirmer_type: "human",
  page_no: 1,
  confirmed_at: "2026-11-05T02:12:00Z",
  confirmed_by: { display_name: "王药师", username: "admin" },
};
const version = {
  body_version_id: "old-v",
  parse_run_id: "p",
  projection_id: "old-v",
  created_at: "2026-11-05T02:40:00Z",
  activated_at: "2026-11-05T02:40:00Z",
  change_kind: "text_supplement",
  actor: "王药师",
  confirmation_summary: [confirmation],
  delta_operations: [{ ...payload, operation_id: "op", confirmation_receipt: confirmation }],
  effective_supplements: [],
  repair_manifest: [],
  delta_repairs: [],
  can_rollback: true,
  current: false,
};
let traceFailureStatus = 403;
let savedPayload: import("@/lib/api").SupplementPayload | null = null;
class RequestError extends Error {
  status: number;
  constructor(status: number) {
    super("request failed");
    this.status = status;
  }
}
const listedDrafts = () =>
  scenarioDrafts || [
    { ...draft, can_edit: writable, can_confirm: writable },
    ...(applying
      ? [
          {
            ...draft,
            draft_id: "applying",
            ui_state: "applying",
            ui_state_label: "正在生效",
            can_confirm: false,
            can_edit: false,
          },
        ]
      : []),
  ];
const apiPath = require.resolve("../../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ApiRequestError: RequestError,
    getDocumentIdentity: async () => ({
      source_version_state: superseded ? "superseded" : "current",
      replacement_file_id: "new-file",
    }),
    getSupplementEditor: async (_doc: string, page = 1) => {
      editorCalls++;
      return {
        ...base,
        page_no: page,
        page_count: 3,
        units: [
          {
            unit_id: "a",
            block_id: "a",
            kind: "paragraph",
            origin: "ir",
            text: sourceText,
            text_hash: "th",
            block_hash: "ah",
            bbox: null,
            coordinate_status: "unknown",
            page_order_index: 0,
            body_order_index: 0,
            editable: true,
            anchor_allowed: true,
          },
          {
            unit_id: "b",
            block_id: "b",
            kind: "paragraph",
            origin: "ir",
            text: "【注意事项】",
            text_hash: "bh",
            block_hash: "bbh",
            bbox: null,
            coordinate_status: "unknown",
            page_order_index: 1,
            body_order_index: 1,
            editable: true,
            anchor_allowed: true,
          },
          {
            unit_id: "t",
            block_id: null,
            kind: "table",
            origin: "ir",
            text: "表格",
            text_hash: "t",
            block_hash: "t",
            bbox: null,
            coordinate_status: "unknown",
            page_order_index: 2,
            body_order_index: 2,
            editable: false,
            anchor_allowed: true,
            edit_rejection_reason: "表格标题和表格内容请用表格修复",
          },
          ...(includeFigure
            ? [
                {
                  unit_id: "figure",
                  block_id: null,
                  kind: "figure",
                  origin: "ir",
                  text: "images/PRIVATE.jpg",
                  text_hash: "f",
                  block_hash: "f",
                  bbox: [1, 1, 100, 100],
                  coordinate_status: "verified",
                  page_order_index: 2,
                  body_order_index: 3,
                  editable: false,
                  anchor_allowed: true,
                },
              ]
            : []),
        ],
        page_image: originalMissing
          ? null
          : { render_id: "img", sha256: imageHash, width_px: 400, height_px: 800 },
        page_image_error: originalMissing ? "source_file_not_found" : null,
        drafts: [draft],
        summary: summary(),
        limits,
        expected_active_pair: { parse_run_id: "p", projection_id: activeVersion },
      };
    },
    listTextSupplements: async () => {
      listingCalls++;
      return {
        items: listedDrafts(),
        summary: summary(),
        next_cursor: null,
        limits,
        expected_active_pair: { parse_run_id: "p", projection_id: activeVersion },
      };
    },
    fetchSupplementPageImage: async () => {
      imageCalls++;
      return new Blob(["png"]);
    },
    confirmTextSupplement: async (_doc: string, _d: unknown, img: { sha256: string }) => {
      assert.equal(img.sha256, imageHash);
      confirmCalls++;
      return {};
    },
    saveTextSupplement: async (_doc: string, p: { text: string }) => {
      if (writeDenied) throw new RequestError(403);
      savedPayload = p as import("@/lib/api").SupplementPayload;
      savedText = p.text;
      return draft;
    },
    getSupplementTrace: async () => {
      traceCalls++;
      if (traceDenied) throw new RequestError(traceFailureStatus);
      return { items: traceItems };
    },
    getSupplementQueue: async (params: URLSearchParams) => {
      queueParams = params;
      return {
        counts_by_state: counts,
        actionable_pending_count: 2,
        groups: [
          {
            doc_id: "doc",
            file_id: "f",
            title: "测试说明书",
            counts,
            can_write: true,
            items: listedDrafts(),
          },
        ],
      };
    },
    getLibraryFile: async () => file,
    getBodyVersions: async () => ({
      versions: [
        {
          ...version,
          body_version_id: "v",
          projection_id: "v",
          current: true,
          can_rollback: false,
        },
        version,
        ...(includePrunedVersion ? [{
          ...version,
          body_version_id: "pruned-v",
          projection_id: "pruned-v",
          can_rollback: false,
          blocked_reason: "这个版本的检索数据已清理，不能退回。",
        }] : []),
      ],
      activation_events: [],
    }),
    previewBodyRollback: async () => ({
      removed_changes: [],
      restored_changes: [],
      can_rollback: true,
    }),
    fetchLibraryFileBlob: async () => new Blob(["pdf"]),
    getLibraryFileTextPreview: async () => ({ content: "plain" }),
    downloadLibraryFile: async () => {},
  },
} as never;
const { render, screen, fireEvent, waitFor, cleanup, act } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { TextSupplementEditor } =
  require("./TextSupplementEditor") as typeof import("./TextSupplementEditor");
const file = {
  file_id: "f",
  doc_id: "doc",
  original_name: "说明书.pdf",
  owner_user_id: "owner",
  lifecycle_status: "active",
} as import("@/lib/api").LibraryFile;
async function run() {
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  const button = await screen.findByRole("button", { name: "确认无误" });
  assert.equal((button as HTMLButtonElement).disabled, true);
  const checkbox = screen.getByRole("checkbox", {
    name: "我已对照原图逐字核对，包括数字、单位、“不/禁/慎”等字。",
  });
  await waitFor(() => assert.equal((checkbox as HTMLInputElement).disabled, false));
  fireEvent.click(checkbox);
  assert.equal((button as HTMLButtonElement).disabled, false);
  assert.ok(screen.getByTestId("gap-after-a").contains(screen.getByTestId("draft-d")), "saved draft stays at its gap");
  const list = screen.getByTestId("supplement-list");
  list.scrollTop = 400;
  fireEvent.click(button);
  await waitFor(() => assert.equal(confirmCalls, 1));
  await waitFor(() => assert.equal((checkbox as HTMLInputElement).checked, false));
  assert.equal((checkbox as HTMLInputElement).disabled, false);
  await waitFor(() => assert.equal(list.scrollTop,400));
  fireEvent.click(await screen.findByRole("button", { name: "修改" }));
  const field = screen.getByRole("textbox", { name: "补的内容（逐字照原图抄）" });
  fireEvent.change(field, { target: { value: "新补录不得自动确认" } });
  fireEvent.click(screen.getByRole("button", { name: "存为草稿" }));
  await waitFor(() => assert.equal(savedText, "新补录不得自动确认"));
  assert.equal(confirmCalls, 1);
  assert.equal(traceCalls, 0);
  cleanup();
  writable = false;
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  await screen.findByText("系统识别的文字（按阅读顺序）");
  await waitFor(() => assert.ok(screen.getByText("原图漏字")));
  assert.equal(screen.queryByRole("button", { name: "确认无误" }), null);
  assert.equal(screen.queryByRole("button", { name: "＋ 补一段（页首）" }), null);
  cleanup();
  const { LibraryFilePreviewBody } =
    require("../LibraryFilePreviewDialog") as typeof import("../LibraryFilePreviewDialog");
  render(<LibraryFilePreviewBody active file={file} />);
  await screen.findByText("在线预览");
  assert.equal(traceCalls, 0);
  cleanup();
  writable = true;
  // C1: direct edit intent preselects the requested paragraph.
  render(
    <TextSupplementEditor
      file={file}
      open
      initialUnit="a"
      initialMode="correct"
      onOpenChange={() => {}}
    />,
  );
  const correction = await screen.findByRole("textbox", { name: "改成" });
  assert.equal((correction as HTMLTextAreaElement).value, "原文😀");
  assert.equal((screen.getByRole("radio", { name: "改错字" }) as HTMLInputElement).checked, true);
  assert.ok(screen.getByText(/拟稿：王药师/));
  assert.equal(screen.queryByText(/第 1 步/),null);
  assert.equal(document.body.textContent?.includes("opaque-owner-id"), false);
  cleanup();
  // B2/C1: both physical gaps are visible, and before binds its preceding unit.
  render(
    <TextSupplementEditor
      file={file}
      open
      initialUnit="b"
      initialMode="gap"
      onOpenChange={() => {}}
    />,
  );
  await screen.findByRole("textbox", { name: "识别文字 1" });
  const afterGap = screen.getByTestId("gap-after-a");
  assert.equal(screen.queryByRole("button", { name: "＋ 在这段之前补一段" }), null);
  fireEvent.click(afterGap.querySelector('summary[aria-label^="补录空隙"]')!);
  fireEvent.click(Array.from(afterGap.querySelectorAll("button")).find(b => b.textContent === "在这里补一段")!);
  assert.ok(afterGap.contains(screen.getByTestId("text-supplement-form")));
  fireEvent.change(screen.getByRole("textbox", { name: "补的内容（逐字照原图抄）" }), {
    target: { value: "【禁忌】禁用" },
  });
  assert.ok(screen.getByText("标题后面的内容会归到这个章节，请选紧挨着正确正文的位置。"));
  fireEvent.click(screen.getByRole("button", { name: "存为草稿" }));
  await waitFor(() => assert.equal(readSavedPayload()?.anchor?.relation, "after"));
  assert.equal(readSavedPayload()?.anchor?.anchor_unit_id, "a");
  assert.equal(readSavedPayload()?.anchor?.anchor_hash, "ah");
  assert.ok(screen.getByText("表格标题和表格内容请用表格修复"));
  cleanup();
  // A13: collapsed UTF-16 selection after a non-BMP character is a codepoint offset.
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  const recognized = (await screen.findByRole("textbox", {
    name: "识别文字 1",
  })) as HTMLTextAreaElement;
  recognized.setSelectionRange(4, 4);
  fireEvent.select(recognized);
  fireEvent.click(await screen.findByRole("button", { name: "在这里插入" }));
  const inside = await screen.findByRole("textbox", { name: "补的内容（逐字照原图抄）" });
  fireEvent.change(inside, { target: { value: "插入" } });
  savedPayload = null;
  fireEvent.click(screen.getByRole("button", { name: "存为草稿" }));
  await waitFor(() => assert.equal(readSavedPayload()?.anchor?.offset, 3));
  const context = "原文😀\0";
  assert.equal(
    readSavedPayload()?.anchor?.context_hash,
    "sha256:" + createHash("sha256").update(context).digest("hex"),
  );
  cleanup();
  // C3: missing original, replacement warning, and server-side permission denial.
  superseded = true;
  writeDenied = true;
  originalMissing = true;
  render(
    <TextSupplementEditor
      file={{ ...file, storage_status: "missing" }}
      open
      initialUnit="a"
      initialMode="correct"
      onOpenChange={() => {}}
    />,
  );
  await screen.findByRole("textbox", { name: "改成" });
  assert.ok(await screen.findByText(/这份资料已被新版替代/));
  assert.ok(screen.getByText("原 PDF 不在了，无法对照。请先在资料详情里恢复原文件。"));
  assert.equal(
    screen.getByRole("link", { name: "去新版查看" }).getAttribute("href"),
    "/library?file_id=new-file",
  );
  fireEvent.change(screen.getByRole("textbox", { name: "改成" }), {
    target: { value: "原文改😀" },
  });
  fireEvent.click(screen.getByRole("button", { name: "存为草稿" }));
  assert.ok(
    await screen.findByText("你不能修改这份资料的正文。只有文档所有者中的管理员可以补录。"),
  );
  cleanup();
  superseded = false;
  writeDenied = false;
  originalMissing = false;
  // C6: applying refreshes status without invalidating manual checks or reloading PNGs.
  const originalInterval = globalThis.setInterval;
  let poll: (() => void) | undefined;
  globalThis.setInterval = ((callback: () => void, ms: number, ...args: unknown[]) => {
    if (ms === 5000) poll = callback;
    return originalInterval(callback, ms, ...args);
  }) as typeof setInterval;
  applying = true;
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  const check = (await screen.findByRole("checkbox", {
    name: "我已对照原图逐字核对，包括数字、单位、“不/禁/慎”等字。",
  })) as HTMLInputElement;
  await waitFor(() => assert.equal(check.disabled, false));
  fireEvent.click(check);
  assert.ok(screen.getByText(/正在生效 1 处，期间可以继续写草稿/));
  const imageBefore = imageCalls,
    editorBefore = editorCalls,
    listingBefore = listingCalls;
  await act(async () => {
    poll?.();
  });
  await waitFor(() => assert.ok(listingCalls > listingBefore));
  assert.equal(check.checked, true);
  assert.equal(imageCalls, imageBefore);
  assert.equal(editorCalls, editorBefore);
  cleanup();
  globalThis.setInterval = originalInterval;
  applying = false;
  // C4: rejected is still its state; replace-file is a reason with a help link.
  const { SupplementStatus } =
    require("./TextSupplementShared") as typeof import("./TextSupplementShared");
  render(
    <SupplementStatus
      draft={{ ui_state: "rejected", ui_state_label: "已拒绝", reason_code: "replace_file" }}
    />,
  );
  assert.ok(screen.getByText("应换文件"));
  assert.ok(screen.getByRole("button", { name: "怎么换文件" }));
  cleanup();
  // A6: multiple diagnostic badges and text renderers share one document request.
  const { DiagnosticSupplementProvider, DiagnosticSupplementTrace } =
    require("./DiagnosticSupplementTrace") as typeof import("./DiagnosticSupplementTrace");
  traceCalls = 0;
  render(
    <DiagnosticSupplementProvider doc="doc" pair={{ parse_run_id: "p", projection_id: "v" }}>
      {Array.from({ length: 20 }, (_, i) => (
        <React.Fragment key={i}>
          <DiagnosticSupplementTrace
            doc="doc"
            page={1}
            pair={{ parse_run_id: "p", projection_id: "v" }}
            block={"b" + i}
          />
          <DiagnosticSupplementTrace
            doc="doc"
            page={1}
            pair={{ parse_run_id: "p", projection_id: "v" }}
            block={"b" + i}
            text="原文"
          />
        </React.Fragment>
      ))}
    </DiagnosticSupplementProvider>,
  );
  await waitFor(() => assert.equal(traceCalls, 1));
  cleanup();
  // C7: access errors remain visible in the library PDF sidebar.
  const { LibraryPageSupplementPanel } =
    require("./LibrarySupplements") as typeof import("./LibrarySupplements");
  traceDenied = true;
  render(<LibraryPageSupplementPanel file={file} page={1} />);
  assert.ok(await screen.findByText("你没有查看这份资料正文补录的权限。"));
  cleanup();
  traceDenied = false;
  traceDenied = true;
  traceFailureStatus = 500;
  render(<LibraryPageSupplementPanel file={file} page={1} />);
  assert.ok(await screen.findByText("本页正文补录加载失败，请重新打开预览重试。"));
  cleanup();
  render(
    <DiagnosticSupplementProvider doc="doc" pair={{ parse_run_id: "p", projection_id: "v" }}>
      诊断
    </DiagnosticSupplementProvider>,
  );
  assert.ok(await screen.findByText("正文补录痕迹加载失败，请重新打开诊断重试。"));
  cleanup();
  traceDenied = false;
  traceFailureStatus = 403;
  // C2: attention rows retain page locations and navigate the editor there.
  const { TextSupplementAttention } =
    require("./LibrarySupplements") as typeof import("./LibrarySupplements");
  render(
    <TextSupplementAttention file={{ ...file, active_parse_run_id: "p" }} onChanged={() => {}} />,
  );
  const pageAttention = await screen.findByRole("button", {
    name: "第 1 页 · 正文补录 1 处待确认",
  });
  fireEvent.click(pageAttention);
  assert.ok(await screen.findByText(/第 1 页 \/ 共 3 页/));
  cleanup();
  // C1: the paragraph menu actually propagates the two distinct entry intents.
  const { LibrarySupplements, SupplementUnitTools } =
    require("./LibrarySupplements") as typeof import("./LibrarySupplements");
  for (const menuName of ["这段有错字 / 标题不对", "这段前后漏了内容"]) {
    render(
      <LibrarySupplements file={file}>
        <SupplementUnitTools page={1} unit="a" />
      </LibrarySupplements>,
    );
    const trigger = await screen.findByRole("button", { name: "正文补录操作" });
    fireEvent.keyDown(trigger, { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: menuName }));
    if (menuName.includes("错字")) assert.ok(await screen.findByRole("textbox", { name: "改成" }));
    else {
      await screen.findByRole("textbox", { name: "识别文字 1" });
      assert.ok(screen.getByTestId("gap-after-a"));
    }
    cleanup();
  }

  // D2: real nested Radix FocusScopes share one stack: focusin stays in the portal.
  const { Sheet, SheetContent, SheetTitle } = require("../../ui/sheet");
  const { SupplementDetail, DraftSource, supplementSummary } = require("./TextSupplementShared");
  const traceOp = {
    ...payload,
    operation_id: "op",
    confirmation_receipt: confirmation,
    drafted_by: "王药师",
    drafted_at: "2026-11-05T02:12:00Z",
    activated_at: "2026-11-05T02:13:00Z",
  };
  traceItems = [{ ...traceOp, effective_ranges: [{ block_id: "a", start: 0, end: 3 }] }];
  render(
    <Sheet open>
      <SheetContent>
        <SheetTitle>解析内容</SheetTitle>
        <LibrarySupplements file={file}>
          <SupplementUnitTools page={1} unit="a" />
        </LibrarySupplements>
      </SheetContent>
    </Sheet>,
  );
  fireEvent.keyDown(await screen.findByRole("button", { name: "正文补录操作" }), { key: "Enter" });
  const menuItem = await screen.findByRole("menuitem", { name: "这段有错字 / 标题不对" });
  await act(async () => {
    menuItem.focus();
  });
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(screen.getByRole("menuitem", { name: "这段有错字 / 标题不对" }));
  assert.equal(document.activeElement, menuItem);
  cleanup();
  render(
    <Sheet open>
      <SheetContent aria-describedby={undefined}>
        <SheetTitle>解析内容</SheetTitle>
        <LibrarySupplements file={file}>
          <SupplementUnitTools page={1} unit="a" />
        </LibrarySupplements>
      </SheetContent>
    </Sheet>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "已补录" }));
  const popover = await screen.findByText("补录详情");
  const pdfLink = screen.getByRole("button", { name: "在原 PDF 中查看" });
  await act(async () => {
    pdfLink.focus();
  });
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(document.body.contains(popover));
  assert.equal(document.activeElement, pdfLink);
  assert.ok(screen.getByText(/部分内容需核对/));
  assert.ok(document.body.textContent?.includes("11-05 10:12"));
  assert.equal(document.body.textContent?.includes("2026-11-05T"), false);
  cleanup();
  traceItems = [];
  // D4 + design: before preview is prev / new / anchor, on three separate lines.
  const { TextSupplementForm } = require("./TextSupplementForm");
  const formBody = [
    { unit_id: "prev", text: "前一段结尾" },
    { unit_id: "anchor", text: "【注意事项】正文" },
  ];
  const beforeForm = {
    ...payload,
    text: "【禁忌】禁用",
    anchor: { relation: "before", anchor_unit_id: "anchor", prev_unit_id: "prev" },
  };
  render(
    <TextSupplementForm
      form={beforeForm}
      data={{ limits, summary: summary() }}
      body={formBody}
      busy={false}
      setForm={() => {}}
      setChecked={() => {}}
      setRegionIndex={() => {}}
      setDrawing={() => {}}
      save={() => {}}
    />,
  );
  assert.equal(screen.getByTestId("preview-before").textContent, "前一段结尾");
  assert.equal(screen.getByTestId("preview-new").textContent, "【禁忌】禁用");
  assert.equal(screen.getByTestId("preview-after").textContent, "【注意事项】正文");
  cleanup();
  // Existing before-B drafts occupy the same physical gap as after-A.
  scenarioDrafts = [
    {
      ...draft,
      payload: {
        ...payload,
        text: "【禁忌】禁用",
        anchor: {
          relation: "before",
          anchor_unit_id: "b",
          anchor_hash: "bbh",
          prev_unit_id: "a",
          prev_unit_hash: "ah",
          sequence: 0,
        },
      },
    },
  ];
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "修改" }));
  assert.ok(screen.getByTestId("gap-after-a").contains(screen.getByTestId("text-supplement-form")));
  assert.equal(screen.getByTestId("preview-before").textContent, "原文😀");
  assert.equal(screen.getByTestId("preview-after").textContent, "【注意事项】");
  cleanup();
  scenarioDrafts = null;
  // D6-8: whole-paragraph preselection is a locator; only actual changes count.
  sourceText = "原".repeat(150) + "错" + "尾".repeat(150);
  render(
    <TextSupplementEditor
      file={file}
      open
      initialUnit="a"
      initialMode="correct"
      onOpenChange={() => {}}
    />,
  );
  const longField = await screen.findByRole("textbox", { name: "改成" });
  assert.equal(screen.queryByText("这么大一块更适合换文件"), null);
  fireEvent.change(longField, { target: { value: sourceText.replace("错", "正") } });
  assert.equal(screen.queryByText("这么大一块更适合换文件"), null);
  assert.ok(screen.getByText("1 字 / 上限 256"));
  cleanup();
  sourceText = "原文😀";
  // D6-5: two-step title guidance is neutral and disappears after synthesis.
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  const first = (await screen.findByRole("textbox", { name: "识别文字 1" })) as HTMLTextAreaElement;
  first.setSelectionRange(0, first.value.length);
  fireEvent.select(first);
  fireEvent.click(screen.getByRole("button", { name: "选标题第一片" }));
  assert.ok(screen.getByRole("status").textContent?.includes("第 2 步"));
  assert.equal(screen.queryByRole("alert"), null);
  const second = screen.getByRole("textbox", { name: "识别文字 2" }) as HTMLTextAreaElement;
  second.setSelectionRange(0, second.value.length);
  fireEvent.select(second);
  fireEvent.click(screen.getByRole("button", { name: "预览合成" }));
  await screen.findByRole("textbox", { name: "改成" });
  assert.equal(screen.queryByRole("status"), null);
  cleanup();
  // D6-7: figure placeholders hide image paths; display numbers are unique.
  includeFigure = true;
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  await screen.findByText("图形");
  assert.equal(document.body.textContent?.includes("images/PRIVATE.jpg"), false);
  assert.equal(document.querySelector("#ts-unit-figure span")?.textContent, "4");
  assert.equal(document.querySelector("#ts-unit-t span")?.textContent, "3");
  cleanup();
  includeFigure = false;
  // D6-9: resubmission retains kind and exact anchor when it is still valid.
  scenarioDrafts = [
    {
      ...draft,
      ui_state: "rejected",
      ui_state_label: "已拒绝",
      can_edit: false,
      can_confirm: false,
      payload: { ...payload, operation_kind: "restore_heading", text: "【禁忌】" },
    },
  ];
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "重新提交" }));
  assert.equal(
    (screen.getByRole("radio", { name: "补/修标题" }) as HTMLInputElement).checked,
    true,
  );
  assert.ok(screen.getByTestId("gap-after-a").contains(screen.getByTestId("text-supplement-form")));
  fireEvent.click(screen.getByRole("button", { name: "存为草稿" }));
  await waitFor(() => assert.equal(readSavedPayload()?.operation_kind, "restore_heading"));
  assert.equal(readSavedPayload()?.anchor?.anchor_unit_id, "a");
  cleanup();
  scenarioDrafts = [
    {
      ...scenarioDrafts[0],
      payload: {
        ...scenarioDrafts[0].payload,
        anchor: { ...payload.anchor, anchor_hash: "stale" },
      },
    },
  ];
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "重新提交" }));
  assert.ok(screen.getByText("原位置已变化，已保留类型和内容，请重新选位置并框选。"));
  assert.equal(
    (screen.getByRole("radio", { name: "补/修标题" }) as HTMLInputElement).checked,
    true,
  );
  cleanup();
  scenarioDrafts = null;
  // D6-3 + design queue: human name, manual/import distinction, 840px and columns.
  render(
    <DraftSource
      draft={{ ...draft, payload: { ...payload, draft_source_note: "撤销这处：说明不是人名" } }}
    />,
  );
  assert.ok(screen.getByText(/拟稿：王药师 · 手工/));
  assert.equal(document.body.textContent?.includes("说明不是人名"), false);
  cleanup();
  render(<DraftSource draft={{ ...draft, payload: { ...payload, import_key: "batch:1" } }} />);
  assert.ok(screen.getByText(/批量导入/));
  cleanup();
  const { TextSupplementQueue } = require("./TextSupplementQueue");
  render(<TextSupplementQueue open onOpenChange={() => {}} />);
  const groupTitle = await screen.findByText(/测试说明书/);
  assert.equal(
    (screen.getByRole("checkbox", { name: "只看我的" }) as HTMLInputElement).checked,
    false,
  );
  assert.equal(queueParams?.get("only_mine"), "false");
  assert.ok(screen.getByRole("dialog").className.includes("sm:max-w-[840px]"));
  assert.ok(
    groupTitle.closest("summary")?.contains(screen.getByRole("button", { name: "打开核对" })),
  );
  assert.ok(screen.getByTestId("supplement-queue-row").className.includes("grid-cols-[60px"));
  cleanup();
  // Design management menu: permission-count badge and its exact meaning.
  const { LibraryManagementMenu } = require("../../../app/(admin)/library/LibraryManagementMenu");
  render(
    <LibraryManagementMenu
      role="admin"
      onOpenStorageIntegrity={() => {}}
      onOpenDuplicateManager={() => {}}
      onOpenDocumentTasks={() => {}}
    />,
  );
  fireEvent.keyDown(screen.getByRole("button", { name: "管理" }), { key: "Enter" });
  const pendingMenu = await screen.findByRole("menuitem", { name: /正文补录待确认/ });
  await waitFor(() => assert.ok(pendingMenu.textContent?.includes("2")));
  assert.equal(queueParams?.get("only_mine"), "false");
  assert.ok(pendingMenu.querySelector("span.rounded-full"));
  assert.ok(screen.getByText("仅管理员可见；数字=你有权确认的条数"));
  cleanup();
  // D6-4 + versions: direct rollback, short title, correct old→new/revert summaries.
  assert.equal(
    supplementSummary({
      ...payload,
      operation_kind: "correct_text",
      ranges: [{ expected_text: "贮 躹" }],
      text: "贮藏",
    }),
    "贮 躹 → 贮藏",
  );
  const inversePayload = {
    ...payload,
    operation_kind: "revert",
    text: "",
    inverse_preview: [{ before_text: "撤销内容", after_text: "" }],
  };
  assert.equal(supplementSummary(inversePayload), "撤销内容 → （删除这段）");
  const { BodyVersionsDialog } = require("./BodyVersionsDialog");
  render(<BodyVersionsDialog file={file} open onOpenChange={() => {}} onChanged={() => {}} />);
  const rollback = await screen.findByRole("button", { name: "退回到这个版本" });
  assert.equal(rollback.closest("details"), null);
  assert.ok(screen.getAllByText(/11-05 10:40 补录 1 处（王药师确认）/).length);
  fireEvent.click(rollback);
  await screen.findByText("表格修复：无");
  assert.ok(screen.getByRole("button", {name:"退回"}).className.includes("text-white"));
  assert.ok(screen.getByRole("button", {name:"退回"}).className.includes("bg-danger-fg"));
  const revert = screen.getByRole("button", { name: "退回" });
  assert.ok(revert.className.includes("bg-destructive") || revert.className.includes("bg-danger"));
  assert.equal((revert as HTMLButtonElement).disabled, true);
  cleanup();
  // D6-4 actual apply confirmation includes original/new and the revoked text.
  scenarioDrafts = [
    {
      ...draft,
      can_apply: true,
      can_confirm: false,
      ui_state: "confirmed",
      payload: {
        ...payload,
        operation_kind: "correct_text",
        text: "贮藏",
        ranges: [{ unit_id: "a", expected_text: "贮 躹", start: 0, end: 3 }],
      },
    },
    {
      ...draft,
      draft_id: "inverse",
      can_apply: true,
      can_confirm: false,
      ui_state: "confirmed",
      payload: inversePayload,
    },
  ];
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "应用已确认的 2 处" }));
  assert.ok(screen.getByText(/改错字：贮 躹 → 贮藏/));
  assert.ok(screen.getByText(/撤销这处：撤销内容/));
  cleanup();
  scenarioDrafts = null;
  // D6-6: activation invalidates the parent content view exactly when pair changes.
  let activationPoll: (() => void) | undefined;
  globalThis.setInterval = ((callback: () => void, ms: number, ...args: unknown[]) => {
    if (ms === 5000) activationPoll = callback;
    return originalInterval(callback, ms, ...args);
  }) as typeof setInterval;
  applying = true;
  render(
    <TextSupplementEditor
      file={file}
      open
      onOpenChange={() => {}}
      onChanged={() => {
        changedCalls++;
      }}
    />,
  );
  await screen.findByText(/正在生效 1 处/);
  activeVersion = "new-v";
  await act(async () => {
    activationPoll?.();
  });
  await waitFor(() => assert.equal(changedCalls, 1));
  cleanup();
  globalThis.setInterval = originalInterval;
  applying = false;
  activeVersion = "v";
  // Round 5: adjacent context, one-line replacements and contextual confirmation summary.
  const adjacent = [{unit_id:"prev",text:"上一段结尾"},{unit_id:"word",text:"贮 躹条件"}];
  const replaceForm = {...payload,operation_kind:"correct_text",anchor:null,text:"藏",ranges:[{unit_id:"word",start:2,end:3,expected_text:"躹"}]};
  render(<TextSupplementForm form={replaceForm} data={{limits,summary:summary()}} body={adjacent} busy={false}
    setForm={() => {}} setChecked={() => {}} setRegionIndex={() => {}} setDrawing={() => {}} save={() => {}} />);
  const line=screen.getByTestId("preview-change");
  assert.ok(line.textContent?.includes("贮 躹 → 藏条件"));
  assert.equal(line.querySelectorAll("p").length,0);
  assert.equal(screen.queryByText("（页首）"),null);
  assert.equal(supplementSummary(replaceForm,adjacent),"贮 躹条件 → 贮 藏条件");
  cleanup();
  render(<TextSupplementForm form={{...replaceForm,ranges:[{unit_id:"word",start:0,end:2,expected_text:"贮 "}],text:"贮"}} data={{limits,summary:summary()}} body={adjacent} busy={false}
    setForm={() => {}} setChecked={() => {}} setRegionIndex={() => {}} setDrawing={() => {}} save={() => {}} />);
  assert.equal(screen.getByTestId("preview-before").textContent,"上一段结尾");
  cleanup();
  // Round 6: active merged IDs and inverse drafts use the current body location.
  const contextual = {before_text:"【贮 躹】密闭保存。",after_text:"【贮藏】密闭保存。"};
  scenarioDrafts = [
    {...draft,draft_id:"merged",ui_state:"active",ui_state_label:"已生效",can_confirm:false,
      location_unit_ids:["a"],display_change:contextual,
      payload:{...payload,anchor:null,operation_kind:"restore_heading",ranges:[{unit_id:"removed-old-unit",start:0,end:2,expected_text:"【禁"}],text:"【禁忌】"}},
    {...draft,draft_id:"inverse-location",location_unit_ids:["a"],
      payload:{...payload,anchor:null,ranges:[],operation_kind:"revert",text:"",inverse_preview:[{before_text:"【禁忌】",after_text:"、禁忌】"}]}},
  ];
  render(<TextSupplementEditor file={file} open onOpenChange={() => {}} />);
  for (const id of ["merged","inverse-location"]) {
    const card=await screen.findByTestId(`draft-${id}`);
    assert.ok(document.getElementById("ts-unit-a")!.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING);
    assert.ok(card.compareDocumentPosition(document.getElementById("ts-unit-b")!) & Node.DOCUMENT_POSITION_FOLLOWING);
  }
  assert.ok(screen.getByTestId("draft-merged").textContent?.includes("【贮 躹】密闭保存。 → 【贮藏】密闭保存。"));
  assert.ok(screen.getByTestId("draft-inverse-location").textContent?.includes("可能包含原错字"));
  cleanup();
  // Queue and popover consume the same frozen context, including closing brackets.
  scenarioDrafts=[{...draft,display_change:contextual}];
  render(<TextSupplementQueue open onOpenChange={() => {}} />);
  assert.ok((await screen.findByTestId("supplement-queue-row")).textContent?.includes("【贮 躹】密闭保存。 → 【贮藏】密闭保存。"));
  cleanup();
  render(<SupplementDetail doc="d" item={{...payload,operation_kind:"correct_text",ranges:[{expected_text:" 躹"}],text:"藏",display_change:contextual,confirmation_receipt:confirmation}} />);
  fireEvent.click(screen.getByRole("button",{name:"含更正"}));
  assert.ok(await screen.findByText("原来：【贮 躹】密闭保存。"));
  assert.ok(screen.getByText("现在：【贮藏】密闭保存。"));
  cleanup();
  scenarioDrafts=null;
  // M25's two ranges are logically ordered but OCR read order is reversed.
  const fs=require("node:fs"), path=require("node:path");
  const fixtures=path.resolve(process.cwd(),"../backend/tests/fixtures/text_supplement/round5-real");
  const m25ir=JSON.parse(fs.readFileSync(path.join(fixtures,"M25-ir.json"),"utf8"));
  const m25op=JSON.parse(fs.readFileSync(path.join(fixtures,"M25-edits.json"),"utf8")).operations[0];
  const m25body=m25ir.blocks.filter((b:any)=>b.page_no===1).sort((a:any,b:any)=>a.page_order_index-b.page_order_index)
    .map((b:any)=>({unit_id:b.block_id,text:b.text}));
  render(<TextSupplementForm form={m25op} data={{limits,summary:summary()}} body={m25body} busy={false}
    setForm={() => {}} setChecked={() => {}} setRegionIndex={() => {}} setDrawing={() => {}} save={() => {}} />);
  const headingTail=screen.getByTestId("preview-after").textContent!;
  assert.ok(headingTail.startsWith("1、对本品过敏者禁用。"));
  assert.ok(!headingTail.includes("扫描"));
  assert.ok(headingTail.endsWith("…"));
  cleanup();
  // Current-version cumulative item and empty rollback restoration.
  version.effective_supplements=[{...payload,operation_id:"op",confirmation_receipt:confirmation,display_change:contextual}] as any;
  render(<BodyVersionsDialog file={file} open onOpenChange={() => {}} onChanged={() => {}} />);
  assert.equal((await screen.findAllByText("第 1 页 · 【贮 躹】密闭保存。 → 【贮藏】密闭保存。")).length,2);
  fireEvent.click(screen.getByRole("button",{name:"退回到这个版本"}));
  await screen.findByText("表格修复：无");
  assert.equal(screen.queryByText("将恢复："),null);
  cleanup();
  version.effective_supplements=[];
  // Pruned versions explain the block without opening details; the retained version still has its button.
  includePrunedVersion = true;
  render(<BodyVersionsDialog file={file} open onOpenChange={() => {}} onChanged={() => {}} />);
  const prunedReason = await screen.findByText("这个版本的检索数据已清理，不能退回。");
  assert.equal(prunedReason.closest("details"), null);
  const prunedCard = prunedReason.parentElement!;
  assert.equal(prunedCard.querySelector("details")?.open, false);
  assert.equal(prunedCard.querySelector("button"), null);
  assert.equal(screen.getAllByRole("button", {name: "退回到这个版本"}).length, 1);
  cleanup();
  includePrunedVersion = false;
  console.log("pruned body version DOM: visible reason, no rollback button, retained version unchanged: passed");
  console.log("round6 DOM: active/inverse placement, inverse warning, frozen card context, queue context, popover context, real M25 preview, cumulative context, empty restoration: 8 passed");
  console.log("round5 DOM: inline drafts, scroll preservation, typo guide absent, red rollback, adjacent context, one-line preview, contextual summary: 7 passed");
  console.log("text supplement DOM: existing interactions + 11 round3 regression groups passed");
}
void run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
