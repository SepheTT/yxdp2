import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import type { ChatSession } from "@/lib/api";
import {
  CHAT_SESSION_PAGE_SIZE,
  filterRecentChatSessionTitles,
  isVisibleTaskSession,
  isChatSessionSearchLimited,
  mergeChatSessionPages,
  visibleTaskSessions,
} from "./chat-session-list";

function session(index: number, title = `会话 ${index}`): ChatSession {
  return {
    session_id: `session-${index}`,
    title,
    user_id: "user-1",
    status: "active",
    model_name: "test",
    message_count: 0,
    created_at: new Date(2026, 0, 1, 0, index).toISOString(),
    updated_at: new Date(2026, 0, 1, 0, index).toISOString(),
    last_message_at: new Date(2026, 0, 1, 0, index).toISOString(),
  };
}

const first = [session(3), session(2), session(1)];
const merged = mergeChatSessionPages(first, [session(1, "更新后的标题"), session(0)]);
assert.deepEqual(merged.map((item) => item.session_id), ["session-3", "session-2", "session-1", "session-0"]);
assert.equal(merged.find((item) => item.session_id === "session-1")?.title, "更新后的标题");

const many = Array.from({ length: CHAT_SESSION_PAGE_SIZE + 10 }, (_, index) => session(100 - index));
many[CHAT_SESSION_PAGE_SIZE + 1] = session(1, "只能浏览不能搜索的旧会话");
assert.equal(filterRecentChatSessionTitles(many, "旧会话").length, 0);
assert.equal(filterRecentChatSessionTitles(many, "").length, many.length);
assert.equal(isChatSessionSearchLimited("", 80), false);
assert.equal(isChatSessionSearchLimited("病例", CHAT_SESSION_PAGE_SIZE), false);
assert.equal(isChatSessionSearchLimited("病例", CHAT_SESSION_PAGE_SIZE + 1), true);
assert.equal(isVisibleTaskSession(session(1)), false);
assert.equal(isVisibleTaskSession({ ...session(1), message_count: 1 }), true);
assert.deepEqual(
  visibleTaskSessions(
    [session(1), { ...session(2), message_count: 2 }],
    true,
  ).map((item) => item.session_id),
  ["session-2"],
);
assert.equal(visibleTaskSessions([session(1)], false).length, 1);

const sidebarSource = readFileSync(new URL("./ChatSessionSidebarNav.tsx", import.meta.url), "utf8");
assert.match(sidebarSource, /loadedLimitRef\.current/);
assert.match(sidebarSource, /listChatSessions\(loadedLimitRef\.current, 0\)/);
assert.match(sidebarSource, /listChatSessions\(CHAT_SESSION_PAGE_SIZE, loadedSessions\.length\)/);
assert.match(sidebarSource, /CHAT_SESSION_LIST_INVALIDATED_EVENT/);

console.log("chat session pagination helpers passed");
