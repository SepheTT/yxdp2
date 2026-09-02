import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";

const chatView = readFileSync(new URL("./ChatView.tsx", import.meta.url), "utf8");
const newTask = readFileSync(new URL("./NewTaskComposer.tsx", import.meta.url), "utf8");
const sessionPage = readFileSync(
  new URL("../../app/(reviewer)/chat/[sessionId]/page.tsx", import.meta.url),
  "utf8",
);
const backendChat = readFileSync(
  new URL("../../../../backend/app/api/v1/chat.py", import.meta.url),
  "utf8",
);

assert.match(chatView, /data-primary-entry-count="1"/);
assert.match(chatView, />\s*知识库问答 Beta\s*</);
assert.doesNotMatch(chatView, />\s*Fast Answer\s*</);
assert.doesNotMatch(chatView, />\s*Deep Agent\s*</);
assert.doesNotMatch(chatView, />\s*Evidence-First\s*</);
assert.match(chatView, /高级功能/);
assert.match(chatView, /深入分析/);
assert.match(chatView, /按原文重新查询/);
assert.match(chatView, /已准备按原文重新查询，确认问题后发送即可/);
assert.doesNotMatch(chatView, /已切换为查看相关原文/);
assert.match(chatView, /onFinish:[\s\S]*finishActiveRequest\([^)]*\)/);
assert.match(chatView, /onError:[\s\S]*finishActiveRequest\("error"\)/);
const stopHandler = chatView.slice(
  chatView.indexOf("onStop={async"),
  chatView.indexOf("status={status}", chatView.indexOf("onStop={async")),
);
assert.match(stopHandler, /activeRequestTransportRef\.current \?\? configuredRequestTransport/);
assert.match(stopHandler, /executeChatStop\(\{/);
assert.match(stopHandler, /finishRequest: finishActiveRequest/);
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
assert.match(chatView, /resolveDocumentScopeFiles\(selectedDocumentIds\)/);
assert.match(chatView, /deep_analysis_document_scope_unavailable/);
assert.match(chatView, /DEEP_HANDOFF_MAX_DOCUMENTS/);
assert.match(backendChat, /_CHAT_MAX_ATTACHMENTS\s*=\s*5/);
assert.match(chatView, /evaluateDeepHandoffScope/);
assert.match(chatView, /handleBoundScopeSelection/);
assert.match(chatView, /initialSelectedFiles=\{pendingScopeSelection\?\.initialFiles\}/);
assert.match(chatView, /selection\.kind === "deep_analysis"[\s\S]*DEEP_HANDOFF_MAX_DOCUMENTS/);
assert.doesNotMatch(chatView, /selectedDocumentIds\.slice\(0,\s*DEEP_HANDOFF_MAX_DOCUMENTS\)/);
const conflictBranch = chatView.slice(
  chatView.indexOf("const handleKbAnswerAction"),
  chatView.indexOf('const confirmDeepAnalysis'),
);
assert.ok(conflictBranch.indexOf("restoreAnswerScope();") >= 0);
assert.ok(conflictBranch.indexOf('openBoundScopeSelection("source_conflict"') >= 0);
assert.ok(
  conflictBranch.indexOf("restoreAnswerScope();")
    < conflictBranch.indexOf('openBoundScopeSelection("source_conflict"'),
  "the clicked answer scope must be restored before opening document selection",
);
assert.doesNotMatch(conflictBranch, /append\(|persistFirstTurnAndNavigate\(/);
assert.match(chatView, /已限定\{activeKbScope\.selectedDocumentIds\.length\}份文档/);
assert.match(chatView, /resolvePendingFirstTurnTransport\(\{/);
assert.match(chatView, /setPendingInitialSubmission\(null\)/);
assert.doesNotMatch(chatView, /kbAnswerModeUsesDirectEndpoint\([^)]*\)\s*&&\s*!initialSubmission/);
assert.match(newTask, /contractVersion:\s*PENDING_FIRST_TURN_CONTRACT_VERSION/);
assert.match(newTask, /const answerMode = newTaskFirstTurnAnswerMode/);
assert.match(newTask, /evaluateFastReferencedFileEligibility/);
assert.match(newTask, /fastReferencedFileBlockingMessage/);
assert.match(newTask, /selectedDocumentIds/);
assert.match(newTask, /selectedCollectionIds:\s*\[\]/);
assert.match(newTask, /doc_id:\s*file\.doc_id/);
assert.match(sessionPage, /onInitialSubmissionAccepted=\{\(\) => setInitialSubmission\(null\)\}/);

const eligibilityIndex = newTask.indexOf("evaluateFastReferencedFileEligibility(");
const firstTurnIndex = newTask.indexOf("beginFirstTurnHandoff(");
assert.ok(eligibilityIndex >= 0 && firstTurnIndex >= 0 && eligibilityIndex < firstTurnIndex);

console.log("unified KB entry contract tests passed");
