/**
 * The external-write loop for a general Skill's saved-version Preview.
 * Run with: npx tsx src/components/skill-editor/external-write-test-state.test.ts
 *
 * A Skill that binds a write operation makes the same promise a Workflow write
 * step does. These are the parts that can be wrong without a browser noticing:
 * which operations count as writes, when the confirmation is required, what the
 * run request carries, and what the publish block is allowed to claim.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { BANNED_USER_COPY_TERMS } from "./workflow-mode/v2/workflow-v2-copy";
import type { ExternalOperationCatalog, SkillExternalWriteReadiness } from "@/lib/api";
import {
  describeExternalWriteMode,
  externalWritePublishView,
  externalWriteReadinessMessage,
  externalWriteRunGate,
  externalWriteTargets,
} from "./external-write-test-state";

const CATALOG = {
  connections: [
    {
      connection_id: "conn_ticket",
      display_name: "院内工单系统",
      operations: [
        {
          operation_id: "create_ticket",
          display_name: "创建工单",
          effect: "write",
          request_fields: [{ display_name: "标题" }, { display_name: "科室" }],
          response_fields: [],
        },
        {
          operation_id: "query_ticket",
          display_name: "查询工单",
          effect: "read",
          request_fields: [{ display_name: "工单号" }],
          response_fields: [],
        },
      ],
    },
  ],
} as unknown as ExternalOperationCatalog;

const WRITE = { connection_id: "conn_ticket", operation_id: "create_ticket" };
const READ = { connection_id: "conn_ticket", operation_id: "query_ticket" };

// --- which bindings are writes ----------------------------------------------
{
  const targets = externalWriteTargets([WRITE, READ], CATALOG);
  assert.equal(targets.length, 1, "a read binding is not a write target");
  assert.deepEqual(targets[0], {
    systemName: "院内工单系统",
    operationName: "创建工单",
    fieldNames: ["标题", "科室"],
  });
  // Without the catalog nothing is claimed: effect is the host's fact.
  assert.deepEqual(externalWriteTargets([WRITE], null), []);
  assert.deepEqual(externalWriteTargets([], CATALOG), []);
}

// --- the run gate -----------------------------------------------------------
// Loading and "no writes" both produce zero targets, so the gate is driven by
// the catalog's *state*. Every case below is one way a run could otherwise
// reach a live system with nobody having chosen anything.
function gate(overrides: Partial<Parameters<typeof externalWriteRunGate>[0]> = {}) {
  return externalWriteRunGate({
    savedVersionRun: true,
    bindings: [WRITE],
    catalogStatus: "ready",
    catalog: CATALOG,
    chosenMode: null,
    ...overrides,
  });
}

// 1. First render, catalog still in flight: no run, and a recoverable message.
{
  const blocked = gate({ catalogStatus: "loading", catalog: null });
  assert.equal(blocked.kind, "blocked");
  assert.match((blocked as { reason: string }).reason, /稍等一下再开始测试/);
}

// 2. Catalog failed: never mistaken for "this version has no writes".
{
  const blocked = gate({ catalogStatus: "failed", catalog: null });
  assert.equal(blocked.kind, "blocked");
  assert.match((blocked as { reason: string }).reason, /读不到可用操作清单/);
  assert.match((blocked as { reason: string }).reason, /信息中心/);
}

// 3. Catalog ready but the binding no longer resolves: still not runnable.
{
  const blocked = gate({ bindings: [{ connection_id: "conn_gone", operation_id: "op_gone" }] });
  assert.equal(blocked.kind, "blocked");
  assert.match((blocked as { reason: string }).reason, /当前不可用/);
}

// 4. Read-only binding: runs straight away, and still states the mode.
{
  const allowed = gate({ bindings: [READ] });
  assert.equal(allowed.kind, "allowed");
  assert.deepEqual(
    (allowed as { runtimeOptions: Record<string, unknown> }).runtimeOptions,
    { external_write_test_mode: "sample" },
  );
}

// 5. Write binding, nothing chosen: the confirmation, with the real targets.
{
  const confirm = gate();
  assert.equal(confirm.kind, "confirm");
  assert.deepEqual((confirm as { targets: unknown[] }).targets, [{
    systemName: "院内工单系统",
    operationName: "创建工单",
    fieldNames: ["标题", "科室"],
  }]);
}

// 6. Write binding, choice made: exactly that choice travels.
for (const mode of ["sample", "real"] as const) {
  const allowed = gate({ chosenMode: mode });
  assert.equal(allowed.kind, "allowed");
  assert.deepEqual(
    (allowed as { runtimeOptions: Record<string, unknown> }).runtimeOptions,
    { external_write_test_mode: mode },
  );
}

// A version with no binding at all is not gated and carries no mode.
{
  const allowed = gate({ bindings: [], catalogStatus: "loading", catalog: null });
  assert.equal(allowed.kind, "allowed");
  assert.deepEqual((allowed as { runtimeOptions: Record<string, unknown> }).runtimeOptions, {});
}

// The draft 试跑 runs the edit box's prompt with no runtime tools, so it can
// neither reach an operation nor be gated on one.
{
  const allowed = gate({ savedVersionRun: false, chosenMode: "real" });
  assert.equal(allowed.kind, "allowed");
  assert.deepEqual((allowed as { runtimeOptions: Record<string, unknown> }).runtimeOptions, {});
}

// --- what the last run is said to have done ---------------------------------
assert.match(describeExternalWriteMode("real"), /真的改动/);
assert.match(describeExternalWriteMode("sample"), /没有向外部系统真实写入/);
assert.match(describeExternalWriteMode(null), /先选择写入方式/);

// --- the publish block ------------------------------------------------------
function readiness(overrides: Partial<SkillExternalWriteReadiness> = {}): SkillExternalWriteReadiness {
  return {
    applicable: true,
    ready: true,
    reason_code: null,
    write_operations: [{
      connection_id: "conn_ticket",
      operation_id: "create_ticket",
      system_name: "院内工单系统",
      operation_name: "创建工单",
    }],
    tested_write_modes: { "conn_ticket:create_ticket": "sample" },
    test_mode: "sample",
    ...overrides,
  };
}

// Nothing bound → the block does not exist, and publishing is not commented on.
assert.deepEqual(externalWritePublishView(null), {
  visible: false, ready: true, message: "", operationLines: [],
});
assert.equal(externalWritePublishView(readiness({ applicable: false })).visible, false);

{
  const view = externalWritePublishView(readiness());
  assert.equal(view.visible, true);
  assert.equal(view.ready, true);
  assert.match(view.message, /样例/, "a sample proof says so instead of implying a real write");
  assert.match(view.message, /未真实发送/);
  assert.deepEqual(view.operationLines, ["院内工单系统 > 创建工单"]);
}
{
  const view = externalWritePublishView(readiness({ test_mode: "real" }));
  assert.match(view.message, /真实写入/);
}
{
  // Not tested yet: the block names the recovery, not the internal code.
  const view = externalWritePublishView(
    readiness({ ready: false, reason_code: "external_operation_proof_required", test_mode: null }),
  );
  assert.equal(view.ready, false);
  assert.match(view.message, /已保存版本测试/);
  assert.ok(!view.message.includes("external_operation_proof_required"));
  // The operations are still named, so the user knows what has to be tested.
  assert.deepEqual(view.operationLines, ["院内工单系统 > 创建工单"]);
}
{
  // A connection edit invalidates an older proof; the reason must survive to
  // the user as something the information centre can act on.
  const view = externalWritePublishView(
    readiness({ ready: false, reason_code: "operation_contract_mismatch", test_mode: null }),
  );
  assert.match(view.message, /字段已经被改动/);
  const inactive = externalWritePublishView(
    readiness({ ready: false, reason_code: "connection_inactive", test_mode: null }),
  );
  assert.match(inactive.message, /信息中心/);
}
// --- the host's own stable codes, read from the host ------------------------
// Keyed on the backend constant rather than a literal: a paraphrased alias is
// exactly how this refusal used to fall through to "just test again", which
// cannot fix two systems sharing one operation name.
{
  const backendSource = readFileSync(
    new URL("../../../../backend/app/services/external_operation_skill_tools.py", import.meta.url),
    "utf8",
  );
  const declared = /AMBIGUOUS_OPERATION_ID_CODE\s*=\s*"([^"]+)"/.exec(backendSource);
  assert.ok(declared, "the host still declares one stable ambiguity code");
  const code = declared![1];
  assert.equal(code, "external_operation_id_ambiguous", "and it is the value the UI keys on");

  const message = externalWriteReadinessMessage(code);
  assert.match(message, /同一个操作名称/);
  assert.match(message, /信息中心/, "the fix is a rename by the information centre");
  assert.ok(
    !/重新测试/.test(message),
    "re-testing cannot resolve an ambiguous operation id, so it must not be suggested",
  );
  assert.ok(!message.includes(code), "the code itself is never shown");

  // The publish block carries the same sentence, not the generic fallback.
  const view = externalWritePublishView(
    readiness({ ready: false, reason_code: code, test_mode: null }),
  );
  assert.equal(view.ready, false);
  assert.equal(view.message, message);
}

// An unknown code still reads as a business sentence.
assert.match(externalWriteReadinessMessage("brand_new_code"), /重新测试/);
assert.ok(!externalWriteReadinessMessage("brand_new_code").includes("brand_new_code"));
assert.equal(externalWriteReadinessMessage(null), "");

// A version with no readable operation name is not rendered as an id.
{
  const view = externalWritePublishView(readiness({
    write_operations: [{
      connection_id: "conn_x", operation_id: "op_x", system_name: "", operation_name: "",
    }],
  }));
  assert.deepEqual(view.operationLines, ["未命名系统 > 未命名操作"]);
}

// --- no technical vocabulary ------------------------------------------------
const messages = [
  describeExternalWriteMode("real"),
  describeExternalWriteMode("sample"),
  describeExternalWriteMode(null),
  externalWritePublishView(readiness()).message,
  externalWritePublishView(readiness({ test_mode: "real" })).message,
  ...["external_operation_proof_required", "external_operation_proof_owner_unknown",
      "external_operations_runtime_not_supported", "connection_not_found", "connection_inactive",
      "connection_not_ready", "operation_not_found", "operation_contract_mismatch",
      "external_operation_unavailable", "external_operation_id_ambiguous", "unknown_code",
     ].map((code) => externalWriteReadinessMessage(code)),
];
for (const message of messages) {
  for (const term of BANNED_USER_COPY_TERMS) {
    assert.ok(
      !message.toLowerCase().includes(term.toLowerCase()),
      `external write copy must not contain "${term}": ${message}`,
    );
  }
}

console.log("skill external write test-state tests passed");
