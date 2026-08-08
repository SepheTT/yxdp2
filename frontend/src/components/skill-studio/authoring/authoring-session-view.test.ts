import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  authoringPrimaryActionLabels,
  authoringTurnNotice,
  parseStoredAuthoringSessionId,
  canApplyAuthoringSession,
  canUndoAuthoringSession,
  generalAuthoringSessionReasonMessage,
  describeAuthoringDiffEntry,
  describeResourceRole,
  summarizeAuthoringDiff,
  type AuthoringSessionView,
} from "./general-authoring-ui-state";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

function view(overrides: Partial<AuthoringSessionView> = {}): AuthoringSessionView {
  return {
    state: "ready",
    revision: 1,
    operation: "create",
    canUndo: false,
    current: { object_type: "skill" },
    validation: { blocking: [] },
    activeTurn: null,
    ...overrides,
  };
}

test("create and revise use the frozen Chinese main-action copy", () => {
  assert.deepEqual(authoringPrimaryActionLabels("create"), {
    discard: "放弃草稿",
    apply: "应用草稿",
    note: null,
  });
  const revise = authoringPrimaryActionLabels("revise");
  assert.equal(revise.discard, "放弃修改");
  assert.equal(revise.apply, "应用更改");
  assert.equal(revise.note, "将创建新的未发布版本，不影响当前发布版本");
});

test("apply is blocked before the first valid revision", () => {
  assert.equal(canApplyAuthoringSession(view({ revision: 0, current: null }), false), false);
  assert.equal(canApplyAuthoringSession(view(), false), true);
});

test("apply is blocked while a turn runs, while applying and while blocked", () => {
  assert.equal(canApplyAuthoringSession(view({ state: "modifying" }), false), false);
  assert.equal(canApplyAuthoringSession(view({ state: "applying" }), false), false);
  assert.equal(canApplyAuthoringSession(view(), true), false);
  assert.equal(
    canApplyAuthoringSession(view({ validation: { blocking: ["resource_not_searchable"] } }), false),
    false,
  );
});

test("undo needs a previous valid revision and an idle session", () => {
  assert.equal(canUndoAuthoringSession(view({ canUndo: false }), false), false);
  assert.equal(canUndoAuthoringSession(view({ canUndo: true }), false), true);
  assert.equal(canUndoAuthoringSession(view({ canUndo: true, state: "modifying" }), false), false);
  assert.equal(canUndoAuthoringSession(view({ canUndo: true }), true), false);
});

test("a failed turn reads as 'not applied this round', not as a lost draft", () => {
  const notice = authoringTurnNotice(
    view({ activeTurn: { state: "failed", reason_code: "candidate_invalid" } }),
  );
  assert.equal(notice.tone, "failed");
  assert.ok(notice.message.startsWith("本轮未应用："));
  assert.ok(notice.message.includes("本轮修改未通过校验"));
});

test("a cancelled turn is distinguished from a failed turn", () => {
  const notice = authoringTurnNotice(view({ activeTurn: { state: "cancelled" } }));
  assert.equal(notice.tone, "cancelled");
  assert.equal(notice.message, "本轮已取消，本轮未应用");
});

test("a running turn says the current revision is unchanged", () => {
  const notice = authoringTurnNotice(view({ state: "modifying" }));
  assert.equal(notice.tone, "running");
  assert.ok(notice.message.includes("当前有效版本保持不变"));
});

test("diff summary groups by change kind, in business words", () => {
  assert.equal(summarizeAuthoringDiff([]), "本轮无字段变化");
  assert.equal(summarizeAuthoringDiff(undefined), "本轮无字段变化");
  assert.equal(
    summarizeAuthoringDiff([
      { kind: "workflow_node", path: "llm_1", change: "added" },
      { kind: "workflow_node", path: "cond_1", change: "modified" },
      { kind: "workflow_edge", path: "e_1", change: "added" },
    ]),
    "步骤 2 处，步骤顺序 1 处",
  );
  // An unknown kind reads as 内容; the raw kind never reaches the user.
  assert.equal(summarizeAuthoringDiff([{ kind: "some_new_kind", path: "x" }]), "内容 1 处");
});

