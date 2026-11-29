"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Loader2, Lock } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Main } from "@/components/layout/main";
import { listSkillVersions, type SkillVersion } from "@/lib/api";

import { READ_ONLY_HISTORY_COPY, readOnlyV2History } from "./workflow-v2-history";

/**
 * What a published V2 Workflow looks like after the old flow canvas retired
 * (`retired`), or while the feature flag is off.
 *
 * Everything here is read-only by construction: the page renders the stored
 * definition and nothing else. There is no editor, no test entry, no publish
 * and no run action, and the V2 Studio routes it would need are 404 while the
 * flag is off — so this cannot become a back door into the V2 runtime. It also
 * never falls back to the V1 editor: a V2 definition stays V2, unopened.
 */
export function WorkflowV2ReadOnlyHistory({ skillId, versionId, retired = false }: { skillId?: string; versionId?: string | null; retired?: boolean }) {
  const [versions, setVersions] = useState<SkillVersion[] | null>(null);

  useEffect(() => {
    if (!skillId) { setVersions([]); return; }
    let alive = true;
    void listSkillVersions(skillId)
      .then((next) => { if (alive) setVersions(next); })
      .catch(() => { if (alive) setVersions([]); });
    return () => { alive = false; };
  }, [skillId]);

  const items = versions ? readOnlyV2History(versions, versionId) : [];

  return (
    <Main className="space-y-4 px-4 py-6">
      <div
        role="status"
        className="mx-auto max-w-3xl space-y-1 rounded-xl border border-warning-border bg-warning-bg p-5 text-sm text-warning-fg"
      >
        <p className="flex items-center gap-2 font-medium">
          <Lock className="size-4" aria-hidden="true" />{retired ? READ_ONLY_HISTORY_COPY.retired : READ_ONLY_HISTORY_COPY.unavailable}
        </p>
        <p>{retired ? READ_ONLY_HISTORY_COPY.retiredReadable : READ_ONLY_HISTORY_COPY.readable}</p>
        {retired && <p className="flex flex-wrap gap-3">
          <Link className="underline" href="/skill-studio/create">新建技能</Link>
          {skillId && <Link className="underline" href={`/skills/${encodeURIComponent(skillId)}`}>查看技能详情</Link>}
        </p>}
      </div>

      <section className="mx-auto max-w-3xl space-y-3" aria-label={READ_ONLY_HISTORY_COPY.title}>
        <h2 className="text-base font-semibold">{READ_ONLY_HISTORY_COPY.title}</h2>
        {versions === null ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取历史记录…
          </p>
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{versionId ? READ_ONLY_HISTORY_COPY.requestedUnreadable : READ_ONLY_HISTORY_COPY.noVersions}</p>
        ) : items.map((item) => (
          <article key={item.versionId} className="space-y-2 rounded-lg border border-border bg-card p-4">
            <header className="flex flex-wrap items-center gap-2">
              <Badge variant="secondary">{item.versionLabel}</Badge>
              {item.isPublished ? <Badge variant="outline" className="border-success-border bg-success-bg text-success-fg">已发布</Badge>
                : <Badge variant="outline">历史版本</Badge>}
              <span className="text-xs text-muted-foreground">{item.createdAt ?? ""}</span>
            </header>
            {!item.isPublished ? <p className="text-sm text-muted-foreground">{READ_ONLY_HISTORY_COPY.notCurrent}</p> : null}
            {item.releaseNote ? (
              <p className="text-sm text-muted-foreground">发布说明：{item.releaseNote}</p>
            ) : null}
            <div>
              <h3 className="text-sm font-medium">{READ_ONLY_HISTORY_COPY.stepsTitle}（{item.stepCount}）</h3>
              <ol className="mt-1 space-y-1">
                {item.steps.map((step, index) => (
                  <li key={step.id} className="text-sm text-foreground">
                    {index + 1}. {step.label || READ_ONLY_HISTORY_COPY.unnamedStep}
                  </li>
                ))}
              </ol>
            </div>
            <div className="text-sm text-muted-foreground">
              <span className="font-medium text-foreground">{READ_ONLY_HISTORY_COPY.resourcesTitle}：</span>
              知识库 {item.knowledgeDocumentCount} 个 · 调用能力 {item.capabilityCount} 个 · 外部系统连接 {item.externalConnectionCount} 个
            </div>
          </article>
        ))}
      </section>
    </Main>
  );
}

export default WorkflowV2ReadOnlyHistory;
