"use client";
import { localTime } from "@/lib/local-time";

// 运行诊断（只读）：按 run id 查看脱敏后的执行路径、配置摘要和失败分类。
// 本页不提供重跑、取消、修复、队列管理等操作。
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  Clock,
  Loader2,
  Search,
  XCircle,
} from "lucide-react";

import {
  fetchRuntimeDiagnostic,
  type RuntimeDiagnosticReport,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import Link from "next/link";
import { normalizeRunReturnHref } from "@/lib/skill-studio-navigation";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Tone = "success" | "danger" | "warning" | "secondary" | "info";

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : value === null || value === undefined ? "" : String(value);
}

function asBool(value: unknown): boolean {
  return value === true;
}

function SummaryBanner({ report }: { report: RuntimeDiagnosticReport }) {
  let tone = "border-faint bg-surface-raised text-muted-foreground";
  let icon = <CircleHelp className="mt-0.5 size-5 shrink-0" />;
  let title = "诊断结果";
  if (report.run_family === "not_found") {
    tone = "border-warning-border bg-warning-bg text-warning-fg";
    icon = <AlertTriangle className="mt-0.5 size-5 shrink-0" />;
    title = "没有找到该运行记录";
  } else if (report.diagnosis.category === "in_progress") {
    tone = "border-warning-border bg-warning-bg text-warning-fg";
    icon = <Clock className="mt-0.5 size-5 shrink-0" />;
    title = "运行仍在进行";
  } else if (report.ok) {
    tone = "border-success-border bg-success-bg text-success-fg";
    icon = <CheckCircle2 className="mt-0.5 size-5 shrink-0" />;
    title = "运行诊断未发现问题。";
  } else {
    tone = "border-danger-border bg-danger-bg text-danger-fg";
    icon = <XCircle className="mt-0.5 size-5 shrink-0" />;
    title = "这次运行未完成，请核对下方原因。";
  }
  return (
    <div className={`flex items-start gap-3 rounded-lg border p-4 ${tone}`}>
      {icon}
      <p className="font-medium">{title}</p>
    </div>
  );
}

function KeyValue({ label, value }: { label: string; value: unknown }) {
  const text = asString(value);
  if (!text) return null;
  return (
    <div className="flex items-baseline justify-between gap-3 text-sm">
      <span className="shrink-0 text-muted-foreground">{label}</span>
      <span className="break-all text-right font-mono text-xs">{text}</span>
    </div>
  );
}

