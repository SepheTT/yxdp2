"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Check,
  Clock3,
  Loader2,
  Menu,
  MessageSquare,
  MoreHorizontal,
  Pencil,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import {
  clearChatSessions,
  deleteChatSession,
  getChatLifecycleOperation,
  getFeatureFlagsResult,
  listChatSessions,
  peekFeatureFlagsResult,
  updateChatSession,
  type ChatSession,
} from "@/lib/api";
import {
  CHAT_SESSION_LIST_INVALIDATED_EVENT,
  dispatchChatSessionUpdated,
} from "@/components/chat/chat-session-events";
import {
  CHAT_SESSION_PAGE_SIZE,
  mergeChatSessionPages,
  visibleTaskSessions,
} from "@/components/chat/chat-session-list";
import { ChatSearchMatch, SearchHighlight, getChatSearchHref } from "@/components/search/chat-search-result";
import { useChatSessionSearch } from "@/components/search/useChatSessionSearch";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { toast } from "sonner";

function formatSessionTime(value?: string | null): string {
  if (!value) return "刚刚";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function getChatSessionHref(session: ChatSession): string {
  return getChatSearchHref(session);
}

type ChatSessionListContentProps = {
  sessions: ChatSession[];
  filteredSessions: ChatSession[];
  loadedSessionCount: number;
  rawTotal: number;
  activeSessionId: string | null;
  pathname: string;
  loading: boolean;
  loadingMore: boolean;
  searchLoading?: boolean;
  searchError?: string | null;
  onSearchRetry?: () => void;
  searchQuery: string;
  editingSessionId: string | null;
  editingTitle: string;
  savingRenameId: string | null;
  clearingAll: boolean;
  embedded?: boolean;
  onNew: () => void;
  onSearchChange: (value: string) => void;
  onLoadMore: () => void;
  onNavigate: (event: React.MouseEvent<HTMLAnchorElement>) => void;
  onStartRename: (event: React.MouseEvent, session: ChatSession) => void;
  onEditingTitleChange: (value: string) => void;
  onCancelRename: (event?: React.MouseEvent | React.KeyboardEvent) => void;
  onRename: (sessionId: string) => void;
  onDelete: (event: React.MouseEvent, sessionId: string) => void;
  onRequestClearAll: () => void;
};

export function ChatSessionListContent({
  sessions,
  filteredSessions,
  loadedSessionCount,
  rawTotal,
  activeSessionId,
  pathname,
  loading,
  loadingMore,
  searchLoading = false,
  searchError = null,
  onSearchRetry,
  searchQuery,
  editingSessionId,
  editingTitle,
  savingRenameId,
  clearingAll,
  embedded = false,
  onNew,
  onSearchChange,
  onLoadMore,
  onNavigate,
  onStartRename,
  onEditingTitleChange,
  onCancelRename,
  onRename,
  onDelete,
  onRequestClearAll,
}: ChatSessionListContentProps) {

  return (
    <div className={cn(
      "flex h-full min-h-0 flex-col",
      embedded && "text-sidebar-foreground [&_.border-border]:border-sidebar-border [&_.border-faint]:border-sidebar-border [&_.bg-background]:bg-sidebar-accent [&_.bg-surface-raised]:bg-sidebar-accent [&_.bg-surface-subtle]:bg-sidebar-accent [&_.text-foreground]:text-sidebar-accent-foreground [&_.text-muted-foreground]:text-sidebar-foreground",
    )}>
      <div className={cn(
        "space-y-2.5 px-3 pb-2 pt-3",
        embedded && "border-t border-sidebar-border",
      )}>
        {!embedded ? (
          <Button
            variant="default"
            className="h-9 w-full justify-start rounded-xl px-3 shadow-sm"
            onClick={onNew}
          >
            <Plus className="size-4" aria-hidden="true" />
            新建任务
          </Button>
        ) : null}

        <div>
          <div className={cn(
            "relative",
            embedded && "border-b border-sidebar-border focus-within:border-sidebar-primary",
          )}>
            <Search
              className={cn(
                "absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground",
                embedded && "text-sidebar-foreground",
              )}
              aria-hidden="true"
            />
            <Input
              type="search"
              aria-label="搜索任务"
              placeholder="搜索任务"
              value={searchQuery}
              onChange={(event) => onSearchChange(event.target.value)}
              className={cn(
                "h-9 rounded-xl border-transparent bg-background pl-9 text-[13px] shadow-sm focus-visible:ring-1",
                embedded && "rounded-none border-0 bg-transparent text-sidebar-accent-foreground shadow-none focus-visible:ring-0",
              )}
            />
          </div>
          {searchQuery.trim() ? <p className="mt-2 text-[10px] text-muted-foreground" role="status">
            {searchLoading ? "正在搜索…" : "搜索全部可见任务的标题和消息，最多显示 50 条。"}
          </p> : null}
          {searchError ? <div role="alert" className="mt-2 text-xs text-red-600">
            {searchError}<Button variant="ghost" size="sm" onClick={onSearchRetry}>重试搜索</Button>
          </div> : null}
        </div>
      </div>

      <div className="flex items-center justify-between px-3 pb-1 pl-4 pt-2 text-[12px] font-[450] text-muted-foreground">
        {/* 合并取舍：样式与「会话记录」文案按本地 UI v2；搜索时显示结果条数是上游新增的行为，保留。 */}
        <span>{searchQuery.trim() ? `搜索结果（${filteredSessions.length}）` : "会话记录"}</span>
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className={cn(
                "size-7 rounded-full",
                embedded &&
                  "text-sidebar-foreground hover:!bg-sidebar-accent hover:!text-sidebar-accent-foreground",
              )}
              aria-label="最近任务操作"
            >
              {clearingAll ? (
                <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
              ) : (
                <MoreHorizontal className="size-3.5" aria-hidden="true" />
              )}
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-44">
            <DropdownMenuItem
              onSelect={onRequestClearAll}
              disabled={rawTotal === 0 || clearingAll}
              className="whitespace-nowrap text-red-600 focus:bg-red-50 focus:text-red-600"
            >
              <Trash2 aria-hidden="true" />
              清空最近任务
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      {/* UI v2：标题下加一条细分隔线（与 /portal 新设计同款：0.5px / rgba(113,141,184,.18)） */}
      <div className="mx-3.5 mb-1.5 h-[0.5px] bg-[rgba(113,141,184,.18)]" aria-hidden="true" />

      <ScrollArea className="min-h-0 min-w-0 flex-1 [&_[data-slot=scroll-area-viewport]>div]:!block [&_[data-slot=scroll-area-viewport]>div]:!w-full">
        <div className="w-full min-w-0 space-y-0.5 px-2 py-1.5">
          {loading && sessions.length === 0 ? (
            <div className="space-y-1">
              {Array.from({ length: 6 }).map((_, index) => (
                <div
                  key={index}
                  className="h-[52px] animate-pulse rounded-xl bg-surface-subtle/70"
                />
              ))}
            </div>
          ) : null}

          {!loading && !searchQuery.trim() && sessions.length === 0 ? (
            <EmptyState
              icon={<MessageSquare className="size-8" />}
              title="还没有任务"
              description="发送第一条消息后，任务会出现在这里。"
              className="px-3 py-10"
            />
          ) : null}

          {!searchLoading && !searchError && filteredSessions.length === 0 && searchQuery.trim() ? (
            <EmptyState
              icon={<Search className="size-8" />}
              title="没有匹配的任务"
              description="换个关键词，或清除搜索。"
              action={
                <Button variant="outline" size="sm" onClick={() => onSearchChange("")}>
                  清除搜索
                </Button>
              }
              className="px-3 py-10"
            />
          ) : null}

          {filteredSessions.map((session) => {
            const isActive =
              session.session_id === activeSessionId ||
              pathname.includes(session.session_id);
            const isEditing = editingSessionId === session.session_id;
            const isSaving = savingRenameId === session.session_id;
            const rowClassName = cn(
              // UI v2：整块渐变药丸选中态（原来是"左侧 2px 竖条"），悬停浅蓝
              "group relative block rounded-[12px] px-3 py-2 no-underline transition-colors",
              embedded ? "hover:!bg-sidebar-accent" : "hover:bg-surface-subtle",
              isActive
                ? cn(
                    embedded
                      ? "bg-[linear-gradient(100deg,rgba(216,230,255,.84),rgba(235,238,255,.68))] text-sidebar-accent-foreground"
                      : "bg-surface-subtle",
                    "font-[550]",
                  )
                : "bg-transparent",
            );

            const rowContent = (
              <div className="flex min-w-0 items-start gap-2">
                <div className="min-w-0 flex-1">
                  {isEditing ? (
                    <div className="space-y-1" onClick={(event) => event.stopPropagation()}>
                      <Input
                        value={editingTitle}
                        onChange={(event) => onEditingTitleChange(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            onRename(session.session_id);
                          } else if (event.key === "Escape") {
                            onCancelRename(event);
                          }
                        }}
                        aria-label={`重命名 ${session.title}`}
                        className="h-8 rounded-lg border-border bg-background text-sm shadow-sm focus-visible:ring-1"
                        autoFocus
                        maxLength={80}
                        disabled={isSaving}
                      />
                      <div className="text-[10px] text-muted-foreground">Enter 保存，Esc 取消</div>
                    </div>
                  ) : (
                    <div
                      className={cn(
                        "line-clamp-1 text-[13px] font-medium leading-5",
                        embedded ? "text-sidebar-accent-foreground" : "text-foreground",
                      )}
                      onDoubleClick={(event) => onStartRename(event, session)}
                    >
                      <SearchHighlight text={session.title} query={searchQuery} />
                    </div>
                  )}
                  {!isEditing && searchQuery.trim() ? <ChatSearchMatch session={session} query={searchQuery} /> : null}
                  {!isEditing && !searchQuery.trim() ? (
                    <div
                      className={cn(
                        "mt-0.5 flex items-center gap-1 text-[10px]",
                        embedded ? "text-sidebar-foreground" : "text-muted-foreground",
                      )}
                    >
                      <Clock3 className="size-3" aria-hidden="true" />
                      {formatSessionTime(session.last_message_at || session.updated_at)}
                    </div>
                  ) : null}
                </div>

                <div className="flex shrink-0 items-center gap-0.5">
                  {isEditing ? (
                    <>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-7 rounded-full text-muted-foreground"
                        onClick={(event) => {
                          event.preventDefault();
                          event.stopPropagation();
                          onRename(session.session_id);
                        }}
                        aria-label={`保存 ${session.title}`}
                        disabled={isSaving}
                      >
                        {isSaving ? (
                          <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                        ) : (
                          <Check className="size-3.5" aria-hidden="true" />
                        )}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        className="size-7 rounded-full text-muted-foreground"
                        onClick={onCancelRename}
                        aria-label={`取消重命名 ${session.title}`}
                        disabled={isSaving}
                      >
                        <X className="size-3.5" aria-hidden="true" />
                      </Button>
                    </>
                  ) : (
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="size-7 rounded-full text-muted-foreground"
                          onClick={(event) => {
                            event.preventDefault();
                            event.stopPropagation();
                          }}
                          aria-label={`任务操作 ${session.title}`}
                        >
                          <MoreHorizontal className="size-3.5" aria-hidden="true" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="w-32">
                        <DropdownMenuItem
                          onClick={(event) => onStartRename(event, session)}
                          aria-label={`重命名 ${session.title}`}
                        >
                          <Pencil aria-hidden="true" />
                          重命名
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={(event) => onDelete(event, session.session_id)}
                          aria-label={`删除 ${session.title}`}
                          className="text-red-600 focus:bg-red-50 focus:text-red-600"
                        >
                          <Trash2 aria-hidden="true" />
                          删除
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                </div>
              </div>
            );

            if (isEditing) {
              return (
                <div key={session.session_id} className={rowClassName}>
                  {rowContent}
                </div>
              );
            }

            return (
              <Link
                key={session.session_id}
                href={getChatSessionHref(session)}
                onClick={onNavigate}
                className={rowClassName}
              >
                {rowContent}
              </Link>
            );
          })}

          {!searchQuery.trim() && loadedSessionCount < rawTotal ? (
            <div className="px-1 py-3">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className={cn(
                  "w-full rounded-lg text-xs text-muted-foreground",
                  embedded &&
                    "text-sidebar-foreground hover:!bg-sidebar-accent hover:!text-sidebar-accent-foreground",
                )}
                onClick={onLoadMore}
                disabled={loadingMore}
              >
                {loadingMore ? (
                  <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />
                ) : null}
                加载更多
              </Button>
            </div>
          ) : null}
        </div>
      </ScrollArea>
    </div>
  );
}

type Props = {
  activeSessionId?: string | null;
  activeSessionFallbackHref?: string;
  featureEnabled?: boolean;
  embedded?: boolean;
  showOnlyPersistedTasks?: boolean;
};

export function ChatSessionSidebarNav({
  activeSessionId = null,
  activeSessionFallbackHref = "/chat",
  featureEnabled,
  embedded = false,
  showOnlyPersistedTasks = false,
}: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const [enabled, setEnabled] = useState<boolean | null>(() => {
    if (typeof featureEnabled === "boolean") return featureEnabled;
    return peekFeatureFlagsResult()?.flags.chat ?? null;
  });
  const [loadedSessions, setLoadedSessions] = useState<ChatSession[]>([]);
  const [rawTotal, setRawTotal] = useState(0);
  const loadedLimitRef = useRef(CHAT_SESSION_PAGE_SIZE);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [savingRenameId, setSavingRenameId] = useState<string | null>(null);
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [clearingAll, setClearingAll] = useState(false);

  const taskSessions = useMemo(
    () => visibleTaskSessions(loadedSessions, showOnlyPersistedTasks),
    [loadedSessions, showOnlyPersistedTasks],
  );
  const search = useChatSessionSearch(searchQuery, enabled === true);
  const filteredSessions = searchQuery.trim() ? search.items : taskSessions;

  const loadSessions = useCallback(async () => {
    try {
      setLoading(true);
      const result = await listChatSessions(loadedLimitRef.current, 0);
      setLoadedSessions(result.items);
      setRawTotal(result.total);
      loadedLimitRef.current = Math.max(CHAT_SESSION_PAGE_SIZE, result.items.length);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载会话列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  const handleLoadMore = useCallback(async () => {
    if (loadingMore || loadedSessions.length >= rawTotal) return;
    try {
      setLoadingMore(true);
      const result = await listChatSessions(CHAT_SESSION_PAGE_SIZE, loadedSessions.length);
      setLoadedSessions((current) => {
        const merged = mergeChatSessionPages(current, result.items);
        loadedLimitRef.current = Math.max(CHAT_SESSION_PAGE_SIZE, merged.length);
        return merged;
      });
      setRawTotal(result.total);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载更多会话失败");
    } finally {
      setLoadingMore(false);
    }
  }, [loadedSessions.length, loadingMore, rawTotal]);

  useEffect(() => {
    if (typeof featureEnabled === "boolean") {
      setEnabled(featureEnabled);
      return;
    }

    let cancelled = false;
    void getFeatureFlagsResult().then((result) => {
      if (!cancelled) setEnabled(result.flags.chat);
    });
    return () => {
      cancelled = true;
    };
  }, [featureEnabled]);

  useEffect(() => {
    if (enabled !== true) return;
    void loadSessions();
    const timer = setTimeout(() => void loadSessions(), 3000);
    return () => clearTimeout(timer);
  }, [pathname, enabled, loadSessions]);

  useEffect(() => {
    if (enabled !== true) return;
    const handleInvalidated = () => {
      void loadSessions();
    };
    window.addEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, handleInvalidated);
    return () => {
      window.removeEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, handleInvalidated);
    };
  }, [enabled, loadSessions]);

  useEffect(() => {
    setEditingSessionId(null);
    setEditingTitle("");
    setSavingRenameId(null);
  }, [pathname]);

  const handleNew = useCallback(() => {
    setMobileOpen(false);
    router.push("/chat");
  }, [router]);

  const handleDelete = useCallback(
    async (event: React.MouseEvent, sessionId: string) => {
      event.preventDefault();
      event.stopPropagation();
      if (!window.confirm("确定要删除这个会话吗？")) return;
      try {
        const operation = await deleteChatSession(sessionId);
        if (operation) {
          setLoadedSessions((current) => current.filter((session) => session.session_id !== sessionId));
          void (async () => {
            for (let attempt = 0; attempt < 120; attempt += 1) {
              const current = await getChatLifecycleOperation(sessionId, operation.operation_id);
              if (current.state === "succeeded") return;
              if (current.state === "lifecycle_failed") {
                await loadSessions();
                search.retry();
                toast.error(current.error_code || "删除会话失败");
                return;
              }
              await new Promise((resolve) => window.setTimeout(resolve, 500));
            }
            await loadSessions();
            search.retry();
            toast.error("删除仍在进行，请稍后重试");
          })();
        }
        await loadSessions();
        search.retry();
        if (activeSessionId === sessionId || pathname.includes(sessionId)) {
          router.push(activeSessionFallbackHref);
        }
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "删除会话失败");
      }
    },
    [activeSessionFallbackHref, activeSessionId, loadSessions, pathname, router, search.retry],
  );

  const handleStartRename = useCallback((event: React.MouseEvent, session: ChatSession) => {
    event.preventDefault();
    event.stopPropagation();
    setEditingSessionId(session.session_id);
    setEditingTitle(session.title || "");
  }, []);

  const handleCancelRename = useCallback(
    (event?: React.MouseEvent | React.KeyboardEvent) => {
      event?.preventDefault();
      event?.stopPropagation();
      if (savingRenameId) return;
      setEditingSessionId(null);
      setEditingTitle("");
    },
    [savingRenameId],
  );

  const handleRename = useCallback(
    async (sessionId: string) => {
      const nextTitle = editingTitle.trim();
      const currentSession = loadedSessions.find((session) => session.session_id === sessionId);
      if (!nextTitle) {
        toast.error("任务标题不能为空");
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
        setLoadedSessions((current) =>
          mergeChatSessionPages(
            current.filter((session) => session.session_id !== sessionId),
            [{ ...currentSession, ...updated } as ChatSession],
          ),
        );
        dispatchChatSessionUpdated(updated);
        setEditingSessionId(null);
        setEditingTitle("");
        toast.success("任务已重命名");
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "任务重命名失败");
      } finally {
        setSavingRenameId(null);
      }
    },
    [editingTitle, loadedSessions],
  );

  const handleClearAll = useCallback(async () => {
    if (clearingAll) return;
    try {
      setClearingAll(true);
      const result = await clearChatSessions();
      setLoadedSessions([]);
      setRawTotal(0);
      loadedLimitRef.current = CHAT_SESSION_PAGE_SIZE;
      setSearchQuery("");
      setEditingSessionId(null);
      setEditingTitle("");
      setClearDialogOpen(false);
      setMobileOpen(false);
      toast.success(
        result.accepted_count > 0
          ? `已接受 ${result.accepted_count} 个清理任务`
          : "最近任务已清空",
      );
      for (const operation of result.operations) {
        void (async () => {
          for (let attempt = 0; attempt < 120; attempt += 1) {
            const current = await getChatLifecycleOperation(operation.session_id, operation.operation_id);
            if (current.state === "succeeded") return;
            if (current.state === "lifecycle_failed") {
              await loadSessions();
              toast.error(current.error_code || "部分会话删除失败，已恢复显示");
              return;
            }
            await new Promise((resolve) => window.setTimeout(resolve, 500));
          }
        })();
      }
      if (activeSessionId || /^\/chat\/[^/]+/.test(pathname)) {
        router.push(activeSessionFallbackHref);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "清空最近任务失败");
    } finally {
      setClearingAll(false);
    }
  }, [
    activeSessionFallbackHref,
    activeSessionId,
    clearingAll,
    pathname,
    router,
  ]);

  if (enabled !== true) return null;

  const contentProps: ChatSessionListContentProps = {
    sessions: taskSessions,
    filteredSessions,
    loadedSessionCount: loadedSessions.length,
    rawTotal,
    activeSessionId,
    pathname,
    loading,
    loadingMore,
    searchLoading: search.loading,
    searchError: search.error,
    onSearchRetry: search.retry,
    searchQuery,
    editingSessionId,
    editingTitle,
    savingRenameId,
    clearingAll,
    embedded,
    onNew: handleNew,
    onSearchChange: setSearchQuery,
    onLoadMore: () => void handleLoadMore(),
    onNavigate: () => setMobileOpen(false),
    onStartRename: handleStartRename,
    onEditingTitleChange: setEditingTitle,
    onCancelRename: handleCancelRename,
    onRename: (sessionId) => void handleRename(sessionId),
    onDelete: (event, sessionId) => void handleDelete(event, sessionId),
    onRequestClearAll: () => setClearDialogOpen(true),
  };

  const clearAllDialog = (
    <AlertDialog
      open={clearDialogOpen}
      onOpenChange={(open) => {
        if (!clearingAll) setClearDialogOpen(open);
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>清空所有最近任务？</AlertDialogTitle>
          <AlertDialogDescription>
            将永久删除当前账号的全部最近任务及其会话内容。此操作无法撤销。
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={clearingAll}>取消</AlertDialogCancel>
          <AlertDialogAction
            className="bg-red-600 text-white hover:bg-red-700"
            disabled={clearingAll}
            onClick={(event) => {
              event.preventDefault();
              void handleClearAll();
            }}
          >
            {clearingAll ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : (
              <Trash2 className="size-4" aria-hidden="true" />
            )}
            确认清空
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );

  if (embedded) {
    return (
      <>
        <ChatSessionListContent {...contentProps} />
        {clearAllDialog}
      </>
    );
  }

  return (
    <>
      <aside
        aria-label="任务导航"
        className="hidden w-[236px] min-w-[236px] flex-col border-r border-faint bg-surface-subtle md:flex"
      >
        <ChatSessionListContent {...contentProps} />
      </aside>

      <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
        <div className="absolute left-3 top-3 z-20 md:hidden">
          <SheetTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-8 rounded-full bg-surface shadow-sm"
              aria-label="打开任务列表"
            >
              {loading ? (
                <Loader2 className="size-4 animate-spin" aria-hidden="true" />
              ) : (
                <Menu className="size-5" aria-hidden="true" />
              )}
            </Button>
          </SheetTrigger>
        </div>
        <SheetContent side="left" className="flex w-[280px] max-w-[86vw] flex-col p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>任务列表</SheetTitle>
          </SheetHeader>
          <ChatSessionListContent {...contentProps} />
        </SheetContent>
      </Sheet>
      {clearAllDialog}
    </>
  );
}

export default ChatSessionSidebarNav;
