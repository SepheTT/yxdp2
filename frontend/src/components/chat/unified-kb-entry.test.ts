import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";

const chatView = readFileSync(new URL("./ChatView.tsx", import.meta.url), "utf8");
const inputArea = readFileSync(new URL("./ChatInputArea.tsx", import.meta.url), "utf8");
const newTask = readFileSync(new URL("./NewTaskComposer.tsx", import.meta.url), "utf8");
const firstTurn = readFileSync(new URL("./first-turn.ts", import.meta.url), "utf8");
const sessionPage = readFileSync(
  new URL("../../app/(reviewer)/chat/[sessionId]/page.tsx", import.meta.url),
  "utf8",
);
const libraryPage = readFileSync(
  new URL("../../app/(admin)/library/page.tsx", import.meta.url),
  "utf8",
);
const backendChat = readFileSync(
  new URL("../../../../backend/app/api/v1/chat.py", import.meta.url),
  "utf8",
);
const chatSchema = readFileSync(
  new URL("../../../../backend/app/schemas/chat.py", import.meta.url),
  "utf8",
);

// Ordinary NewTask has one owner: a new chat session and /messages.
assert.match(firstTurn, /return "deep_agent"/);
assert.match(firstTurn, /session_type: "chat"/);
assert.match(newTask, /const answerMode = newTaskFirstTurnAnswerMode/);
assert.doesNotMatch(newTask, /evaluateFastReferencedFileEligibility/);
assert.doesNotMatch(newTask, /fastReferencedFileBlockingMessage/);
assert.match(chatView, /session\.session_type === "chat"[\s\S]*\? "messages"/);

// The reviewed E1 interim entry opens only an explicitly chosen document.
assert.match(libraryPage, /createLibraryDocumentChatSession\(fileId\)/);
assert.match(libraryPage, /onAskDocument=\{handleAskDocument\}/);
assert.doesNotMatch(libraryPage, /createControlledEvidenceChatSession|session_type: "knowledge_query"/);
assert.match(newTask, /setSourceQaEnabled\(Boolean\(modelResult\.catalog\?\.source_qa_enabled\)\)/);
assert.match(newTask, /sourceQaMode: composerSourceQaMode/);
// Existing Knowledge Query sessions still own /fast-answer.
assert.match(chatView, /session\.session_type === "knowledge_query"[\s\S]*\? "fast_answer"/);
assert.match(chatView, /查询范围/);
assert.match(chatView, /只查原文/);
assert.match(chatView, /清除范围/);
assert.doesNotMatch(chatView, /EXPERIMENTAL · NOT PRODUCTION QUALIFIED/);
assert.doesNotMatch(chatView, />\s*Fast Answer\s*</);
assert.doesNotMatch(chatView, />\s*Deep Agent\s*</);
assert.doesNotMatch(chatView, />\s*Evidence-First\s*</);
assert.doesNotMatch(chatView, />\s*高级功能\s*</);
assert.doesNotMatch(chatView, />\s*深入分析\s*</);
assert.match(inputArea, /allowTemporaryAttachments/);
assert.match(
  chatView,
  /session\.session_type === "knowledge_query" \|\| session\.session_type == null[\s\S]*\? handleKbAnswerAction[\s\S]*: undefined/,
);

// Server-owned session type is controlled and both wrong transports fail closed.
assert.match(chatSchema, /session_type: Literal\["chat", "knowledge_query", "patient_record"\] = "chat"/);
assert.match(backendChat, /chat_session_fast_answer_not_allowed/);
assert.match(backendChat, /knowledge_query_agent_handoff_required/);
assert.match(backendChat, /status_code=409/);

// Refresh restores the persisted owner and the URL-selected document scope.
assert.match(sessionPage, /session\?\.session_type === "knowledge_query"/);
assert.match(sessionPage, /initialKnowledgeDocumentIds=\{initialKnowledgeDocumentIds\}/);
assert.match(chatView, /kbFastAnswerFromMessage\(message\) !== null/);
assert.match(chatView, /latestKbFastAnswerScope\(initialMessages\)/);
assert.match(chatView, /selected_document_ids: activeKbScope\.selectedDocumentIds/);
assert.match(chatView, /selected_collection_ids: activeKbScope\.selectedCollectionIds/);

// Fast -> Agent is an explicit new-session handoff. Only question and resolved
// document/collection scope enter the new request; answer/receipt/grounding objects do not.
assert.match(chatView, /基于这些来源创建任务/);
assert.match(chatView, /beginFirstTurnHandoff\(\{/);
assert.match(chatView, /createSession: createChatSession/);
assert.match(chatView, /answerMode: "deep_agent"/);
assert.match(chatView, /persistFirstTurnAndNavigate\(\{/);
assert.match(chatView, /重新检索知识库/);
assert.match(chatView, /不会把当前快速回答、旧引用或旧 Receipt 当作证据/);
assert.match(chatView, /selectedCollectionIds\.length/);
assert.match(firstTurn, /body\.selected_collection_ids = selectedCollectionIds/);
assert.doesNotMatch(chatView, /deep_analysis_collection_scope_unsupported/);
const handoffAction = chatView.slice(
  chatView.indexOf("const handleKbAnswerAction"),
  chatView.indexOf("const confirmDeepAnalysis"),
);
assert.doesNotMatch(handoffAction, /resolvedEvaluation\.eligible/);
assert.match(handoffAction, /resolvedEvaluation\.requiresSelection/);
const handoffBody = firstTurn.slice(
  firstTurn.indexOf("export function pendingFirstTurnRequestBody"),
  firstTurn.indexOf("export function pendingFastAnswerRequestBody"),
);
assert.doesNotMatch(handoffBody, /answer|receipt|grounding|citation|source_ref/i);

// Source conflict still requires an explicit document choice and never starts
// either owner automatically.
const conflictBranch = chatView.slice(
  chatView.indexOf("const handleKbAnswerAction"),
  chatView.indexOf("const confirmDeepAnalysis"),
);
assert.match(conflictBranch, /openBoundScopeSelection\("source_conflict"/);
assert.doesNotMatch(
  conflictBranch.slice(conflictBranch.lastIndexOf("restoreAnswerScope")),
  /append\(/,
);

console.log("chat product ownership contract tests passed");
