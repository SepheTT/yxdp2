/**
 * Library upload dialog interaction contract.
 * Run with: npx tsx src/components/library/UploadDialog.dom.test.tsx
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
  File: dom.window.File,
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
let fetchImpl: typeof fetch = () => new Promise<Response>(() => {});
Object.defineProperty(globalThis, "fetch", {
  value: (...args: Parameters<typeof fetch>) => fetchImpl(...args),
  configurable: true,
});

async function run() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { default: UploadDialog } = await import("./UploadDialog");

  // Closing is always available while the original file request is pending.
  let uploadPosts = 0;
  fetchImpl = (_input, init) => {
    if (init?.method === "POST") {
      uploadPosts += 1;
      assert.equal((init.body as FormData).get("doc_type"), "drug_label");
    }
    return new Promise<Response>(() => {});
  };
  let closeCount = 0;

  let view = render(
    <UploadDialog
      open
      onClose={() => { closeCount += 1; }}
      onUploadComplete={() => {}}
      targetScope="user"
      targetFolderId={null}
    />,
  );

  const fileInput = document.querySelector('input[type="file"]:not([webkitdirectory])');
  assert.ok(fileInput instanceof dom.window.HTMLInputElement);
  assert.ok(view.getByRole("button", { name: /^选择文件$/ }));
  assert.ok(view.getByRole("button", { name: "选择文件夹（仅目录）" }));
  for (const name of ["指南", "论文", "共识", "制度", "其他", "药品说明书"]) assert.ok(view.getByRole("button", { name }));
  assert.equal(view.getByRole("button", { name: "其他" }).getAttribute("aria-pressed"), "false");
  // Every file-type option, including 药品说明书, must look selected when chosen.
  const typeButton = (name: string) => view.getByRole("button", { name });
  fireEvent.click(typeButton("药品说明书"));
  assert.equal(typeButton("药品说明书").getAttribute("aria-pressed"), "true");
  assert.match(typeButton("药品说明书").className, /shadow-sm/);
  for (const other of ["其他", "论文"]) assert.doesNotMatch(typeButton(other).className, /shadow-sm/);
  fireEvent.click(typeButton("其他"));
  assert.match(typeButton("其他").className, /shadow-sm/);
  assert.doesNotMatch(typeButton("药品说明书").className, /shadow-sm/);
  assert.equal(
    fileInput.getAttribute("accept"),
    null,
    "the native picker must not gray out backend-supported files through platform-specific accept filtering",
  );
  fireEvent.change(fileInput, {
    target: { files: [new dom.window.File(["test"], "slow.pdf", { type: "application/pdf" })] },
  });

  const waitHint = "将在前一个文件上传后开始";
  const slowFile = new dom.window.File(["test"], "slow.pdf", { type: "application/pdf" });
  const nextFile = new dom.window.File(["next"], "next.pdf", { type: "application/pdf" });
  const rows = () => view.getAllByTestId("upload-queue-row");
  assert.match(rows()[0].textContent || "", /等待上传/);
  assert.doesNotMatch(rows()[0].textContent || "", new RegExp(waitHint), "the only pending file has no predecessor");
  fireEvent.change(fileInput, { target: { files: [slowFile, nextFile] } });
  assert.equal(rows().length, 2);
  assert.doesNotMatch(rows()[0].textContent || "", new RegExp(waitHint), "the first in a batch has no predecessor");
  assert.match(rows()[1].textContent || "", new RegExp(waitHint), "a later file actually waits for its predecessor");
  fireEvent.change(fileInput, { target: { files: [slowFile] } });

  assert.equal(uploadPosts, 0);
  fireEvent.click(typeButton("药品说明书"));
  fireEvent.click(view.getByRole("button", { name: "上传并解析" }));
  assert.equal(uploadPosts, 1);

  await waitFor(() => assert.match(view.getByText(/正在上传 1 \/ 1 个文件/).textContent || "", /1 \/ 1/));
  assert.equal(view.queryByText("上传进度"), null, "the modal must not show a determinate background progress bar");
  assert.match(view.getByTestId("upload-queue-status").textContent || "", /正在上传/);
  fireEvent.click(view.getByRole("button", { name: "关闭" }));
  assert.equal(closeCount, 1, "close must remain available while the upload request is pending");
  cleanup();

  // After upload, the queue shows the real canonical ingest stage and no
  // row-level cancel action or misleading completion button.
  fetchImpl = async (input, init) => {
    const url = String(input);
    if (init?.method === "POST" && url.includes("/library/files/upload")) {
      assert.ok(["paper", "drug_label"].includes(String((init.body as FormData).get("doc_type"))));
      return new Response(JSON.stringify({
        summary: {
          received: 1,
          accepted: 1,
          uploaded: 1,
          deduped: 0,
          skipped_duplicate: 0,
          skipped_unsupported: 0,
          skipped_empty: 0,
          failed: 0,
        },
        files: [{
          file_id: "file-1",
          original_name: "智慧药学服务平台.pdf",
          visibility_scope: "user",
          folder_id: null,
          source_channel: "library_upload",
          doc_id: "doc-1",
          doc_type: "paper",
          parse_status: "pending",
          index_status: "pending",
          is_searchable: false,
        }],
        skipped: [],
        failed: [],
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes("/library/files/file-1")) {
      return new Response(JSON.stringify({
        file_id: "file-1",
        original_name: "智慧药学服务平台.pdf",
        file_size_bytes: 6081741,
        visibility_scope: "user",
        owner_user_id: "owner-1",
        folder_id: null,
        source_channel: "library_upload",
        lifecycle_status: "active",
        created_at: "2026-08-11T21:00:00+08:00",
        doc_id: "doc-1",
        doc_type: "paper",
        parse_status: "processing",
        index_status: "pending",
        is_searchable: false,
        availability_state: "processing",
        latest_ingest_request_status: "running",
        latest_ingest_stage: "request_created",
        graph_status: "pending",
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    throw new Error(`unexpected fetch: ${url}`);
  };

  closeCount = 0;
  view = render(
    <UploadDialog
      open
      onClose={() => { closeCount += 1; }}
      onUploadComplete={() => {}}
      targetScope="user"
      targetFolderId={null}
    />,
  );
  fireEvent.click(view.getByRole("button", { name: "论文" }));
  const successInput = document.querySelector('input[type="file"]:not([webkitdirectory])');
  assert.ok(successInput instanceof dom.window.HTMLInputElement);
  fireEvent.change(successInput, {
    target: { files: [new dom.window.File(["x".repeat(1024)], "智慧药学服务平台.pdf", { type: "application/pdf" })] },
  });

  fireEvent.click(view.getByRole("button", { name: "上传并解析" }));
  await waitFor(() => assert.match(view.getByTestId("upload-queue-status").textContent || "", /已接收，后台处理中/));
  assert.ok(view.getByText(/已接收 1 个文件/));
  assert.equal(view.queryByText("操作"), null);
  assert.equal(view.queryByRole("button", { name: "完成" }), null);
  assert.equal(view.getByTestId("upload-queue-row").querySelectorAll("button").length, 0);
  assert.ok(view.getByRole("button", { name: "继续上传" }));
  assert.ok(view.getByRole("button", { name: "关闭窗口" }));
  fireEvent.click(view.getByRole("button", { name: "关闭窗口" }));
  assert.equal(closeCount, 1);
  cleanup();

  const initialFetch = fetchImpl;
  fetchImpl = async (input, init) => {
    if (String(input).endsWith("/identity")) return Response.json({
      formal: { doc_type: "drug_label" }, source_snapshot: {}, card: {},
      stale_filename_fields: ["product.manufacturer"],
      draft: {
        proposed_changes: { doc_type: "drug_label" }, source_snapshot: {},
        product: { generic_name: "示例片", manufacturer: "旧文件名中的厂", specifications: ["5mg"], approval_number: "示例批准号" },
        provenance: { "product.generic_name": [{ page_no: 1 }], "product.manufacturer": { source: "filename" },
          "product.specifications": { source: "filename" } },
        issues: ["ambiguous_manufacturer"],
      },
    });
    if (init?.method !== "POST" && String(input).includes("/library/files/file-1")) return Response.json({
      file_id: "file-1", doc_id: "doc-1", doc_type: "drug_label", availability_state: "ready",
      document_identity_conflict: { message: "文件名与正文中的资料名称不一致" },
    });
    return initialFetch(input, init);
  };
  for (const canReviewIdentity of [false, true]) {
    view = render(<UploadDialog open onClose={() => {}} onUploadComplete={() => {}}
      targetScope="user" targetFolderId={null} canReviewIdentity={canReviewIdentity} />);
    const input = document.querySelector('input[type="file"]:not([webkitdirectory])');
    assert.ok(input instanceof dom.window.HTMLInputElement);
    fireEvent.change(input, { target: { files: [new dom.window.File(["test"], "示例片.pdf", { type: "application/pdf" })] } });
    assert.equal((view.getByRole("button", { name: "上传并解析" }) as HTMLButtonElement).disabled, true);
    fireEvent.click(view.getByRole("button", { name: "药品说明书" }));
    fireEvent.click(view.getByRole("button", { name: "上传并解析" }));
    await waitFor(() => assert.ok(view.getByRole("region", { name: "资料身份" })));
    const summary = view.getByRole("region", { name: "资料身份" });
    assert.match(summary.textContent || "", /修改中草稿/);
    assert.match(summary.textContent || "", /通用名示例片/);
    assert.doesNotMatch(summary.textContent || "", /示例片 正文/);
    assert.match(summary.textContent || "", /5mg 文件名/);
    assert.match(summary.textContent || "", /示例批准号/);
    assert.doesNotMatch(summary.textContent || "", /旧文件名中的厂/);
    assert.match(summary.textContent || "", /文件名与正文中的资料名称不一致/);
    const reviewLink = view.queryByRole("link", { name: "到详情校对身份" });
    assert.equal(reviewLink?.getAttribute("href") ?? null, canReviewIdentity ? "/library?file_id=file-1" : null);
    assert.equal(view.queryByRole("button", { name: "发布新版" }), null);
    cleanup();
  }

  // Folder selection and drag/drop are staged too, and duplicates display the saved type.
  const requests: FormData[] = [];
  fetchImpl = async (input, init) => {
    if (init?.method === "POST") {
      requests.push(init.body as FormData);
      return Response.json({
        files: [], failed: [],
        skipped: [{ original_name: "duplicate.pdf", reason: "skipped_duplicate", existing_file_id: "existing" }],
      });
    }
    assert.match(String(input), /\/library\/files\/existing/);
    return Response.json({ file_id: "existing", original_name: "旧文件.pdf", doc_type: "drug_label" });
  };
  view = render(<UploadDialog open onClose={() => {}} onUploadComplete={() => {}}
    targetScope="user" targetFolderId={null} />);
  const directory = document.querySelector('input[webkitdirectory]');
  assert.ok(directory instanceof dom.window.HTMLInputElement);
  const nested = new dom.window.File(["x"], "duplicate.pdf");
  Object.defineProperty(nested, "webkitRelativePath", { value: "目录/duplicate.pdf" });
  fireEvent.click(view.getByRole("button", { name: "其他" }));
  fireEvent.change(directory, { target: { files: [nested] } });
  assert.equal(requests.length, 0);
  fireEvent.click(view.getByRole("button", { name: "上传并解析" }));
  await waitFor(() => assert.match(document.body.textContent || "", /已保留原有记录：旧文件\.pdf · 药品说明书/));
  assert.equal(requests[0].get("relative_paths[]"), "目录/duplicate.pdf");
  const dropZone = view.getByRole("button", { name: /^选择文件$/ }).closest("[aria-disabled]")!;
  fireEvent.drop(dropZone, { dataTransfer: { files: [new dom.window.File(["y"], "new.pdf")] } });
  assert.equal(requests.length, 1);
  fireEvent.click(view.getByRole("button", { name: "清空待上传文件" }));
  assert.equal(view.queryByRole("button", { name: "上传并解析" }), null);
  cleanup();

  let duplicateFollowups = 0;
  fetchImpl = async (input, init) => {
    if (init?.method === "POST") {
      assert.equal((init.body as FormData).get("doc_type"), "drug_label");
      return Response.json({ skipped: [], failed: [], files: [{
        file_id: "existing-system", original_name: "原系统资料.pdf", doc_type: "other",
        visibility_scope: "system", source_channel: "system_kb_upload", doc_id: "system-doc", dedup_hit: true,
      }] });
    }
    assert.match(String(input), /existing-system/);
    duplicateFollowups += 1;
    return Response.json({});
  };
  view = render(<UploadDialog open onClose={() => {}} onUploadComplete={() => {}}
    targetScope="system" targetFolderId={null} libraryCategory="system_knowledge_base" />);
  const systemInput = document.querySelector('input[type="file"]:not([webkitdirectory])');
  assert.ok(systemInput instanceof dom.window.HTMLInputElement);
  fireEvent.click(view.getByRole("button", { name: "药品说明书" }));
  fireEvent.change(systemInput, { target: { files: [new dom.window.File(["复制"], "再传.pdf")] } });
  fireEvent.click(view.getByRole("button", { name: "上传并解析" }));
  await waitFor(() => assert.match(view.getByTestId("upload-queue-row").textContent || "", /已保留原有记录：原系统资料\.pdf · 其他/));
  assert.doesNotMatch(document.body.textContent || "", /药品说明书|后台处理中/);
  assert.equal(duplicateFollowups, 0, "reused records must not be polled for the new upload");
  cleanup();

  console.log("UploadDialog queue and close interaction contract: passed");
  cleanup();
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
