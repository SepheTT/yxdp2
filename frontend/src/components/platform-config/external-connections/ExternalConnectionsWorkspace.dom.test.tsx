import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock, setRole } from "@/components/chat/entry-audit-test-support";
import type { ExternalConnection } from "@/lib/api";

const connection: ExternalConnection = {
  connection_id: "synthetic_connection",
  display_name: "合成连接",
  status: "active",
  base_url: "https://synthetic.invalid",
  auth_type: "none",
  auth_config: {},
  secret_configured: false,
  operations: [],
  config_revision: 1,
  last_checked_revision: 1,
  last_check_status: "success",
  ready: true,
  in_use_count: 0,
};
let operations: ExternalConnection["operations"] = [];
let listRequests = 0;
const redirects: string[] = [];
mock("next/link", { __esModule: true, default: ({ children, href }: React.PropsWithChildren<{ href: string }>) => <a href={href}>{children}</a> });
mock("next/navigation", { useRouter: () => ({ replace: (href: string) => redirects.push(href) }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
mock("@/lib/api", {
  ...require("@/lib/api"),
  listManagedExternalConnections: async () => {
    listRequests += 1;
    return [connection];
  },
  getManagedExternalConnection: async () => ({ ...connection, operations }),
});

const Page = require("../../../app/(admin)/platform-config/external-connections/page").default;
const { cleanup, render, fireEvent, within } = require("@testing-library/react") as typeof import("@testing-library/react");

afterEach(() => {
  cleanup();
  setRole("admin");
  operations = [];
  listRequests = 0;
  redirects.length = 0;
});

test("empty operations give one message and keep the create entry", async () => {
  const view = render(<Page />);
  const section = within(await view.findByRole("region", { name: "B. 可用操作" }));
  assert.ok(view.getByRole("heading", { name: "外部系统连接", level: 1 }));
  assert.equal(view.getByRole("link", { name: "管理中心" }).getAttribute("href"), "/platform-config");
  assert.equal(section.getByText("还没有配置可用操作。").textContent, "还没有配置可用操作。");
  assert.equal(section.queryByText("能力和流程只能使用这里配置的操作。"), null);
  fireEvent.click(section.getByRole("button", { name: "新建操作" }));
  assert.equal((section.getByLabelText("操作名称") as HTMLInputElement).value, "");
});

test("configured operations give one explanation and keep editing and usage protection", async () => {
  operations = [{
    operation_id: "synthetic_read",
    display_name: "查询合成数据",
    status: "active",
    effect: "read",
    method: "GET",
    path: "/sample",
    request_fields: [],
    response_format: "json",
    response_fields: [],
    in_use_count: 1,
  }];
  const view = render(<Page />);
  const section = within(await view.findByRole("region", { name: "B. 可用操作" }));
  assert.equal(section.getAllByText("能力和流程只能使用这里配置的操作。").length, 1);
  assert.equal(section.queryByText("还没有配置可用操作。"), null);
  assert.equal((section.getByRole("button", { name: "删除" }) as HTMLButtonElement).disabled, true);
  fireEvent.click(section.getByRole("button", { name: "编辑" }));
  assert.equal((section.getByLabelText("操作名称") as HTMLInputElement).value, "查询合成数据");
  assert.ok(view.getByRole("button", { name: "检查连接" }));
});

test("members are redirected before requesting connection data", () => {
  setRole("member");
  const view = render(<Page />);
  assert.equal(view.container.textContent, "");
  assert.deepEqual(redirects, ["/"]);
  assert.equal(listRequests, 0);
});
