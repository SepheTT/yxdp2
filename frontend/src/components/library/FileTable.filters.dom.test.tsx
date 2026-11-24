/**
 * 资料库文件列表：位置标题、更多筛选与筛选条、系统知识库来源列。
 * Run with: npx tsx src/components/library/FileTable.filters.dom.test.tsx
 *
 * Every non-default filter must be visible as a removable chip, so a narrowed
 * list never looks like the whole directory; and 未归类 must reach the server as
 * the `__unfiled__` folder id.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent, PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "admin", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

function systemFile(fileId: string, sourceChannel: string) {
  return {
    file_id: fileId, original_name: `${fileId}.pdf`, file_size_bytes: 2048, visibility_scope: "system",
    owner_user_id: "system", folder_id: null, source_channel: sourceChannel, lifecycle_status: "active",
    created_at: "2026-10-20T10:00:00Z", doc_id: null, doc_type: "guideline", stored_file_exists: true,
    storage_backend: "local", storage_status: "available",
    document_knowledge_summary: { availability: "none", chat_status: null, document_id: null },
  };
}

const urls: string[] = [];
let generatedError = false;
Object.defineProperty(globalThis, "fetch", {
  value: async (input: unknown) => {
    const url = String(input);
    urls.push(url);
    if (url.includes("category=ai_generated")) {
      if (generatedError) return new Response(JSON.stringify({ detail: "INTERNAL" }), { status: 500 });
      return new Response(JSON.stringify({ success: true, data: { items: [], total: 0, page: 1, page_size: 20 } }));
    }
    const items = [
      systemFile("upload", "system_kb_upload"),
      systemFile("release", "content_release"),
      systemFile("legacy", "kb_upload"),
    ];
    return {
      ok: true, status: 200,
      json: async () => ({ success: true, data: { items, total: items.length, page: 1, page_size: 20 }, error: null }),
    } as unknown as Response;
  },
  configurable: true,
});

async function main() {
  const { render, fireEvent, waitFor, within, cleanup } = await import("@testing-library/react");
  const { default: FileTable } = await import("./FileTable");
  const { UNFILED_FOLDER_ID } = await import("../../lib/library-file-navigation");

  const view = render(
    <FileTable isAdmin category="system_knowledge_base" folderId={UNFILED_FOLDER_ID} scope="system"
      selectedFileId={null} onSelectFile={() => {}} refreshKey={0} locationTitle="未归类" />,
  );
  await waitFor(() => assert.ok(view.getByTestId("library-file-row-upload")));
  const lastList = () => urls.filter((url) => url.includes("/library/files")).at(-1) || "";
  assert.match(lastList(), /folder_id=__unfiled__/, "未归类 reaches the server as its sentinel id");
  assert.match(lastList(), /category=system_knowledge_base/);

  // Location title + count.
  assert.match(view.getByTestId("library-location").textContent || "", /未归类/);
  assert.equal(view.getByTestId("library-location-count").textContent, "3 份");

  assert.ok(!view.getAllByRole("columnheader").some(cell => ["来源", "资料核对"].includes(cell.textContent || "")));
  assert.equal(within(view.getByTestId("library-file-row-upload")).queryByText("系统"), null);
  assert.equal(within(view.getByTestId("library-file-row-upload")).getByTestId("library-file-status").textContent, "不能");
  assert.match(view.getByTestId("library-doc-type-filter").textContent || "", /资料类型：全部/);

  // Defaults show no chips.
  assert.equal(view.queryByTestId("library-filter-chips"), null);

  // 更多筛选 applies on click and each choice becomes a chip.
  fireEvent.click(view.getByRole("button", { name: "更多筛选" }));
  await waitFor(() => assert.ok(view.getByRole("group", { name: "文件状态" })));
  fireEvent.click(within(view.getByRole("group", { name: "问答准备进度" })).getByRole("button", { name: "处理中" }));
  await waitFor(() => assert.match(lastList(), /index_status=pending/));
  assert.equal(view.getByTestId("library-filter-chip-qa").textContent, "问答准备进度：处理中");
  const lifecycle = within(view.getByRole("group", { name: "文件状态" }));
  assert.equal(lifecycle.getByRole("button", { name: "在用" }).getAttribute("aria-pressed"), "true");
  fireEvent.click(lifecycle.getByRole("button", { name: "已归档" }));
  await waitFor(() => assert.match(lastList(), /lifecycle_status=archived/));
  fireEvent.click(within(view.getByRole("group", { name: "原文件" })).getByRole("button", { name: "原文件丢失" }));
  await waitFor(() => assert.match(lastList(), /storage_status=missing/));
  fireEvent.click(within(view.getByRole("group", { name: "整理成果" })).getByRole("button", { name: "已整理" }));
  await waitFor(() => assert.match(lastList(), /document_knowledge=available/));
  assert.equal(view.queryByRole("button", { name: "正常" }), null, "the redundant 正常 option is gone");
  fireEvent.click(view.getByRole("button", { name: "完成" }));

  assert.equal(view.getByTestId("library-filter-chip-lifecycle").textContent, "文件状态：已归档");
  assert.equal(view.getByTestId("library-filter-chip-storage").textContent, "原文件：原文件丢失");
  assert.equal(view.getByTestId("library-filter-chip-knowledge").textContent, "整理成果：已整理");

  // Removing one chip restores that filter's default only.
  fireEvent.click(view.getByRole("button", { name: "移除筛选 文件状态：已归档" }));
  await waitFor(() => assert.equal(view.queryByTestId("library-filter-chip-lifecycle"), null));
  await waitFor(() => assert.match(lastList(), /lifecycle_status=active/));
  assert.match(lastList(), /storage_status=missing/);

  // 清除筛选 resets everything to the defaults.
  fireEvent.click(view.getByRole("button", { name: "清除筛选" }));
  await waitFor(() => assert.equal(view.queryByTestId("library-filter-chips"), null));
  await waitFor(() => assert.match(lastList(), /storage_status=usable/));
  assert.doesNotMatch(lastList(), /document_knowledge=/);

  // 恢复默认 inside the popover does the same for its groups.
  fireEvent.click(view.getByRole("button", { name: "更多筛选" }));
  await waitFor(() => assert.ok(view.getByRole("group", { name: "文档身份" })));
  fireEvent.click(within(view.getByRole("group", { name: "文档身份" })).getByRole("button", { name: "待复核" }));
  await waitFor(() => assert.equal(view.getByTestId("library-filter-chip-identity").textContent, "身份：待复核"));
  fireEvent.click(view.getByRole("button", { name: "恢复默认" }));
  await waitFor(() => assert.equal(view.queryByTestId("library-filter-chips"), null));
  fireEvent.click(view.getByRole("button", { name: "完成" }));
  fireEvent.click(view.getByRole("button", { name: "更多筛选" }));
  fireEvent.click(within(view.getByRole("group", { name: "待核对资料" })).getByRole("button", { name: "待处理" }));
  await waitFor(() => assert.match(lastList(), /quality_state=needs_attention/));
  assert.ok(view.getAllByTestId("library-file-quality").length > 0);
  assert.equal(view.getByTestId("library-filter-chip-quality").textContent, "待核对资料");
  fireEvent.click(view.getByRole("button", { name: "完成" }));
  fireEvent.click(view.getByRole("button", { name: "移除筛选 待核对资料" }));
  await waitFor(() => assert.doesNotMatch(lastList(), /quality_state=/));
  cleanup();

  const member = render(<FileTable category="system_knowledge_base" folderId={null} scope="system"
    selectedFileId={null} onSelectFile={() => {}} refreshKey={0} initialDocumentKnowledge="available" />);
  await waitFor(() => assert.ok(member.getByTestId("library-file-row-upload")));
  assert.doesNotMatch(lastList(), /document_knowledge=|quality_state=|identity_state=/);
  assert.equal(member.queryByTestId("library-quality-filter"), null);
  fireEvent.click(member.getByRole("button", { name: "更多筛选" }));
  for (const name of ["待核对资料", "文档身份", "整理成果"]) {
    assert.equal(member.queryByRole("group", { name }), null);
  }
  cleanup();

  generatedError = true;
  const generated = render(<FileTable category="ai_generated" folderId={null} scope={null}
    selectedFileId={null} onSelectFile={() => {}} refreshKey={0} />);
  await generated.findByRole("alert");
  assert.equal(generated.queryByText("暂无已保存的生成文件"), null);
  generatedError = false;
  fireEvent.click(generated.getByRole("button", { name: "重试" }));
  await generated.findByText("暂无已保存的生成文件");
  assert.ok(generated.getByText(/保存到资料库/));
  fireEvent.change(generated.getByRole("textbox", { name: "搜索文件名" }), { target: { value: "示例" } });
  await generated.findByText("没有符合条件的文件");
  assert.equal(generated.queryByText(/保存到资料库/), null);
  cleanup();

  console.log("FileTable filters and generated empty states DOM: passed");
}

void main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
