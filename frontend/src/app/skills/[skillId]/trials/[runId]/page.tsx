"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EncounterTrialReview } from "@/components/skills/EncounterTrialReview";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { savedVersionPreviewErrorMessage } from "@/components/skill-editor/saved-version-preview-error";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { getSavedVersionPreview, getSkillDetail, listSkillVersions, type SavedVersionPreviewDetail } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { getRunResultStatus } from "@/lib/run-result-status";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";
import { providerQuotaMessage } from "@/lib/provider-quota-message";

function trialFailureReason(error: string, stage?: string | null) {
  if (stage === "provider_quota_exhausted") return providerQuotaMessage(error);
  const code = /^[a-z][a-z0-9_]+(?=:|$)/i.exec(error)?.[0];
  if (code) {
    const message = savedVersionPreviewErrorMessage(code);
    if (message !== `运行失败：${code}`) {
      return message.replace(/结果契约/g, "输出要求").replace(/合法 JSON/g, "预期格式")
        .replace("Deep Agent 运行环境预检失败，请检查包内容和运行配置。", "试跑准备失败，请检查能力材料后重试。");
    }
  }
  if (/^\p{Script=Han}/u.test(error) && !/[{}\n]|[\da-f]{16}|\b[a-z\d]+_[a-z\d_]+\b/i.test(error)) {
    return error;
  }
  return "暂时无法确认试跑情况，请重试。";
}

export default function SkillTrialPage({ params: { skillId, runId } }: { params: { skillId: string; runId: string } }) {
  const query = useSearchParams();
  const { user, loading } = useAuth();
  const versionId = query.get("version_id");
  const readOnly = query.get("view") === "readonly";
  const requestedReturn = query.get("returnTo");
  const queueHref = "/platform-config/encounter-trials";
  const fromQueue = user?.role === "admin" && requestedReturn === queueHref;
  const returnTo = fromQueue ? queueHref
    : normalizeStudioReturnHref(requestedReturn || `/skills/${encodeURIComponent(skillId)}?tab=runs`);
  const member = user?.role === "admin" || user?.role === "member";
  const identity = JSON.stringify([user?.user_id, user?.role, skillId, versionId, runId]);
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<{
    identity: string; attempt: number; report: SavedVersionPreviewDetail | null; recordTrial?: boolean;
    isPublished?: boolean; wasPublished?: boolean; skillName?: string;
  } | null>(null);

  useEffect(() => {
    if (!member || loading || !versionId) return;
    const abort = new AbortController();
    void Promise.all([
      getSavedVersionPreview(runId, abort.signal), listSkillVersions(skillId), getSkillDetail(skillId).catch(() => null),
    ]).then(([report, versions, skill]) => {
        if (abort.signal.aborted) return;
        const version = versions.find(item => item.skill_version_id === versionId);
        const matches = version && report.run_id === runId && report.skill_id === skillId
          && report.skill_version_id === versionId && report.run_purpose === "studio_eval";
        const fields = version?.input_schema?.fields;
        const recordTrial = Array.isArray(fields) && fields.some(field => field?.type === "encounter");
        setLoaded({ identity, attempt, report: matches ? report : null, recordTrial,
          skillName: skill?.skill_id === skillId ? skill.skill_name : undefined,
          isPublished: Boolean(version?.is_published), wasPublished: Boolean(version?.published_version_number) });
      })
      .catch(() => {
        if (!abort.signal.aborted) setLoaded({ identity, attempt, report: null });
      });
    return () => abort.abort();
  }, [member, loading, identity, skillId, versionId, runId, attempt]);

  const current = !loading && member && loaded?.identity === identity && loaded.attempt === attempt ? loaded : null;
  const report = current?.report;
  const status = report ? getRunResultStatus(report) : null;
  const unavailable = !loading && (!versionId || !member || current && !report);
  return <>
    <Header fixed breadcrumbs={[{ label: fromQueue ? "待核对列表" : "能力详情", href: returnTo }, { label: "发布前试跑" }]} />
    <Main className="max-w-[1180px] space-y-4">
      <div className="flex items-center justify-between gap-3"><h1 className="text-page-title">发布前试跑</h1>
        <Button asChild variant="outline"><Link href={returnTo}>{fromQueue ? "返回待核对列表" : "返回能力详情"}</Link></Button>
      </div>
      {unavailable ? <Card className="space-y-2 p-4">
        <p role="alert">无法读取这次试跑。请确认版本和查看权限。</p>
        {member && versionId && <Button variant="outline" onClick={() => setAttempt(value => value + 1)}>重试</Button>}
      </Card> : !report || !versionId ? <p role="status">正在读取试跑报告…</p> : <>
        <RunResultStatusBadge run={report} />
        {status?.detailNote && <p className="text-sm text-muted-foreground">{status.detailNote}</p>}
        <RunResultRenderer runPurpose="studio_eval" markdownOutput statusInHeader detail={{
          ...previewRunResultDetail(report),
          capability_name: current?.skillName,
          error: report.error_text ? trialFailureReason(report.error_text, report.error_stage) : null,
          error_stage: null,
        }} sourceOwner={generalRunKnowledgeSourceOwner(report.run_id)} />
        {(report.error_text || report.error_stage) && <AdminTechnicalDetails authorized={report.technical_access === true}>
          {() => <pre className="overflow-auto whitespace-pre-wrap">{[report.error_stage, report.error_text].filter(Boolean).join("\n")}</pre>}
        </AdminTechnicalDetails>}
      </>}
      {!loading && versionId && (fromQueue || (report && current?.recordTrial)) && <EncounterTrialReview
        key={identity} skillId={skillId} versionId={versionId} runId={runId}
        exactReport={report ?? null} disabled={readOnly || user?.role !== "admin"}
        workspacePublish={Boolean(report?.workspace_attempt) && (!current?.wasPublished || current.isPublished)}
        isPublished={current?.isPublished} />}
    </Main>
  </>;
}
