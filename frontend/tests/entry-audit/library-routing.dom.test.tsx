import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
let query = "";
let role = "admin";
let detailFailure = false;
let systemEnabled = true;
let holdDetail = false;
let releaseDetail: (() => void) | null = null;
let source = "library_upload";
let owner = "owner";
let selectedId = "file-1";
let tableProps: any;
let uploadProps: any;
let previewProps: any;
const detailCalls: string[] = [];
mock("next/navigation", { useSearchParams: () => new URLSearchParams(query), useRouter: () => ({ push() {} }) });
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: "owner" } }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
// 改版后页头带手机端「打开产品导航」按钮（SidebarTrigger 实现，要 SidebarProvider 上下文），
// 与本用例的目录/分类路由无关 —— 和 Header/Main 一样直接置空。
mock("@/components/layout/product-mobile-nav-trigger", { __esModule: true, ProductMobileNavTrigger: () => null, default: () => null });
mock("@/lib/api", {
  getFeatureFlags: async () => ({ system_kb_tab: systemEnabled }), getUserId: () => "owner",
  getLabelLibraryPackage: async () => ({ available: false, package_version: null, data_license: null, source_label: null, label_count: 0 }),
  getLibraryFile: async (id: string) => { detailCalls.push(id); if (holdDetail) await new Promise<void>((resolve) => { releaseDetail = resolve; }); if (detailFailure) throw new Error("403"); // 扩展名刻意不用 .pdf：改版后选中文件会挂 PDF 预览（pdfjs 在 jsdom 里要 DOMMatrix），与本用例的路由断言无关。
  return { file_id: id, original_name: "同名.txt", owner_user_id: owner, source_channel: source, visibility_scope: source === "system_kb_upload" || source === "kb_upload" ? "system" : "user" }; },
});
mock("@/components/library/FolderTree", { __esModule: true, default: ({ onSelect, mode }: any) => <>
  <button onClick={() => onSelect("old-folder", mode === "system_kb" ? "system" : "user", "foreign-owner")}>选目录</button>
  <button onClick={() => onSelect("__unfiled__", mode === "system_kb" ? "system" : "user")}>选未归类</button>
</> });
mock("@/components/library/FileTable", { __esModule: true, default: (props: any) => { tableProps = props; return <div>文件列表</div>; } });
mock("@/components/library/FileDetailPanel", { __esModule: true, default: ({ file }: any) => <div data-testid="selected-file">{file.file_id}</div> });
mock("@/components/library/UploadDialog", { __esModule: true, default: (props: any) => { uploadProps = props; return null; } });
for (const [path, name] of [["DuplicateFileManagerDialog", "default"], ["StorageIntegrityManagerDialog", "StorageIntegrityManagerDialog"]]) {
  mock(`@/components/library/${path}`, { __esModule: true, [name]: () => null });
}
mock("@/components/document-distillation/LibraryDocumentOrganizationDialog", { LibraryDocumentOrganizationDialog: () => null });
// 切片预览面板一挂载就 import("react-pdf")，pdfjs 在**模块求值**时就要 DOMMatrix，jsdom 里没有
// → 整份测试炸在这里（与 LibraryDocumentKnowledgeEntry.dom.test.tsx:136-146 同一处理）。
// 改版后「点文件行」弹的就是这个面板（桌面右栏详情已按用户口径删除，详情改走 Sheet），
// 所以这里同时抓它的 props —— 用它断言"打开的就是命中的那个文件 ID"。
mock("@/components/library/LibrarySlicePreviewPanel", { LibrarySlicePreviewPanel: (props: any) => { previewProps = props; return null; } });
mock("@/app/(admin)/library/LibraryManagementMenu", { LibraryManagementMenu: () => null });
mock("@/app/(admin)/library/library.css", {});
const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const Page = require("@/app/(admin)/library/page").default;
const { getFileHref } = require("@/components/search/useUnifiedSearch");
afterEach(() => { cleanup(); query = ""; source = "library_upload"; owner = "owner"; role = "admin"; detailFailure = false; systemEnabled = true; holdDetail = false; releaseDetail = null; detailCalls.length = 0; previewProps = undefined; });
test("B02 category changes reset folder, owner and upload destination in both directions", async () => {
  // 分类页签已按用户口径整排删除（page.tsx:668-672），分类现在只能靠 `?category=` 深链切换 ——
  // 所以这里用深链驱动（改 query 再重渲染），断言与当初点页签时同样的重置语义。
  const v = render(<Page />);
  await waitFor(() => assert.equal(tableProps.category, "my_files"));
  fireEvent.click(v.getByText("选目录"));
  assert.equal(tableProps.folderId, "old-folder");
  assert.equal(v.getByTestId("library-upload-action").disabled, true);
  query = "category=system_knowledge_base";
  v.rerender(<Page />);
  await waitFor(() => assert.equal(tableProps.category, "system_knowledge_base"));
  assert.equal(tableProps.folderId, null); assert.equal(uploadProps.targetFolderId, null);
  fireEvent.click(v.getByText("选目录"));
  query = "category=my_files";
  v.rerender(<Page />);
  await waitFor(() => assert.equal(tableProps.category, "my_files"));
  assert.equal(tableProps.folderId, null); assert.equal(uploadProps.targetFolderId, null);
  assert.equal(v.getByTestId("library-upload-action").disabled, false, "foreign owner was reset");
});
test("未归类 lists files without a folder and uploads with no folder", async () => {
  const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole("tab", { name: "系统知识库" })));
  assert.equal(tableProps.locationTitle, "全部文件");
  fireEvent.click(v.getByText("选未归类"));
  assert.equal(tableProps.folderId, "__unfiled__", "the list asks the server for unfiled files");
  assert.equal(tableProps.locationTitle, "未归类");
  assert.equal(v.getByTestId("library-upload-action").disabled, false);
  assert.equal(uploadProps.targetFolderId, null, "未归类 is not a real folder id");
  assert.equal(uploadProps.targetScope, "user");
  assert.equal(v.queryByText("目录导航"), null);
  fireEvent.mouseDown(v.getByRole("tab", { name: "系统知识库" }), { button: 0, ctrlKey: false });
  await waitFor(() => assert.equal(tableProps.category, "system_knowledge_base"));
  assert.equal(tableProps.locationTitle, "全部系统资料");
  assert.match(v.getByTestId("library-upload-action").textContent, /上传到系统知识库/);
  fireEvent.click(v.getByText("选未归类"));
  assert.equal(uploadProps.targetFolderId, null);
  assert.equal(uploadProps.targetScope, "system");
});
for (const channel of ["library_upload", "kb_upload", "system_kb_upload", "chat_upload", "chat_artifact"]) {
  test(`B03/B04 opens the exact readable shared ${channel} hit by ID`, async () => {
    source = channel; owner = "other";
    const systemWide = channel === "system_kb_upload" || channel === "kb_upload";
    const href = getFileHref({ file_id: selectedId, original_name: "同名.pdf", source_channel: channel, visibility_scope: systemWide ? "system" : "user" });
    query = href.split("?")[1];
    const v = render(<Page />);
    await waitFor(() => assert.equal(previewProps?.file?.file_id, selectedId));
    assert.equal(previewProps.open, true, "命中的文件要真的被打开（切片预览面板）");
    assert.ok(detailCalls.includes(selectedId));
    // Every system-wide document opens on the system KB tab, whichever way it arrived.
    assert.equal(tableProps.category, channel === "chat_upload" ? "chat_attachments" : channel === "chat_artifact" ? "ai_generated" : systemWide ? "system_knowledge_base" : "my_files");
    if (channel === "library_upload") assert.match(v.container.textContent, /他人上传/);
  });
}
test("B04 names do not collapse identities", () => {
  const file = { original_name: "同名.pdf", source_channel: "library_upload", visibility_scope: "user" };
  assert.notEqual(getFileHref({ ...file, file_id: "first" }), getFileHref({ ...file, file_id: "second" }));
  assert.equal(new URL(getFileHref({ ...file, file_id: "second" }), "http://local").searchParams.get("file_id"), "second");
});
test("B03/B04 forbidden/deleted target is explained and retry stays on the exact ID", async () => {
  role = "viewer"; query = "category=ai_generated&file_id=forbidden"; detailFailure = true;
  const v = render(<Page />);
  await waitFor(() => assert.match(v.container.textContent, /打开目标文件失败/));
  assert.equal(previewProps, undefined, "打不开就不该有打开的预览面板");
  assert.equal(v.queryByTestId("library-upload-action"), null);
  detailFailure = false; source = "chat_artifact";
  fireEvent.click(v.getByRole("button", { name: "重试打开文件" }));
  await waitFor(() => assert.equal(previewProps?.file?.file_id, "forbidden"));
  assert.equal(v.queryByText(/打开目标文件失败/), null);
});

