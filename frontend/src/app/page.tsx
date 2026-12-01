"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Button } from "@/components/ui/button";
import { listSkillRuns, type ReviewListItem, type ReviewListResponse } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { getRunResultStatusKey } from "@/lib/run-result-status";
import { getSkillRunDisplayTitle } from "@/lib/skill-run-display";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

const ATTENTION_LIMIT = 5;

function RecentRun({ run, label }: { run: ReviewListItem; label: string }) {
  return (
    <Link
      href={skillRunDetailHref(run.run_id, "/")}
      className="flex items-center gap-4 px-5 py-3 hover:bg-surface-hover"
    >
      <div className="min-w-0 flex-1">
        <div className="truncate text-body-medium">{getSkillRunDisplayTitle(run)}</div>
        <time className="text-caption-light text-muted-foreground" dateTime={run.created_at}>
          {new Date(run.created_at).toLocaleString("zh-CN", { hour12: false })}
        </time>
      </div>
      <RunResultStatusBadge run={run} />
      <span className="w-28 text-right text-sm text-primary">{label}</span>
    </Link>
  );
}

type RecentRuns =
  | { userId: string; result: ReviewListResponse }
  | { userId: string; failed: true };

export default function HomePage() {
  const { user } = useAuth();
  const userId = user?.user_id;
  const [recent, setRecent] = useState<RecentRuns | null>(null);
  const [attention, setAttention] = useState<RecentRuns | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!userId) return;
    const controller = new AbortController();
    for (const [query, update] of [
      [{ page_size: 1 }, setRecent],
      [{ page_size: ATTENTION_LIMIT, result_status: "attention" }, setAttention],
    ] as const) {
      void listSkillRuns({ ...query, page: 1, only_mine: true, include_filter_choices: false }, controller.signal).then(
        result => { if (!controller.signal.aborted) update({ userId, result }); },
        () => { if (!controller.signal.aborted) update({ userId, failed: true }); },
      );
    }
    return () => controller.abort();
  }, [userId, attempt]);

  const current = recent?.userId === userId ? recent : null;
  const result = current && "result" in current ? current.result : null;
  const resume = result?.items[0];
  const currentAttention = attention?.userId === userId ? attention : null;
  const pending = currentAttention && "result" in currentAttention ? currentAttention.result : null;
  const retry = () => { setRecent(null); setAttention(null); setAttempt(value => value + 1); };

  return (
    <>
      <Header />
      <Main className="mx-auto flex max-w-[1400px] flex-col gap-5">
        <PageHeader title="继续上次工作" />
        <div className="rounded-lg border border-faint bg-card">
          {!current ? <SectionSkeleton variant="table" rows={1} />
            : !result ? (
              <div role="alert" className="flex items-center gap-3 p-5 text-sm">
                <span>暂时无法读取最近运行。</span>
                <Button variant="outline" size="sm" onClick={retry}>重试</Button>
              </div>
            ) : resume ? <RecentRun run={resume} label="接着查看" />
              : (
                <div className="flex items-center justify-between gap-3 p-5 text-sm text-muted-foreground">
                  <p>暂无你发起的运行可以查看。</p>
                  <Button asChild variant="ghost" size="sm"><Link href="/skill-runs">查看全部运行记录</Link></Button>
                </div>
              )}
        </div>
        <PageSectionCard title="待我处理" contentClassName="divide-y divide-faint">
          {!currentAttention ? <SectionSkeleton variant="table" rows={1} />
            : !pending ? <div role="alert" className="flex items-center gap-3 p-5 text-sm">
              <span>暂时无法读取待处理运行。</span>
              <Button variant="outline" size="sm" onClick={retry}>重试</Button>
            </div> : pending.items.length ? pending.items.map(run => (
              <RecentRun
                key={run.run_id}
                run={run}
                label={getRunResultStatusKey(run) === "unfinished" ? "查看未完成原因" : "查看结果"}
              />
            )) : <p className="p-5 text-sm text-muted-foreground">暂无待处理的运行。</p>}
          {pending && pending.total > pending.items.length && <div className="flex justify-end px-5 py-2">
            <Button asChild variant="ghost" size="sm">
              <Link href="/skill-runs?result_status=attention&only_mine=true">查看全部 {pending.total} 条</Link>
            </Button>
          </div>}
        </PageSectionCard>
      </Main>
    </>
  );
}
