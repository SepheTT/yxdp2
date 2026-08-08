import assert from "node:assert/strict";

import type { ExternalConnection } from "@/lib/api";
import {
  connectionErrorMessage,
  connectionReadiness,
  connectionReadinessLabel,
  connectionUsageLabel,
  lastCheckedLabel,
  operationContractLocked,
  operationDeletable,
  operationEffectLabel,
  operationStatusLabel,
  searchConnections,
  validateOperationDraft,
  type OperationDraft,
} from "./external-connections-view";

function connection(overrides: Partial<ExternalConnection> = {}): ExternalConnection {
  return {
    connection_id: "ticket_system",
    display_name: "院内工单系统",
    status: "active",
    base_url: "https://workorder.hospital.local",
    auth_type: "bearer_token",
    auth_config: {},
    secret_configured: true,
    operations: [],
    config_revision: 3,
    last_checked_revision: 3,
    last_check_status: "success",
    last_checked_at: null,
    ready: true,
    in_use_count: 2,
    ...overrides,
  };
}

// --- frozen state table (connection UI freeze §7) ---------------------------
assert.equal(connectionReadiness(connection()), "connected");
assert.equal(connectionReadinessLabel(connection()), "已连接");
assert.equal(
  connectionReadinessLabel(connection({ last_check_status: "failed" })),
  "需要处理",
);
assert.equal(
  connectionReadinessLabel(connection({ last_check_status: "needs_recheck", last_checked_revision: 3 })),
  "需要处理",
);
// A changed address / auth / secret bumps config_revision: it must read as
// 需要重新检查 even though the previous check succeeded.
assert.equal(
  connectionReadinessLabel(connection({ config_revision: 4, last_checked_revision: 3 })),
  "需要重新检查",
);
// A disabled connection is 已停用 regardless of its last check.
assert.equal(connectionReadinessLabel(connection({ status: "inactive" })), "已停用");
assert.equal(
  connectionReadinessLabel(connection({ status: "inactive", config_revision: 9, last_checked_revision: 1 })),
  "已停用",
);

// --- neutral usage copy -----------------------------------------------------
assert.equal(connectionUsageLabel(2), "2 项在用");
assert.equal(connectionUsageLabel(0), "0 项在用");
assert.equal(connectionUsageLabel(undefined), "0 项在用");
assert.ok(!connectionUsageLabel(2).includes("流程"));

// --- operation status / effect ---------------------------------------------
assert.equal(operationStatusLabel("active"), "已启用");
assert.equal(operationStatusLabel("inactive"), "已停用");
assert.equal(operationEffectLabel("write"), "写入数据");
assert.equal(operationEffectLabel("read"), "读取数据");

// --- published-use conflict is clear and non-destructive --------------------
assert.equal(operationContractLocked({ in_use_count: 1 }), true);
assert.equal(operationDeletable({ in_use_count: 1 }), false);
assert.equal(operationDeletable({ in_use_count: 0 }), true);
const immutableCopy = connectionErrorMessage("operation_contract_immutable");
assert.ok(immutableCopy.includes("新建一个操作"));
assert.ok(!immutableCopy.includes("operation_contract_immutable"));
const referencedCopy = connectionErrorMessage("operation_referenced_by_published");
assert.ok(referencedCopy.includes("停用"));
// An unmapped code must never be printed raw.
assert.ok(!connectionErrorMessage("some_new_backend_code").includes("some_new_backend_code"));

// --- last check ------------------------------------------------------------
const now = new Date("2026-08-08T14:32:00");
assert.equal(lastCheckedLabel(null, now), "尚未检查");
assert.equal(lastCheckedLabel("2026-08-08T14:30:00", now), "刚刚检查");
assert.equal(lastCheckedLabel("2026-08-08T09:30:00", now), "今天 09:30 检查");
assert.equal(lastCheckedLabel("2026-08-07T09:30:00", now), "昨天检查");
assert.equal(lastCheckedLabel("2026-08-01T09:30:00", now), "2026-08-01 检查");

// --- operation draft validation --------------------------------------------
function draft(overrides: Partial<OperationDraft> = {}): OperationDraft {
  return {
    operation_id: "create_ticket",
    display_name: "创建工单",
    status: "active",
    effect: "write",
    method: "POST",
    path: "/api/v1/tickets",
    request_fields: [
      { field_key: "summary", display_name: "问题摘要", type: "text", required: true, location: "body" },
    ],
    response_fields: [
      { field_key: "ticket_no", display_name: "工单编号", type: "text", required: true, source_path: ["data", "no"] },
    ],
    ...overrides,
  };
}
assert.deepEqual(validateOperationDraft(draft()), []);
assert.ok(validateOperationDraft(draft({ effect: "write", method: "GET" })).some((m) => m.includes("POST")));
assert.ok(validateOperationDraft(draft({ effect: "read", method: "PUT" })).some((m) => m.includes("GET")));
assert.ok(validateOperationDraft(draft({ path: "api/v1/tickets" })).some((m) => m.includes("/ 开头")));
// A path placeholder without a matching 接口路径 field, and vice versa.
assert.ok(
  validateOperationDraft(draft({ path: "/api/v1/patients/{patient_id}" }))
    .some((m) => m.includes("{patient_id}")),
);
assert.ok(
  validateOperationDraft(draft({
    request_fields: [
      { field_key: "patient_id", display_name: "患者编号", type: "text", required: true, location: "path" },
    ],
  })).some((m) => m.includes("patient_id")),
);
assert.ok(validateOperationDraft(draft({ operation_id: "Create Ticket" })).some((m) => m.includes("操作编号")));
assert.ok(
  validateOperationDraft(draft({
    response_fields: [
      { field_key: "ticket_no", display_name: "工单编号", type: "text", required: true, source_path: [] },
    ],
  })).some((m) => m.includes("取值位置")),
);

// --- search ----------------------------------------------------------------
const list = [
  connection(),
  connection({ connection_id: "wecom", display_name: "企业微信" }),
];
assert.equal(searchConnections(list, "").length, 2);
assert.equal(searchConnections(list, "工单")[0]?.connection_id, "ticket_system");
assert.equal(searchConnections(list, "wecom")[0]?.connection_id, "wecom");
assert.equal(searchConnections(list, "不存在").length, 0);

console.log("external connections view tests passed");