function ActionList({ title, items, tone }: { title: string; items: string[]; tone: "danger" | "warning" | "default" }) {
  if (!items.length) return null;
  const color = tone === "danger" ? "text-danger-fg" : tone === "warning" ? "text-warning-fg" : "text-muted-foreground";
  return (
    <PageSectionCard title={title} contentClassName="px-6 py-5">
      <ul className={`list-disc space-y-1 pl-5 text-sm ${color}`}>
        {items.slice(0, 12).map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </PageSectionCard>
  );
}

function IdentityPanel({ report }: { report: RuntimeDiagnosticReport }) {
  const identity = asRecord(report.resolved_identity);
  const external = asRecord(report.external_run);
  return (
    <PageSectionCard title="身份解析" description="只展示 ID 与状态，不展示请求体或结果正文。" contentClassName="px-6 py-5">
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2">
          <KeyValue label="输入类型" value={report.input.run_id_type} />
          <KeyValue label="External Run" value={identity.external_run_id} />
          <KeyValue label="Internal Run" value={identity.internal_run_id} />
          <KeyValue label="External Skill" value={identity.external_skill_id} />
        </div>
        <div className="space-y-2">
          <KeyValue label="Skill Code" value={identity.skill_code} />
          <KeyValue label="Tenant" value={identity.tenant_name || identity.tenant_id} />
          <KeyValue label="Adapter" value={external.adapter_kind} />
          <KeyValue label="Status" value={external.status} />
        </div>
      </div>
    </PageSectionCard>
  );
}

function RuntimePanel({ report }: { report: RuntimeDiagnosticReport }) {
  const runtime = asRecord(report.runtime);
  const llm = asRecord(runtime.llm_route);
  const ocr = asRecord(runtime.ocr);
  const embedding = asRecord(runtime.embedding);
  return (
    <PageSectionCard title="运行路径与配置解释" contentClassName="px-6 py-5">
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">LLM Route</div>
          <div className="space-y-2 text-sm">
            <KeyValue label="模式" value={llm.effective_mode} />
            <KeyValue label="Registry" value={llm.model_registry_enabled} />
            <KeyValue label="默认模型" value={llm.default_model} />
            <p className="text-xs text-muted-foreground">{asString(llm.summary)}</p>
          </div>
        </div>
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">OCR</div>
          <div className="space-y-2 text-sm">
            <KeyValue label="状态" value={ocr.status} />
            <KeyValue label="解析策略" value={ocr.pdf_parse_engine_default} />
            <KeyValue label="backend max" value={ocr.backend_vlm_ocr_max_pages} />
            <KeyValue label="adapter max" value={ocr.adapter_vllm_max_pages} />
            {asBool(ocr.truncation_risk) ? <Badge variant="warning">页数截断风险</Badge> : null}
            <p className="text-xs text-muted-foreground">{asString(ocr.summary)}</p>
          </div>
        </div>
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">Worker / Embedding</div>
          <div className="space-y-2 text-sm">
            <KeyValue label="worker" value={runtime.worker_id} />
            <KeyValue label="heartbeat" value={runtime.worker_heartbeat_at} />
            <KeyValue label="embedding" value={embedding.provider} />
            <KeyValue label="模型" value={embedding.model} />
            <KeyValue label="Qdrant" value={embedding.qdrant_collection} />
          </div>
        </div>
      </div>
    </PageSectionCard>
  );
}

function InternalRunsPanel({ report }: { report: RuntimeDiagnosticReport }) {
  const general = asRecord(report.internal_runs.general);
  const review = asRecord(report.internal_runs.review);
  const qcRun = asRecord(review.current_qc_run);
  const analysis = asRecord(review.analysis_result_summary);
  return (
    <PageSectionCard title="内部运行摘要" contentClassName="px-6 py-5">
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">General Run</div>
          <div className="space-y-2">
            <KeyValue label="run_id" value={general.run_id} />
            <KeyValue label="status" value={general.status} />
            <KeyValue label="error_stage" value={general.error_stage} />
            <KeyValue label="protocol" value={general.execution_protocol} />
          </div>
        </div>
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">Review Run</div>
          <div className="space-y-2">
            <KeyValue label="run_id" value={review.run_id} />
            <KeyValue label="status" value={review.status} />
            <KeyValue label="final_outcome" value={review.final_outcome} />
            <KeyValue label="schema" value={review.result_schema_version} />
            <KeyValue label="analysis" value={analysis.present ? "present (raw omitted)" : ""} />
          </div>
        </div>
        <div className="rounded-lg border border-border p-4">
          <div className="mb-2 font-medium">Active QC Run</div>
          <div className="space-y-2">
            <KeyValue label="qc_run_id" value={qcRun.qc_run_id} />
            <KeyValue label="status" value={qcRun.status} />
            <KeyValue label="parser" value={qcRun.parser_version} />
            <KeyValue label="model" value={qcRun.model_name} />
            <KeyValue label="path" value={qcRun.execution_path} />
          </div>
        </div>
      </div>
    </PageSectionCard>
  );
}

function TimelinePanel({ report }: { report: RuntimeDiagnosticReport }) {
  const timeline = report.timeline || [];
  return (
    <PageSectionCard title="事件时间线" description="按 seq 排序；事件正文与 payload 均不返回。" contentClassName="px-6 py-5">
      {timeline.length ? (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="bg-secondary text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">Run</th>
                <th className="px-3 py-2 font-medium">Seq</th>
                <th className="px-3 py-2 font-medium">Type</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Label</th>
                <th className="px-3 py-2 font-medium">Time</th>
              </tr>
            </thead>
            <tbody>
              {timeline.slice(0, 80).map((event, index) => (
                <tr key={`${event.run_kind}-${event.seq}-${index}`} className="border-t border-border">
                  <td className="px-3 py-2">{asString(event.run_kind)}</td>
                  <td className="px-3 py-2 font-mono text-xs">{asString(event.seq)}</td>
                  <td className="px-3 py-2">{asString(event.event_type)}</td>
                  <td className="px-3 py-2">{asString(event.status)}</td>
                  <td className="px-3 py-2">{asString(event.label)}</td>
                  <td className="px-3 py-2 text-xs text-muted-foreground">{asString(event.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">没有可展示的事件记录。</p>
      )}
    </PageSectionCard>
  );
}

function SignalPanel({ report }: { report: RuntimeDiagnosticReport }) {
  const signals = asRecord(report.diagnosis.signals);
  const active = Object.entries(signals).filter(([, value]) => value === true);
  return (
    <PageSectionCard title="诊断信号" contentClassName="px-6 py-5">
      {active.length ? (
        <div className="flex flex-wrap gap-2">
          {active.map(([key]) => (
            <Badge key={key} variant="warning">{key}</Badge>
          ))}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">未命中特定失败分类信号。</p>
      )}
    </PageSectionCard>
  );
}

export default function RuntimeDiagnosticsPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [runId, setRunId] = useState("");
  const [returnHref, setReturnHref] = useState("/platform-config");
  const initialQueryRead = useRef(false);
  const [report, setReport] = useState<RuntimeDiagnosticReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  const normalizedRunId = useMemo(() => runId.trim(), [runId]);

  async function queryRun(value: string) {
    setLoading(true);
    setError(null);
    try {
      setReport(await fetchRuntimeDiagnostic(value));
    } catch {
      setError("暂时无法读取运行诊断，请确认运行编号后重试。");
      setReport(null);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (user?.role !== "admin" || initialQueryRead.current) return;
    initialQueryRead.current = true;
    const query = new URLSearchParams(window.location.search);
    const presetId = query.get("run_id")?.trim();
    const returnTo = query.get("returnTo");
    if (returnTo) setReturnHref(normalizeRunReturnHref(returnTo));
    if (presetId) {
      setRunId(presetId);
      void queryRun(presetId);
    }
  }, [user?.role]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (normalizedRunId) void queryRun(normalizedRunId);
  }

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-5">
          <div className="flex items-end justify-between gap-4">
            <PageHeader title="运行诊断" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
            <Button asChild variant="outline"><Link href={returnHref}>返回</Link></Button>
          </div>
          <PageSectionCard title="查询" contentClassName="px-6 py-5">
            <form onSubmit={handleSubmit} className="flex flex-col gap-3 sm:flex-row">
              <Input
                value={runId}
                onChange={(event) => setRunId(event.target.value)}
                placeholder="输入运行编号"
                className="font-mono"
                aria-label="运行编号"
              />
              <Button type="submit" disabled={loading || !normalizedRunId} className="sm:w-28">
                {loading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Search className="mr-2 size-4" />}
                查询
              </Button>
            </form>
            {error ? (
              <div className="mt-3 flex items-start gap-2 rounded-md border border-danger-border bg-danger-bg p-3 text-sm text-danger-fg">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" />
                <span>{error}</span>
              </div>
            ) : null}
          </PageSectionCard>

          {!report && !loading ? (
            <div className="flex items-start gap-3 rounded-lg border border-faint bg-surface-raised p-4 text-muted-foreground">
              <Clock className="mt-0.5 size-5 shrink-0" />
              <div>
                <div className="font-medium">尚未查询</div>
                <p className="mt-1 text-sm">输入运行编号后查看诊断。</p>
              </div>
            </div>
          ) : null}

          {report ? (
            <>
              <SummaryBanner report={report} />
              <div className="grid gap-4 lg:grid-cols-2">
                <ActionList title="阻断项" items={report.blockers} tone="danger" />
                <ActionList title="建议动作" items={report.next_actions} tone="default" />
              </div>
              <ActionList title="警告" items={report.warnings} tone="warning" />
              <AdminTechnicalDetails className="rounded-lg border border-faint p-4">
                {() => <div className="space-y-4">
                  <IdentityPanel report={report} />
                  <RuntimePanel report={report} />
                  <SignalPanel report={report} />
                  <InternalRunsPanel report={report} />
                  <TimelinePanel report={report} />
                </div>}
              </AdminTechnicalDetails>
            </>
          ) : null}
        </div>
      </Main>
    </>
  );
}
