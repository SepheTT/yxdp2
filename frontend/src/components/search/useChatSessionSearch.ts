"use client";

import { useCallback, useEffect, useState } from "react";
import { CHAT_SESSION_LIST_INVALIDATED_EVENT, CHAT_SESSION_UPDATED_EVENT } from "@/components/chat/chat-session-events";
import { chatSearchErrorMessage } from "./chat-search-result";
import { useAuth } from "@/lib/auth-context";
import { listChatSessions, type ChatSession } from "@/lib/api";

export function useChatSessionSearch(query: string, enabled = true) {
  const { user } = useAuth();
  const [state, setState] = useState<{ items: ChatSession[]; loading: boolean; error: string | null }>({ items: [], loading: false, error: null });
  const [revision, setRevision] = useState(0);
  const retry = useCallback(() => setRevision(value => value + 1), []);
  useEffect(() => {
    if (!enabled || !query.trim()) return;
    window.addEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, retry);
    window.addEventListener(CHAT_SESSION_UPDATED_EVENT, retry);
    return () => {
      window.removeEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, retry);
      window.removeEventListener(CHAT_SESSION_UPDATED_EVENT, retry);
    };
  }, [enabled, query, retry]);
  useEffect(() => {
    if (!enabled || !query.trim()) {
      setState({ items: [], loading: false, error: null });
      return;
    }
    let active = true;
    setState({ items: [], loading: true, error: null });
    const timer = window.setTimeout(() => {
      void listChatSessions(50, 0, query.trim()).then(result => {
        if (active) setState({ items: result.items, loading: false, error: null });
      }).catch(error => {
        if (active) setState({ items: [], loading: false, error: chatSearchErrorMessage(error) });
      });
    }, 250);
    return () => { active = false; window.clearTimeout(timer); };
  }, [query, enabled, revision, user?.user_id]);
  return { ...state, retry };
}
