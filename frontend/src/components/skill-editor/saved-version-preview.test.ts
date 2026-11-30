import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  savedVersionPreviewErrorMessage,
  savedVersionPreviewHttpErrorMessage,
} from "./saved-version-preview-error";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

const apiSource = readFileSync(new URL("../../lib/api.ts", import.meta.url), "utf8");

test("the client targets the owner-scoped studio preview route", () => {
  assert.match(apiSource, /export async function getSavedVersionPreview/);
  assert.match(apiSource, /`\/skill-editor\/previews\/\$\{encodeURIComponent\(runId\)\}`/);
  assert.match(apiSource, /run_purpose: "studio_eval"/);
});

test("known authoring result codes map to actionable Chinese copy", () => {
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_json_missing_keys:summary,decisions"),
    "输出缺少该版本要求的字段：summary,decisions。",
  );
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_json_invalid"),
    "输出不是合法 JSON，不符合该版本声明的结构化结果契约。",
  );
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_text_empty"),
    "运行结束但没有产生任何文本输出。",
  );
  assert.equal(savedVersionPreviewErrorMessage("user_stop"), "本次运行已被手动停止。");
});

test("prefixed and unknown codes stay informative", () => {
  assert.match(
    savedVersionPreviewErrorMessage("deep_agent_preflight_failed:bundle missing"),
    /Deep Agent 运行环境预检失败.*bundle missing/,
  );
  assert.equal(savedVersionPreviewErrorMessage("weird_backend_code"), "运行失败：weird_backend_code");
  assert.equal(savedVersionPreviewErrorMessage(""), "运行失败，但没有返回具体原因。");
  assert.equal(savedVersionPreviewErrorMessage(null), "运行失败，但没有返回具体原因。");
});

test("FastAPI object details are converted to render-safe text", () => {
  assert.equal(savedVersionPreviewHttpErrorMessage(422, JSON.stringify({detail:'workflow_encounter_batch_size_invalid'})), '请重新选择至少一份可运行的病历，再开始试跑。');
  assert.equal(
    savedVersionPreviewHttpErrorMessage(
      422,
      JSON.stringify({ detail: { error: "missing_required_fields", fields: ["text"] } }),
    ),
    "缺少必填输入：text",
  );
  assert.equal(
    savedVersionPreviewHttpErrorMessage(422, JSON.stringify({ detail: { error: "bad", fields: [] } })),
    '请求失败 (422)：{"error":"bad","fields":[]}',
  );
  assert.equal(savedVersionPreviewHttpErrorMessage(500, "plain failure"), "plain failure");
});

test("source freshness errors show the provided instruction without internal JSON", () => {
  const message = '院内数据有更新，新版本准备中，完成后再运行。请在病历中心核对并确认新版本。';
  const error = { error: 'HIS_SOURCE_UPDATED', message, new_version_id: 'internal-version-id' };
  for (const payload of [error, { detail: error }]) {
    assert.equal(savedVersionPreviewHttpErrorMessage(409, JSON.stringify(payload)), message);
  }
});

console.log(`saved-version-preview tests: ${passed} passed, 0 failed`);
