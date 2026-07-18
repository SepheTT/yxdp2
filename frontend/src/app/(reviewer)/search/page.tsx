"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  FolderOpen,
  LayoutGrid,
  MessageSquare,
  Search,
  Sparkles,
} from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  type ChatSession,
  type LibraryFile,
  type SkillItem,
} from "@/lib/api";
import {
  getFileHref,
  getSkillHref,
  useUnifiedSearch,
} from "@/components/search/useUnifiedSearch";
import { getStatusLabel } from "@/lib/i18n/status-map";

function ResultSection({
  title,
  description,
  count,
  loading,
  error,
  children,
}: {
  title: string;
  description: string;
  count: number;
  loading: boolean;
  error: string | null;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-[12px] border border-border bg-white p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-semibold text-foreground">{title}</div>
          <p className="text-xs leading-5 text-muted-foreground">{description}</p>
        </div>
        <Badge variant="secondary">{loading ? "搜索中" : `${count} 条`}</Badge>
      </div>

      <div className="mt-4">
        {loading ? (
          <div className="space-y-2">
            {Array.from({ length: 3 }).map((_, index) => (
              <div
                key={`${title}-skeleton-${index}`}
                className="rounded-[10px] border border-border-faint p-3"
              >
                <Skeleton className="h-4 w-1/3" />
                <Skeleton className="mt-2 h-3 w-4/5" />
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="rounded-[10px] border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            {error}
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}

export default function SearchPage() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const searchParamString = searchParams.toString();
  const urlQuery = searchParams.get("q") ?? "";
  const [query, setQuery] = useState(urlQuery);
  const {
    debouncedQuery,
    chatBucket,
    fileBucket,
    skillBucket,
    pageBucket,
    firstHref,
    totalResults,
    hasLoading,
    hasError,
  } = useUnifiedSearch(query);

  useEffect(() => {
    setQuery(urlQuery);
  }, [urlQuery]);

  useEffect(() => {
    const trimmed = debouncedQuery.trim();
    const nextParams = new URLSearchParams(searchParamString);
    if (trimmed) {
      nextParams.set("q", trimmed);
    } else {
      nextParams.delete("q");
    }
    const nextQueryString = nextParams.toString();
    const currentQueryString = searchParamString;
    if (nextQueryString !== currentQueryString) {
      router.replace(nextQueryString ? `${pathname}?${nextQueryString}` : pathname);
    }
  }, [debouncedQuery, pathname, router, searchParamString]);


  return (
    <>
      <Header breadcrumbs={[{ label: "搜索" }]} />
      <Main className="mx-auto flex max-w-5xl flex-col gap-6">
        <section className="rounded-[16px] border border-border bg-white p-6 shadow-sm">
          <div className="space-y-4">
            <div className="space-y-2">
              <div className="inline-flex items-center gap-2 rounded-full border border-border bg-secondary px-3 py-1 text-[11px] font-medium text-muted-foreground">
                <Search className="size-3.5 text-primary" />
                统一搜索入口
              </div>
              <div className="space-y-1">
                <h1 className="text-2xl font-semibold tracking-tight text-foreground">搜索能力、资料或对话</h1>
                <p className="text-sm leading-6 text-muted-foreground">
                  输入标题、名称或标识，快速找到页面入口和相关内容。
                </p>
                <p className="text-xs leading-5 text-muted-foreground">
                  页面入口来自能力注册表；内容只搜索对话标题、文件名、能力名称和标识，不搜索正文；对话范围为最近 50 条。
                </p>
              </div>
            </div>

            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                id="search-page-input"
                autoFocus
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && firstHref) {
                    event.preventDefault();
                    router.push(firstHref);
                  }
                }}
                placeholder="搜索能力、资料或对话"
                className="h-11 rounded-[12px] border-border bg-white pl-10 text-sm"
              />
            </div>

            <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
              <Badge variant="outline">对话标题</Badge>
              <Badge variant="outline">文件名搜索</Badge>
              <Badge variant="outline">能力名称 / 标识</Badge>
              <Badge variant="outline">页面与管理入口</Badge>
            </div>
          </div>
        </section>

        {!query.trim() ? (
          <EmptyState
            icon={<Search className="size-10" />}
            title="输入关键词开始搜索"
            description="这里会按分组展示对话标题、资料库文件和能力，回车会优先打开第一条结果。"
            className="rounded-[16px] border border-dashed border-border bg-white"
          />
        ) : !hasLoading && !hasError && totalResults === 0 ? (
          <EmptyState
            icon={<Search className="size-10" />}
            title={`没有找到“${query.trim()}”`}
            description="可以试试缩短关键词，或者换成文件名、能力名称、对话标题中的核心词。"
            className="rounded-[16px] border border-dashed border-border bg-white"
          />
        ) : (
          <div className="grid gap-4">
            <ResultSection
              title="页面与管理入口"
              description="仅展示当前角色可达的产品页面和管理能力。"
              count={pageBucket.items.length}
              loading={pageBucket.loading}
              error={pageBucket.error}
            >
              {pageBucket.items.length === 0 ? (
                <div className="rounded-[10px] border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">
                  没有匹配的页面入口
                </div>
              ) : (
                <div className="space-y-2">
                  {pageBucket.items.map((entry) => (
                    <Link
                      key={entry.id}
                      href={entry.route}
                      className="flex items-start gap-3 rounded-[10px] border border-border-faint px-3 py-3 transition-colors hover:bg-secondary"
                    >
                      <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-[10px] border border-border bg-secondary text-muted-foreground">
                        <LayoutGrid className="size-4" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="truncate text-sm font-medium text-foreground">{entry.label}</div>
                        <div className="truncate text-xs text-muted-foreground">{entry.description}</div>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </ResultSection>

            <ResultSection
              title="对话"
              description="搜索对话标题，点击后继续在原会话里查看上下文。"
              count={chatBucket.items.length}
              loading={chatBucket.loading}
              error={chatBucket.error}
            >
              {chatBucket.items.length === 0 ? (
                <div className="rounded-[10px] border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">
                  没有匹配的对话标题
                </div>
              ) : (
                <div className="space-y-2">
                  {chatBucket.items.map((session) => (
                    <Link
                      key={session.session_id}
                      href={`/chat/${session.session_id}`}
                      className="flex items-start gap-3 rounded-[10px] border border-border-faint px-3 py-3 transition-colors hover:bg-secondary"
                    >
                      <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-[10px] border border-border bg-secondary text-muted-foreground">
                        <MessageSquare className="size-4" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="truncate text-sm font-medium text-foreground">{session.title}</div>
                        <div className="text-xs text-muted-foreground">
                          {session.message_count} 条消息
                        </div>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </ResultSection>

            <ResultSection
              title="资料库文件"
              description="按文件名搜索，点击后会带着搜索词跳到资料库页面。"
              count={fileBucket.items.length}
              loading={fileBucket.loading}
              error={fileBucket.error}
            >
              {fileBucket.items.length === 0 ? (
                <div className="rounded-[10px] border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">
                  没有匹配的文件名
                </div>
              ) : (
                <div className="space-y-2">
                  {fileBucket.items.map((file) => (
                    <Link
                      key={file.file_id}
                      href={getFileHref(file)}
                      className="flex items-start gap-3 rounded-[10px] border border-border-faint px-3 py-3 transition-colors hover:bg-secondary"
                    >
                      <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-[10px] border border-border bg-secondary text-muted-foreground">
                        <FolderOpen className="size-4" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="truncate text-sm font-medium text-foreground">{file.original_name}</div>
                        <div className="text-xs text-muted-foreground">
                          {file.visibility_scope === "system" ? "系统" : "个人"} · {file.doc_type || "文件"}
                          {file.index_status ? ` · 索引 ${file.index_status}` : ""}
                        </div>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </ResultSection>

            <ResultSection
              title="能力"
              description="按能力名称或代码搜索，点击后直接进入运行入口。"
              count={skillBucket.items.length}
              loading={skillBucket.loading}
              error={skillBucket.error}
            >
              {skillBucket.items.length === 0 ? (
                <div className="rounded-[10px] border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">
                  没有匹配的能力
                </div>
              ) : (
                <div className="space-y-2">
                  {skillBucket.items.map((skill) => (
                    <Link
                      key={skill.skill_id}
                      href={getSkillHref(skill)}
                      className="flex items-start gap-3 rounded-[10px] border border-border-faint px-3 py-3 transition-colors hover:bg-secondary"
                    >
                      <div className="mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-[10px] border border-border bg-secondary text-muted-foreground">
                        <Sparkles className="size-4" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="truncate text-sm font-medium text-foreground">{skill.skill_name}</div>
                        <div className="text-xs text-muted-foreground">
                          {skill.skill_code}
                          {skill.current_version ? ` · v${skill.current_version}` : ""}
                          {skill.status ? ` · ${getStatusLabel(skill.status)}` : ""}
                        </div>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </ResultSection>
          </div>
        )}
      </Main>
    </>
  );
}
