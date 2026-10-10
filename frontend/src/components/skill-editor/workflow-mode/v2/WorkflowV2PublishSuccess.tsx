"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowLeft, BookOpen, CheckCircle2, ChevronRight, Clock, Code2, Lock, MessageSquare, Play } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { getWorkflowV2PublishResult, type WorkflowV2PublishResult } from "@/lib/api";
import { versionLabelDisplay } from "@/lib/version-label";
import { WorkflowCardDetail } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardDetail';

import { publishedRunEntries, type RunEntryKey } from "./workflow-v2-publish";
import { externalWriteDisclosure } from "./workflow-v2-publish";

const ENTRY_ICONS: Record<RunEntryKey, LucideIcon> = {
  run_now: Play,
  use_in_chat: MessageSquare,
  schedule: Clock,
  developer_api: Code2,
  capability_centre: ArrowLeft,
};

/** Shown wherever the host could not prove a fact. */
export const UNPROVEN_FIELD_TEXT = "未提供";

/** Dependency line when this version froze no dependencies at all. */
export const NO_DEPENDENCY_TEXT = "不适用";

export function dependencyLine(
  result: WorkflowV2PublishResult | null,
  key: "knowledge_document_count" | "external_connection_count" | "capability_count",
): string {
  if (!result) return UNPROVEN_FIELD_TEXT;
  if (!result.dependencies_frozen || !result.dependencies) return UNPROVEN_FIELD_TEXT;
  const count = result.dependencies[key] ?? 0;
  if (count === 0) return NO_DEPENDENCY_TEXT;
  return `${count} 个`;
}

/**
 * 发布成功与运行入口.
 *
 * Everything on this page is read back from the host after the publish
 * committed — publish time from the publish audit row, publisher from the actor
 * that published, the supporting test record from the very run the publish gate
 * matched, the resources from the version's frozen dependencies. Nothing is
 * carried over from the editor's in-memory state, so a refresh or a later
 * reopen of this version shows exactly the same receipt, and a fact the host
 * cannot prove is shown as 未提供 rather than asserted.
 */
