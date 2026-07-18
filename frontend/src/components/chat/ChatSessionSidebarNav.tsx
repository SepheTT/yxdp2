"use client";

import { useEffect, useState, useCallback, useMemo, useRef } from "react";
import { useRouter, usePathname } from "next/navigation";
import Link from "next/link";
import {
  Check,
  Clock3,
  Loader2,
  Menu,
  MessageSquare,
  Pencil,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import {
  getFeatureFlagsResult,
  peekFeatureFlagsResult,
  listChatSessions,
  createChatSession,
  deleteChatSession,
  updateChatSession,
  type ChatSession,
} from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { toast } from "sonner";
import { dispatchChatSessionUpdated } from "@/components/chat/chat-session-events";
import {
  CHAT_SESSION_PAGE_SIZE,
  filterRecentChatSessionTitles,
  mergeChatSessionPages,
} from "@/components/chat/chat-session-list";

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

function getChatSessionHref(session: ChatSession): string {
  return `/chat/${session.session_id}`;
}

type Props = {
  activeSessionId?: string | null;
  activeSessionFallbackHref?: string;
  featureEnabled?: boolean;
};

export function ChatSessionSidebarNav({
  activeSessionId = null,
  activeSessionFallbackHref = "/chat",
  featureEnabled,
}: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const [enabled, setEnabled] = useState<boolean | null>(() => {
    if (typeof featureEnabled === "boolean") {
      return featureEnabled;
    }
    return peekFeatureFlagsResult()?.flags.chat ?? null;
  });
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [totalSessions, setTotalSessions] = useState(0);
  const loadedLimitRef = useRef(CHAT_SESSION_PAGE_SIZE);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [savingRenameId, setSavingRenameId] = useState<string | null>(null);

  const filteredSessions = useMemo(() => {
    return filterRecentChatSessionTitles(sessions, searchQuery);
  }, [sessions, searchQuery]);

  const loadSessions = useCallback(async () => {
    try {
      setLoading(true);
      const result = await listChatSessions(loadedLimitRef.current, 0);
      setSessions(result.items);
      setTotalSessions(result.total);
      loadedLimitRef.current = Math.max(CHAT_SESSION_PAGE_SIZE, result.items.length);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载会话列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const handleLoadMore = useCallback(async () => {
    if (loadingMore || sessions.length >= totalSessions) return;
    try {
      setLoadingMore(true);
      // Offset pagination can shift when sessions are reordered mid-request.
      // The next navigation/refresh re-fetches the whole loaded depth from zero;
      // a strict snapshot guarantee requires a future backend cursor contract.
      const result = await listChatSessions(CHAT_SESSION_PAGE_SIZE, sessions.length);
      setSessions((current) => {
        const merged = mergeChatSessionPages(current, result.items);
        loadedLimitRef.current = Math.max(CHAT_SESSION_PAGE_SIZE, merged.length);
        return merged;
      });
      setTotalSessions(result.total);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载更多会话失败");
    } finally {
      setLoadingMore(false);
    }
  }, [loadingMore, sessions.length, totalSessions]);

  useEffect(() => {
    if (typeof featureEnabled === "boolean") {
      setEnabled(featureEnabled);
      return;
    }

    let cancelled = false;
    getFeatureFlagsResult().then((result) => {
      if (cancelled) return;
      setEnabled(result.flags.chat);
    });

    return () => {
      cancelled = true;
    };
  }, [featureEnabled]);

  useEffect(() => {
    if (enabled !== true) return;
    loadSessions();
    const timer = setTimeout(() => loadSessions(), 3000);
    return () => clearTimeout(timer);
  }, [pathname, enabled, loadSessions]);

  useEffect(() => {
    setEditingSessionId(null);
    setEditingTitle("");
    setSavingRenameId(null);
  }, [pathname]);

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
      if (activeSessionId === sessionId || pathname.includes(sessionId)) {
        router.push(activeSessionFallbackHref);
      }
    },
    [activeSessionFallbackHref, activeSessionId, loadSessions, pathname, router]
  );

  const handleStartRename = useCallback((e: React.MouseEvent, session: ChatSession) => {
    e.preventDefault();
    e.stopPropagation();
    setEditingSessionId(session.session_id);
    setEditingTitle(session.title || "");
  }, []);

  const handleCancelRename = useCallback((e?: React.MouseEvent | React.KeyboardEvent) => {
    e?.preventDefault();
    e?.stopPropagation();
    if (savingRenameId) {
      return;
    }
    setEditingSessionId(null);
    setEditingTitle("");
  }, [savingRenameId]);

  const handleRename = useCallback(async (sessionId: string) => {
    const nextTitle = editingTitle.trim();
    const currentSession = sessions.find((session) => session.session_id === sessionId);

    if (!nextTitle) {
      toast.error("会话标题不能为空");
      return;
    }

    if (currentSession && nextTitle === currentSession.title.trim()) {
      setEditingSessionId(null);
      setEditingTitle("");
      return;
    }

    try {
      setSavingRenameId(sessionId);
      const updated = await updateChatSession(sessionId, { title: nextTitle });
      setSessions((prev) => {
        const merged = prev.map((session) => (
          session.session_id === sessionId ? { ...session, ...updated } : session
        ));
        return merged.sort((a, b) => {
          const aTime = new Date(a.updated_at).getTime();
          const bTime = new Date(b.updated_at).getTime();
          return bTime - aTime;
        });
      });
      dispatchChatSessionUpdated(updated);
      setEditingSessionId(null);
      setEditingTitle("");
      toast.success("会话已重命名");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重命名失败");
    } finally {
      setSavingRenameId(null);
    }
  }, [editingTitle, sessions]);

  if (enabled === null) {
    return null;
  }

  if (!enabled) {
    return null;
  }

  const sessionListContent = (
    <>
      <div className="bg-surface-raised px-4 py-4">
        <div className="space-y-4">
          <div className="space-y-2">
            <div className="space-y-1">
              <div className="text-base font-semibold text-foreground">会话列表</div>
              <p className="text-xs leading-5 text-muted-foreground">
                快速回到最近会话，继续检索、引用资料库内容，或让 AI 助手调用合适的能力。
              </p>
            </div>
          </div>

          <Button variant="default" className="w-full rounded-xl shadow-sm" onClick={handleNew}>
            <Plus className="size-4" />
            新建对话
          </Button>

          {sessions.length > 3 && (
            <div className="relative">
              <Search className="absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="搜索最近 50 条会话标题..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="h-9 rounded-xl border-transparent bg-background pl-9 text-[13px] shadow-sm focus-visible:ring-1"
              />
            </div>
          )}

        </div>
      </div>

      <ScrollArea className="flex-1 min-h-0">
        <div className="space-y-1.5 px-2.5 py-3">
          {loading && sessions.length === 0 && (
            <div className="space-y-1.5">
              {Array.from({ length: 6 }).map((_, index) => (
                <div
                  key={index}
                  className="h-[58px] animate-pulse rounded-2xl bg-surface-subtle/70"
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
              description="当前只搜索最近 50 条会话标题；更早会话仍可通过“加载更多”浏览。"
              action={
                <Button variant="outline" size="sm" onClick={() => setSearchQuery("")}>
                  清除搜索
                </Button>
              }
              className="px-4 py-10"
            />
          )}

          {filteredSessions.map((s) => {
            const isActive = s.session_id === activeSessionId || pathname.includes(s.session_id);
            const isEditing = editingSessionId === s.session_id;
            const isSaving = savingRenameId === s.session_id;
            const cardClassName = cn(
              "group relative block rounded-2xl px-3 py-2.5 no-underline transition-colors hover:bg-surface-subtle/80",
              isActive
                ? "bg-surface-subtle before:absolute before:inset-y-2 before:left-1 before:w-[3px] before:rounded-full before:bg-primary"
                : "bg-transparent",
            );
            const cardContent = (
              <div className="flex items-start gap-2.5">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      {isEditing ? (
                        <div className="space-y-1.5" onClick={(e) => e.stopPropagation()}>
                          <Input
                            value={editingTitle}
                            onChange={(e) => setEditingTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") {
                                e.preventDefault();
                                void handleRename(s.session_id);
                              } else if (e.key === "Escape") {
                                handleCancelRename(e);
                              }
                            }}
                            className="h-9 rounded-xl border-transparent bg-background text-sm shadow-sm focus-visible:ring-1"
                            placeholder="输入会话标题"
                            autoFocus
                            maxLength={80}
                            disabled={isSaving}
                          />
                          <div className="text-[11px] text-muted-foreground">
                            Enter 保存，Esc 取消
                          </div>
                        </div>
                      ) : (
                        <div
                          className="line-clamp-1 text-sm font-medium leading-5 text-foreground"
                          onDoubleClick={(e) => handleStartRename(e, s)}
                        >
                          {s.title}
                        </div>
                      )}
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
                        <span className="inline-flex items-center gap-1">
                          <Clock3 className="size-3" />
                          {formatSessionTime(s.last_message_at || s.updated_at)}
                        </span>
                      </div>
                    </div>

                    <div
                      className={cn(
                        "flex shrink-0 items-center gap-1 transition-opacity",
                        isEditing ? "opacity-100" : "opacity-0 group-hover:opacity-100 group-focus-within:opacity-100",
                      )}
                    >
                      {isEditing ? (
                        <>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-7 rounded-full text-muted-foreground"
                            onClick={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              void handleRename(s.session_id);
                            }}
                            title="保存"
                            disabled={isSaving}
                          >
                            {isSaving ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-7 rounded-full text-muted-foreground"
                            onClick={handleCancelRename}
                            title="取消"
                            disabled={isSaving}
                          >
                            <X className="size-3.5" />
                          </Button>
                        </>
                      ) : (
                        <>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-7 rounded-full text-muted-foreground"
                            onClick={(e) => handleStartRename(e, s)}
                            title="重命名"
                          >
                            <Pencil className="size-3.5" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="icon"
                            className="size-7 shrink-0 rounded-full text-muted-foreground"
                            onClick={(e) => handleDelete(e, s.session_id)}
                            title="删除"
                          >
                            <Trash2 className="size-3.5" />
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );

            if (isEditing) {
              return (
                <div key={s.session_id} className={cardClassName}>
                  {cardContent}
                </div>
              );
            }

            return (
              <Link
                key={s.session_id}
                href={getChatSessionHref(s)}
                onClick={() => setMobileOpen(false)}
                className={cardClassName}
              >
                {cardContent}
              </Link>
            );
          })}

          {sessions.length < totalSessions ? (
            <div className="px-1 py-3">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="w-full rounded-xl"
                onClick={() => void handleLoadMore()}
                disabled={loadingMore}
              >
                {loadingMore ? <Loader2 className="size-3.5 animate-spin" /> : null}
                加载更多（已加载 {sessions.length} / {totalSessions}）
              </Button>
            </div>
          ) : null}
        </div>
      </ScrollArea>

      <div className="bg-surface-raised px-4 py-3 text-xs leading-5 text-muted-foreground">
        共 {totalSessions} 条会话；标题搜索仅覆盖最近 50 条。会话会保留附件、资料引用、模型和能力调用记录。
      </div>
    </>
  );

  return (
    <>
      <div className="hidden w-[256px] min-w-[256px] flex-col border-r border-border-faint bg-surface-subtle md:flex">
        {sessionListContent}
      </div>

      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <div className="absolute left-3 top-3 z-20 md:hidden">
          <SheetTrigger asChild>
            <Button variant="ghost" size="icon" className="h-8 w-8 rounded-sm bg-surface shadow-sm">
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Menu className="h-5 w-5" />}
            </Button>
          </SheetTrigger>
        </div>
        <SheetContent side="left" className="w-[256px] p-0 flex flex-col">
          <SheetHeader className="sr-only">
            <SheetTitle>会话列表</SheetTitle>
          </SheetHeader>
          {sessionListContent}
        </SheetContent>
      </Sheet>
    </>
  );
}

export default ChatSessionSidebarNav;
