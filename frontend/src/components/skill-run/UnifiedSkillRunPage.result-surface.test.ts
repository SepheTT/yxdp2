/**
 * Run with: npx tsx src/components/skill-run/UnifiedSkillRunPage.result-surface.test.ts
 */
import assert from "node:assert/strict";
import { resultSurfaceLabel } from "./UnifiedSkillRunPage";

const cases: Array<[unknown, string]> = [
  ["chat_session", "对话回复和过程记录"],
  ["workspace_editor", "可继续编辑的内容"],
  ["artifact_preview", "可预览或下载的结果文件"],
  ["table_batch_report", "可预览或下载的结果文件"],
  ["review_detail", "结构化审查结果"],
  ["unexpected_surface", "结果摘要和必要的产出文件"],
];

for (const [input, expected] of cases) {
  assert.equal(resultSurfaceLabel(input), expected);
}

console.log("UnifiedSkillRunPage result surface mapper tests passed");