export function WorkflowV2PublishSuccess({
  skillId,
  versionId,
  versionLabel,
  workflowName,
  onBackToEditor,
}: {
  skillId: string;
  versionId: string;
  versionLabel: string;
  workflowName: string;
  onBackToEditor: () => void;
}) {
  const [result, setResult] = useState<WorkflowV2PublishResult | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    setResult(null);
    setLoadFailed(false);
    void getWorkflowV2PublishResult(skillId, versionId)
      .then((next) => { if (alive) {
        if (next.skill_id === skillId && next.version_id === versionId) setResult(next);
        else setLoadFailed(true);
      } })
      .catch(() => { if (alive) setLoadFailed(true); });
    return () => { alive = false; };
  }, [skillId, versionId]);

  const entries = publishedRunEntries({ skillId, versionId });
  const primary = entries[0];
  const rest = entries.slice(1, 4);
  const back = entries[4];
  const label = versionLabelDisplay(result?.version_label || versionLabel);
  const name = result?.workflow_name || workflowName;
  const disclosure = result
    ? externalWriteDisclosure(
        result.test_record?.external_write_test_mode ?? null,
        result.has_external_writes,
      )
    : null;
  const testRecordId = result?.test_record?.run_id ?? null;
  const published = result?.is_published === true;

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center gap-3">
        <Button variant="ghost" size="sm" onClick={onBackToEditor}>
          <ArrowLeft className="mr-1 size-4" aria-hidden="true" />返回编辑
        </Button>
        <h2 className="text-base font-semibold">{name}</h2>
        <Badge variant="outline">{published ? '已发布' : result ? '未发布' : '正在确认发布结果'}</Badge>
        <Badge variant="secondary">{label}</Badge>
      </header>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <section className="space-y-4">
          <div className="flex items-start gap-3 rounded-lg border border-border bg-card p-5">
            <CheckCircle2 className="size-10 shrink-0 text-success-fg" aria-hidden="true" />
            <div>
              <h3 className="text-lg font-semibold">{published ? '发布成功' : '发布结果待确认'}</h3>
              <p className="mt-1 text-sm text-muted-foreground">{published ? `已发布精确版本 ${label}，请核对下面的试跑记录与警告。` : '读取服务器保存的精确版本发布状态。'}</p>
            </div>
          </div>

          <ul className="space-y-2 rounded-lg border border-border bg-card p-4 text-sm">
            <li className="flex items-start gap-2">
              <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success-fg" aria-hidden="true" />
              {testRecordId
                  ? `发布门采用的完整试跑 · 测试记录 ${testRecordId.slice(0, 8)}`
                : `支持本次发布的测试记录：${UNPROVEN_FIELD_TEXT}`}
            </li>
            <li className="flex items-start gap-2">
              <BookOpen className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
              {/* Never a blanket "everything is fine": only what the frozen
                  dependency snapshot actually recorded. */}
              本版本使用的资源：知识库 {dependencyLine(result, "knowledge_document_count")}
              ，外部系统连接 {dependencyLine(result, "external_connection_count")}
            </li>
            <li className="flex items-start gap-2">
              <Lock className="mt-0.5 size-4 shrink-0 text-warning-fg" aria-hidden="true" />
              已发布版本保持不变；后续修改将保存为新草稿
            </li>
            {disclosure ? (
              <li className="text-xs text-warning-fg">{disclosure}</li>
            ) : null}
            {result?.release_note ? (
              <li className="text-xs text-muted-foreground">发布说明：{result.release_note}</li>
            ) : null}
            {loadFailed ? (
              <li className="text-xs text-muted-foreground">
                暂时读不到本次发布的详细记录，稍后重新打开这个版本即可查看。
              </li>
            ) : null}
          </ul>
          <WorkflowCardDetail snapshot={result?.workflow_cards_display_snapshot} />
          {result?.warnings?.map((warning, i) => <p role="alert" className="text-sm text-warning-fg" key={i}>{warning}</p>)}
          <Link className="text-sm text-primary underline" href={`/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(versionId)}`}>查看这个版本的详情与运行记录</Link>

          {published && <section className="space-y-2" aria-label="现在如何使用">
            <h3 className="text-base font-semibold">现在如何使用</h3>
            <Button asChild className="h-12 w-full text-base">
              <Link href={primary.href} data-run-entry={primary.key}>
                <Play className="mr-2 size-5" aria-hidden="true" />{primary.label}
              </Link>
            </Button>
            {rest.map((entry) => {
              const Icon = ENTRY_ICONS[entry.key];
              return (
                <Link
                  key={entry.key}
                  href={entry.href}
                  data-run-entry={entry.key}
                  className="flex items-center gap-3 rounded-lg border border-border bg-card px-4 py-3 transition-colors hover:border-primary/40"
                >
                  <Icon className="size-5 shrink-0 text-primary" aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    <span className="block text-body-medium text-foreground">{entry.label}</span>
                    <span className="mt-0.5 block text-caption-light text-muted-foreground">{entry.description}</span>
                  </span>
                  <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </Link>
              );
            })}
            <Link
              href={back.href}
              data-run-entry={back.key}
              className="inline-flex items-center gap-1.5 text-sm text-primary hover:underline"
            >
              <ArrowLeft className="size-4" aria-hidden="true" />{back.label}
            </Link>
          </section>}
        </section>

        <aside className="space-y-3 rounded-lg border border-border bg-card p-4">
          <h3 className="text-sm font-semibold">已发布版本</h3>
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">发布时间</dt>
              <dd className="text-foreground">{result?.published_at && !Number.isNaN(Date.parse(result.published_at))
                ? new Date(result.published_at).toLocaleString('zh-CN', { hour12: false }) : UNPROVEN_FIELD_TEXT}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">发布者</dt>
              <dd className="text-foreground">{result?.published_by ?? UNPROVEN_FIELD_TEXT}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">测试记录</dt>
              <dd className="text-foreground">{testRecordId ? testRecordId.slice(0, 8) : UNPROVEN_FIELD_TEXT}</dd>
            </div>
          </dl>

          <h4 className="pt-2 text-sm font-semibold">本版本使用的资源</h4>
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">知识库</dt>
              <dd className="text-foreground">{dependencyLine(result, "knowledge_document_count")}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">外部系统连接</dt>
              <dd className="text-foreground">{dependencyLine(result, "external_connection_count")}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">调用能力</dt>
              <dd className="text-foreground">
                {dependencyLine(result, "capability_count")}
                {result?.dependencies?.capability_versions_locked ? "（版本已锁定）" : ""}
              </dd>
            </div>
          </dl>

          <p className="rounded-md border border-border-faint bg-secondary/40 px-3 py-2 text-xs text-muted-foreground">
            每次运行都会保留执行过程、结果和引用来源，便于追溯。
          </p>
        </aside>
      </div>
    </div>
  );
}

export default WorkflowV2PublishSuccess;
