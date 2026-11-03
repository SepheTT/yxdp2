/**
 * Structural guarantees of the test / publish / run surface.
 *
 * These are contracts about *what the code is wired to*, which a pure-function
 * test cannot express: one run entry, sample-by-default external writes, a
 * second confirmation before a real one, no automatic retry, run recovery from
 * owner-scoped host facts, incremental event reads, and the five
 * version-bound run entries.
 *
 * Behavioural coverage for the parts that *are* pure lives next door:
 * `workflow-v2-test-scope.test.ts` (closure + typed simulated values),
 * `workflow-v2-autosave.test.ts` (no lost edit, no false success) and
 * `workflow-v2-run.test.ts` (incremental event folding).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { EXTERNAL_WRITE_COPY, TEST_SCOPE_COPY } from "./workflow-v2-copy";

const here = dirname(fileURLToPath(import.meta.url));
const read = (name: string) => readFileSync(join(here, name), "utf8");

const workbench = read("WorkflowV2TestWorkbench.tsx");
const writeDialog = read("WorkflowV2ExternalWriteDialog.tsx");
const publishDialog = read("WorkflowV2PublishDialog.tsx");
const publishSuccess = read("WorkflowV2PublishSuccess.tsx");
const editor = read("GeneralWorkflowV2EditorPage.tsx");
const canvas = read("WorkflowV2Canvas.tsx");
const inspector = read("WorkflowV2Inspector.tsx");
const businessView = read("WorkflowV2BusinessView.tsx");

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

test("the workbench has a single run entry", () => {
  // TestRunner keeps the streaming request but renders nothing: a second
  // "测试运行" button on the same page is exactly what the freeze forbids.
  assert.match(workbench, /hideControls/);
  assert.match(workbench, /autoRunToken=\{runToken\}/);
  assert.equal((workbench.match(/<TestRunner/g) ?? []).length, 1);
  // Exactly one place bumps the run token per user gesture: startTest, the
  // confirmed write dialog and resume — all three funnel through beginRun or
  // the explicit resume handler.
  assert.match(workbench, /function beginRun\(/);
});

test("run state comes from owner-scoped host facts, never from a browser bit", () => {
  assert.match(workbench, /listWorkflowV2TestRuns/, "the run id is recovered from the host");
  assert.match(workbench, /current_run_id \?\? result\.latest_run_id/);
  assert.ok(
    !/recoverRunId/.test(workbench) && !/recoverRunId/.test(editor),
    "recovery must not depend on a prop the editor resets",
  );
  assert.match(workbench, /projectRunStepStatuses/);
  assert.ok(!/useState\(true\)[^\n]*passed/.test(workbench));
  // The editor mirrors the settled statuses and clears them on any edit.
  assert.match(editor, /setRunStatuses\(info\.statuses\)/);
  assert.match(editor, /setRunStatuses\(\{\}\);/);
});

test("progress is read incrementally, not by re-downloading the trace", () => {
  assert.match(workbench, /getWorkflowV2RunEvents\(runId, seq\)/);
  assert.match(workbench, /seq = page\.last_seq/);
  assert.match(workbench, /applyRunEvents/);
  // The whole-detail poll inside TestRunner is switched off for this surface;
  // one launch read freezes the card map; one terminal read fetches output and sources.
  assert.match(workbench, /suppressDetailPolling/);
  assert.equal((workbench.match(/getSavedVersionPreview\(/g) ?? []).length, 2);
});

test("publish eligibility is a host fact, never a browser bit", () => {
  // The page keeps no `passed` flag of its own: one could not survive a
  // refresh, could not tell a stale run from a current one, and treated a
  // selected-step or continued run as full evidence.
  assert.ok(
    !/testRun\.passed/.test(editor),
    "publish eligibility must not be inferred from a remembered run",
  );
  assert.match(editor, /readiness\?\.tested === true/, "「已测试」 comes from the host proof");
  assert.match(editor, /Boolean\(readiness\?\.publishable\)/);
  // Re-read at every moment the answer can change.
  assert.match(editor, /onRefreshProof=\{loadReadiness\}/);
  assert.match(editor, /loadReadiness\(\);\s*\n\s*\}\)/, "an accepted autosave re-reads it");
  // A pure layout save must not force a retest: the host's hashes decide, so
  // the page asks instead of clearing the proof itself.
  assert.ok(
    !/setTestRun\(\{ runId: null, passed: false, mode: null \}\)/.test(editor),
    "a save must not locally invalidate a proof the host still holds",
  );
});

test("a run reports its real scope, and a continuation is its own scope", () => {
  assert.match(workbench, /export type TestScope = "full" \| "selected" \| "resume"/);
  assert.ok(
    !/scopeRef\.current = "full";\s*\n\s*seedRef\.current = resumePlan/.test(workbench),
    "a continuation must not relabel itself as a full run",
  );
  assert.match(workbench, /beginRun\("resume", null, runId\)/);
  assert.match(workbench, /TEST_SCOPE_COPY\.resumeRunNote/);
  assert.match(workbench, /TEST_SCOPE_COPY\.partialRunNote/);
  // 「本次运行成功」 and 「当前草稿已完整测试通过」 are separate claims.
  assert.match(workbench, /data-run-outcome=/);
  assert.match(workbench, /data-draft-proof=/);
  assert.match(TEST_SCOPE_COPY.runSucceeded, /本次运行成功/);
  assert.match(TEST_SCOPE_COPY.draftFullyTested, /当前草稿已完整测试通过/);
});

test("continuing sends the failed run's identity, never executable values", () => {
  assert.match(workbench, /workflow_v2_resume_run_id = resumeRunIdRef\.current/);
  // Simulated values stay legitimate for 只测试所选步骤 — the user typed them and
  // the host re-checks each against the derived output type. A *continuation*
  // is different: its values claim to be what an earlier run really produced,
  // so they are re-derived from that run and never round-trip.
  const resumeBranch = workbench.split('scopeRef.current === "resume"')[1]?.slice(0, 600) ?? "";
  assert.ok(resumeBranch, "the resume branch exists");
  assert.ok(
    !/seeded_outputs/.test(resumeBranch),
    "a continuation must not carry reused values back to the host",
  );
  assert.ok(
    !/resumePlan\.seeded_outputs|resumePlan\?\.seeded_outputs/.test(workbench),
    "the workbench must not read executable values off the resume plan",
  );
  const planType = read("../../../../lib/api.ts").split("export type WorkflowV2ResumePlan")[1]?.split("};")[0] ?? "";
  assert.ok(planType, "the resume plan type exists");
  assert.ok(
    !/seeded_outputs/.test(planType),
    "the resume projection must not hand executable values to the browser",
  );
});

test("external writes default to the sample and need a second confirmation", () => {
  assert.match(writeDialog, /useState<"sample" \| "real">\("sample"\)/);
  assert.match(writeDialog, /confirmedReal/);
  assert.match(writeDialog, /disabled=\{mode === "real" && !confirmedReal\}/);
  assert.match(writeDialog, /EXTERNAL_WRITE_COPY\.irreversible/);
  assert.match(writeDialog, /EXTERNAL_WRITE_COPY\.noRetry/);
  assert.match(EXTERNAL_WRITE_COPY.irreversible, /无法自动撤销/);
  assert.match(writeDialog, /setMode\("sample"\); setConfirmedReal\(false\)/);
  assert.match(workbench, /external_write_test_mode: writeMode \?\? "sample"/);
  for (const source of [workbench, writeDialog, publishDialog, editor]) {
    assert.ok(!/自动重试/.test(source) || /永不自动重试|不会自动重试/.test(source));
  }
});

test("the write confirmation names the system, the action and the fields", () => {
  assert.match(writeDialog, /target\.systemName/);
  assert.match(writeDialog, /target\.operationName/);
  assert.match(writeDialog, /target\.fieldNames/);
  for (const banned of ["base_url", "secret", "operation_id", "connection_id"]) {
    assert.ok(!writeDialog.includes(banned), `the confirmation must not show ${banned}`);
  }
});

test("failure recovery offers every frozen action, driven by the backend", () => {
  assert.match(workbench, /返回编辑并找到问题/);
  assert.match(workbench, /使用相同内容重新测试/);
  // 生成修复建议 hands the failure to the existing candidate review flow.
  assert.match(workbench, /onRequestFixSuggestion/);
  assert.match(editor, /setFixRequest\(/);
  assert.match(editor, /setDrawerOpen\(true\)/);
  // 修复后从这里继续 is enabled by the host's own resume plan, not hard-disabled.
  assert.match(workbench, /getWorkflowV2ResumePlan/);
  assert.match(workbench, /disabled=\{!resumePlan\?\.can_resume\}/);
  assert.ok(
    !/disabled title="请先修复问题"/.test(workbench),
    "the resume action must not be permanently disabled",
  );
  assert.match(TEST_SCOPE_COPY.resumeHint, /新建一次测试记录/);
  // A stable error code only appears inside the collapsed technical detail.
  assert.match(workbench, /技术详情（错误码）/);
  assert.match(workbench, /<details/);
});

test("both test scopes really exist and the selected one is target-scoped", () => {
  assert.match(workbench, /data-test-scope="full"/);
  assert.match(workbench, /data-test-scope="selected"/);
  assert.ok(
    !/disabled\s*\n\s*title=\{SELECTED_STEP_UNAVAILABLE\}/.test(workbench),
    "只测试所选步骤 must not be rendered permanently disabled",
  );
  // The scope reaches the host as a run option the coordinator owns.
  assert.match(workbench, /workflow_v2_test_scope = "selected_step"/);
  assert.match(workbench, /workflow_v2_target_node_id/);
  // Simulated upstream values go through the shared typed parser.
  assert.match(workbench, /parseMockValue/);
  assert.match(workbench, /prerequisiteClosure/);
});

test("test history is owner-scoped and reopenable", () => {
  assert.match(workbench, /TEST_SCOPE_COPY\.historyLabel/);
  assert.match(workbench, /data-history-run=/);
  assert.match(TEST_SCOPE_COPY.historyLabel, /查看历史/);
});

test("sources render only when the run adopted one", () => {
  assert.match(workbench, /<RunResultRenderer/, "final results use the shared source-aware renderer");
  assert.match(workbench, /<AnswerSources/);
  assert.match(workbench, /from "@\/components\/knowledge-sources\/AnswerSources"/);
});

test("the step detail tabs are real, and there is a way to stop a run", () => {
  // Behaviour (selection, keyboard, per-tab content) is covered for real in
  // `WorkflowV2TestWorkbench.dom.test.tsx`; this only pins the wiring that a
  // DOM test cannot see from outside.
  assert.match(workbench, /role="tablist"/);
  assert.match(workbench, /role="tabpanel"/);
  assert.match(workbench, /stepOutputEntries/, "输出 comes from the host's own summary");
  assert.match(workbench, /stepSourceNames/, "来源 comes from validated sources only");
  assert.match(workbench, /knowledgeSourceForRef/, "an unresolvable reference is dropped");
  // Cancelling really calls the existing owner.
  assert.match(workbench, /cancelSavedVersionPreview\(runId\)/);
  assert.match(workbench, /data-action="cancel-test"/);
  assert.match(TEST_SCOPE_COPY.cancelRequested, /已请求取消/);
  // Required inputs are checked before a run is created.
  assert.match(workbench, /validateStartInputs\(fields, inputs\)/);
  assert.match(workbench, /data-field-error=/);
});

test("publish is driven by the backend readiness projection", () => {
  assert.match(publishDialog, /buildPublishGate/);
  assert.match(publishDialog, /disabled=\{!gate\.canPublish \|\| loading \|\| busy \|\| \(!!cards && !checked\)\}/);
  assert.match(editor, /getWorkflowV2PublishReadiness/);
  assert.match(editor, /stablePublishCode\(caught\.detail\)/);
  assert.match(editor, /setNotice\(workflowV2ReasonMessage\(code[\s\S]{0,80}loadReadiness\(\);/);
  // 配置检查通过 may not be claimed while the host says the definition is invalid.
  assert.match(editor, /serverDefinitionInvalid/);
});

test("the publish success page renders server facts only", () => {
  assert.match(publishSuccess, /getWorkflowV2PublishResult/);
  assert.match(publishSuccess, /published_at/);
  assert.match(publishSuccess, /published_by/);
  assert.ok(
    !/version\.created_at/.test(editor.split("screen === \"published\"")[1] ?? ""),
    "publish time must not come from version creation time",
  );
  assert.ok(!publishSuccess.includes("owner_user_id"), "publisher must not be the Skill owner");
  assert.ok(
    !publishSuccess.includes("知识库和外部系统连接正常"),
    "the page must not assert dependency health it cannot prove",
  );
  assert.match(publishSuccess, /UNPROVEN_FIELD_TEXT/);
  assert.match(publishSuccess, /publishedRunEntries/);
  for (const label of ["立即运行", "在对话中使用", "创建定时任务", "通过接口调用（开发者）", "返回能力中心"]) {
    assert.ok(publishSuccess.includes(label) || read("workflow-v2-publish.ts").includes(label), label);
  }
  assert.match(publishSuccess, /继续编辑会创建新的未发布草稿|后续修改将保存为新草稿/);
});

test("autosave never claims success it does not have", () => {
  assert.match(editor, /autosaveReducer/);
  assert.match(editor, /readyToSend\(save\)/);
  assert.match(editor, /SAVE_STATE_COPY\[save\.status\]/);
  // A conflict offers an explicit choice instead of overwriting the local draft.
  assert.match(editor, /keepLocalDraft/);
  assert.match(editor, /takeServerDraft/);
  assert.ok(
    !/setDefinition\(current\);\n\s*setSavedEtag\(String\(detail\?\.current_draft_etag_hash/.test(editor),
    "a 409 must not silently adopt the server definition",
  );
});

test("the business view edits for real", () => {
  // A real drag handle, wired to the same safe reorder owner as the arrows —
  // the arrows are the accessible equivalent, not a substitute for the frozen
  // gesture. Behaviour is asserted in `WorkflowV2BusinessView.dom.test.tsx`.
  assert.match(businessView, /data-drag-handle=/);
  assert.match(businessView, /draggable=\{!readOnly\}/);
  assert.match(businessView, /onDrop=\{/);
  assert.match(businessView, /onMoveTo\(moving, step\.node\.id\)/);
  assert.match(businessView, /data-reorder=/);
  assert.match(editor, /reorderBusinessStep/);
  assert.match(editor, /moveBusinessStepTo/);
  // 添加下一步 opens a type picker instead of always inserting one type.
  assert.match(editor, /data-add-step-type=/);
  assert.ok(
    !/createWorkflowV2Node\("llm", catalog/.test(editor),
    "添加下一步 must not hard-code a step type",
  );
  assert.match(businessView, /data-add-branch=/);
  assert.match(editor, /function addBranch\(/);
});

test("the canvas refuses an illegal gesture instead of saving it", () => {
  assert.match(canvas, /canConnectWorkflowV2\(definition, catalog, candidate\)/);
  assert.match(canvas, /canConnectWorkflowV2\(withoutOld, catalog, candidate\)/, "reconnect is checked too");
  assert.match(canvas, /onEdgesDelete=\{deleteEdges\}/);
  assert.match(canvas, /onNodesDelete=\{deleteNodes\}/);
  assert.match(canvas, /开始步骤和输出步骤不能删除/);
  assert.match(canvas, /onNodeDragStop=\{commitPositions\}/);
});

test("there is no generic JSON editor anywhere in the inspector", () => {
  for (const banned of ["JSON.parse(", "JSON.stringify("]) {
    assert.ok(!inspector.includes(banned), `the inspector must not hand-edit ${banned}`);
  }
  assert.match(inspector, /RENDERER_COVERAGE_BLOCKED_MESSAGE/, "an unknown type disables editing");
});

test("a write step can never be configured to auto-retry", () => {
  assert.match(inspector, /写入外部系统的步骤失败后一定停止流程，永不自动重试。/);
});

console.log(`workflow v2 test/publish surface contracts: ${passed} passed`);
