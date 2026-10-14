"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  FolderOpen,
  Bot,
  LayoutGrid,
  MessageSquare,
  Search,
  Sparkles,
  Wrench,
} from "lucide-react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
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

  return (
    <CommandDialog
      open={open}
      onOpenChange={setOpen}
      title="全局搜索"
      description="搜索页面入口、任务、文件和能力"
      className="max-h-[calc(100vh-2rem)] sm:max-w-2xl"
      showCloseButton={false}
    >
      <CommandInput
        value={query}
        onValueChange={setQuery}
        placeholder="搜索页面入口、任务标题或消息正文、文件名或能力"
      />
      <CommandList className="max-h-[min(420px,calc(100vh-8rem))] py-2">
        {!hasTypedQuery ? (
          <>
            <CommandGroup heading="快捷入口">
              {[
                { href: '/search', label: '打开完整搜索页', Icon: Search },
                { href: '/chat', label: '开始新任务', Icon: MessageSquare },
                { href: '/library', label: '打开资料库', Icon: FolderOpen },
                { href: '/my-skills', label: '打开能力中心', Icon: Sparkles },
                { href: '/my-skills?presentation=agent', label: '查看智能体', Icon: Bot },
                { href: '/my-skills?presentation=skill', label: '查看技能', Icon: Wrench },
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
        ) : (
          <>
            <CommandEmpty>没有找到匹配结果</CommandEmpty>

            {hasLoading ? (
              <CommandGroup heading="搜索中">
                <CommandItem disabled value="search-loading">
                  <Search className="size-4" />
                  正在搜索任务、文件和能力...
                </CommandItem>
              </CommandGroup>
            ) : null}

            {pageBucket.items.length > 0 ? (
              <CommandGroup heading="页面与管理入口">
                {pageBucket.items.map((entry) => (
                  <CommandItem
                    key={entry.id}
                    value={`${entry.label} ${entry.description} ${entry.searchableKeywords.join(" ")}`}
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
              <CommandGroup heading="任务">
                {chatBucket.items.map((session) => (
                  <CommandItem
                    key={session.session_id}
                    value={`${session.session_id} ${session.title} ${session.match_snippet ?? ""} ${query}`}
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
                    value={`${file.original_name} ${file.visibility_scope} ${file.doc_type ?? ""}`}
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

            {capabilityBucket.items.length > 0 ? (
              <CommandGroup heading="能力">
                {capabilityBucket.items.map((capability) => (
                  <CommandItem
                    key={capability.skill_id}
                    value={`${capability.display.name} ${capability.display.description ?? ""} ${capability.presentation}`}
                    onSelect={() => navigateTo(getCapabilityHref(capability))}
                  >
                    {capability.presentation === "agent" ? <Bot className="size-4" /> : <Wrench className="size-4" />}
                    <div className="flex min-w-0 flex-1 items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium">{capability.display.name}</div>
                        <div className="truncate text-xs text-muted-foreground">
                          {capability.presentation === "agent" ? "智能体" : "技能"}
                          {capability.display.category ? ` · ${capability.display.category}` : ""}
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
              <CommandItem value={`open-search-page ${query}`} onSelect={() => navigateTo(fullSearchHref)}>
                <Search className="size-4" />
                打开完整搜索页
                <CommandShortcut>↵</CommandShortcut>
              </CommandItem>
            </CommandGroup>
          </>
        )}
      </CommandList>
    </CommandDialog>
  );
}
