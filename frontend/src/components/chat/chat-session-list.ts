import type { ChatSession } from "@/lib/api";

export const CHAT_SESSION_PAGE_SIZE = 50;

export function isVisibleTaskSession(session: ChatSession): boolean {
  return session.message_count > 0;
}

export function visibleTaskSessions(
  sessions: ChatSession[],
  showOnlyPersistedTasks: boolean,
): ChatSession[] {
  return showOnlyPersistedTasks
    ? sessions.filter(isVisibleTaskSession)
    : sessions;
}

function sessionTime(session: ChatSession): number {
  return new Date(session.last_message_at || session.updated_at).getTime() || 0;
}

export function mergeChatSessionPages(
  current: ChatSession[],
  incoming: ChatSession[],
): ChatSession[] {
  const byId = new Map(current.map((session) => [session.session_id, session]));
  for (const session of incoming) {
    byId.set(session.session_id, { ...byId.get(session.session_id), ...session });
  }
  return [...byId.values()].sort((a, b) => sessionTime(b) - sessionTime(a));
}

export function filterRecentChatSessionTitles(
  sessions: ChatSession[],
  query: string,
): ChatSession[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return sessions;
  return sessions
    .slice(0, CHAT_SESSION_PAGE_SIZE)
    .filter((session) => session.title.toLowerCase().includes(normalized));
}

export function isChatSessionSearchLimited(
  query: string,
  totalSessions: number,
): boolean {
  return query.trim().length > 0 && totalSessions > CHAT_SESSION_PAGE_SIZE;
}
