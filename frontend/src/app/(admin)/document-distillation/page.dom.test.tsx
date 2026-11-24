import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock } from "@/components/chat/entry-audit-test-support";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });
const visited: string[] = [];
require.extensions[".css"] = () => undefined;
mock("next/navigation", {
  useRouter: () => ({ push: (href: string) => visited.push(href), replace: () => undefined }),
  useSearchParams: () => new URLSearchParams("tab=review"),
});
mock("@/lib/api", {
  ...require("@/lib/api"),
  getDocumentDistillationWorkspace: async () => ({ tasks: [], total: 0, counts: { running: 0, review: 0, attention: 0 } }),
});
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const Page = require("./page").default;
const { render, cleanup, fireEvent } = require("@testing-library/react") as typeof import("@testing-library/react");
afterEach(() => { cleanup(); visited.length = 0; });

test("an empty tab uses a single panel and keeps the available document entry", async () => {
  const view = render(<Page />);
  await view.findByText("暂无等待审核的任务。");
  assert.ok(view.container.querySelector(".task-workspace--single"));
  assert.equal(view.queryByTestId("document-task-overview"), null);
  assert.equal(view.queryByTestId("document-task-detail-empty"), null);
  assert.equal(view.queryByText("下一页"), null);
  assert.equal(view.getAllByRole("tab").length, 3);
  fireEvent.click(view.getByRole("button", { name: "查看可用资料" }));
  assert.deepEqual(visited, ["/library?document_knowledge=available"]);
});
