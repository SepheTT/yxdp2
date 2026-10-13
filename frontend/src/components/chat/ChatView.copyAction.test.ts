/**
 * Run with: npx tsx src/components/chat/ChatView.copyAction.test.ts
 */
import assert from "node:assert/strict";
import { shouldShowMessageCopyButton } from "./ChatView";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

console.log("ChatView copy action tests:");

// 用户口径（2026-09-26）："增强模式下复制按钮单独起了一行，和之前的医生评价本来在一行……
// 复制评价，留增强核验的，指的就是它的位置也不要动" ——
// 有思考卡片/文档答案卡时，复制按钮由卡片反馈条（与「医生评价」同一行）提供，消息层不再渲染；
// 资料问答与普通文本没有反馈条，由消息层提供同一个按钮（"资料问答下这个按钮要显示出来"）。
test("assistant turn card does not render a second message-level copy row", () => {
  assert.equal(shouldShowMessageCopyButton({
    isUser: false,
    content: "已生成结果",
    hasAssistantTurnCard: true,
  }), false);
});

test("source-QA and plain assistant text both expose the message copy button", () => {
  assert.equal(shouldShowMessageCopyButton({
    isUser: false,
    content: "资料问答回答",
    hasAssistantTurnCard: false,
  }), true);
});

test("user messages do not expose assistant copy action", () => {
  assert.equal(shouldShowMessageCopyButton({
    isUser: true,
    content: "用户消息",
    hasAssistantTurnCard: false,
  }), false);
});

if (failed > 0) {
  console.error(`${failed} failed, ${passed} passed`);
  process.exit(1);
}

console.log(`${passed} passed, ${failed} failed`);
