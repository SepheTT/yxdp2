"use client";

import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { RuntimeLimitNotice } from "@/components/skill-run/RuntimeLimitNotice";
import { readWorkflowV2Trace } from "@/components/skill-editor/workflow-mode/v2/workflow-v2-run";
import { RunStageSummary } from "@/components/skill-run/RunStageSummary";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { savedVersionPreviewErrorMessage } from "@/components/skill-editor/saved-version-preview-error";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { Button } from "@/components/ui/button";
import type { AuthorResultView, SavedVersionPreviewDetail } from "@/lib/api";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { getRunResultStatus, type RunResultStatusInput } from "@/lib/run-result-status";
import { runWarningPresentation } from "@/lib/run-warning-presentation";

export type TrialReadback = SavedVersionPreviewDetail & Pick<RunResultStatusInput, "result_status_facts"> & {
  basis_material_unavailable?: boolean;
  basis_scope_empty?: boolean;
  reader_warnings?: string[];
};

const noReadableBasis = runWarningPresentation("tool_runtime_search_skill_kb_no_readable_docs").message;

export const trialResultAnchor = (runId: string) => `authoring-trial-result-${runId}`;

export function TrialResult({ detail, sameMissingBasis, onChooseBasis, onAuthorViewChange }: {
  detail: TrialReadback; sameMissingBasis?: boolean;
  onChooseBasis?: () => void; onAuthorViewChange?: (view: AuthorResultView) => void;
}) {
  const view = detail.result_view;
  const conclusion = view?.conclusion;
  const differentAuthorOption = view?.kind === "row" && !!conclusion?.value && conclusion.value !== conclusion.display;
  const status = getRunResultStatus(detail);
  const completion = detail.result_completion;
  const root = previewRunResultDetail(detail);
  const limits = view?.result_completion?.runtime_limits ?? completion?.runtime_limits;
  const publicLimits = limits && { ...limits, hits: [], frozen_ref: null };
  const authorCompletion = view?.result_completion ?? completion;
  const publicWarnings = detail.reader_warnings?.filter(message =>
    !detail.basis_material_unavailable || message !== noReadableBasis);
  const technicalWarnings = view?.attention_technical ?? detail.warnings;
  const attention = view?.attention?.filter(message => message.text !== noReadableBasis || !detail.basis_material_unavailable);
  const report = <RunResultRenderer key={view?.revision} markdownOutput statusInHeader detail={{
    ...root,
    reader_warnings: publicWarnings,
    result_completion: completion && { ...completion, runtime_limits: publicLimits },
    result_view: view && {
      ...view, attention, attention_technical: undefined,
      result_completion: authorCompletion && { ...authorCompletion, runtime_limits: publicLimits },
      ...(differentAuthorOption && { conclusion: { ...conclusion!, label: "平台核验结论" } }),
    },
    error: detail.error_text ? savedVersionPreviewErrorMessage(detail.error_text).replace(/结果契约/g, "输出要求").replace(/Deep Agent/g, "能力") : null,
  }} sourceOwner={generalRunKnowledgeSourceOwner(detail.run_id)} onAuthorViewChange={onAuthorViewChange} />;
  // Only a verified empty scope allows a quiet problem-only report to start
  // collapsed. Author text, uncertain coverage and actionable items stay readable.
  const quiet = view?.kind === "row" && view.show === "problems_only" && view.organized !== false && !differentAuthorOption
    && completion?.state === "complete" && completion.coverage_known && completion.expected === 0
    && completion.issue_count === 0 && completion.manual_count === 0
    && !attention?.length && !completion.runtime_limits?.message && !completion.runtime_limits?.info_messages?.length
    && view.fields.every(field => !field.unverified && !field.edit) && !view.conclusion?.edit;
  const hasReportBody = !!(detail.output || detail.output_object || view || detail.error_text
    || detail.artifacts.length || detail.workflow_trace?.length || readWorkflowV2Trace(detail.workflow_trace)?.nodes.length
    || root.knowledge_grounding?.sources.length
    || (publicWarnings ?? detail.warnings).length);
  return <>
    {status && <div className="space-y-1">
      <RunResultStatusBadge run={detail} />
      {status.detailNote && <p className="text-sm text-muted-foreground">{status.detailNote}。</p>}
      {status.label === "有问题" && (detail.result_status_facts?.state === "incomplete" || detail.result_status_facts?.needs_manual) &&
        !attention?.length && !completion?.pending?.length && !completion?.manual?.length &&
        <p className="text-sm text-muted-foreground">
          {[
            detail.result_status_facts?.state === "incomplete" && "另有内容没跑完",
            detail.result_status_facts?.needs_manual && "另有内容需人工核对",
          ].filter(Boolean).join("，")}。
        </p>}
    </div>}
    {detail.basis_material_unavailable && <div className="space-y-1 text-sm">
      <p>{sameMissingBasis ? "当前草稿还没选依据资料，这次试跑没有使用依据资料。" : "这次没有可查阅的依据资料。"}{onChooseBasis && "需要引用原文时，请先选择可读资料，再试跑。"}</p>
      {onChooseBasis && <Button variant="link" className="h-auto px-0" onClick={onChooseBasis}>去选依据资料</Button>}
    </div>}
    {!hasReportBody ? <>
      <RuntimeLimitNotice value={publicLimits} />
      <RunStageSummary packet={detail.packet_progress} stages={detail.business_stages} />
    </>
      : view && !view.decision
      ? <details className="rounded-md border p-3" open={!quiet}>
          <summary className="cursor-pointer text-sm font-medium">查看报告正文</summary>
          {differentAuthorOption && !conclusion?.edit && <p className="mt-3 text-sm text-muted-foreground">作者原选项：{conclusion?.value}</p>}
          <div className="mt-3 [&_[data-testid=author-result]_button.opacity-0]:opacity-100">{report}</div>
        </details>
      : report}
    {detail.technical_access === true && (!!technicalWarnings?.length || !!limits?.hits?.length) &&
      <AdminTechnicalDetails authorized={detail.technical_access}>
        {() => <>
          {limits?.hits?.length ? <RuntimeLimitNotice technical value={{ ...limits, message: "", info_messages: [] }} /> : null}
          {technicalWarnings?.length > 0 && <pre className="whitespace-pre-wrap break-all text-xs">{technicalWarnings.join("\n")}</pre>}
        </>}
      </AdminTechnicalDetails>}
  </>;
}
