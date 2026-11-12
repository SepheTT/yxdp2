import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { ChatSession } from "./api";
import { composerCanSend } from "../components/chat/composer-state";
import { documentInteractionModeForContextType } from "./document-grounded-chat";

const panel = readFileSync(new URL("../components/document-distillation/DocumentVersionPanel.tsx", import.meta.url), "utf8");
const picker = readFileSync(new URL("../components/skill-editor/FileBindingPicker.tsx", import.meta.url), "utf8");
const chat = readFileSync(new URL("../app/(reviewer)/chat/[sessionId]/page.tsx", import.meta.url), "utf8");
const chatView = readFileSync(new URL("../components/chat/ChatView.tsx", import.meta.url), "utf8");
const chatInput = readFileSync(new URL("../components/chat/ChatInputArea.tsx", import.meta.url), "utf8");
const documentSetPicker = readFileSync(new URL("../components/document-distillation/DocumentSetPickerDialog.tsx", import.meta.url), "utf8");

assert.equal((panel.match(/data-testid="version-primary-action"/g) || []).length, 1, "version panel must expose exactly one primary action");
assert.ok(panel.includes("进入审核") && panel.includes("设为当前版本") && panel.includes("恢复该版本"));
assert.ok(panel.includes("发布到问答") && panel.includes("已用于智能问答") && panel.includes("尚未用于问答"));
assert.ok(panel.includes("publishDistilledVersionToSkillKb"));
assert.ok(panel.includes("测试问答") && panel.includes("createCurrentDocumentChatSession"));
assert.equal((panel.match(/>测试问答<\/Button>/g) || []).length, 1, "current version must expose one compact Chat validation action");
assert.ok(picker.includes("已发布蒸馏知识") && picker.includes("蒸馏版本"));
assert.ok(picker.includes('doc.source_channel === "distillation"'));
// Scope and historical-version blocking now live in the redesigned composer.
// The server policy still blocks historical versions; the fixed scope stays visible.
assert.ok(chatView.includes("（固定版本）") && chatView.includes("scopeTags="));
assert.ok(chatView.includes("composerCanSend(session, readOnly)"));
assert.ok(chatView.includes("!policyAllowsSend ?") && chatView.includes('data-testid="composer-blocked"'));
const historicalSession = { composer_policy: { can_send: false, reason_code: "document_version_superseded" } } as ChatSession;
assert.equal(composerCanSend(historicalSession), false, "historical versions must remain unsendable");
assert.equal(composerCanSend({ composer_policy: { can_send: true } } as ChatSession), true);
assert.equal(composerCanSend({ composer_policy: { can_send: true } } as ChatSession, true), false);
assert.ok(!chat.includes("问已审核文档"));
assert.ok(!chat.includes('<select className="h-8 min-w-52'));
assert.ok(chat.includes("documentInteractionModeForContextType(contextType)"));
assert.equal(documentInteractionModeForContextType("distilled_document_validation"), "single_document_validation");
assert.equal(documentInteractionModeForContextType("distilled_document_set_qa"), "multi_document_qa");
assert.ok(chat.includes("documentFeedbackHrefBase") && chat.includes("?tab=feedback&case="));
assert.ok(chat.includes('user?.role === "admin"'));
assert.ok(chat.includes("document-retest-draft:"));
assert.match(chatInput, /allowDocumentPicker && onOpenDocumentPicker && .*title="只在几份资料里问答".*onClick=\{\(\) => action\(onOpenDocumentPicker\)\}/);
assert.ok(chatView.includes("onOpenDocumentPicker={onOpenDocumentPicker}"));
assert.ok(documentSetPicker.includes("选择 1–5 份当前版本文档"));
assert.ok(!chat.includes("所有文档"));

console.log("document-distillation lifecycle UI tests: ok");
