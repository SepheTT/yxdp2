"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  Database,
  FileSearch,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Upload,
  X,
} from "lucide-react";

import {
  ApiRequestError,
  confirmDocumentDistillationScope,
  exportDocumentDistillationDbReviewPack,
  getDocumentDistillationCoverage,
  getDocumentDistillationEvidenceDetail,
  getDocumentDistillationStatus,
  getDocumentDistillationStructure,
  importDocumentDistillationStaging,
  listDocumentDistillationModels,
  listDocumentDistillationReviewItems,
  preflightDocumentDistillationRun,
  queryDocumentDistillationSourceGrounding,
  saveDocumentDistillationContentDecisions,
  saveDocumentDistillationResolutions,
  startDocumentDistillationRun,
  uploadDocumentDistillationSource,
  validateDocumentDistillationRun,
  type DocumentDistillationActionResult,
  type DocumentDistillationEvidenceDetail,
  type DocumentDistillationCoverage,
  type DocumentDistillationModel,
  type DocumentDistillationReviewItem,
  type DocumentDistillationStatus,
  type DocumentDistillationStructure,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  getDocumentDistillationPrimaryAction,
  getDocumentDistillationStatusTone,
  hasForbiddenDocumentDistillationContent,
  type DocumentDistillationActionKind,
} from "@/lib/document-distillation-workbench";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";

type Notice = { tone: "success" | "warning" | "danger"; message: string };
type ReviewAction = "accept" | "revise" | "reject";
type ResolutionAction = "exclude_with_reason" | "retry" | "keep_blocked";

