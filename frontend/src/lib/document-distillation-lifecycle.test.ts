import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const panel = readFileSync(new URL("../components/document-distillation/DocumentVersionPanel.tsx", import.meta.url), "utf8");
const picker = readFileSync(new URL("../components/skill-editor/FileBindingPicker.tsx", import.meta.url), "utf8");
const chat = readFileSync(new URL("../app/(reviewer)/chat/[sessionId]/page.tsx", import.meta.url), "utf8");
const chatInput = readFileSync(new URL("../components/chat/ChatInputArea.tsx", import.meta.url), "utf8");
const documentSetPicker = readFileSync(new URL("../components/document-distillation/DocumentSetPickerDialog.tsx", import.meta.url), "utf8");

assert.equal((panel.match(/data-testid="version-primary-action"/g) || []).length, 1, "version panel must expose exactly one primary action");
assert.ok(panel.includes("进入审核") && panel.includes("启用此版本") && panel.includes("恢复该版本"));
assert.ok(panel.includes("发布到技能") && panel.includes("混合检索") && panel.includes("关键词检索"));
assert.ok(panel.includes("publishDistilledVersionToSkillKb"));
assert.ok(panel.includes("Chat 验收") && panel.includes("createCurrentDocumentChatSession"));
assert.equal((panel.match(/Chat 验收/g) || []).length, 1, "current version must expose one compact Chat validation action");
assert.ok(picker.includes("已发布蒸馏知识") && picker.includes("蒸馏版本"));
assert.ok(picker.includes('doc.source_channel === "distillation"'));
assert.ok(chat.includes("当前检索可能漏掉不同措辞的问题"));
assert.ok(chat.includes("此会话使用的是历史版本，不能继续提问"));
assert.ok(!chat.includes("问已审核文档"));
assert.ok(!chat.includes('<select className="h-8 min-w-52'));
assert.ok(chat.includes("distilled_document_set_qa") && chat.includes("multi_document_qa"));
assert.ok(chat.includes("documentFeedbackHrefBase") && chat.includes("?tab=feedback&case="));
assert.ok(chat.includes('user?.role === "admin"'));
assert.ok(chat.includes("document-retest-draft:"));
assert.ok(chatInput.includes('data-testid="document-set-picker-trigger"'));
assert.ok(documentSetPicker.includes("选择 1–5 份当前版本文档"));
assert.ok(!chat.includes("所有文档"));

console.log("document-distillation lifecycle UI tests: ok");
