/**
 * The one rule both candidate types use to decide whether Apply may run.
 * Run with: npx tsx src/components/skill-studio/authoring/authoring-operation-catalog.test.ts
 *
 * "Still loading", "could not load" and "this operation really is gone" all
 * produce zero resolvable names, so the decision has to be driven by the
 * catalog's *state*. Collapsing them is exactly what let Apply run before the
 * user had seen 「将使用：系统 > 业务操作」.
 */
import assert from "node:assert/strict";

import { BANNED_USER_COPY_TERMS } from "@/components/skill-editor/workflow-mode/v2/workflow-v2-copy";
import type { ExternalOperationCatalog } from "@/lib/api";
import {
  OPERATION_CATALOG_COPY,
  operationCatalogApplyBlocker,
  operationCatalogNames,
} from "./authoring-operation-catalog";

// --- names come from the host, in one shape ---------------------------------
{
  const names = operationCatalogNames({
    connections: [{
      connection_id: "conn_ticket",
      display_name: "院内工单系统",
      operations: [
        { operation_id: "create_ticket", display_name: "创建工单" },
        { operation_id: "close_ticket", display_name: "关闭工单" },
      ],
    }],
  } as unknown as ExternalOperationCatalog);
  assert.equal(names.get("conn_ticket:create_ticket"), "院内工单系统 > 创建工单");
  assert.equal(names.get("conn_ticket:close_ticket"), "院内工单系统 > 关闭工单");
  assert.equal(names.get("conn_ticket:missing"), undefined, "an unknown pair names nothing");
  assert.equal(
    operationCatalogNames({ connections: [] } as unknown as ExternalOperationCatalog).size,
    0,
  );
}

// --- the blocker ------------------------------------------------------------
const blocker = (
  bindingCount: number,
  unresolvedCount: number,
  status: "loading" | "ready" | "failed",
) => operationCatalogApplyBlocker({ bindingCount, unresolvedCount, status });

// A draft that binds nothing never waits on a catalog it does not use.
for (const status of ["loading", "ready", "failed"] as const) {
  assert.equal(blocker(0, 0, status), null, status);
}

// Loading is its own answer: not "gone", not "fine".
assert.equal(blocker(1, 1, "loading"), OPERATION_CATALOG_COPY.loading);
assert.equal(blocker(2, 0, "loading"), OPERATION_CATALOG_COPY.loading);
assert.match(OPERATION_CATALOG_COPY.loading, /正在确认/);

// A failed read is reported as a failed read, with a recovery.
assert.equal(blocker(1, 1, "failed"), OPERATION_CATALOG_COPY.failed);
assert.match(OPERATION_CATALOG_COPY.failed, /稍后重试|信息中心/);

// Ready is the only state where "unresolved" means what it says.
assert.equal(blocker(2, 1, "ready"), OPERATION_CATALOG_COPY.unresolved);
assert.match(OPERATION_CATALOG_COPY.unresolved, /当前不可用/);
assert.equal(blocker(2, 0, "ready"), null, "everything named: the other gates decide");

// The three reasons are distinct sentences — a user must be able to tell which
// one they are looking at, and none of them may read as "you have unsaved work".
{
  const messages = Object.values(OPERATION_CATALOG_COPY);
  assert.equal(new Set(messages).size, messages.length);
  for (const message of messages) {
    assert.ok(!/未保存|保存到草稿/.test(message), `must not read as an unsaved edit: ${message}`);
    for (const term of BANNED_USER_COPY_TERMS) {
      assert.ok(
        !message.toLowerCase().includes(term.toLowerCase()),
        `catalog copy must not contain "${term}": ${message}`,
      );
    }
  }
}

console.log("authoring operation catalog tests passed");
