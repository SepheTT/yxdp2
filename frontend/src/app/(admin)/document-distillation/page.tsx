"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Database,
  FileCheck2,
  Loader2,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";

import {
  ApiRequestError,
  applyDocumentDistillationReview,
  buildDocumentDistillationReviewPack,
  exportDocumentDistillationDbReviewPack,
  getDocumentDistillationStatus,
  importDocumentDistillationStaging,
  parseDocumentDistillationRun,
  prepareDocumentDistillationRun,
  queryDocumentDistillationSourceGrounding,
  sealDocumentDistillationRun,
  validateDocumentDistillationRun,
  type DocumentDistillationActionResult,
  type DocumentDistillationStatus,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  getDocumentDistillationActionSuccessMessage,
  getDocumentDistillationPrimaryAction,
  getDocumentDistillationStatusTone,
  hasForbiddenDocumentDistillationContent,
  type DocumentDistillationActionKind,
} from "@/lib/document-distillation-workbench";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";

const DEFAULT_RUN_ID = "anti-seizure-adr-real-run";

type Notice = {
  tone: "success" | "warning" | "danger" | "info";
  message: string;
};

function parseJsonObject(value: string, label: string): Record<string, unknown> {
  const trimmed = value.trim();
  if (!trimmed) return {};
  const parsed = JSON.parse(trimmed) as unknown;
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(`${label} 必须是 JSON object`);
  }
  return parsed as Record<string, unknown>;
}

function formatError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    return error.error_code ? `${error.error_code}: ${error.message}` : error.message;
  }
  if (error instanceof Error) return error.message;
  return String(error);
}

function StatusBadge({ status }: { status: DocumentDistillationStatus | null }) {
  const tone = getDocumentDistillationStatusTone(status);
  const label = !status
    ? "未查询"
    : status.source_grounding_ready
      ? "可查询"
      : status.go_qualified === true
        ? "已通过"
        : status.go_qualified === false
          ? "需修复"
          : status.next_action || "处理中";
  return <Badge variant={tone}>{label}</Badge>;
}

function Stat({ label, value }: { label: string; value: string | number | boolean | null | undefined }) {
  return (
    <div className="min-w-0 rounded-sm border border-border-faint bg-surface-subtle px-3 py-2">
      <div className="text-caption text-muted-foreground">{label}</div>
      <div className="mt-1 truncate font-mono text-sm text-foreground">{value === undefined || value === null || value === "" ? "-" : String(value)}</div>
    </div>
  );
}

