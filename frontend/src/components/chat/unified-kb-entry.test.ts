import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";

const chatView = readFileSync(new URL("./ChatView.tsx", import.meta.url), "utf8");
const newTask = readFileSync(new URL("./NewTaskComposer.tsx", import.meta.url), "utf8");
const sessionPage = readFileSync(
  new URL("../../app/(reviewer)/chat/[sessionId]/page.tsx", import.meta.url),
  "utf8",
);

assert.match(chatView, /data-primary-entry-count="1"/);
assert.match(chatView, />\s*知识库问答 Beta\s*</);
assert.doesNotMatch(chatView, />\s*Fast Answer\s*</);
assert.doesNotMatch(chatView, />\s*Deep Agent\s*</);
assert.doesNotMatch(chatView, />\s*Evidence-First\s*</);
assert.match(chatView, /高级功能/);
assert.match(chatView, /深入分析/);
assert.match(chatView, /查看相关原文/);
assert.match(chatView, /data-kb-answer-action=\{action\}/);
assert.match(chatView, /kbAnswerActionsForStatus\(status\)/);
assert.match(chatView, /setPendingDeepAnalysis\(\{ question: cleanQuestion, \.\.\.answerScope \}\)/);
assert.match(chatView, /beginFirstTurnHandoff\(\{/);
assert.match(chatView, /createSession: createChatSession/);
assert.match(chatView, /deepAnalysisSubmissionLockRef/);
assert.match(chatView, /persistFirstTurnAndNavigate\(\{/);
assert.match(chatView, /answerMode: "deep_agent"/);
assert.match(chatView, /storage: window\.sessionStorage/);
assert.match(chatView, /重新检索知识库/);
assert.match(chatView, /不会把当前快速回答、旧引用或旧 Receipt 当作证据/);
assert.match(chatView, /latestKbFastAnswerScope\(initialMessages\)/);
assert.match(chatView, /selected_document_ids: activeKbScope\.selectedDocumentIds/);
assert.match(chatView, /selected_collection_ids: activeKbScope\.selectedCollectionIds/);
assert.match(chatView, /resolveDeepScopeReferences\(selectedDocumentIds\)/);
assert.match(chatView, /deep_analysis_document_scope_unavailable/);
assert.match(chatView, /已限定\{activeKbScope\.selectedDocumentIds\.length\}份文档/);
assert.match(chatView, /resolvePendingFirstTurnTransport\(\{/);
assert.match(chatView, /setPendingInitialSubmission\(null\)/);
assert.doesNotMatch(chatView, /kbAnswerModeUsesDirectEndpoint\([^)]*\)\s*&&\s*!initialSubmission/);
assert.match(newTask, /contractVersion:\s*PENDING_FIRST_TURN_CONTRACT_VERSION/);
assert.match(newTask, /answerMode:\s*newTaskFirstTurnAnswerMode/);
assert.match(newTask, /selectedDocumentIds/);
assert.match(newTask, /selectedCollectionIds:\s*\[\]/);
assert.match(newTask, /doc_id:\s*file\.doc_id/);
assert.match(sessionPage, /onInitialSubmissionAccepted=\{\(\) => setInitialSubmission\(null\)\}/);

console.log("unified KB entry contract tests passed");
