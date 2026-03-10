"use client";

import { useEffect, useState, useCallback } from "react";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import {
  getFeatureFlags,
  listChatSessions,
  createChatSession,
  deleteChatSession,
  type ChatSession,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SidebarTrigger } from "@/components/ui/sidebar";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getFeatureFlags()
      .then((flags) => {
        setEnabled(flags.chat);
        if (!flags.chat) return;
        loadSessions();
      })
      .catch(() => {
        setEnabled(false);
      });
  }, []);

  const loadSessions = useCallback(async () => {
    try {
      setLoading(true);
      const result = await listChatSessions();
      setSessions(result.items);
    } finally {
      setLoading(false);
    }
  }, []);

  const handleNew = useCallback(async () => {
    const session = await createChatSession();
    await loadSessions();
    router.push(`/chat/${session.session_id}`);
  }, [loadSessions, router]);

  const handleDelete = useCallback(
    async (e: React.MouseEvent, sessionId: string) => {
      e.preventDefault();
      e.stopPropagation();
      await deleteChatSession(sessionId);
      await loadSessions();
      if (pathname.includes(sessionId)) {
        router.push("/chat");
      }
    },
    [loadSessions, pathname, router]
  );

  if (enabled === null) {
    return <div className="flex items-center justify-center h-full text-zinc-400">加载中...</div>;
  }
  if (!enabled) {
    return <div className="flex items-center justify-center h-full text-zinc-400">Chat 功能未启用</div>;
  }

  return (
    <div style={{ display: "flex", height: "100%", overflow: "hidden" }}>
      {/* Left sidebar */}
      <div
        style={{
          width: 280,
          minWidth: 280,
          borderRight: "1px solid rgba(0,0,0,0.08)",
          display: "flex",
          flexDirection: "column",
          background: "#fafaf8",
        }}
      >
        <div className="md:hidden" style={{ padding: "12px 12px 0" }}>
          <SidebarTrigger className="h-8 w-8" />
        </div>
        <div style={{ padding: "16px 12px 8px" }}>
          <Button
            variant="default"
            className="w-full"
            onClick={handleNew}
          >
            + 新建对话
          </Button>
        </div>
        <ScrollArea className="flex-1">
          <div style={{ padding: "4px 8px" }}>
            {loading && sessions.length === 0 && (
              <div style={{ padding: 16, color: "#9a9a95", fontSize: 13 }}>加载中...</div>
            )}
            {sessions.map((s) => {
              const isActive = pathname.includes(s.session_id);
              return (
                <Link
                  key={s.session_id}
                  href={`/chat/${s.session_id}`}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    padding: "10px 12px",
                    borderRadius: 8,
                    textDecoration: "none",
                    color: isActive ? "#1a1a18" : "#6b6b65",
                    background: isActive ? "rgba(174, 86, 48, 0.08)" : "transparent",
                    fontSize: 13,
                    marginBottom: 2,
                    transition: "background 0.15s",
                  }}
                >
                  <span
                    style={{
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                      flex: 1,
                    }}
                  >
                    {s.title}
                  </span>
                  <button
                    onClick={(e) => handleDelete(e, s.session_id)}
                    style={{
                      border: "none",
                      background: "none",
                      cursor: "pointer",
                      color: "#9a9a95",
                      padding: "2px 4px",
                      borderRadius: 4,
                      fontSize: 12,
                      opacity: 0.6,
                      flexShrink: 0,
                    }}
                    title="删除"
                  >
                    ×
                  </button>
                </Link>
              );
            })}
          </div>
        </ScrollArea>
      </div>

      {/* Right content */}
      <div style={{ flex: 1, overflow: "hidden", display: "flex", flexDirection: "column" }}>
        {children}
      </div>
    </div>
  );
}