test("B04 disabled system knowledge entry explains why the target cannot be opened", async () => {
  systemEnabled = false; source = "system_kb_upload"; query = "category=system_knowledge_base&file_id=file-1";
  const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByText(/系统知识库入口未启用/)));
  // 改版后整排分类页签都删了：禁用状态下页面上没有任何 tab 控件，也就没有能进系统知识库的入口。
  // （注意：可读文件本身的深链解析与上游同一份代码，仍会打开切片预览 —— 这条这里不再断言。）
  assert.equal(v.queryByRole("tab"), null);
});
test("B02 pending search target cannot undo a newer category navigation", async () => {
  // 旧版是"点页签手动切分类"；页签删除后等价场景是**用户又导航了一次**（深链换分类）——
  // 断言同一件事：在途的旧搜索目标响应回来时，不能把新的分类状态顶掉。
  const { act } = require("@testing-library/react");
  query = "category=my_files&file_id=file-1"; holdDetail = true;
  const v = render(<Page />);
  await waitFor(() => assert.ok(releaseDetail));
  query = "category=system_knowledge_base";
  v.rerender(<Page />);
  holdDetail = false;
  await act(async () => { releaseDetail?.(); });
  assert.equal(tableProps.category, "system_knowledge_base");
  assert.equal(previewProps, undefined);
});
