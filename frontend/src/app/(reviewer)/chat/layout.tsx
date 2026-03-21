"use client";

import { useEffect, useState, useCallback, useMemo } from "react";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import { Bell, Menu, Search, Trash2 } from "lucide-react";
import {
  getFeatureFlags,
  listChatSessions,
  createChatSession,
  deleteChatSession,
  type ChatSession,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SidebarTrigger } from "@/components/ui/sidebar";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");

  const filteredSessions = useMemo(() => {
    if (!searchQuery.trim()) return sessions;
    const q = searchQuery.trim().toLowerCase();
    return sessions.filter((s) => s.title.toLowerCase().includes(q));
  }, [sessions, searchQuery]);

  const loadSessions = useCallback(async () => {
    try {
      setLoading(true);
      const result = await listChatSessions();
      setSessions(result.items);
    } finally {
      setLoading(false);
    }
  }, []);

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
  }, [loadSessions]);

  // Refresh session list when pathname changes and periodically for auto-generated titles
  useEffect(() => {
    if (!enabled) return;
    loadSessions();
    const timer = setTimeout(() => loadSessions(), 3000);
    return () => clearTimeout(timer);
  }, [pathname, enabled, loadSessions]);

  const handleNew = useCallback(async () => {
    const session = await createChatSession();
    await loadSessions();
    setMobileOpen(false);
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
    return <div className="flex items-center justify-center h-full text-muted-foreground">加载中...</div>;
  }
  if (!enabled) {
    return <div className="flex items-center justify-center h-full text-muted-foreground">Chat 功能未启用</div>;
  }

  // Shared session list content (reused in desktop sidebar and mobile sheet)
  const sessionListContent = (
    <>
      <div className="p-3 pb-2 flex flex-col gap-2">
        <Button variant="default" className="w-full" onClick={handleNew}>
          + 新建对话
        </Button>
        {sessions.length > 3 && (
          <div className="relative">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              placeholder="搜索会话..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="h-8 pl-8 text-[13px]"
            />
          </div>
        )}
      </div>
      <ScrollArea className="flex-1">
        <div className="px-2 py-1">
          {loading && sessions.length === 0 && (
            <div className="p-4 text-muted-foreground text-[13px]">加载中...</div>
          )}
          {filteredSessions.length === 0 && sessions.length > 0 && searchQuery.trim() && (
            <div className="p-4 text-muted-foreground text-[13px] text-center">无匹配会话</div>
          )}
          {filteredSessions.map((s) => {
            const isActive = pathname.includes(s.session_id);
            return (
              <Link
                key={s.session_id}
                href={`/chat/${s.session_id}`}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center justify-between px-3 py-2.5 rounded-lg no-underline text-[13px] mb-0.5 transition-colors group ${
                  isActive
                    ? "bg-[rgba(0,0,0,0.04)] text-foreground"
                    : "text-muted-foreground hover:bg-[rgba(0,0,0,0.02)]"
                }${s.session_type === "scheduled_notify" ? " border-l-2 border-amber-400" : ""}`}
              >
                <span className="overflow-hidden text-ellipsis whitespace-nowrap flex-1">
                  {s.session_type === "scheduled_notify" && (
                    <Bell className="inline-block size-3 mr-1 text-amber-500" />
                  )}
                  {s.title}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-5 w-5 p-0 text-muted-foreground opacity-0 group-hover:opacity-60 hover:!opacity-100 shrink-0"
                  onClick={(e) => handleDelete(e, s.session_id)}
                  title="删除"
                >
                  <Trash2 className="size-3" />
                </Button>
              </Link>
            );
          })}
        </div>
      </ScrollArea>
    </>
  );

  return (
    <div className="flex h-full overflow-hidden">
      {/* Desktop sidebar (hidden on mobile) */}
      <div className="hidden md:flex w-[280px] min-w-[280px] border-r border-border flex-col bg-card">
        {sessionListContent}
      </div>

      {/* Mobile: hamburger + sheet drawer */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <div className="md:hidden absolute top-3 left-3 z-20 flex items-center gap-2">
          <SidebarTrigger className="h-8 w-8" />
          <SheetTrigger asChild>
            <Button variant="ghost" size="icon" className="h-8 w-8">
              <Menu className="h-5 w-5" />
            </Button>
          </SheetTrigger>
        </div>
        <SheetContent side="left" className="w-[280px] p-0 flex flex-col">
          <SheetHeader className="sr-only">
            <SheetTitle>会话列表</SheetTitle>
          </SheetHeader>
          {sessionListContent}
        </SheetContent>
      </Sheet>

      {/* Right content */}
      <div className="flex-1 overflow-hidden flex flex-col">
        {children}
      </div>
    </div>
  );
}
