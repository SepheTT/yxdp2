"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  FolderOpen,
  LayoutGrid,
  MessageSquare,
  Search,
  Sparkles,
} from "lucide-react";
import {
  Command,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  getFileHref,
  getSearchPageHref,
  getCapabilityHref,
  useUnifiedSearch,
} from "@/components/search/useUnifiedSearch";
import { ChatSearchMatch, SearchHighlight, getChatSearchHref } from "./chat-search-result";
import { useAuth } from "@/lib/auth-context";
import { canAccessProductCapability, matchProductCapability, type ProductRole } from "@/lib/product-capabilities";
import { OPEN_GLOBAL_SEARCH_EVENT } from "@/components/search/global-search-events";

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  const tagName = target.tagName.toLowerCase();
  return (
    tagName === "input"
    || tagName === "textarea"
    || tagName === "select"
    || target.isContentEditable
  );
}

export function GlobalSearchCommand() {
  const { user } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const {
    awaitingQuery,
    featureFlags,
    chatBucket,
    fileBucket,
    capabilityBucket,
    pageBucket,
    totalResults,
    hasLoading,
    hasError,
  } = useUnifiedSearch(query, { enabled: open });

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented) {
        return;
      }
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) {
        return;
      }
      if (event.key.toLowerCase() !== "k") {
        return;
      }
      if (isEditableElement(event.target) || open) {
        event.preventDefault();
        setOpen((prev) => !prev);
        return;
      }
      event.preventDefault();
      setOpen(true);
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open]);

  useEffect(() => {
    function handleOpenEvent() {
      setOpen(true);
    }

    window.addEventListener(OPEN_GLOBAL_SEARCH_EVENT, handleOpenEvent);
    return () => window.removeEventListener(OPEN_GLOBAL_SEARCH_EVENT, handleOpenEvent);
  }, []);

  useEffect(() => {
    setOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!open) {
      setQuery("");
    }
  }, [open]);

  function navigateTo(href: string) {
    setOpen(false);
    router.push(href);
  }

  const fullSearchHref = getSearchPageHref(query);
  const hasTypedQuery = query.trim().length > 0;
  const searching = awaitingQuery || hasLoading;

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-h-[calc(100vh-2rem)] overflow-hidden p-0 sm:max-w-2xl" showCloseButton={false}>
        <DialogTitle className="sr-only">全局搜索</DialogTitle>
        <DialogDescription className="sr-only">搜索能力、页面入口、对话和文件</DialogDescription>
        <Command shouldFilter={false}>
          <CommandInput
            value={query}
            onValueChange={setQuery}
            placeholder="搜索页面入口、对话标题或消息正文、文件名或能力"
          />
          <CommandList className="max-h-[min(420px,calc(100vh-8rem))] py-2">
            {!hasTypedQuery ? (
              <>
                <CommandGroup heading="快捷入口">
                  {[
                    { href: '/search', label: '打开完整搜索页', Icon: Search },
                    { href: '/chat', label: '新建对话', Icon: MessageSquare },
                    { href: '/library', label: '打开资料库', Icon: FolderOpen },
                    { href: '/my-skills', label: '打开能力', Icon: Sparkles },
                  ].filter(({ href }) => {
                    const entry = matchProductCapability(href);
                    return !!user && !!entry && canAccessProductCapability(entry, {
                      role: user.role as ProductRole, accessProfile: user.access_profile,
                      isDepartmentHead: user.is_department_head, isClinicalReviewer: user.is_clinical_reviewer,
                      featureFlags,
                    });
                  }).map(({ href, label, Icon }) => <CommandItem key={href} value={href} onSelect={() => navigateTo(href)}>
                    <Icon className="size-4" />{label}
                    {href === '/search' ? <CommandShortcut>Enter</CommandShortcut> : null}
                  </CommandItem>)}
                </CommandGroup>
              </>
            ) : searching ? (
              <p role="status" className="px-3 py-2 text-sm text-muted-foreground">正在搜索…</p>
            ) : (
              <>
                {!totalResults && !hasError && (
                  <p role="status" className="px-3 py-2 text-sm text-muted-foreground">没有找到匹配结果</p>
                )}
                {capabilityBucket.items.length > 0 && (
                  <CommandGroup heading="能力">
                    {capabilityBucket.items.map(capability => (
                      <CommandItem key={capability.skill_id} value={`ability:${capability.skill_id}`}
                        onSelect={() => navigateTo(getCapabilityHref(capability))}>
                        <Sparkles className="size-4" />
                        <div className="truncate text-sm font-medium">{capability.display.name}</div>
                      </CommandItem>
                    ))}
                  </CommandGroup>
                )}

                {pageBucket.items.length > 0 ? (
                  <CommandGroup heading="页面与管理入口">
                    {pageBucket.items.map((entry) => (
                      <CommandItem
                        key={entry.id}
                        value={`page:${entry.id}`}
                        onSelect={() => navigateTo(entry.route)}
                      >
                        <LayoutGrid className="size-4" />
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium">{entry.label}</div>
                          <div className="truncate text-xs text-muted-foreground">{entry.description}</div>
                        </div>
                      </CommandItem>
                    ))}
                  </CommandGroup>
                ) : null}

                {chatBucket.items.length > 0 ? (
                  <CommandGroup heading="对话">
                    {chatBucket.items.map((session) => (
                      <CommandItem
                        key={session.session_id}
                        value={`chat:${session.session_id}`}
                        onSelect={() => navigateTo(getChatSearchHref(session))}
                      >
                        <MessageSquare className="size-4" />
                        <div className="flex min-w-0 flex-1 items-center justify-between gap-3">
                          <div className="min-w-0">
                            <div className="truncate text-sm font-medium"><SearchHighlight text={session.title} query={query} /></div>
                            <div className="truncate text-xs text-muted-foreground">
                              <ChatSearchMatch session={session} query={query} />
                            </div>
                          </div>
                        </div>
                      </CommandItem>
                    ))}
                  </CommandGroup>
                ) : null}

                {fileBucket.items.length > 0 ? (
                  <CommandGroup heading="资料库文件">
                    {fileBucket.items.map((file) => (
                      <CommandItem
                        key={file.file_id}
                        value={`file:${file.file_id}`}
                        onSelect={() => navigateTo(getFileHref(file))}
                      >
                        <FolderOpen className="size-4" />
                        <div className="flex min-w-0 flex-1 items-center justify-between gap-3">
                          <div className="min-w-0">
                            <div className="truncate text-sm font-medium">{file.original_name}</div>
                            <div className="truncate text-xs text-muted-foreground">
                              {file.visibility_scope === "system" ? "系统" : "个人"} · {file.doc_type || "文件"}
                            </div>
                          </div>
                        </div>
                      </CommandItem>
                    ))}
                  </CommandGroup>
                ) : null}

                {hasError ? (
                  <CommandGroup heading="提示">
                    <CommandItem disabled value="search-error">
                      <Search className="size-4" />
                      {chatBucket.error || "部分结果加载失败，可以打开完整搜索页继续查看"}
                    </CommandItem>
                  </CommandGroup>
                ) : null}

                <CommandSeparator />

                <CommandGroup heading="操作">
                  <CommandItem value="open-search-page" onSelect={() => navigateTo(fullSearchHref)}>
                    <Search className="size-4" />
                    打开完整搜索页
                    <CommandShortcut>↵</CommandShortcut>
                  </CommandItem>
                </CommandGroup>
              </>
            )}
          </CommandList>
        </Command>
      </DialogContent>
    </Dialog>
  );
}
