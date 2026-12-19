"use client";

import { ReportBlueprintView } from "./ReportBlueprintView";
import { LegacyRunResult } from "./LegacyRunResult";
import { getSkillRunDetailTitle } from "@/lib/skill-run-display";
import { RunFailureMessage, runFailurePresentation } from './RunFailureMessage';
import { DecisionResultView } from "@/components/decision-rules/DecisionResultView";
import type { DecisionResult } from "@/components/decision-rules/types";
import { Component, type ReactNode, useId, useMemo, useState } from "react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { repeatsFailureNotice } from "./CheckCompletion";
import { runWarningPresentation } from "@/lib/run-warning-presentation";
import { RunWarningContent } from "./RunWarningContent";
import { evidenceFloorMarkdown, resultTableBreaks } from "@/lib/result-markdown";
import { WorkflowCardRunResults } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardRunResults';
import { isPatientRecordReport, patientRecordReportText } from "@/lib/patient-record-report";

import type { CheckItemsReportValue } from "./CheckItemsReport";
import { buildPacketResultModel, reportSummary } from "./packet-result-model";
import { CitationOriginalImages, knowledgeVisualRequests } from "@/components/chat/CitationOriginalImages";
import { EvidenceFloorPanel, evidenceFloorVisualRefs } from "./EvidenceFloorPanel";
import { AlertTriangle, FileText } from "lucide-react";
import type { AuthorResultView, RunStatus, SkillRunDetail } from "@/lib/api";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { type KnowledgeSourceOwner, skillRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { StructuredResultPreview } from "@/components/shared/StructuredResultPreview";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { getRunResultStatus } from "@/lib/run-result-status";
import {
  getGeneralRunArtifacts,
  getSkillRunAnalysisResult,
} from "./skillRunReportShell";
import { TERMINAL_SKILL_RUN_STATUSES } from "./skillRunStatus";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { readerLimitMessage, resultAttention } from "@/components/result-view/resultAttention";
import { tableCapacityAttention } from "./packet-result-presentation";
import { PatientRecordReport, PatientRecordVerificationDetails, type PatientRecordReportValue } from "./PatientRecordReport";
import { UserTableReviewSummary } from './UserTableReviewSummary';
import { BatchCheckSummary } from './BatchCheckSummary';
import { RunArtifactDownload, runArtifactDisplayName } from './RunArtifactDownload';
import { CheckRunnerReport, checkRunnerVisualRows, type CheckRunnerReportValue } from './CheckRunnerReport';
import { DocumentSectionResult, documentSectionVisualRows } from './DocumentSectionResult';
import {RuntimeLimitDetails, RuntimeLimitNotice} from './RuntimeLimitNotice';
import {RunStageSummary} from './RunStageSummary';
import {RunAnswers} from './RunAnswers';
import {WorkflowReportParts, workflowReportParts} from './WorkflowReportParts';
import {AnswerSources} from '@/components/knowledge-sources/AnswerSources';
import {SourcePanel} from '@/components/result-view/SourcePanel';
import {KnowledgeSourcePreviewDialog} from '@/components/knowledge-sources/KnowledgeSourcePreviewDialog';
import {answerSourceSelections, knowledgeSourceForRef} from '@/lib/knowledge-grounding';

import {ItemReviewProvider, hasReviewableReport} from '@/components/result-view/ItemReviews';

class LegacyReportBoundary extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

export function RunResultRenderer(props: Omit<Parameters<typeof RunResultContent>[0], 'inlineReviews'>) {
  const analysis = getSkillRunAnalysisResult(props.detail);
  const enabled = hasReviewableReport(analysis.output_object);
  const reportHash = props.detail.item_review_report_hash ?? props.detail.result_view?.item_review_report_hash;
  const saved = analysis.output_object as {schema_version?: string} | undefined;
  const shown = (analysis.patient_record_report_view || saved) as Partial<CheckItemsReportValue> | undefined;
  const inlineReviews = enabled && !!reportHash && saved?.schema_version === 'check_items/v1'
    && shown?.schema_version === 'check_items/v1' && !!shown.completion && Array.isArray(shown.items) && workflowReportParts(props.detail.workflow_trace).length === 0
    && !analysis.table_review_summary && !analysis.batch_check_summary;
  return <ItemReviewProvider runId={props.detail.run_id} enabled={enabled} reportHash={reportHash ?? undefined}
    hidePendingCount={inlineReviews} fallback={!!props.detail.result_view && !inlineReviews}>
    <RunResultContent {...props} inlineReviews={inlineReviews}/>
  </ItemReviewProvider>;
}

function RunResultContent({ detail, inlineReviews, sourceOwner, runPurpose, headerExports = false, statusInHeader = headerExports, onAuthorViewChange, onBatchReadyChange, onBatchOverviewChange, onBatchSummaryChange }: { inlineReviews: boolean; onBatchSummaryChange?: (summary: import('./batchCompletionCopy').BatchCompletionSummary | null) => void; onBatchOverviewChange?: (overview: import("react").ReactNode) => void; onBatchReadyChange?: (ready: boolean) => void; headerExports?: boolean; statusInHeader?: boolean; onAuthorViewChange?: (view: AuthorResultView) => void; markdownOutput?: boolean; detail: SkillRunDetail & {reader_warnings?: unknown[]}; sourceOwner?: KnowledgeSourceOwner | null; runPurpose?: string }) {
  const [selectedSource, setSelectedSource] = useState<{runId: string; ref: string} | null>(null);
  const sourceRunId = sourceOwner?.runtime === 'skill_run' ? sourceOwner.runId : detail.run_id;
  const labelSources = (sourceOwner === undefined || sourceOwner?.runtime === 'skill_run')
    && detail.knowledge_grounding?.sources.some(source => source.document_id.startsWith('label:'));
  const selectedRef = selectedSource?.runId === sourceRunId ? selectedSource.ref : null;
  const selected = selectedRef ? knowledgeSourceForRef(detail.knowledge_grounding, selectedRef) : null;
  const selectedLabel = selected?.document_id.startsWith('label:')
    ? answerSourceSelections(detail.knowledge_grounding).find(selection => selection.group.key === selected.document_id) : null;
  const sourceRefs = Object.fromEntries((selectedLabel?.sources || []).map(source => [source.source_ref,
    {...source, page_no: source.page_no ?? undefined, chunk_id: source.chunk_id ?? undefined, excerpt: source.excerpt ?? undefined}]));
  // Edits replace the shown author result in place; a new detail (refresh) resets it.
  const [edited, setAuthorView] = useState<{ runId: string; view: AuthorResultView } | null>(null);
  const analysis = getSkillRunAnalysisResult(detail);
  const authorView = edited?.runId === detail.run_id ? edited.view : detail.result_view || null;
  const decision = (analysis.output_object as {decision?: DecisionResult} | undefined)?.decision || authorView?.decision;
  const output = analysis.output;
  const artifacts = getGeneralRunArtifacts(detail);
  const savedWarnings = Array.from(new Set([
    ...(Array.isArray(detail.warnings) ? detail.warnings : []),
    ...(Array.isArray(analysis.warnings) ? analysis.warnings : []),
  ].filter(Boolean)));
  const warnings = detail.reader_warnings ?? savedWarnings;
  const hasOutput = typeof output === "string" ? Boolean(output.trim()) : output !== undefined && output !== null;
  const answerNotice = detail.answer_notice;
  const failed = detail.status === 'failed';
  const inlineTechnical = detail.technical_access === true && !failed;
  const failure = detail.error ? runFailurePresentation({ status: String(detail.status), error: detail.error,
    stage: detail.error_stage, userMessage: !hasOutput ? answerNotice : undefined }) : null;
  const answerDiagnostics = inlineTechnical && !!detail.answer_diagnostics?.length ? (
    <AdminTechnicalDetails key={detail.run_id} authorized={detail.technical_access}>
      {() => <pre className="whitespace-pre-wrap break-words">{detail.answer_diagnostics?.join("\n")}</pre>}
    </AdminTechnicalDetails>
  ) : null;
  // A general run carries empty output/artifact/warning slots from the start; those are no result yet.
  const hasAnalysis = Object.values(analysis).some(value => value !== undefined && value !== null && value !== ""
    && !(Array.isArray(value) && value.length === 0)
    && !(typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0));
  const runnerReport = (analysis.output_object as {schema_version?: string; kind?: string} | undefined)?.schema_version === 'check_runner/v1'
    && (analysis.output_object as {kind?: string}).kind === 'object' ? analysis.output_object as CheckRunnerReportValue : null;
  const documentSections = (analysis.output_object as {kind?: string} | undefined)?.kind === "document_sections/v1" ? analysis.output_object : null;
  const recordReport = analysis.patient_record_report_view || analysis.output_object;
  const patientReport = isPatientRecordReport(recordReport)
    || (recordReport as {schema_version?: string} | undefined)?.schema_version === "check_items/v1"
    ? recordReport as PatientRecordReportValue | CheckItemsReportValue : null;
  const packetReport = patientReport as CheckItemsReportValue | null;
  // A versioned report the host already arranged as the author result is data, never reader text.
  const hostSealedReport = !!authorView && authorView.organized !== false && !runnerReport && !documentSections && !patientReport
    && typeof (analysis.output_object as {schema_version?: unknown} | undefined)?.schema_version === 'string';
  const failedLegacyRecord = detail.status === "failed" && !!detail.error && !!patientReport
    && packetReport?.schema_version !== "check_items/v1";
  const packetCompletion = detail.result_completion || packetReport?.result_completion || authorView?.result_completion;
  const authorUnverified = Boolean(authorView?.fields.some(field => field.unverified)
    || authorView?.sections.some(section => section.unverified));
  const packetActive = detail.result_status_facts?.state === "processing" || detail.status === "running" || detail.status === "cancel_requested";
  const packetSummary = useMemo(() => {
    if (packetReport?.schema_version !== "check_items/v1" || !packetReport.completion || !Array.isArray(packetReport.items)) return undefined;
    const report = {...packetReport, packet_presentation: detail.packet_presentation, result_completion: packetCompletion};
    return reportSummary(report, buildPacketResultModel(report), packetActive, authorUnverified);
  }, [packetReport, packetCompletion, detail.packet_presentation, authorUnverified, packetActive]);
  const attentionAnchor = useId();
  const authorReferenceId = authorView && !decision && packetSummary?.authorReferenceReview ? attentionAnchor : undefined;
  const composite = !documentSections && !analysis.table_review_summary && !analysis.batch_check_summary && workflowReportParts(detail.workflow_trace).length > 0;

  const evidenceFloor = analysis.evidence_floor || ((analysis.output_object as { schema_version?: string } | undefined)?.schema_version === 'evidence_floor/v1' ? analysis.output_object : undefined);
  const body = typeof output === "string" ? patientRecordReportText(output) : "";
  const reportMarkdown = evidenceFloor ? evidenceFloorMarkdown(body) : body;
  const headerStatus = statusInHeader ? getRunResultStatus(detail)?.label : undefined;
  const authorAttention = authorView && !decision ? resultAttention(authorView) : [];
  const packetCapacity = packetReport?.schema_version === 'check_items/v1' && packetReport?.completion
    ? tableCapacityAttention({...packetReport, result_completion: packetCompletion}) : undefined;
  const capacityReasonInAuthor = !!packetCapacity && authorAttention.some(item => item.text === packetCapacity.text);
  const recordCompletion = detail.result_completion || patientReport?.result_completion;
  const scopeNote = recordCompletion?.state === 'coverage_unknown' ? recordCompletion.scope_note : null;
  const scopeInAuthor = scopeNote && authorAttention.find(
    item => item.group === 'coverage' && item.text.endsWith(scopeNote));
  const originalCompletion = recordCompletion && scopeNote && scopeInAuthor ? {
    ...recordCompletion, scope_note: null,
    reader_attention: recordCompletion.reader_attention?.filter(item => item.text !== scopeInAuthor.text),
    runtime_limits: recordCompletion.runtime_limits?.message?.endsWith(scopeNote)
      ? {...recordCompletion.runtime_limits, message: ''} : recordCompletion.runtime_limits,
  } : recordCompletion;
  const visualOwner = sourceOwner === undefined ? skillRunKnowledgeSourceOwner(detail.run_id) : sourceOwner;
  const visualSources = detail.knowledge_grounding?.status === 'used' ? detail.knowledge_grounding.sources : [];
  const visualsByRef = new Map(visualSources.flatMap((source, index) => knowledgeVisualRequests(visualOwner, [source], [index + 1]).map(request => [source.source_ref, request] as const)));
  const hasFloor = !composite && !runnerReport && !patientReport && !documentSections;
  const basisRefs = hasFloor ? new Set(evidenceFloorVisualRefs(evidenceFloor, !!authorView?.evidence_review?.length)) : new Set<string>();
  const boundPaths = new Set([
    ...[...basisRefs].flatMap(ref => (ref && visualsByRef.get(ref)?.path) || []),
    ...(documentSections ? documentSectionVisualRows(documentSections).flat().map(request => request.path) : []),
    ...(runnerReport ? [...checkRunnerVisualRows(runnerReport, visualsByRef).values()].flat().map(request => request.path) : []),
  ]);
  const otherVisuals = [...visualsByRef.values()].filter(request => !boundPaths.has(request.path));
  const reportBody = <>
      {composite ? <WorkflowReportParts trace={detail.workflow_trace} completion={detail.result_completion} />
        : documentSections ? <DocumentSectionResult value={{...(documentSections as Record<string, unknown>),result_completion:detail.result_completion}} />
        : runnerReport ? <CheckRunnerReport report={{...runnerReport,result_completion:detail.result_completion}} visualsByRef={visualsByRef}/>
        : patientReport ? <PatientRecordReport key={detail.run_id} technical={inlineTechnical}
          report={{...patientReport,result_completion:packetSummary ? packetCompletion : originalCompletion}}
          packetPresentation={detail.packet_presentation}
          runId={detail.run_id} packetSummary={packetSummary} authorReferenceId={authorReferenceId} headerStatus={headerStatus}
          referenceReasonInAuthor={!!authorView && !decision} capacityReasonInAuthor={capacityReasonInAuthor}
          runFailureShown={failedLegacyRecord} /> : hostSealedReport ? null : hasOutput ? (
        <section className="space-y-3" aria-labelledby="run-result-output-heading">
          <h2 id="run-result-output-heading" className="text-base font-semibold text-primary">结果</h2>
          {typeof output === "string" ? (
            <div className="rounded-[10px] border border-faint bg-secondary px-4 py-4 text-sm leading-7 text-foreground">
              <MarkdownRenderer content={reportMarkdown} remarkPlugins={[resultTableBreaks]} />
            </div>
          ) : (
            <StructuredResultPreview value={output} label="结构化结果" />
          )}
        </section>
      ) : hasAnalysis && !answerNotice ? (
        <section className="space-y-3">
          <h2 className="text-base font-semibold text-primary">分析结果</h2>
          <StructuredResultPreview value={detail.analysis_result} label="分析结果" />
        </section>
      ) : null}
  </>;
  // Sources stay outside the legacy report boundary: a report that fails to
  // render must not hide independently stored, still-valid sources.
  const sources = <>
      {!composite && !runnerReport && !patientReport && !documentSections && <EvidenceFloorPanel value={evidenceFloor}
        compact={!!authorView?.evidence_review?.length} body={reportMarkdown} visualsByRef={visualsByRef} />}
      <CitationOriginalImages requests={otherVisuals} />

      {labelSources ? <>
        <AnswerSources grounding={detail.knowledge_grounding}
          onOpenSource={ref => setSelectedSource({runId: sourceRunId, ref})} />
        {selectedLabel && selectedRef ? <SourcePanel id={selectedRef}
          source={{...sourceRefs[selectedRef], refs:selectedLabel.sources.map(source => source.source_ref)}}
          refs={sourceRefs} runId={sourceRunId} /> : null}
        <KnowledgeSourcePreviewDialog open={Boolean(selected && !selectedLabel)}
          onOpenChange={open => {if (!open) setSelectedSource(null);}}
          owner={sourceOwner === undefined ? skillRunKnowledgeSourceOwner(detail.run_id) : sourceOwner}
          sourceRef={selected && !selectedLabel ? selectedRef : null}
          initialPage={selected?.page_no} docTitle={selected?.document_name} />
      </> : <AnswerSourcesWithPreview
        grounding={detail.knowledge_grounding}
        owner={sourceOwner === undefined ? skillRunKnowledgeSourceOwner(detail.run_id) : sourceOwner}
      />}
  </>;
  const original = <>{reportBody}{sources}</>;

  const tableBatch = (analysis.table_review_summary as Record<string, unknown> | undefined)?.kind === 'user_table_review/v1';
  const recordBatch = (analysis.batch_check_summary as Record<string, unknown> | undefined)?.kind === 'encounter_batch_summary_v1';

  const legacy = !composite && detail.result_view_source === 'legacy' && detail.status === 'success' && !authorView && !decision;
  const limits = detail.result_completion?.runtime_limits;
  // Nothing usable was produced: the one plain sentence stands alone; raw limit wording stays in technical views.
  const noUsableResult = !!detail.result_completion?.no_usable_result;
  const publicLimits = limits && !noUsableResult ? {...limits, message: readerLimitMessage(detail.result_completion)} : undefined;
  const legacyResultProps = { runId: detail.run_id, output, outputObject: analysis.output_object, technicalAccess: detail.technical_access };
  const publicWarnings = new Map<string, Set<string>>();
  const technicalWarnings = new Set<string>();
  const useSavedWarningDiagnostics = inlineTechnical && detail.status === 'success' && !authorView && detail.reader_warnings != null;
  for (const warning of warnings) {
    const {message, technical: original} = runWarningPresentation(warning);
    const technical = useSavedWarningDiagnostics ? '' : original;
    if (failed && technical) technicalWarnings.add(technical);
    if (!message || failedLegacyRecord && (repeatsFailureNotice(message)
      || originalCompletion?.reader_attention?.some(item => item.text === message))) {
      if (technical) technicalWarnings.add(technical);
      continue;
    }
    const originals = publicWarnings.get(message) || new Set<string>();
    if (technical && technical !== message) originals.add(technical);
    publicWarnings.set(message, originals);
  }
  if (useSavedWarningDiagnostics) {
    for (const warning of savedWarnings) {
      const {technical} = runWarningPresentation(warning);
      if (technical && !publicWarnings.has(technical)) technicalWarnings.add(technical);
    }
  }
  const reminders = (!authorView || tableBatch || recordBatch) && (publicWarnings.size > 0 || inlineTechnical && technicalWarnings.size > 0) ? (
    <section className="space-y-2">
      {!!publicWarnings.size && <h2 className="flex items-center gap-2 text-base font-semibold text-warning-fg">
        <AlertTriangle className="size-4" />
        提醒
      </h2>}
      {[...publicWarnings].map(([message, originals]) => (
        <Alert key={message}>
          <AlertDescription>
            <RunWarningContent message={message} originals={failed ? [] : [...originals]} technicalAccess={inlineTechnical} />
          </AlertDescription>
        </Alert>
      ))}
      {inlineTechnical && <RunWarningContent originals={[...technicalWarnings]} technicalAccess />}
    </section>
  ) : null;
  const failedDiagnostics = failed && detail.technical_access === true ? (() => {
    const originalError = failure?.original || (tableBatch || recordBatch ? detail.error : undefined);
    const originals = [...new Set([originalError, ...(detail.answer_diagnostics || []),
      ...(authorView?.attention_technical || []), ...technicalWarnings,
      ...savedWarnings.map(warning => runWarningPresentation(warning).technical)].filter(Boolean))];
    const limitDetails = new Map<string, NonNullable<typeof limits>>();
    for (const value of [limits, recordCompletion?.runtime_limits, authorView?.result_completion?.runtime_limits]) {
      if (value?.hits?.length) limitDetails.set(JSON.stringify([value.hits, value.frozen_ref]), value);
    }
    const record = isPatientRecordReport(recordReport) ? recordReport as PatientRecordReportValue : undefined;
    const ruleDetails = packetReport?.schema_version === 'check_items/v1' && Array.isArray(packetReport.items)
      ? [...new Set(packetReport.items.flatMap(item => (item.basis || []).filter(basis => basis.role === 'local_rule_original')
        .map(basis => [basis.rule_id, basis.skill_version_id && `技能版本 ${basis.skill_version_id}`].filter(Boolean).join(' · '))))].filter(Boolean) : [];
    return (originals.length || limitDetails.size || record || ruleDetails.length) ? (
      <AdminTechnicalDetails key={detail.run_id} authorized>
        {() => <div className="space-y-3">
          {!!originals.length && <pre className="whitespace-pre-wrap break-words">{originals.join('\n')}</pre>}
          {[...limitDetails].map(([key, value]) => <RuntimeLimitDetails key={key} value={value} />)}
          {record && <PatientRecordVerificationDetails report={record} />}
          {ruleDetails.map(text => <p key={text}>{text}</p>)}
        </div>}
      </AdminTechnicalDetails>
    ) : null;
  })() : null;
  if (tableBatch || recordBatch) {
    const batchProps = {runId: detail.run_id, runStatus: detail.status, embedded: headerExports,
      onReady: onBatchReadyChange, onOverviewChange: onBatchOverviewChange, onSummaryChange: onBatchSummaryChange};
    const summary = tableBatch ? <UserTableReviewSummary {...batchProps} technicalAccess={detail.technical_access} />
      : <BatchCheckSummary {...batchProps} />;
    return failed ? <>{summary}{reminders}{failedDiagnostics}</> : summary;
  }
  if (legacy && !patientReport && !runnerReport && !documentSections && !detail.report_blueprint_view) {
    return <><RuntimeLimitNotice technical={detail.technical_access} value={publicLimits} />
      <LegacyRunResult {...legacyResultProps} />{answerNotice && <p className="text-sm text-muted-foreground">{answerNotice}</p>}
      {answerDiagnostics}{reminders}<CitationOriginalImages requests={[...visualsByRef.values()]} /></>;
  }

  return (
    <div className="space-y-6 rounded-[12px] border border-faint bg-surface px-5 py-5" data-testid="run-result-renderer">
      {(decision || !authorView && !runnerReport && !patientReport && !documentSections) &&
        <RuntimeLimitNotice technical={inlineTechnical} value={publicLimits} />}
      {detail.record_version_status === "voided" ? <Alert><AlertDescription>引用的病历版本已作废</AlertDescription></Alert> : null}
      <RunAnswers answers={detail.run_answers} />
      {failure ? (
        <Alert variant="destructive">
          <AlertDescription>
            <RunFailureMessage {...failure} technicalAccess={inlineTechnical} />
          </AlertDescription>
        </Alert>
      ) : null}
      {composite ? <details><summary className="cursor-pointer text-sm">查看处理步骤</summary>
        <WorkflowCardRunResults snapshot={detail.skill_version_snapshot?.workflow_cards_display_snapshot}
          trace={detail.workflow_trace} status={String(detail.status)} runId={detail.run_id} purpose={runPurpose} summariesHidden />
      </details> : <WorkflowCardRunResults snapshot={detail.skill_version_snapshot?.workflow_cards_display_snapshot}
        trace={detail.workflow_trace} status={String(detail.status)} runId={detail.run_id} grounding={detail.knowledge_grounding} purpose={runPurpose} />}

      {!hasOutput && !hasAnalysis && !detail.error && !answerNotice ? (
        <div className="rounded-[10px] border border-dashed border-faint px-4 py-10 text-center">
          {!headerStatus && <RunResultStatusBadge run={detail} />}
          <p className="mt-3 text-sm text-muted-foreground">{TERMINAL_SKILL_RUN_STATUSES.has(detail.status as RunStatus)
            ? "这次没有可查看的运行结果。" : "运行结果将在完成后显示在这里。"}</p>
          {(detail.packet_progress || !!detail.business_stages?.length) &&
            <RunStageSummary packet={detail.packet_progress} stages={detail.business_stages} />}
        </div>
      ) : null}

      {detail.report_blueprint_view ? <>
        <ReportBlueprintView key={detail.run_id} view={detail.report_blueprint_view} runId={detail.run_id} />
        <details className="rounded-[10px] border border-faint px-4 py-3" open={visualsByRef.size > 0 || boundPaths.size > 0 || undefined}>
          <summary className="cursor-pointer text-sm">查看逐项检查与原文</summary>
          <div className="mt-4 space-y-6">{original}</div>
        </details>
      </> : composite ? original : decision ? <DecisionResultView decision={decision} view={authorView} objectLabel={detail.object_display_name || "本次对象"} >{authorView?.editable ? <details><summary>人工修改结果</summary><AuthorResult runId={detail.run_id} view={authorView} warnings={warnings} technicalAccess={inlineTechnical} showExport={!headerExports} onChange={view => { setAuthorView({ runId: detail.run_id, view }); onAuthorViewChange?.(view); }} /></details> : null}</DecisionResultView> : authorView ? <>
        <AuthorResult key={detail.run_id} runId={detail.run_id} view={authorView} warnings={warnings} technicalAccess={inlineTechnical}
          packetSummary={packetSummary} attentionId={authorReferenceId} headerStatus={headerStatus} showExport={!headerExports}
          exportName={getSkillRunDetailTitle(detail)} onChange={view => { setAuthorView({ runId: detail.run_id, view }); onAuthorViewChange?.(view); }} />
      </> : legacy ? <>
        <LegacyReportBoundary key={detail.run_id} fallback={
          <LegacyRunResult {...legacyResultProps} showDownload={Boolean(detail.technical_access)} />
        }>
          {reportBody}
          {detail.technical_access && <LegacyRunResult {...legacyResultProps} showLegacyNotice={false} />}
        </LegacyReportBoundary>
        {sources}
      </> : original}

      {decision && !authorView && !detail.report_blueprint_view && <CitationOriginalImages requests={[...visualsByRef.values()]} />}
      {answerNotice && (hasOutput || !detail.error) && <p className="text-sm text-muted-foreground">{answerNotice}</p>}
      {answerDiagnostics}
      {reminders}
      {failedDiagnostics}

      {artifacts.length > 0 ? (
        <section className="space-y-3">
          <h2 className="text-base font-semibold">生成文件</h2>
          <div className="space-y-2">
            {artifacts.map((artifact, index) => {
              const name = runArtifactDisplayName(artifact, detail.capability_name, detail.started_at || detail.created_at);
              return <div key={`${name}-${index}`} className="flex items-center gap-3 rounded-[10px] border border-faint px-4 py-3">
                <div className="flex size-8 items-center justify-center rounded-[8px] bg-secondary text-primary">
                  <FileText className="size-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">{name}</div>
                </div>
                <RunArtifactDownload runId={detail.run_id} artifact={artifact} name={name} />
              </div>;
            })}
          </div>
        </section>
      ) : null}

      {detail.platform_context ? <PlatformContextSection context={detail.platform_context} /> : null}
      {!composite && authorView ? <>
        {/* The run's own result stays one click away; when it could not be arranged, it is what the reader needs. */}
        <details className="rounded-[10px] border border-faint px-4 py-3" open={(authorView.organized === false && !noUsableResult) || visualsByRef.size > 0 || boundPaths.size > 0} data-testid="original-record">
          <summary className="cursor-pointer text-sm text-muted-foreground">{noUsableResult ? "模型原始输出（未核实，仅供排查）"
            : authorView.organized === false ? "这次没能整理成报告，下面是整理前的内容"
            : packetSummary ? "查看逐项检查与原文" : hostSealedReport ? "查看原文出处" : "查看整理前的内容"}{inlineReviews && authorView.organized !== false && "（含逐条复核）"}</summary>
          <div className="mt-4 space-y-6">{original}</div>
        </details>
      </> : null}
    </div>
  );
}
