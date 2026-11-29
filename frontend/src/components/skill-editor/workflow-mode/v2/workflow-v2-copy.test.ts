/**
 * User-facing copy: every stable backend code has a plain-Chinese message, and
 * no technical vocabulary reaches an ordinary user.
 */
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import type { WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import {
  BANNED_USER_COPY_TERMS,
  EXTERNAL_WRITE_COPY,
  LIFECYCLE_COPY,
  RECOVERY_ACTION_LABELS,
  RUN_STEP_STATUS_LABELS,
  hasWorkflowV2ReasonMessage,
  workflowV2ReasonMessage,
  workflowV2RecoveryAction,
} from "./workflow-v2-copy";

const catalog = rawCatalog as unknown as WorkflowV2NodeCatalog;

// --- every registry error code has business copy ----------------------------
const registryCodes = [...new Set(catalog.nodes.flatMap((node) => node.error_codes))];
assert.ok(registryCodes.length > 0);
for (const code of registryCodes) {
  assert.ok(hasWorkflowV2ReasonMessage(code), `missing user copy for ${code}`);
  const message = workflowV2ReasonMessage(code);
  assert.ok(!message.includes(code), `${code} must not be printed to the user`);
  assert.ok(/[一-龥]/.test(message), `${code} must have Chinese copy`);
}

// The shared external operation vocabulary is covered too.
for (const code of [
  "connection_not_found", "connection_inactive", "connection_not_ready",
  "operation_not_found", "operation_contract_mismatch", "invalid_input",
  "authentication_failed", "network_timeout", "remote_rejected",
  "response_too_large", "response_invalid", "duplicate_write_blocked",
  "write_result_unknown",
]) {
  assert.ok(hasWorkflowV2ReasonMessage(code), `missing user copy for ${code}`);
}

// A write that cannot be confirmed must say so and must not promise a retry.
assert.match(workflowV2ReasonMessage("write_result_unknown"), /人工确认/);
assert.match(workflowV2ReasonMessage("write_result_unknown"), /不会自动重试/);
assert.match(workflowV2ReasonMessage("duplicate_write_blocked"), /已阻止重复写入/);

// An unmapped code falls back rather than leaking itself.
assert.ok(!workflowV2ReasonMessage("brand_new_code").includes("brand_new_code"));
assert.equal(workflowV2ReasonMessage(null, "自定义兜底"), "自定义兜底");

// --- recovery actions -------------------------------------------------------
assert.equal(workflowV2RecoveryAction("workflow_knowledge_unreadable"), "contact_information_centre");
assert.equal(workflowV2RecoveryAction("connection_inactive"), "contact_information_centre");
assert.equal(workflowV2RecoveryAction("workflow_v2_proof_required"), "retest");
assert.equal(workflowV2RecoveryAction("workflow_node_invalid"), "edit");
assert.equal(workflowV2RecoveryAction("something_else"), "none");
assert.equal(RECOVERY_ACTION_LABELS.none, "");

// --- frozen strings ---------------------------------------------------------
assert.equal(LIFECYCLE_COPY.configCheckPassed, "配置检查通过");
assert.equal(LIFECYCLE_COPY.autosaved, "已自动保存");
assert.equal(LIFECYCLE_COPY.candidateNotApplied, "这次修改还没有应用");
assert.equal(LIFECYCLE_COPY.draftUnchanged, "当前草稿没有变化");
assert.equal(LIFECYCLE_COPY.draftUnchangedShort, "当前草稿未变更");
assert.equal(LIFECYCLE_COPY.suggestionReady, "已生成修改建议，流程检查通过");
assert.deepEqual(Object.values(RUN_STEP_STATUS_LABELS), ["等待", "运行中", "成功", "失败", "未执行"]);
assert.match(EXTERNAL_WRITE_COPY.irreversible, /无法自动撤销/);
assert.match(EXTERNAL_WRITE_COPY.sampleOnlyPublishNote, /外部写入未真实发送/);

// --- the sample mode covers writes, and says only that ----------------------
// A mixed flow — an external read step and an external write step — really does
// call the outside system its read step is bound to. Promising that "本次不会向
// 外部系统发送请求" is therefore false exactly where the stakes are highest, so
// every surface that describes the sample mode scopes the promise to writes and
// says out loud that reads still happen.
{
  const scoped = [
    EXTERNAL_WRITE_COPY.sampleModeScope,
    EXTERNAL_WRITE_COPY.sampleHint,
    EXTERNAL_WRITE_COPY.sampleOnlyPublishNote,
  ];
  for (const message of scoped) {
    assert.ok(
      !/不会向外部系统发送请求|不会访问外部系统|完全离线/.test(message),
      `the sample mode must not promise more than it delivers: ${message}`,
    );
  }
  assert.match(EXTERNAL_WRITE_COPY.sampleModeScope, /不发送外部写入请求/);
  assert.match(EXTERNAL_WRITE_COPY.sampleModeScope, /读取步骤/, "reads are named explicitly");

  // And no V2 surface may state the absolute version anywhere.
  const surfaceDir = dirname(fileURLToPath(import.meta.url));
  for (const file of readdirSync(surfaceDir).filter((name) => name.endsWith(".tsx"))) {
    const source = readFileSync(join(surfaceDir, file), "utf8");
    assert.ok(
      !source.includes("不会向外部系统发送请求"),
      `${file} must not promise a mixed read/write flow sends nothing at all`,
    );
  }
}

// --- banned technical vocabulary --------------------------------------------
// Every message this module can produce is checked, plus the visible strings in
// the V2 components. Internal identifiers (props, imports, css classes) are not
// user copy, so only quoted Chinese-bearing literals are inspected.
const here = dirname(fileURLToPath(import.meta.url));
const allMessages = [
  ...registryCodes.map((code) => workflowV2ReasonMessage(code)),
  ...Object.values(LIFECYCLE_COPY),
  ...Object.values(RUN_STEP_STATUS_LABELS),
  ...Object.values(RECOVERY_ACTION_LABELS),
  ...Object.values(EXTERNAL_WRITE_COPY),
];
for (const message of allMessages) {
  for (const term of BANNED_USER_COPY_TERMS) {
    assert.ok(
      !message.toLowerCase().includes(term.toLowerCase()),
      `user copy must not contain "${term}": ${message}`,
    );
  }
}

const componentFiles = readdirSync(here)
  .filter((name) => (name.endsWith(".tsx") || name.endsWith(".ts")) && !name.includes(".test."));
// The canvas editor retired with the old flow pages; the read-only history surface remains.
assert.ok(componentFiles.length >= 5, "the V2 surface is scanned");
const CHINESE_LITERAL = /["'`]([^"'`\n]*[一-龥][^"'`\n]*)["'`]/g;
const ALLOWED_IN_LITERAL = new Set(["workflow-v2-copy.ts"]);
for (const file of componentFiles) {
  if (ALLOWED_IN_LITERAL.has(file)) continue;
  const source = readFileSync(join(here, file), "utf8");
  for (const match of source.matchAll(CHINESE_LITERAL)) {
    // `${…}` is code, not copy: what it evaluates to is covered by the value
    // labels above, and the identifier inside it is never rendered.
    const literal = match[1].replace(/\$\{[^}]*\}/g, "");
    for (const term of BANNED_USER_COPY_TERMS) {
      assert.ok(
        !literal.toLowerCase().includes(term.toLowerCase()),
        `${file}: user-visible string must not contain "${term}": ${literal}`,
      );
    }
  }
}

console.log(`workflow v2 copy tests passed (${registryCodes.length} node error codes)`);
