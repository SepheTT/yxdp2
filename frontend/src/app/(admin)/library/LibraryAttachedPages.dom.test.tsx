import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/library" });
for (const key of ["document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "CustomEvent", "FocusEvent", "KeyboardEvent"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
Object.defineProperty(dom.window.HTMLElement.prototype, "scrollIntoView", { value() {}, configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

function stub(path: string, exports: Record<string, unknown>) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

stub("../../../components/layout/header", { Header: () => null });
let role = "admin";
const auth = () => ({ user: { role, user_id: "reviewer" }, loading: false });
stub("../../../lib/auth-context", { useAuth: auth, useOptionalAuth: auth });

const requests: string[] = [];
Object.defineProperty(globalThis, "fetch", {
  configurable: true,
  value: async (input: RequestInfo | URL) => {
    const url = String(input);
    requests.push(url);
    let data: unknown = null;
    if (url.includes("/kb/submissions")) data = {
      items: [{
        request_id: "synthetic-request", doc_title: "示例上传申请", approval_status: "pending",
        requested_kb_tier: "department", requested_department_id: "internal-department-id",
        submitter_user_id: "internal-submitter-id", created_at: "2026-11-20",
      }],
      total: 1,
    };
    else if (url.includes("/kb/documents")) data = [{
      doc_id: "internal-document-id", doc_title: "示例知识文档", doc_type: "guideline",
      parse_strategy: "fast", upload_status: "uploaded", parse_status: "success", index_status: "failed",
      last_index_error_text: "INTERNAL_INDEX_ERROR", availability_state: "failed",
      bound_skills: [{ skill_id: "internal-skill-id", skill_name: "交接核对" }],
    }, {
      doc_id: "ready-document-id", doc_title: "可用示例文档", doc_type: "paper",
      upload_status: "uploaded", parse_status: "success", index_status: "success", availability_state: "ready",
    }, {
      doc_id: "processing-document-id", doc_title: "处理中示例文档", doc_type: "paper",
      upload_status: "uploaded", parse_status: "running", index_status: "pending", availability_state: "processing",
      latest_ingest_request_status: "running", latest_ingest_stage: "request_created",
    }];
    else if (url.endsWith("/settings/pdf-parse-engine")) data = {
      default_engine: "fast", available_engines: ["fast"], vlm_ocr_enabled: false, ocr_provider_label: "测试识别服务",
    };
    else if (url.includes("/departments")) data = [];
    return new Response(JSON.stringify({ success: true, data }), { headers: { "Content-Type": "application/json" } });
  },
});

async function run() {
  const { cleanup, fireEvent, render, within } = await import("@testing-library/react");
  const { default: KbSubmissionsPage } = await import("../kb-submissions/page");
  const { default: KbPage } = await import("../kb/page");

  const approvals = render(<KbSubmissionsPage />);
  await approvals.findByText("示例上传申请");
  assert.ok(approvals.getByRole("heading", { name: "资料上传审批" }));
  assert.equal(approvals.getByRole("link", { name: "资料库" }).getAttribute("href"), "/library");
  assert.ok(approvals.getByText("科室"));
  assert.ok(approvals.getByRole("button", { name: "通过" }));
  assert.ok(approvals.getByRole("button", { name: "拒绝" }));
  assert.doesNotMatch(approvals.container.textContent || "", /internal-department-id|internal-submitter-id/);
  cleanup();

  const kb = render(<KbPage />);
  await kb.findByText("示例知识文档");
  assert.ok(kb.getByRole("heading", { name: "知识库文档中心" }));
  assert.equal(kb.getAllByText("知识库文档中心").length, 1);
  assert.equal(kb.getByRole("link", { name: "返回资料库" }).getAttribute("href"), "/library");
  assert.ok(kb.getByText(/知识文档统计，资料库按文件统计/));
  assert.ok(kb.getByText("可上传 PDF、Word（DOC、DOCX）、TXT、Markdown 和 RTF 文件。"));
  assert.ok(kb.getByText("1 份处理中 · 1 份需要修复"));
  assert.equal(kb.getAllByText("被能力引用").length, 1);
  assert.equal(kb.queryByText(/原有的入库流程/), null);
  const documentType = kb.getByLabelText("文档类型");
  assert.equal(documentType.textContent, "指南");
  fireEvent.keyDown(documentType, { key: "ArrowDown" });
  const typeOptions = await kb.findByRole("listbox");
  assert.deepEqual(within(typeOptions).getAllByRole("option").map(option => option.textContent?.trim()),
    ["指南", "文献", "共识", "医保政策"]);
  fireEvent.keyDown(typeOptions, { key: "Escape" });
  const scope = kb.getByLabelText("可见范围");
  assert.equal(scope.textContent, "系统（所有用户可读）");
  fireEvent.keyDown(scope, { key: "ArrowDown" });
  const scopeOptions = await kb.findByRole("listbox");
  assert.deepEqual(within(scopeOptions).getAllByRole("option").map(option => option.textContent?.trim()),
    ["系统（所有用户可读）", "科室（仅同科室可读）", "个人（仅上传者可读）"]);
  fireEvent.keyDown(scopeOptions, { key: "Escape" });
  assert.ok(kb.getByText("交接核对"));
  const failedRow = within(kb.getByRole("row", { name: /示例知识文档/ }));
  assert.ok(failedRow.getByRole("button", { name: "重新处理" }));
  assert.ok(failedRow.getByRole("button", { name: "重新准备检索" }));
  assert.equal(kb.queryByRole("button", { name: "重解析" }), null);
  const processingRow = within(kb.getByRole("row", { name: /处理中示例文档/ }));
  assert.equal(processingRow.getByTestId("kb-availability-processing").textContent, "处理中");
  assert.doesNotMatch(kb.container.textContent || "", /internal-document-id|internal-skill-id|INTERNAL_INDEX_ERROR|绑定 Skill/);
  await kb.findByRole("link", { name: "打开系统设置" });
  assert.ok(kb.getByText("扫描件文字识别暂未启用"));
  const settingsDisclosure = kb.getAllByText("技术详情").find(summary => !summary.closest("tr"))?.closest("details");
  assert.ok(settingsDisclosure);
  assert.equal(settingsDisclosure.open, false);
  assert.equal(kb.queryByText(/测试识别服务/), null);
  settingsDisclosure.open = true;
  fireEvent(settingsDisclosure, new Event("toggle"));
  await kb.findByText(/测试识别服务/);
  assert.equal(within(kb.getByRole("row", { name: /可用示例文档/ })).queryByText("技术详情"), null);
  cleanup();

  role = "member";
  const memberKb = render(<KbPage />);
  await memberKb.findByRole("link", { name: "打开系统设置" });
  await memberKb.findByText("示例知识文档");
  assert.ok(memberKb.getByText("扫描件文字识别暂未启用"));
  assert.equal(memberKb.queryByText("技术详情"), null);
  assert.equal(memberKb.queryByText(/测试识别服务/), null);
  assert.ok(requests.some(url => url.endsWith("/kb/documents")));
  assert.ok(requests.some(url => url.includes("/kb/submissions")));
  cleanup();
  console.log("Library companion pages DOM: approval actions and KB scope displayed");
}

void run().catch(error => { console.error(error); process.exitCode = 1; });