test("one diff line names the change without the internal path", () => {
  assert.equal(
    describeAuthoringDiffEntry({ kind: "workflow_node", path: "llm_1", change: "added" }),
    "新增步骤",
  );
  assert.equal(
    describeAuthoringDiffEntry({ kind: "workflow_edge", path: "e_1", change: "removed" }),
    "将删除步骤顺序",
  );
  assert.equal(describeAuthoringDiffEntry({ kind: "field", path: "a.b" }), "调整配置");
  for (const entry of [
    { kind: "workflow_node", path: "llm_1", change: "added" },
    { kind: "some_new_kind", path: "secret_node_id", change: "weird" },
  ]) {
    const line = describeAuthoringDiffEntry(entry);
    assert.ok(!line.includes(entry.path), "the internal path must not be shown");
    assert.ok(!line.includes(entry.kind), "the raw diff kind must not be shown");
  }
});

test("a bound resource's role reads as business wording", () => {
  assert.equal(describeResourceRole("reference"), "参考资料");
  assert.equal(describeResourceRole("sample"), "样例");
  assert.equal(describeResourceRole("mystery_role"), "已绑定");
  assert.equal(describeResourceRole(null), "已绑定");
});

test("session reason codes have stable Chinese copy and fall back safely", () => {
  assert.equal(
    generalAuthoringSessionReasonMessage("authoring_model_unqualified"),
    "创建模型尚未通过资格测试",
  );
  assert.equal(
    generalAuthoringSessionReasonMessage("resource_change_requires_new_object"),
    "修改既有对象时不能调整资源绑定，请新建",
  );
  assert.equal(generalAuthoringSessionReasonMessage("base_version_conflict"), "基线版本已变化，请重新载入基线");
  // Falls through to the legacy draft table, then to the raw code.
  assert.equal(generalAuthoringSessionReasonMessage("route_unavailable"), "创建模型未配置");
  assert.equal(generalAuthoringSessionReasonMessage("unknown_code"), "unknown_code");
});

test("apply is blocked when the runtime model is not ready", () => {
  assert.equal(canApplyAuthoringSession(view({ runtimeModelReady: false }), false), false);
  assert.equal(canApplyAuthoringSession(view({ runtimeModelReady: true }), false), true);
  // Undefined means "not reported"; it must not silently block a valid draft.
  assert.equal(canApplyAuthoringSession(view(), false), true);
});

test("v2 storage keeps only a session id and ignores legacy draft payloads", () => {
assert.equal(parseStoredAuthoringSessionId('{"sessionId":"gas_1"}'), "gas_1");
assert.equal(parseStoredAuthoringSessionId('{"requestId":"r1","draftId":"d1"}'), null);
assert.equal(parseStoredAuthoringSessionId('{"sessionId":"  "}'), null);
assert.equal(parseStoredAuthoringSessionId("not-json"), null);
assert.equal(parseStoredAuthoringSessionId(null), null);

const capabilityShellSource = readFileSync(
  new URL("./CapabilityAuthoringShell.tsx", import.meta.url),
  "utf8",
);
assert.match(capabilityShellSource, /data-testid="authoring-initial-turn-controls"/);
assert.match(capabilityShellSource, /onClick=\{\(\) => void cancelGeneration\(\)\}/);
assert.ok(
  capabilityShellSource.indexOf('step === 3 && session') <
    capabilityShellSource.indexOf('data-testid="authoring-initial-turn-controls"'),
  "initial-turn cancellation must be visible after the UI enters step 3",
);
});

test("a zero-diff round reads as not applied and keeps the previous revision usable", () => {
  const notice = authoringTurnNotice(
    view({ activeTurn: { state: "failed", reason_code: "candidate_unchanged" } }),
  );
  assert.equal(notice.tone, "failed");
  assert.ok(notice.message.startsWith("本轮未应用："));
  assert.ok(notice.message.includes("本轮没有产生任何修改"));
  assert.equal(
    generalAuthoringSessionReasonMessage("candidate_unchanged"),
    "本轮没有产生任何修改（模型可能拒绝了该请求）",
  );
  // The refused round must not disable Apply for the still-valid revision.
  assert.equal(
    canApplyAuthoringSession(
      view({ activeTurn: { state: "failed", reason_code: "candidate_unchanged" } }),
      false,
    ),
    true,
  );
});

console.log(`authoring-session-view tests: ${passed} passed, 0 failed`);
