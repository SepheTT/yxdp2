import type { ChatSession } from "@/lib/api";

export const CHAT_SESSION_UPDATED_EVENT = "app:chat-session-updated";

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
