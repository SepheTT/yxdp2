import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import "@/components/chat/entry-audit-test-support";

const { cleanup, render, screen } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { KnowledgeSourcePreviewDialog } = require("./KnowledgeSourcePreviewDialog") as typeof import("./KnowledgeSourcePreviewDialog");
const { setAuthToken } = require("@/lib/api") as typeof import("@/lib/api");

const owner = { runtime: "chat", sessionId: "session", messageId: "message" } as const;
const base = "/api/v1/chat/sessions/session/messages/message/knowledge-sources/ref";
afterEach(() => {
  cleanup();
  setAuthToken("");
});

function mount() {
  return render(<KnowledgeSourcePreviewDialog open onOpenChange={() => {}} owner={owner} sourceRef="ref" initialPage={3} />);
}

test("chat opens the authorized PDF at the cited page with one reader", async () => {
  const requests: string[] = [];
  setAuthToken("synthetic-token");
  globalThis.fetch = async (input, init) => {
    const path = new URL(String(input)).pathname;
    requests.push(path);
    assert.equal(new Headers(init?.headers).get("Authorization"), "Bearer synthetic-token");
    if (path === base + "/meta") {
      return Response.json({ original_name: "示例资料.pdf", preview_supported: "pdf",
        content_type: "application/pdf", content_length: 778854 });
    }
    assert.equal(path, base + "/download");
    return new Response(new Blob(["%PDF sample"], { type: "application/pdf" }));
  };
  mount();
  const frame = await screen.findByTitle<HTMLIFrameElement>("示例资料.pdf");
  assert.match(frame.src, /#page=3&view=FitH$/);
  assert.equal(screen.getByRole("dialog").querySelectorAll("iframe").length, 1);
  assert.ok(screen.getByRole("button", { name: "下载原文件" }));
  assert.equal(screen.queryByRole("button", { name: "下一页" }), null);
  assert.equal(screen.queryByRole("button", { name: "上一页" }), null);
  assert.equal(screen.queryByLabelText("跳转页码"), null);
  assert.doesNotMatch(screen.getByRole("dialog").textContent ?? "", /application\/pdf|760\.6 KB|PDF 在线预览/);
  assert.deepEqual(requests, [base + "/meta", base + "/download"]);
});

test("a download-only source keeps the authorized download entry without launching the reader", async () => {
  globalThis.fetch = async input => {
    assert.equal(new URL(String(input)).pathname, base + "/meta");
    return Response.json({ original_name: "示例原文", preview_supported: "download",
      content_type: "application/octet-stream" });
  };
  mount();
  assert.ok(await screen.findByText("此文件请下载后查看"));
  assert.ok(screen.getByRole("button", { name: "下载原文件" }));
  assert.equal(screen.getByRole("dialog").querySelector("iframe"), null);
  assert.equal(screen.queryByText("application/octet-stream"), null);
});