function formatError(error: unknown): string {
  if (error instanceof ApiRequestError) return error.error_code || error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

function noticeClasses(tone: Notice["tone"]): string {
  if (tone === "success") return "border-success-border bg-success-bg text-success-fg";
  if (tone === "warning") return "border-warning-border bg-warning-bg text-warning-fg";
  return "border-danger-border bg-danger-bg text-danger-fg";
}

function SafeJsonView({ value }: { value: unknown }) {
  if (!value) return <p className="text-sm text-muted-foreground">暂无运行结果</p>;
  if (hasForbiddenDocumentDistillationContent(value)) {
    return <p className="text-sm text-danger-fg">结果含受保护内容，已停止渲染。</p>;
  }
  return <pre className="max-h-56 overflow-auto text-xs leading-5 text-muted-foreground">{JSON.stringify(value, null, 2)}</pre>;
}

function StageStrip({ status }: { status: DocumentDistillationStatus | null }) {
  const stages = ["上传", "预检", "范围", "蒸馏", "内容审核", "暂存", "签核"];
  const stage = status?.stage || "prepared";
  const index = stage === "prepared" ? 0
    : stage === "scope_pending" ? 2
      : stage === "preflight_passed" ? 2
        : ["queued", "parsing", "ingestion_gate", "unitizing", "distilling", "reviewer_suggestion", "coverage_blocked"].includes(stage) ? 3
          : ["awaiting_human_review", "validating", "blocked"].includes(stage) ? 4
            : stage === "staging_ready" ? 5 : 6;
  return (
    <div className="grid min-h-14 grid-cols-7 border-y border-border-faint bg-surface-subtle">
      {stages.map((label, itemIndex) => (
        <div key={label} className="flex min-w-0 items-center gap-2 border-r border-border-faint px-3 last:border-r-0">
          <span className={`flex size-5 shrink-0 items-center justify-center rounded-full text-xs ${itemIndex < index ? "bg-success text-white" : itemIndex === index ? "bg-foreground text-background" : "border text-muted-foreground"}`}>
            {itemIndex < index ? <Check className="size-3" /> : itemIndex + 1}
          </span>
          <span className={`truncate text-xs ${itemIndex === index ? "font-medium text-foreground" : "text-muted-foreground"}`}>{label}</span>
        </div>
      ))}
    </div>
  );
}

export default function DocumentDistillationPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [runId, setRunId] = useState(() => `distill-${new Date().toISOString().slice(0, 10).replace(/-/g, "")}`);
  const [file, setFile] = useState<File | null>(null);
  const [sourceTitle, setSourceTitle] = useState("");
  const [sourceDocType, setSourceDocType] = useState("guideline");
  const [sourceAuthority, setSourceAuthority] = useState("");
  const [sourceClearance, setSourceClearance] = useState<"cleared" | "local_only">("local_only");
  const [parseStrategy, setParseStrategy] = useState<"fast" | "vlm_ocr" | "force_vlm_ocr">("fast");
  const [modelAuthorized, setModelAuthorized] = useState(false);
  const [ocrAuthorized, setOcrAuthorized] = useState(false);
  const [models, setModels] = useState<DocumentDistillationModel[]>([]);
  const [modelId, setModelId] = useState("");
  const [reviewMode, setReviewMode] = useState<"human_only" | "second_model_suggestion">("human_only");
  const [reviewerModelId, setReviewerModelId] = useState("");
  const [status, setStatus] = useState<DocumentDistillationStatus | null>(null);
  const [structure, setStructure] = useState<DocumentDistillationStructure | null>(null);
  const [coverage, setCoverage] = useState<DocumentDistillationCoverage | null>(null);
  const [scopeMode, setScopeMode] = useState<"full" | "selected" | "custom">("full");
  const [scopeObjective, setScopeObjective] = useState("");
  const [selectedNodeIds, setSelectedNodeIds] = useState<string[]>([]);
  const [resolutionActions, setResolutionActions] = useState<Record<string, ResolutionAction>>({});
  const [reviewItems, setReviewItems] = useState<DocumentDistillationReviewItem[]>([]);
  const [selectedItemId, setSelectedItemId] = useState("");
  const [detail, setDetail] = useState<DocumentDistillationEvidenceDetail | null>(null);
  const [decisions, setDecisions] = useState<Record<string, ReviewAction>>({});
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});
  const [pdfSpotChecks, setPdfSpotChecks] = useState<Record<string, boolean>>({});
  const [collectionId, setCollectionId] = useState("");
  const [lastResult, setLastResult] = useState<DocumentDistillationActionResult | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [user, router]);

  useEffect(() => {
    if (!user || user.role !== "admin") return;
    void listDocumentDistillationModels().then((result) => {
      setModels(result.models);
      setModelId((current) => current || result.models[0]?.model_id || "");
    }).catch((error) => setNotice({ tone: "danger", message: formatError(error) }));
  }, [user]);

  useEffect(() => {
    if (!status || !["queued", "parsing", "ingestion_gate", "unitizing", "distilling", "reviewer_suggestion"].includes(status.stage || "")) return;
    const timer = window.setInterval(() => void refreshStatus(), 2500);
    return () => window.clearInterval(timer);
  }, [status?.stage, runId]);

  const primaryAction = useMemo(() => {
    if (!status) return { kind: "upload-source" as DocumentDistillationActionKind, label: "上传并创建运行", tone: "accent" as const };
    return getDocumentDistillationPrimaryAction(status);
  }, [status]);

  const decidedCount = Object.keys(decisions).length;
  const progress = Math.max(0, Math.min(100, Number(status?.progress_percent || 0)));
  const selectedItem = reviewItems.find((item) => item.item_id === selectedItemId);

  if (!user || user.role !== "admin") return null;

  async function refreshStatus() {
    if (!runId.trim()) return;
    try {
      const data = await getDocumentDistillationStatus(runId.trim(), collectionId || undefined);
      setStatus(data);
      if (data.next_action === "confirm_scope") {
        const result = await getDocumentDistillationStructure(runId.trim());
        setStructure(result.structure);
        setSelectedNodeIds((current) => current.length > 0 ? current : result.structure.nodes.filter((node) => node.eligible_for_distillation).map((node) => node.structure_node_id));
      }
      if (data.next_action === "remediate_coverage" || data.coverage?.review_ready === false) {
        const result = await getDocumentDistillationCoverage(runId.trim());
        setCoverage(result.coverage);
      }
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 404) setStatus(null);
      else setNotice({ tone: "danger", message: formatError(error) });
    }
  }

  async function loadReviewItems() {
    const result = await listDocumentDistillationReviewItems(runId.trim());
    setReviewItems(result.items);
    if (result.items[0]) await selectReviewItem(result.items[0].item_id);
  }

  async function selectReviewItem(itemId: string) {
    setSelectedItemId(itemId);
    const nextDetail = await getDocumentDistillationEvidenceDetail(runId.trim(), itemId);
    setDetail(nextDetail);
  }

  async function executePrimary() {
    setBusy(true);
    setNotice(null);
    try {
      let result: DocumentDistillationActionResult = {};
      if (primaryAction.kind === "upload-source") {
        if (!file || !sourceTitle.trim() || !sourceAuthority.trim() || !modelId || !modelAuthorized) throw new Error("请补齐文档、来源、模型和模型传输授权");
        result = await uploadDocumentDistillationSource(runId.trim(), {
          file,
          source_title: sourceTitle.trim(),
          source_doc_type: sourceDocType,
          source_authority: sourceAuthority.trim(),
          source_clearance: sourceClearance,
          parse_strategy: parseStrategy,
          ocr_transmission_authorized: ocrAuthorized,
          model_transmission_authorized: modelAuthorized,
          model_id: modelId,
          reviewer_model_id: reviewMode === "second_model_suggestion" ? reviewerModelId : "",
          review_mode: reviewMode,
        });
      } else if (primaryAction.kind === "preflight") {
        result = await preflightDocumentDistillationRun(runId.trim());
      } else if (primaryAction.kind === "confirm-scope") {
        result = await confirmDocumentDistillationScope(runId.trim(), {
          mode: scopeMode,
          objective_text: scopeObjective,
          selected_structure_node_ids: scopeMode === "full" ? [] : selectedNodeIds,
          desired_outlets: ["source_rag_only", "checklist_candidate"],
        });
      } else if (primaryAction.kind === "start" || primaryAction.kind === "retry") {
        result = await startDocumentDistillationRun(runId.trim(), primaryAction.kind === "retry");
      } else if (primaryAction.kind === "review-content") {
        if (reviewItems.length === 0) {
          await loadReviewItems();
          setNotice({ tone: "warning", message: "请逐条完成内容决定" });
          return;
        }
        if (decidedCount !== reviewItems.length) throw new Error(`仍有 ${reviewItems.length - decidedCount} 条未决定`);
        result = await saveDocumentDistillationContentDecisions(
          runId.trim(),
          reviewItems.map((item) => ({ item_id: item.item_id, action: decisions[item.item_id], pdf_spot_check_passed: pdfSpotChecks[item.item_id] === true, review_note: reviewNotes[item.item_id] || "" })),
        );
      } else if (primaryAction.kind === "validate") {
        result = await validateDocumentDistillationRun(runId.trim());
      } else if (primaryAction.kind === "remediate-coverage") {
        if (!coverage || !structure) throw new Error("覆盖账本或结构图尚未加载");
        const decisions = coverage.nodes
          .filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status))
          .map((node) => ({
            structure_node_id: node.structure_node_id,
            action: resolutionActions[node.structure_node_id] || "keep_blocked",
            reason: resolutionActions[node.structure_node_id] === "exclude_with_reason" ? "human_confirmed_out_of_scope" : node.exclusion_reason || "requires_follow_up",
            pdf_spot_check_passed: true,
          }));
        result = await saveDocumentDistillationResolutions(runId.trim(), {
          expected_structure_map_hash: structure.structure_map_hash,
          expected_scope_hash: coverage.scope_hash,
          decisions,
        });
      } else if (primaryAction.kind === "import-staging") {
        result = await importDocumentDistillationStaging(runId.trim(), { collection_id: collectionId || undefined, apply: false });
      } else {
        await refreshStatus();
        return;
      }
      setLastResult(result);
      setNotice({ tone: "success", message: "操作完成" });
      await refreshStatus();
    } catch (error) {
      setNotice({ tone: "danger", message: formatError(error) });
    } finally {
      setBusy(false);
    }
  }

  async function runSecondary(kind: "db-review" | "source-grounding") {
    setBusy(true);
    try {
      const result = kind === "db-review"
        ? await exportDocumentDistillationDbReviewPack(runId.trim(), collectionId || undefined)
        : await queryDocumentDistillationSourceGrounding(runId.trim(), collectionId || undefined);
      setLastResult(result);
    } catch (error) {
      setNotice({ tone: "danger", message: formatError(error) });
    } finally {
      setBusy(false);
    }
  }

  function setDecision(itemId: string, action: ReviewAction) {
    setDecisions((current) => ({ ...current, [itemId]: action }));
    const next = reviewItems.findIndex((item) => item.item_id === itemId) + 1;
    if (reviewItems[next]) void selectReviewItem(reviewItems[next].item_id);
  }

  return (
    <>
      <Header fixed>
        <div className="flex min-w-0 items-center gap-3">
          <FileSearch className="size-5 text-muted-foreground" />
          <h1 className="truncate text-base font-semibold">文档蒸馏工作台</h1>
          <Badge variant={getDocumentDistillationStatusTone(status)}>{status?.stage || "新运行"}</Badge>
        </div>
      </Header>
      <Main className="gap-0 px-0 py-0">
        <StageStrip status={status} />

        <section className="border-b px-5 py-4">
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-[140px_minmax(200px,1fr)_150px_150px_minmax(180px,1fr)]">
            <Field label="运行标识">
              <div className="flex gap-2">
                <Input value={runId} onChange={(event) => setRunId(event.target.value)} disabled={!!status} />
                {!status ? <Button type="button" variant="outline" size="icon" className="size-9 shrink-0" title="加载已有运行" onClick={() => void refreshStatus()} disabled={busy || !runId.trim()}><RefreshCw className="size-4" /></Button> : null}
              </div>
            </Field>
            <Field label="文档">
              <Input type="file" accept=".pdf,.docx,.md,.txt" onChange={(event) => {
                const next = event.target.files?.[0] || null;
                setFile(next);
                if (next && !sourceTitle) setSourceTitle(next.name.replace(/\.[^.]+$/, ""));
              }} disabled={!!status} />
            </Field>
            <Field label="文档类型">
              <Select value={sourceDocType} onValueChange={setSourceDocType} disabled={!!status}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>
                <SelectItem value="guideline">指南</SelectItem><SelectItem value="drug_label">说明书</SelectItem><SelectItem value="local_policy">本院规则</SelectItem><SelectItem value="review_consensus">共识</SelectItem><SelectItem value="other">其他</SelectItem>
              </SelectContent></Select>
            </Field>
            <Field label="解析方式">
              <Select value={parseStrategy} onValueChange={(value) => setParseStrategy(value as typeof parseStrategy)} disabled={!!status}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>
                <SelectItem value="fast">文本层</SelectItem><SelectItem value="vlm_ocr">选择性 OCR</SelectItem><SelectItem value="force_vlm_ocr">全页 OCR</SelectItem>
              </SelectContent></Select>
            </Field>
            <Field label="蒸馏模型">
              <Select value={modelId} onValueChange={setModelId} disabled={!!status}><SelectTrigger><SelectValue placeholder="选择注册模型" /></SelectTrigger><SelectContent>
                {models.map((model) => <SelectItem key={model.model_id} value={model.model_id}>{model.display_name || model.model_alias}{model.provider_name ? ` · ${model.provider_name}` : ""}</SelectItem>)}
              </SelectContent></Select>
            </Field>
          </div>

          {!status ? (
            <div className="mt-3 grid gap-3 md:grid-cols-2 xl:grid-cols-[minmax(180px,1fr)_minmax(160px,0.8fr)_150px_190px_minmax(240px,1.1fr)]">
              <Field label="标题"><Input value={sourceTitle} onChange={(event) => setSourceTitle(event.target.value)} /></Field>
              <Field label="来源机构"><Input value={sourceAuthority} onChange={(event) => setSourceAuthority(event.target.value)} /></Field>
              <Field label="许可范围"><Select value={sourceClearance} onValueChange={(value) => setSourceClearance(value as typeof sourceClearance)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="local_only">仅本机</SelectItem><SelectItem value="cleared">已获授权</SelectItem></SelectContent></Select></Field>
              <Field label="复核方式"><Select value={reviewMode} onValueChange={(value) => setReviewMode(value as typeof reviewMode)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="human_only">人工复核</SelectItem><SelectItem value="second_model_suggestion">第二模型建议 + 人工决定</SelectItem></SelectContent></Select></Field>
              <div className="flex flex-wrap items-end gap-x-4 gap-y-2 pb-2 text-xs">
                <label className="flex items-center gap-2 whitespace-nowrap"><Checkbox checked={modelAuthorized} onCheckedChange={(value) => setModelAuthorized(value === true)} />允许所选模型接收文档</label>
                {parseStrategy !== "fast" ? <label className="flex items-center gap-2 whitespace-nowrap"><Checkbox checked={ocrAuthorized} onCheckedChange={(value) => setOcrAuthorized(value === true)} />允许 OCR 服务接收页面</label> : null}
              </div>
            </div>
          ) : null}

          {reviewMode === "second_model_suggestion" && !status ? (
            <div className="mt-3 w-72"><Field label="独立复核模型"><Select value={reviewerModelId} onValueChange={setReviewerModelId}><SelectTrigger><SelectValue placeholder="必须不同于蒸馏模型" /></SelectTrigger><SelectContent>{models.filter((model) => model.model_id !== modelId).map((model) => <SelectItem key={model.model_id} value={model.model_id}>{model.display_name || model.model_alias}{model.provider_name ? ` · ${model.provider_name}` : ""}</SelectItem>)}</SelectContent></Select></Field></div>
          ) : null}

          <div className="mt-3 flex justify-end">
            <Button data-testid="primary-action" className="h-9 min-w-36" onClick={() => void executePrimary()} disabled={busy || (!status && !file)}>
              {busy ? <Loader2 className="size-4 animate-spin" /> : primaryAction.kind === "upload-source" ? <Upload className="size-4" /> : primaryAction.kind === "retry" ? <RotateCcw className="size-4" /> : <Play className="size-4" />}
              {primaryAction.kind === "review-content" && reviewItems.length > 0 ? `提交决定 ${decidedCount}/${reviewItems.length}` : primaryAction.label}
            </Button>
          </div>
        </section>

        {notice ? <div className={`mx-5 mt-3 flex items-center gap-2 border px-3 py-2 text-sm ${noticeClasses(notice.tone)}`}>{notice.tone === "success" ? <CheckCircle2 className="size-4" /> : <AlertTriangle className="size-4" />}<span>{notice.message}</span></div> : null}

        {status ? (
          <section className="border-b px-5 py-3">
            <div className="flex items-center gap-5 text-xs text-muted-foreground">
              <span>{status.source_title}</span><span>{status.completed_units || 0}/{status.total_units || 0} units</span><span>{progress}%</span><span>{status.preflight?.distiller_model_alias || "-"}</span>
              <Button variant="ghost" size="icon" className="ml-auto size-7" title="刷新" onClick={() => void refreshStatus()}><RefreshCw className="size-4" /></Button>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-muted"><div className="h-full bg-foreground transition-all" style={{ width: `${progress}%` }} /></div>
          </section>
        ) : null}

        {status?.blocking_reasons?.length ? <div className="flex gap-2 border-b px-5 py-3">{status.blocking_reasons.map((reason) => <Badge key={reason} variant="warning">{reason}</Badge>)}</div> : null}

        {status?.next_action === "confirm_scope" && structure ? (
          <section className="border-b px-5 py-4">
            <div className="mb-3 flex flex-wrap items-end gap-3">
              <div className="w-44"><Field label="蒸馏范围"><Select value={scopeMode} onValueChange={(value) => setScopeMode(value as typeof scopeMode)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="full">全文有价值内容</SelectItem><SelectItem value="selected">选择章节</SelectItem><SelectItem value="custom">按目标选择</SelectItem></SelectContent></Select></Field></div>
              {scopeMode === "custom" ? <div className="min-w-[260px] flex-1"><Field label="蒸馏目标"><Input value={scopeObjective} onChange={(event) => setScopeObjective(event.target.value)} placeholder="例如：抽取所有监测、不良反应与处置建议" /></Field></div> : null}
              <div className="ml-auto text-xs text-muted-foreground">{structure.metrics.clinical_question_count || 0} 个临床问题 · {structure.metrics.numbered_recommendation_count || 0} 条编号推荐</div>
            </div>
            <div className="max-h-72 overflow-auto border">
              {structure.nodes.filter((node) => node.eligible_for_distillation).map((node) => {
                const checked = scopeMode === "full" || selectedNodeIds.includes(node.structure_node_id);
                return <label key={node.structure_node_id} className="grid cursor-pointer grid-cols-[28px_120px_minmax(0,1fr)_100px] items-center border-b px-3 py-2 text-sm last:border-b-0 hover:bg-surface-subtle">
                  <Checkbox checked={checked} disabled={scopeMode === "full"} onCheckedChange={(value) => setSelectedNodeIds((current) => value === true ? [...new Set([...current, node.structure_node_id])] : current.filter((id) => id !== node.structure_node_id))} />
                  <span className="text-xs text-muted-foreground">{node.role}</span>
                  <span className="truncate">{node.label}</span>
                  <span className="text-right text-xs text-muted-foreground">第 {node.page_numbers.join(", ")} 页</span>
                </label>;
              })}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">参考文献、作者信息和出版元数据默认排除。全文模式要求所有选中结构节点都有终态记录，缺项时不会进入内容审核。</p>
          </section>
        ) : null}

        {status?.next_action === "remediate_coverage" && coverage ? (
          <section className="border-b px-5 py-4">
            <div className="mb-3 flex items-center justify-between"><div><h2 className="text-sm font-medium">覆盖阻断</h2><p className="mt-1 text-xs text-muted-foreground">候选集尚不完整，先处理阻断，再进入内容审核。</p></div><Badge variant="warning">{coverage.metrics.blocked_needs_human_count || 0} 待处理</Badge></div>
            <div className="border">
              {coverage.nodes.filter((node) => ["needs_structure_review", "coverage_blocked", "blocked_needs_human"].includes(node.terminal_status)).map((node) => (
                <div key={node.structure_node_id} className="grid gap-3 border-b px-3 py-2 last:border-b-0 md:grid-cols-[120px_minmax(0,1fr)_190px] md:items-center">
                  <Badge variant="warning">{node.terminal_status}</Badge>
                  <div className="min-w-0"><div className="truncate text-sm">{structure?.nodes.find((value) => value.structure_node_id === node.structure_node_id)?.label || node.structure_node_id}</div><div className="text-xs text-muted-foreground">{node.exclusion_reason || "未说明原因"}</div></div>
                  <Select value={resolutionActions[node.structure_node_id] || "keep_blocked"} onValueChange={(value) => setResolutionActions((current) => ({ ...current, [node.structure_node_id]: value as ResolutionAction }))}><SelectTrigger className="h-8"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="retry">重新蒸馏</SelectItem><SelectItem value="exclude_with_reason">人工确认排除</SelectItem><SelectItem value="keep_blocked">保留阻断</SelectItem></SelectContent></Select>
                </div>
              ))}
            </div>
          </section>
        ) : null}

        {reviewItems.length > 0 ? (
          <section className="grid min-h-[520px] lg:grid-cols-[340px_minmax(0,1fr)]">
            <div className="border-b lg:border-b-0 lg:border-r">
              <div className="flex h-11 items-center justify-between border-b px-4 text-sm font-medium"><span>候选内容</span><span className="text-xs text-muted-foreground">{decidedCount}/{reviewItems.length}</span></div>
              <div className="max-h-[calc(100vh-330px)] overflow-auto">
                {reviewItems.map((item) => (
                  <button key={item.item_id} type="button" onClick={() => void selectReviewItem(item.item_id)} className={`flex w-full items-center gap-3 border-b px-4 py-3 text-left ${selectedItemId === item.item_id ? "bg-surface-subtle" : "hover:bg-surface-subtle/60"}`}>
                    <span className={`flex size-5 shrink-0 items-center justify-center rounded-full border ${decisions[item.item_id] === "accept" ? "border-success-border bg-success-bg text-success-fg" : decisions[item.item_id] === "reject" ? "border-danger-border bg-danger-bg text-danger-fg" : "text-muted-foreground"}`}>{decisions[item.item_id] === "accept" ? <Check className="size-3" /> : decisions[item.item_id] === "reject" ? <X className="size-3" /> : ""}</span>
                    <span className="min-w-0 flex-1"><span className="block truncate text-sm font-medium">{item.item_type}</span><span className="block truncate text-xs text-muted-foreground">第 {item.page_numbers.join(", ")} 页 · {item.evidence_count} 条证据</span></span>
                    <ChevronRight className="size-4 text-muted-foreground" />
                  </button>
                ))}
              </div>
            </div>
            <div className="min-w-0 p-5">
              {detail && selectedItem ? <>
                <div className="flex items-start justify-between gap-4"><div><div className="text-xs text-muted-foreground">{detail.item_type}</div><h2 className="mt-1 text-base font-semibold">{detail.claim_text}</h2></div><Badge variant="secondary">{selectedItem.max_execution_class}</Badge></div>
                {selectedItem.suggestion ? <div className="mt-3 border-l-2 border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg"><span className="font-medium">模型建议：{String(selectedItem.suggestion.suggested_action || "待复核")}</span>{selectedItem.suggestion.reason ? <span className="ml-2">{String(selectedItem.suggestion.reason)}</span> : null}<span className="ml-2 opacity-75">仅供参考，不能批准知识。</span></div> : null}
                <Separator className="my-4" />
                <div className="space-y-4">
                  {detail.source_refs.map((ref, index) => <div key={String(ref.quote_hash || index)} className="border-l-2 border-foreground/25 pl-4"><div className="mb-1 text-xs text-muted-foreground">第 {String(ref.page_no || "-")} 页 · {String(ref.source_chunk_id || "")}</div><p className="text-sm leading-6">{String(ref.quote_text || "")}</p></div>)}
                </div>
                <label className="mt-5 flex items-center gap-2 text-xs text-muted-foreground"><Checkbox checked={pdfSpotChecks[detail.item_id] === true} onCheckedChange={(value) => setPdfSpotChecks((current) => ({ ...current, [detail.item_id]: value === true }))} />已对照原 PDF 核实当前证据页码与内容</label>
                <div className="mt-5 flex flex-wrap items-end gap-2">
                  <Button size="sm" variant={decisions[detail.item_id] === "accept" ? "default" : "outline"} onClick={() => setDecision(detail.item_id, "accept")} disabled={pdfSpotChecks[detail.item_id] !== true}><Check className="size-4" />接受</Button>
                  <Button size="sm" variant={decisions[detail.item_id] === "revise" ? "secondary" : "outline"} onClick={() => setDecision(detail.item_id, "revise")}><ClipboardCheck className="size-4" />修订</Button>
                  <Button size="sm" variant={decisions[detail.item_id] === "reject" ? "destructive" : "outline"} onClick={() => setDecision(detail.item_id, "reject")}><X className="size-4" />拒绝</Button>
                  <Textarea className="min-h-9 min-w-[220px] flex-1" placeholder="审核备注" value={reviewNotes[detail.item_id] || ""} onChange={(event) => setReviewNotes((current) => ({ ...current, [detail.item_id]: event.target.value }))} />
                </div>
              </> : <div className="flex h-full items-center justify-center text-sm text-muted-foreground">选择一条候选内容</div>}
            </div>
          </section>
        ) : (
          <section className="grid gap-4 px-5 py-5 lg:grid-cols-[minmax(0,1fr)_360px]">
            <div className="grid grid-cols-2 gap-x-8 gap-y-4 border-r pr-6 lg:grid-cols-4">
              <Metric label="页数" value={status?.preflight?.page_count} /><Metric label="蒸馏单元" value={status?.preflight?.unit_count} /><Metric label="估算 tokens" value={status?.preflight?.estimated_input_tokens} /><Metric label="表格结构已证" value={status?.preflight?.table_structure_proven ? "是" : "否"} />
            </div>
            <div className="space-y-3">
              <div className="flex gap-2"><Input value={collectionId} onChange={(event) => setCollectionId(event.target.value)} placeholder="collection_id" /><Button size="sm" variant="outline" title="DB 审核包" onClick={() => void runSecondary("db-review")} disabled={!collectionId || busy}><Database className="size-4" /></Button><Button size="sm" variant="outline" title="已审证据" onClick={() => void runSecondary("source-grounding")} disabled={!collectionId || busy}><Search className="size-4" /></Button></div>
              <SafeJsonView value={lastResult} />
            </div>
          </section>
        )}
      </Main>
    </>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="min-w-0 space-y-1"><Label className="text-xs text-muted-foreground">{label}</Label>{children}</div>;
}

function Metric({ label, value }: { label: string; value: unknown }) {
  return <div><div className="text-xs text-muted-foreground">{label}</div><div className="mt-1 text-sm font-medium">{value === undefined || value === null || value === "" ? "-" : String(value)}</div></div>;
}
