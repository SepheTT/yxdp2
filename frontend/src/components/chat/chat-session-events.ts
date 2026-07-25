import type { ChatSession } from "@/lib/api";

export const CHAT_SESSION_UPDATED_EVENT = "app:chat-session-updated";
export const CHAT_SESSION_LIST_INVALIDATED_EVENT = "app:chat-session-list-invalidated";

export function dispatchChatSessionUpdated(session: ChatSession) {
  if (typeof window === "undefined") {
    return;
  }

  window.dispatchEvent(
    new CustomEvent<ChatSession>(CHAT_SESSION_UPDATED_EVENT, {
      detail: session,
    }),
  );
}

export function dispatchChatSessionListInvalidated() {
  if (typeof window === "undefined") {
    return;
  }

  window.dispatchEvent(new Event(CHAT_SESSION_LIST_INVALIDATED_EVENT));
}
