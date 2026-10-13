import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
let loadFailure = false;
let operationFailure = false;
let refreshAfterOperationFailure = false;
let chatFailure = false;
const transitions: string[] = [];
const pushes: string[] = [];
const versions = [{ version_id: "current", version_number: 2, lifecycle_status: "current", created_at: "2026-01-01" }, { version_id: "old", version_number: 1, lifecycle_status: "superseded", created_at: "2026-01-01" }];
mock("next/navigation", { useRouter: () => ({ push: (href: string) => pushes.push(href) }) });
mock("@/components/document-distillation/DocumentRepairWorkspace", { DocumentRepairWorkspace: () => null, caseStatusLabel: () => "" });
mock("@/lib/api", {
  listDistilledDocuments: async () => { if (loadFailure) throw new Error("403"); return { documents: [{ document_id: "doc", current_version_id: "current", title: "测试文档" }] }; },
  listDistilledDocumentVersions: async () => ({ versions }),
  transitionDistilledDocumentVersion: async (_d: string, _v: string, action: string) => { transitions.push(action); if (operationFailure) throw new Error("403"); if (refreshAfterOperationFailure) loadFailure = true; },
  createCurrentDocumentChatSession: async () => { if (chatFailure) throw new Error("403"); return { session_id: "exact-chat" }; },
});
window.confirm = () => true;
const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const { DocumentVersionPanel } = require("@/components/document-distillation/DocumentVersionPanel");
const { DocumentFeedbackWorkspace } = require("@/components/document-distillation/DocumentFeedbackWorkspace");
afterEach(() => { cleanup(); loadFailure = operationFailure = refreshAfterOperationFailure = chatFailure = false; transitions.length = pushes.length = 0; });
test("B07 initial load denied shows failure and refresh recovers", async () => {
  loadFailure = true;
  const v = render(<DocumentVersionPanel documentId="doc" />);
  await waitFor(() => assert.match(v.container.textContent, /加载发布版本记录失败/));
  loadFailure = false;
  fireEvent.click(v.getByRole("button", { name: "刷新版本记录" }));
  await waitFor(() => assert.ok(v.getByTitle("恢复该版本")));
  assert.equal(v.queryByText(/加载发布版本记录失败/), null);
});
for (const [title, action, label] of [["恢复该版本", "rollback", "恢复版本"], ["归档", "archive", "归档版本"]]) {
  test(`B07 ${action} denial is not reported as success`, async () => {
    const v = render(<DocumentVersionPanel documentId="doc" />);
    await waitFor(() => assert.ok(v.getByTitle(title)));
    operationFailure = true; fireEvent.click(v.getByTitle(title));
    await waitFor(() => assert.match(v.container.textContent, new RegExp(`${label}失败`)));
    assert.deepEqual(transitions, [action]);
    assert.doesNotMatch(v.container.textContent, /已完成/);
    operationFailure = false; fireEvent.click(v.getByTitle(title));
    await waitFor(() => assert.match(v.container.textContent, new RegExp(`${label}已完成`)));
  });
  test(`B07 ${action} succeeds but refresh fails: retry only reads`, async () => {
    const v = render(<DocumentVersionPanel documentId="doc" />);
    await waitFor(() => assert.ok(v.getByTitle(title)));
    refreshAfterOperationFailure = true; fireEvent.click(v.getByTitle(title));
    await waitFor(() => assert.match(v.container.textContent, /已完成。但刷新版本记录失败/));
    assert.equal(v.getByTitle(title).disabled, true);
    loadFailure = false; fireEvent.click(v.getByRole("button", { name: "刷新版本记录" }));
    await waitFor(() => assert.equal(v.getByTitle(title).disabled, false));
    assert.deepEqual(transitions, [action]);
  });
}
for (const surface of ["version", "feedback"]) {
  test(`B06 ${surface} chat denial is visible and the original button retries`, async () => {
    const v = surface === "version" ? render(<DocumentVersionPanel documentId="doc" />) : render(<DocumentFeedbackWorkspace documentId="doc" currentUserId="owner" hasCurrentVersion cases={[]} onChanged={async () => {}} />);
    await waitFor(() => assert.ok(v.getByRole("button", { name: "测试问答" })));
    chatFailure = true; fireEvent.click(v.getByRole("button", { name: "测试问答" }));
    await waitFor(() => assert.match(v.container.textContent, /创建文档问答失败/));
    assert.deepEqual(pushes, []);
    chatFailure = false; fireEvent.click(v.getByRole("button", { name: "测试问答" }));
    await waitFor(() => assert.deepEqual(pushes, ["/chat/exact-chat"]));
  });
}
test("B06 no current version has no test chat action", () => {
  const v = render(<DocumentFeedbackWorkspace documentId="doc" currentUserId="owner" hasCurrentVersion={false} cases={[]} onChanged={async () => {}} />);
  assert.equal(v.queryByRole("button", { name: "测试问答" }), null);
});
