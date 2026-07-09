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

test("consumed assistant turn card does not render a separate message copy row", () => {
  assert.equal(shouldShowMessageCopyButton({
    isUser: false,
    content: "已生成结果",
    hasAssistantTurnCard: true,
  }), false);
});

test("plain assistant text can still expose message copy", () => {
  assert.equal(shouldShowMessageCopyButton({
    isUser: false,
    content: "普通回答",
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
