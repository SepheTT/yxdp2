import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function source(relativePath: string): string {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

const rootPage = source("../../app/(reviewer)/chat/page.tsx");
assert.match(rootPage, /<NewTaskComposer\s*\/>/);
assert.doesNotMatch(rootPage, /createChatSession|listChatSessions|getChatSession/);

const composer = source("./NewTaskComposer.tsx");
assert.match(composer, /beginFirstTurnHandoff\(\{/);
assert.match(composer, /modelName: selectedModelId/);
assert.match(composer, /createSession: createChatSession/);
assert.match(composer, /enterCreatedTask\(handoff\)/);

const header = source("../layout/header.tsx");
assert.doesNotMatch(header, /createChatSession/);
assert.match(header, /router\.push\('\/chat'\)/);

const sessionNav = source("./ChatSessionSidebarNav.tsx");
assert.doesNotMatch(sessionNav, /createChatSession/);
assert.match(sessionNav, /router\.push\("\/chat"\)/);
assert.match(sessionNav, /activeSessionFallbackHref = "\/chat"/);

const chatView = source("./ChatView.tsx");
assert.match(chatView, /completeAcceptedFirstTurn\(/);
assert.match(chatView, /removePendingFirstTurn\(window\.sessionStorage, sessionId\)[\s\S]*initialSubmissionStartedRef\.current = pending\.submissionId[\s\S]*void append\(/);
assert.match(chatView, /void reload\(\{[\s\S]*requested_skill_id: pending\.requestedSkillId/);

const unifiedSearch = source("../search/useUnifiedSearch.ts");
assert.match(unifiedSearch, /listChatSessions\(Math.min\(perGroupLimit, 100\), 0, trimmed\)/);
assert.doesNotMatch(unifiedSearch, /session.title\)\.includes/);

const skillWorkspace = source("../skill-run/SkillWorkspacePage.tsx");
assert.doesNotMatch(skillWorkspace, /showOnlyPersistedTasks/);

const loginPage = source("../../app/login/page.tsx");
assert.match(loginPage, /accessProfile === "chat_first" \|\| result\.flags\.chat/);

const chatLayout = source("../../app/(reviewer)/chat/layout.tsx");
assert.match(chatLayout, /if \(!isChatFirst\) \{\s*router\.replace\("\/"\)/);
assert.match(chatLayout, /任务功能当前不可用/);
assert.match(chatLayout, /productShellEnabled \? \([\s\S]*standard-chat-product-sidebar-trigger[\s\S]*ChatSessionSidebarNav featureEnabled showOnlyPersistedTasks/);

console.log("task-first navigation contracts passed");
