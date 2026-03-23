"use client";

import { useEffect, useState, useCallback, useMemo } from "react";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import {
  Bell,
  Clock3,
  Loader2,
  Menu,
  MessageSquare,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import {
  getFeatureFlags,
  listChatSessions,
  createChatSession,
  deleteChatSession,
  type ChatSession,
} from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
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
import { cn } from "@/lib/utils";

function formatSessionTime(value?: string | null): string {
  if (!value) {
    return "刚刚创建";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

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
      if (!window.confirm("确定要删除这个会话吗？")) return;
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
      <div className="border-b border-border/80 bg-[linear-gradient(180deg,rgba(15,118,110,0.07),rgba(15,23,42,0.01))] px-4 py-4">
        <div className="space-y-4">
          <div className="space-y-2">
            <div className="inline-flex items-center gap-2 rounded-full border border-border bg-background/80 px-3 py-1 text-[11px] font-medium text-muted-foreground">
              <MessageSquare className="size-3.5 text-primary" />
              AI 对话
            </div>
            <div className="space-y-1">
              <div className="text-base font-semibold text-foreground">会话列表</div>
              <p className="text-xs leading-5 text-muted-foreground">
                快速回到最近会话，并继续检索、插入技能提示词或引用资料库内容。
              </p>
            </div>
          </div>

          <Button variant="default" className="w-full" onClick={handleNew}>
            <Plus className="size-4" />
            新建对话
          </Button>

          {sessions.length > 3 && (
            <div className="relative">
              <Search className="absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="搜索会话标题..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="h-9 rounded-xl border-border/80 bg-background/80 pl-9 text-[13px]"
              />
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <Badge variant="secondary">会话数 {sessions.length}</Badge>
            <Badge variant="secondary">
              {sessions.filter((session) => session.session_type === "scheduled_notify").length} 个定时通知
            </Badge>
          </div>
        </div>
      </div>

      <ScrollArea className="flex-1 min-h-0">
        <div className="space-y-3 px-3 py-3">
          {loading && sessions.length === 0 && (
            <div className="space-y-2">
              {Array.from({ length: 6 }).map((_, index) => (
                <div
                  key={index}
                  className="h-[74px] animate-pulse rounded-[12px] border border-border/70 bg-muted/40"
                />
              ))}
            </div>
          )}

          {!loading && sessions.length === 0 && (
            <EmptyState
              icon={<MessageSquare className="size-10" />}
              title="还没有会话"
              description="创建首个对话后，这里会展示最近的会话标题、更新时间和消息数。"
              action={
                <Button size="sm" onClick={handleNew}>
                  <Plus className="size-4" />
                  新建对话
                </Button>
              }
              className="px-4 py-10"
            />
          )}

          {filteredSessions.length === 0 && sessions.length > 0 && searchQuery.trim() && (
            <EmptyState
              icon={<Search className="size-10" />}
              title="没有匹配的会话"
              description="试试缩短关键词，或者直接新建一个对话。"
              action={
                <Button variant="outline" size="sm" onClick={() => setSearchQuery("")}>
                  清除搜索
                </Button>
              }
              className="px-4 py-10"
            />
          )}

          {filteredSessions.map((s) => {
            const isActive = pathname.includes(s.session_id);
            return (
              <Link
                key={s.session_id}
                href={`/chat/${s.session_id}`}
                onClick={() => setMobileOpen(false)}
                className={cn(
                  "group block rounded-[12px] border p-3 no-underline shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/20 hover:bg-card hover:shadow-md",
                  isActive
                    ? "border-primary/30 bg-primary/5 shadow-[0_10px_30px_rgba(15,118,110,0.08)]"
                    : "border-border/70 bg-card/70",
                )}
              >
                <div className="flex items-start gap-3">
                  <div
                    className={cn(
                      "mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-2xl border text-muted-foreground",
                      s.session_type === "scheduled_notify"
                        ? "border-amber-300 bg-amber-50 text-amber-600"
                        : "border-border bg-muted/60",
                    )}
                  >
                    {s.session_type === "scheduled_notify" ? (
                      <Bell className="size-4" />
                    ) : (
                      <MessageSquare className="size-4" />
                    )}
                  </div>

                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1">
                        <div className="line-clamp-2 text-sm font-medium leading-5 text-foreground">
                          {s.title}
                        </div>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                          <span className="inline-flex items-center gap-1">
                            <Clock3 className="size-3" />
                            {formatSessionTime(s.last_message_at || s.updated_at)}
                          </span>
                          <span>{s.message_count} 条消息</span>
                        </div>
                      </div>

                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-7 shrink-0 rounded-full text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100"
                        onClick={(e) => handleDelete(e, s.session_id)}
                        title="删除"
                      >
                        <Trash2 className="size-3.5" />
                      </Button>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {s.session_type === "scheduled_notify" ? (
                        <Badge variant="warning">定时通知</Badge>
                      ) : (
                        <Badge variant="secondary">标准会话</Badge>
                      )}
                      {s.model_name ? (
                        <Badge variant="outline" className="max-w-[120px] truncate">
                          {s.model_name}
                        </Badge>
                      ) : null}
                    </div>
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      </ScrollArea>

      <div className="border-t border-border/80 px-4 py-3 text-xs leading-5 text-muted-foreground">
        会话保留附件上传、资料引用、模型切换和技能提示词插入能力。
      </div>
    </>
  );

  const contentShell = (
    <>
      {sessionListContent}
    </>
  );

  return (
    <div className="flex h-full overflow-hidden bg-background">
      <div className="hidden md:flex w-[320px] min-w-[320px] flex-col border-r border-border/80 bg-card/80 backdrop-blur">
        {contentShell}
      </div>

      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <div className="md:hidden absolute top-3 left-3 z-20 flex items-center gap-2">
          <SidebarTrigger className="h-8 w-8" />
          <SheetTrigger asChild>
            <Button variant="ghost" size="icon" className="h-8 w-8 rounded-full bg-background/90 shadow-sm">
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Menu className="h-5 w-5" />}
            </Button>
          </SheetTrigger>
        </div>
        <SheetContent side="left" className="w-[320px] p-0 flex flex-col">
          <SheetHeader className="sr-only">
            <SheetTitle>会话列表</SheetTitle>
          </SheetHeader>
          {contentShell}
        </SheetContent>
      </Sheet>

      <div className="flex-1 overflow-hidden flex flex-col">
        {children}
      </div>
    </div>
  );
}
