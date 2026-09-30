import assert from "node:assert/strict";
import {
  canApplyGeneralAuthoringDraft,
  generalAuthoringReasonMessage,
  generalAuthoringSessionReasonMessage,
  generalAuthoringRecoveryAction,
  parseGeneralAuthoringSession,
} from "./general-authoring-ui-state";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

test("session recovery accepts only request or draft identifiers", () => {
  assert.deepEqual(parseGeneralAuthoringSession('{"requestId":"r1"}'), { requestId: "r1", draftId: undefined });
  assert.deepEqual(parseGeneralAuthoringSession('{"requestId":"r1","draftId":"d1"}'), { requestId: "r1", draftId: "d1" });
  assert.equal(parseGeneralAuthoringSession("{}"), null);
  assert.equal(parseGeneralAuthoringSession("not-json"), null);
});

test("recovery state distinguishes polling, adoption, cancellation, failure, and expiry", () => {
  assert.equal(generalAuthoringRecoveryAction("generating"), "poll");
  assert.equal(generalAuthoringRecoveryAction("generated", "d1"), "adopt_draft");
  assert.equal(generalAuthoringRecoveryAction("cancelled"), "cancelled");
  assert.equal(generalAuthoringRecoveryAction("failed"), "failed");
  assert.equal(generalAuthoringRecoveryAction("discarded"), "expired");
  assert.equal(generalAuthoringRecoveryAction("generated"), "expired");
});

test("Apply stays blocked until a draft is ready and no operation is active", () => {
  assert.equal(canApplyGeneralAuthoringDraft({ hasDraft: true, runtimeModelReady: true, busy: false }), true);
  assert.equal(canApplyGeneralAuthoringDraft({ hasDraft: false, runtimeModelReady: true, busy: false }), false);
  assert.equal(canApplyGeneralAuthoringDraft({ hasDraft: true, runtimeModelReady: false, busy: false }), false);
  assert.equal(canApplyGeneralAuthoringDraft({ hasDraft: true, runtimeModelReady: true, busy: true }), false);
});

test("known backend reason codes have stable Chinese copy", () => {
  assert.equal(generalAuthoringReasonMessage("route_unavailable"), "创建模型未配置");
  assert.equal(generalAuthoringReasonMessage("draft_expired"), "草稿已过期，请重新生成");
  assert.equal(generalAuthoringReasonMessage("custom_reason"), "custom_reason");
});

console.log(`general-authoring-ui-state tests: ${passed} passed, 0 failed`);

assert.equal(generalAuthoringSessionReasonMessage("workflow_v1_authoring_unsupported"), "该流程为旧格式，创作助手不再支持修改，请新建");