function SafeJsonView({ value }: { value: unknown }) {
  if (!value) {
    return <div className="rounded-sm border border-border-faint bg-surface-subtle px-3 py-2 text-sm text-muted-foreground">暂无结果</div>;
  }
  if (hasForbiddenDocumentDistillationContent(value)) {
    return (
      <div className="flex items-start gap-2 rounded-sm border border-danger-border bg-danger-bg px-3 py-2 text-sm text-danger-fg">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" />
        <span>结果含未脱敏字段，已停止渲染。</span>
      </div>
    );
  }
  return (
    <pre className="max-h-[320px] overflow-auto rounded-sm border border-border-faint bg-surface-subtle p-3 text-xs leading-5 text-muted-foreground">
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

function noticeClasses(tone: Notice["tone"]): string {
  if (tone === "success") return "border-success-border bg-success-bg text-success-fg";
  if (tone === "warning") return "border-warning-border bg-warning-bg text-warning-fg";
  if (tone === "danger") return "border-danger-border bg-danger-bg text-danger-fg";
  return "border-info-border bg-info-bg text-info-fg";
}

export default function DocumentDistillationPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [runId, setRunId] = useState(DEFAULT_RUN_ID);
  const [collectionId, setCollectionId] = useState("");
  const [query, setQuery] = useState("");
  const [sourceManifestText, setSourceManifestText] = useState("");
  const [sourcePacketText, setSourcePacketText] = useState("");
  const [promptText, setPromptText] = useState("");
  const [modelProfileText, setModelProfileText] = useState("");
  const [modelOrAgent, setModelOrAgent] = useState("manual_capture");
  const [distillerSessionId, setDistillerSessionId] = useState("");
  const [decisionPackText, setDecisionPackText] = useState("");
  const [status, setStatus] = useState<DocumentDistillationStatus | null>(null);
  const [lastResult, setLastResult] = useState<DocumentDistillationActionResult | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState<DocumentDistillationActionKind | null>(null);

  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  const primaryAction = useMemo(() => getDocumentDistillationPrimaryAction(status), [status]);
  const canRun = runId.trim().length > 0 && !loading && !busyAction;
  const canImportStaging = canRun && status?.go_qualified === true;
  const primaryActionDisabled = !canRun
    || primaryAction.disabled
    || (primaryAction.kind === "import-staging" && !canImportStaging);

  if (!user || user.role !== "admin") {
    return null;
  }

  async function refreshStatus() {
    if (!runId.trim()) return;
    setLoading(true);
    setNotice(null);
    try {
      const data = await getDocumentDistillationStatus(runId.trim(), collectionId.trim() || undefined);
      setStatus(data);
      setLastResult(data as unknown as DocumentDistillationActionResult);
    } catch (error) {
      setNotice({ tone: "danger", message: formatError(error) });
    } finally {
      setLoading(false);
    }
  }

  async function runAction(kind: DocumentDistillationActionKind) {
    if (!runId.trim()) {
      setNotice({ tone: "warning", message: "run_id 不能为空" });
      return;
    }
    setBusyAction(kind);
    setNotice(null);
    try {
      let result: DocumentDistillationActionResult;
      if (kind === "prepare") {
        result = await prepareDocumentDistillationRun(runId.trim(), {
          source_manifest: parseJsonObject(sourceManifestText, "source_manifest"),
          source_packet_text: sourcePacketText || undefined,
          prompt_text: promptText || undefined,
          model_profile: parseJsonObject(modelProfileText, "model_profile"),
        });
      } else if (kind === "seal") {
        result = await sealDocumentDistillationRun(runId.trim(), {
          model_or_agent: modelOrAgent.trim() || "manual_capture",
          distiller_session_id: distillerSessionId.trim(),
          capture_method: "manual_capture",
          post_edited: false,
        });
      } else if (kind === "parse") {
        result = await parseDocumentDistillationRun(runId.trim());
      } else if (kind === "review-pack") {
        result = await buildDocumentDistillationReviewPack(runId.trim());
      } else if (kind === "validate") {
        result = await validateDocumentDistillationRun(runId.trim());
      } else if (kind === "import-staging") {
        result = await importDocumentDistillationStaging(runId.trim(), {
          collection_id: collectionId.trim() || undefined,
          apply: false,
        });
      } else if (kind === "export-db-review-pack") {
        result = await exportDocumentDistillationDbReviewPack(runId.trim(), collectionId.trim() || undefined);
      } else if (kind === "apply-review") {
        result = await applyDocumentDistillationReview(runId.trim(), {
          decision_pack: parseJsonObject(decisionPackText, "decision_pack"),
          apply: false,
        });
      } else if (kind === "query-source-grounding") {
        result = await queryDocumentDistillationSourceGrounding(runId.trim(), collectionId.trim() || undefined, query.trim() || undefined);
      } else {
        await refreshStatus();
        return;
      }
      setLastResult(result);
      setNotice({ tone: "success", message: getDocumentDistillationActionSuccessMessage(kind) });
      await refreshStatus();
    } catch (error) {
      setNotice({ tone: "danger", message: formatError(error) });
    } finally {
      setBusyAction(null);
    }
  }

  function handleStatusSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void refreshStatus();
  }

  return (
    <>
      <Header fixed>
        <div className="flex min-w-0 items-center gap-3">
          <FileCheck2 className="size-5 text-muted-foreground" />
          <h1 className="truncate text-lg font-semibold">文档蒸馏工作台</h1>
          <StatusBadge status={status} />
        </div>
      </Header>
      <Main>
        <section className="space-y-4">
          <form onSubmit={handleStatusSubmit} className="grid gap-3 lg:grid-cols-[minmax(220px,1fr)_minmax(220px,1fr)_auto]">
            <div className="space-y-1.5">
              <Label htmlFor="distillation-run-id">run_id</Label>
              <Input
                id="distillation-run-id"
                value={runId}
                onChange={(event) => setRunId(event.target.value)}
                placeholder="anti-seizure-adr-real-run"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="distillation-collection-id">collection_id</Label>
              <Input
                id="distillation-collection-id"
                value={collectionId}
                onChange={(event) => setCollectionId(event.target.value)}
                placeholder="可选"
              />
            </div>
            <div className="flex items-end gap-2">
              <Button type="submit" variant="outline" disabled={loading || !!busyAction}>
                {loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCw className="size-4" />}
                状态
              </Button>
              <Button
                type="button"
                data-testid="primary-action"
                variant={primaryAction.tone === "accent" ? "default" : primaryAction.tone === "warning" ? "secondary" : "outline"}
                disabled={primaryActionDisabled}
                onClick={() => void runAction(primaryAction.kind)}
              >
                {busyAction === primaryAction.kind ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />}
                {primaryAction.label}
              </Button>
            </div>
          </form>

          {notice ? (
            <div className={`flex items-start gap-2 rounded-sm border px-3 py-2 text-sm ${noticeClasses(notice.tone)}`}>
              {notice.tone === "success" ? <CheckCircle2 className="mt-0.5 size-4 shrink-0" /> : <AlertTriangle className="mt-0.5 size-4 shrink-0" />}
              <span>{notice.message}</span>
            </div>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Stat label="下一步" value={status?.next_action} />
            <Stat label="go qualified" value={status?.go_qualified} />
            <Stat label="collection" value={status?.collection_exists ? status.collection_status || "exists" : "missing"} />
            <Stat label="source grounding" value={status?.source_grounding_ready} />
          </div>
        </section>

        {status?.blocking_reasons?.length ? (
          <PageSectionCard title="阻断原因" contentClassName="px-4 py-3">
            <div className="flex flex-wrap gap-2">
              {status.blocking_reasons.map((reason) => (
                <Badge key={reason} variant="warning">{reason}</Badge>
              ))}
            </div>
          </PageSectionCard>
        ) : null}

        <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
          <PageSectionCard title="输入" contentClassName="px-4 py-4">
            <Tabs defaultValue="packet">
              <TabsList>
                <TabsTrigger value="packet">资料包</TabsTrigger>
                <TabsTrigger value="seal">封存</TabsTrigger>
                <TabsTrigger value="review">审核</TabsTrigger>
                <TabsTrigger value="query">查询</TabsTrigger>
              </TabsList>
              <TabsContent value="packet" className="mt-4 space-y-3">
                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="source-manifest">source_manifest</Label>
                    <Textarea id="source-manifest" className="min-h-[180px] font-mono text-xs" value={sourceManifestText} onChange={(event) => setSourceManifestText(event.target.value)} placeholder='{"source_id":"..."}' />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="model-profile">model_profile</Label>
                    <Textarea id="model-profile" className="min-h-[180px] font-mono text-xs" value={modelProfileText} onChange={(event) => setModelProfileText(event.target.value)} placeholder='{"model_or_agent":"..."}' />
                  </div>
                </div>
                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="space-y-1.5">
                    <Label htmlFor="source-packet">source_packet</Label>
                    <Textarea id="source-packet" className="min-h-[160px] font-mono text-xs" value={sourcePacketText} onChange={(event) => setSourcePacketText(event.target.value)} />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="prompt-text">prompt</Label>
                    <Textarea id="prompt-text" className="min-h-[160px] font-mono text-xs" value={promptText} onChange={(event) => setPromptText(event.target.value)} />
                  </div>
                </div>
              </TabsContent>
              <TabsContent value="seal" className="mt-4 grid gap-3 md:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="model-or-agent">model_or_agent</Label>
                  <Input id="model-or-agent" value={modelOrAgent} onChange={(event) => setModelOrAgent(event.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="distiller-session-id">distiller_session_id</Label>
                  <Input id="distiller-session-id" value={distillerSessionId} onChange={(event) => setDistillerSessionId(event.target.value)} />
                </div>
              </TabsContent>
              <TabsContent value="review" className="mt-4 space-y-1.5">
                <Label htmlFor="decision-pack">review_decision_pack</Label>
                <Textarea id="decision-pack" className="min-h-[240px] font-mono text-xs" value={decisionPackText} onChange={(event) => setDecisionPackText(event.target.value)} placeholder='{"decisions":[...]}' />
              </TabsContent>
              <TabsContent value="query" className="mt-4 space-y-1.5">
                <Label htmlFor="source-grounding-query">query</Label>
                <Input id="source-grounding-query" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="可选" />
              </TabsContent>
            </Tabs>
          </PageSectionCard>

          <div className="space-y-4">
            <PageSectionCard title="次级操作" contentClassName="px-4 py-4">
              <div className="grid gap-2">
                <Button variant="outline" size="sm" onClick={() => void runAction("validate")} disabled={!canRun}>
                  <ShieldCheck className="size-4" />
                  校验
                </Button>
                <Button variant="outline" size="sm" onClick={() => void runAction("import-staging")} disabled={!canImportStaging}>
                  <Database className="size-4" />
                  试导入
                </Button>
                <Button variant="outline" size="sm" onClick={() => void runAction("export-db-review-pack")} disabled={!canRun}>
                  <ClipboardCheck className="size-4" />
                  DB 审核包
                </Button>
                <Button variant="outline" size="sm" onClick={() => void runAction("query-source-grounding")} disabled={!canRun}>
                  <Search className="size-4" />
                  证据查询
                </Button>
              </div>
            </PageSectionCard>

            <PageSectionCard title="结果" contentClassName="px-4 py-4">
              <SafeJsonView value={lastResult} />
            </PageSectionCard>
          </div>
        </div>
      </Main>
    </>
  );
}
