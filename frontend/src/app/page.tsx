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
import { getRunResultStatus } from "@/lib/run-result-status";
import { getSkillRunDisplayTitle } from "@/lib/skill-run-display";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

const RECENT_LIMIT = 5;

function needsAttention(run: ReviewListItem) {
  const label = getRunResultStatus(run)?.label;
  return run.result_status_facts?.kind === "check" && (label === "需人工" || label === "没跑完");
}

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
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!userId) return;
    const controller = new AbortController();
    void listSkillRuns({ page: 1, page_size: RECENT_LIMIT }, controller.signal).then(
      result => { if (!controller.signal.aborted) setRecent({ userId, result }); },
      () => { if (!controller.signal.aborted) setRecent({ userId, failed: true }); },
    );
    return () => controller.abort();
  }, [userId, attempt]);

  const current = recent?.userId === userId ? recent : null;
  const result = current && "result" in current ? current.result : null;
  const mine = result?.items.filter(run => run.operator === userId) ?? [];
  const pending = mine.filter(needsAttention);
  const resume = mine.find(run => !needsAttention(run));
  const emptyResume = result?.total === 0 ? "还没有运行记录。"
    : mine.length === 0 ? "最近的记录里没有你的运行。"
      : "最近的运行都在下方。";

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
                <Button variant="outline" size="sm" onClick={() => { setRecent(null); setAttempt(value => value + 1); }}>重试</Button>
              </div>
            ) : resume ? <RecentRun run={resume} label="接着查看" />
              : (
                <div className="flex items-center justify-between gap-3 p-5 text-sm text-muted-foreground">
                  <p>{emptyResume}</p>
                  <Button asChild variant="ghost" size="sm"><Link href="/skill-runs">查看全部运行记录</Link></Button>
                </div>
              )}
        </div>
        {result && (
          <PageSectionCard title="待我处理" contentClassName="divide-y divide-faint">
            {pending.length ? pending.map(run => (
              <RecentRun
                key={run.run_id}
                run={run}
                label={getRunResultStatus(run)?.label === "没跑完" ? "查看未完成原因" : "查看结果"}
              />
            )) : <p className="p-5 text-sm text-muted-foreground">最近的运行里没有已确认的待处理事项。</p>}
          </PageSectionCard>
        )}
      </Main>
    </>
  );
}
