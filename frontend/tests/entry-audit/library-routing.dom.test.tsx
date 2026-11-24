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
const fileName = "合成资料.pdf";
const detailCalls: string[] = [];
mock("next/navigation", { useSearchParams: () => new URLSearchParams(query), useRouter: () => ({ push() {} }) });
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: "owner" } }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
mock("@/lib/api", {
  getFeatureFlags: async () => ({ system_kb_tab: systemEnabled }), getUserId: () => "owner",
  getLabelLibraryPackage: async () => ({ available: false, package_version: null, data_license: null, source_label: null, label_count: 0 }),
  getLibraryFile: async (id: string) => { detailCalls.push(id); if (holdDetail) await new Promise<void>((resolve) => { releaseDetail = resolve; }); if (detailFailure) throw new Error("403"); return { file_id: id, original_name: fileName, owner_user_id: owner, source_channel: source, visibility_scope: source === "system_kb_upload" || source === "kb_upload" ? "system" : "user" }; },
});
mock("@/components/library/FolderTree", { __esModule: true, default: ({ onSelect, mode }: any) => <>
  <button onClick={() => onSelect("old-folder", mode === "system_kb" ? "system" : "user", "foreign-owner")}>选目录</button>
  <button onClick={() => onSelect("__unfiled__", mode === "system_kb" ? "system" : "user")}>选未归类</button>
</> });
mock("@/components/library/FileTable", { __esModule: true, default: (props: any) => { tableProps = props; return <div>文件列表</div>; } });
const { SheetTitle } = require("@/components/ui/sheet") as typeof import("@/components/ui/sheet");
mock("@/components/library/FileDetailPanel", { __esModule: true, default: ({ file, inSheet }: any) => <>
  {inSheet && <SheetTitle>{file.original_name}</SheetTitle>}
  <div data-testid="selected-file">{file.file_id}</div>
</> });
mock("@/components/library/UploadDialog", { __esModule: true, default: (props: any) => { uploadProps = props; return null; } });
for (const [path, name] of [["DuplicateFileManagerDialog", "default"], ["StorageIntegrityManagerDialog", "StorageIntegrityManagerDialog"]]) {
  mock(`@/components/library/${path}`, { __esModule: true, [name]: () => null });
}
mock("@/components/document-distillation/LibraryDocumentOrganizationDialog", { LibraryDocumentOrganizationDialog: () => null });
mock("@/app/(admin)/library/LibraryManagementMenu", { LibraryManagementMenu: () => null });
mock("@/app/(admin)/library/library.css", {});
const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const Page = require("@/app/(admin)/library/page").default;
const { getFileHref } = require("@/components/search/useUnifiedSearch");
afterEach(() => { cleanup(); query = ""; source = "library_upload"; owner = "owner"; role = "admin"; detailFailure = false; systemEnabled = true; holdDetail = false; releaseDetail = null; detailCalls.length = 0; });
test("B02 category changes reset folder, owner and upload destination in both directions", async () => {
  const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole("tab", { name: "系统知识库" })));
  fireEvent.click(v.getByText("选目录"));
  assert.equal(tableProps.folderId, "old-folder");
  assert.equal(v.queryByRole("button", { name: "上传" }), null);
  assert.ok(v.getByText("这是他人的个人目录，只能浏览，不能上传。"));
  fireEvent.mouseDown(v.getByRole("tab", { name: "系统知识库" }), { button: 0, ctrlKey: false });
  await waitFor(() => assert.equal(tableProps.category, "system_knowledge_base"));
  assert.equal(tableProps.folderId, null); assert.equal(uploadProps.targetFolderId, null);
  fireEvent.click(v.getByText("选目录"));
  fireEvent.mouseDown(v.getByRole("tab", { name: "我的文件" }), { button: 0, ctrlKey: false });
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
  assert.equal(v.getByRole("button", { name: "上传" }), v.getByTestId("library-upload-action"));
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
    await waitFor(() => assert.equal(v.getByTestId("selected-file").textContent, selectedId));
    assert.ok(v.getByRole("dialog", { name: fileName }));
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
  assert.equal(v.queryByTestId("selected-file"), null);
  assert.equal(v.queryByTestId("library-upload-action"), null);
  detailFailure = false; source = "chat_artifact";
  fireEvent.click(v.getByRole("button", { name: "重试打开文件" }));
  await waitFor(() => assert.equal(v.getByTestId("selected-file").textContent, "forbidden"));
  assert.equal(v.queryByText(/打开目标文件失败/), null);
});

test("B04 disabled system knowledge entry explains why the target cannot be opened", async () => {
  systemEnabled = false; source = "system_kb_upload"; query = "category=system_knowledge_base&file_id=file-1";
  const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByText(/系统知识库入口未启用/)));
  assert.equal(v.queryByTestId("selected-file"), null);
  assert.equal(v.queryByRole("tab", { name: "系统知识库" }), null);
});
test("B02 pending search target cannot undo a manual category switch", async () => {
  const { act } = require("@testing-library/react");
  query = "category=my_files&file_id=file-1"; holdDetail = true;
  const v = render(<Page />);
  await waitFor(() => assert.ok(releaseDetail && v.getByRole("tab", { name: "系统知识库" })));
  fireEvent.mouseDown(v.getByRole("tab", { name: "系统知识库" }), { button: 0, ctrlKey: false });
  holdDetail = false;
  await act(async () => { releaseDetail?.(); });
  assert.equal(tableProps.category, "system_knowledge_base");
  assert.equal(v.queryByTestId("selected-file"), null);
});
