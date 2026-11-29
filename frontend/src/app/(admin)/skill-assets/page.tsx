"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronRight,
  Circle,
  Download,
  FileArchive,
  FileCheck2,
  Loader2,
  PackageOpen,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Upload,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { PageHeader } from "@/components/shared/PageHeader";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ContentTargetDecisions, unresolvedRemovalBlockers } from "@/components/content-release/ContentTargetDecisions";
import { ContentGeneralValidation } from "@/components/content-release/ContentGeneralValidation";
import {
  activateContentDeployment,
  createContentRelease,
  downloadContentAsset,
  exportContentRelease,
  getContentDeployment,
  getContentReleaseCandidates,
  getCurrentContentRelease,
  importContentReceipt,
  installContentDeployment,
  preflightContentDeployment,
  preflightContentRelease,
  prepareContentGeneralBatch,
  reconcileContentRestoreEvidence,
  retryContentDeploymentSmoke,
  runContentWorkflowValidation,
  uploadContentDeployment,
  validateContentDeploymentAsset,
  type ContentDeployment,
  type ContentDeploymentRemoval,
  type ContentDeploymentItem,
  type ContentReleaseCandidates,
  type ContentReleaseRecord,
  type CurrentContentRelease,
  type ContentReleaseIdentity,
} from "@/lib/api";

const DEPLOYMENT_STORAGE_KEY = "yxdp2:last-content-deployment";
const RELEASE_STORAGE_KEY = "yxdp2:last-content-release";
const CHANGES_CURRENT_RELEASE = new Set(["install", "prepare-batch", "activate", "smoke", "restore-reconcile"]);
const ACTIVATION_DECISION_ERRORS = new Set([
  "managed_asset_removal_confirmation_required",
  "managed_asset_removal_confirmation_mismatch",
  "managed_asset_removal_blocked",
  "content_replacement_blocked",
  "managed_asset_retention_invalid",
]);
const CURRENT_RELEASE_LABELS = {
  empty: "本环境尚无生效发布记录",
  changing: "正在变更",
  restore_required: "需要恢复",
  check_failed: "启用后检查未通过",
  unconfirmed: "暂时无法确认，请刷新",
} as const;

type CurrentReleaseView = CurrentContentRelease | "loading" | "error";

function environmentName(key: string, fallback = "指定环境") {
  return ({
    "local-dev": "本机",
    "verification-machine": "验证机",
    "middle-machine": "中间机",
  } as Record<string, string>)[key] || fallback;
}

function releaseTime(release: ContentReleaseIdentity) {
  return new Date(release.receipt_kind === "restored" ? release.restored_at : release.activated_at)
    .toLocaleString("zh-CN", { hour12: false });
}

function CurrentReleaseCard({ view, onRefresh }: { view: CurrentReleaseView; onRefresh: () => void }) {
  const release = typeof view === "string" ? undefined : view.status === "confirmed" ? view.release : view.last_confirmed_release;
  const confirmed = typeof view !== "string" && view.status === "confirmed";
  const label = view === "loading" ? "正在读取生效发布" : view === "error" ? CURRENT_RELEASE_LABELS.unconfirmed
    : view.status === "confirmed" ? view.release.receipt_kind === "restored" ? "已恢复并生效" : "已生效"
    : CURRENT_RELEASE_LABELS[view.status];
  return (
    <section aria-labelledby="current-release-heading" className="rounded-lg border border-border bg-card px-5 py-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 id="current-release-heading" className="font-semibold">当前生效发布</h2>
          {typeof view !== "string" ? <p className="mt-1 text-sm text-muted-foreground">{environmentName(view.target_environment_key, "本环境")}</p> : null}
        </div>
        <Button type="button" variant="outline" size="sm" onClick={onRefresh} disabled={view === "loading"} aria-label="刷新生效发布">
          <RefreshCw className="mr-2 size-4" />刷新
        </Button>
      </div>
      <div role="status" className="mt-2 text-sm">
        <p className={confirmed ? "font-medium text-emerald-700" : "font-medium"}>{label}</p>
        {release ? (
          <p className="mt-1 text-muted-foreground">
            {confirmed ? "生效时间" : "上次确认的发布时间"} {releaseTime(release)}
          </p>
        ) : null}
      </div>
      {typeof view !== "string" && <AdminTechnicalDetails className="mt-2">
        <p>环境标识 {view.target_environment_key}</p>
        {release && <p className="break-all">发布编号 {release.release_id}</p>}
      </AdminTechnicalDetails>}
    </section>
  );
}

const STEPS = ["上传发布包", "自动检查", "安装与建索引", "院内验证", "正式启用"];

const FAMILY_LABELS: Record<string, string> = {
  general_skill: "普通能力",
  general_workflow_v2: "批量与流程能力",
  uploaded_knowledge: "上传知识库",
  distilled_knowledge: "蒸馏知识库",
};

const STATUS_LABELS: Record<string, string> = {
  uploaded: "发布包已上传",
  preflight_failed: "自动检查未通过",
  preflight_passed: "自动检查通过",
  installing: "正在安装",
  indexing: "正在重建知识索引",
  install_failed: "安装未完成",
  validation_required: "等待院内验证",
  validation_failed: "院内验证未通过",
  publish_failed: "单对象发布未完成",
  batch_prepare_failed: "单对象已发布，批量准备未完成",
  ready_to_activate: "验证完成，可正式启用",
  activating: "正在启用",
  activated_pending_smoke: "正在执行启用后检查",
  activated: "已正式启用",
  activated_degraded: "启用后检查异常",
  restore_required: "需要宿主机恢复",
};

function formatBytes(value?: number | null): string {
  if (value == null || Number.isNaN(value)) return "-";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function shortHash(value?: string | null): string {
  if (!value) return "-";
  const clean = value.replace(/^sha256:/, "");
  return clean.length > 12 ? `${clean.slice(0, 12)}…` : clean;
}

function releaseErrorLabel(code?: string | null) {
  if (code === "ocr_quality_rejected") return "需更换原件";
  if (code === "archive_expanded_size_exceeded" || code === "archive_too_large" || code === "archive_file_too_large") {
    return "发布包超出大小限制，请缩小发布包。";
  }
  if (code && /^(archive_|manifest_)/.test(code)) return "发布包未通过检查，请重新导出后上传。";
  return undefined;
}

function errorText(error: unknown): string {
  const detail = (error as { raw_detail?: { detail?: unknown }; error_code?: string } | null);
  const label = releaseErrorLabel(detail?.error_code);
  if (label) return label;
  if (typeof detail?.raw_detail?.detail === "string" && detail.raw_detail.detail.trim()) return detail.raw_detail.detail;
  return error instanceof Error ? error.message : "操作未完成，请查看检查结论后重试";
}

function ReleaseTechnicalDetails({ children }: { children: React.ReactNode }) {
  return <details className="mt-2 text-xs text-muted-foreground">
    <summary className="cursor-pointer">技术详情</summary>
    <div className="mt-1 break-all">{children}</div>
  </details>;
}

async function readJsonFile(file: File): Promise<Record<string, unknown>> {
  const value: unknown = JSON.parse(await file.text());
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("请选择有效的 JSON 回执文件");
  return value as Record<string, unknown>;
}

function stepState(step: number, current: number): "done" | "current" | "future" {
  if (step < current) return "done";
  if (step === current) return "current";
  return "future";
}

function Stepper({ current, viewed, onView }: { current: number; viewed: number; onView: (step: number) => void }) {
  return (
    <ol className="grid grid-cols-5 rounded-lg border border-border bg-card px-5 py-4" aria-label="内容部署步骤">
      {STEPS.map((label, index) => {
        const step = index + 1;
        const state = stepState(step, current);
        const enabled = step <= current;
        return (
          <li key={label} className="relative flex min-w-0 items-center">
            <button
              type="button"
              disabled={!enabled}
              onClick={() => enabled && onView(step)}
              aria-current={step === current ? "step" : undefined}
              className="group flex min-w-0 items-center gap-2 text-left disabled:cursor-not-allowed"
            >
              <span className={`grid size-7 shrink-0 place-items-center rounded-full border text-xs font-semibold ${
                state === "done"
                  ? "border-emerald-600 bg-emerald-600 text-white"
                  : state === "current"
                    ? "border-primary bg-primary text-primary-foreground"
                    : "border-border bg-muted text-muted-foreground"
              } ${viewed === step ? "ring-2 ring-primary/20 ring-offset-2" : ""}`}>
                {state === "done" ? <Check className="size-4" /> : step}
              </span>
              <span className={`truncate text-sm ${state === "future" ? "text-muted-foreground" : "font-medium text-foreground"}`}>
                {label}
              </span>
            </button>
            {index < STEPS.length - 1 ? <ChevronRight className="mx-3 size-4 shrink-0 text-muted-foreground/45" /> : null}
          </li>
        );
      })}
    </ol>
  );
}

function ItemStatus({ item }: { item: ContentDeploymentItem }) {
  const passed = ["validated", "activated"].includes(item.status);
  const failed = Boolean(item.error_code) || item.status.includes("failed");
  const payload = item.target_refs.source_payload as { skill?: { skill_name?: string } } | undefined;
  const name = payload?.skill?.skill_name || FAMILY_LABELS[item.family] || "发布内容";
  return (
    <div className="flex items-start gap-3 rounded-md border border-border bg-background px-3 py-2.5">
      {passed ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600" /> : failed ? <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" /> : <Circle className="mt-0.5 size-4 shrink-0 text-muted-foreground" />}
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-3">
          <span className="truncate text-sm font-medium">{name}</span>
          <Badge variant={passed ? "success" : failed ? "destructive" : "secondary"}>{passed ? "通过" : failed ? "未通过" : "待完成"}</Badge>
        </div>
        <AdminTechnicalDetails className="mt-1">
          <p className="break-all">内容编号 {item.asset_key}</p>
          {item.target_refs.skill_version_id ? <p className="break-all">目标版本 {String(item.target_refs.skill_version_id)}</p> : null}
          {item.target_refs.kb_doc_id ? <p className="break-all">目标资料编号 {String(item.target_refs.kb_doc_id)}</p> : null}
          {item.proof_refs.run_id ? <p className="break-all">验证运行编号 {String(item.proof_refs.run_id)}</p> : null}
        </AdminTechnicalDetails>
        {Boolean(item.target_refs.publication) ? <p className="mt-1 text-xs text-muted-foreground">{(item.target_refs.publication as {stage?: string}).stage === "published" ? (item.family === "general_skill" ? "单对象已正式发布" : "批量已正式发布") : "发布尚未完成"}</p> : null}
        {item.error_detail ? <p className="mt-1 break-words text-xs text-destructive">{item.error_detail}</p> : null}
      </div>
    </div>
  );
}

function PackageStrip({ deployment, onDetails }: { deployment: ContentDeployment; onDetails: () => void }) {
  return (
    <section className="flex min-h-[104px] items-center justify-between gap-5 rounded-lg border border-border bg-card px-5 py-4">
      <div className="flex min-w-0 items-center gap-4">
        <div className="grid size-11 shrink-0 place-items-center rounded-md bg-primary/10 text-primary"><FileArchive className="size-5" /></div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="truncate text-base font-semibold">本次发布包</h2>
            <Badge variant="secondary">{deployment.items.length} 项资产</Badge>
          </div>
          <p className="mt-1 truncate text-sm text-muted-foreground">目标环境：{environmentName(deployment.target_environment_key)}</p>
          <AdminTechnicalDetails className="mt-2">
            <p>目标环境标识 {deployment.target_environment_key}</p>
            <p className="break-all">发布编号 {deployment.release_id}</p>
          </AdminTechnicalDetails>
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-6">
        <div className="hidden text-right lg:block"><div className="text-xs text-muted-foreground">文件 / 解压后</div><div className="mt-1 text-sm font-medium">{formatBytes(deployment.archive_bytes)} / {formatBytes(deployment.expanded_bytes)}</div></div>
        <Button type="button" variant="outline" onClick={onDetails}>查看资产明细</Button>
      </div>
    </section>
  );
}

export default function ContentReleasePage() {
  const [mode, setMode] = useState<"deploy" | "export">("deploy");
  const [deployment, setDeployment] = useState<ContentDeployment | null>(null);
  const [viewedStep, setViewedStep] = useState(1);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deploymentUnconfirmed, setDeploymentUnconfirmed] = useState(false);
  const recoveryOperation = useRef(false);
  const detailReadVersion = useRef(0);
  const [technicalError, setTechnicalError] = useState<string | null>(null);
  const [currentRelease, setCurrentRelease] = useState<CurrentReleaseView>("loading");
  const currentReleaseRequest = useRef<AbortController | null>(null);
  const refreshCurrentRelease = useCallback(async () => {
    currentReleaseRequest.current?.abort();
    const request = new AbortController();
    currentReleaseRequest.current = request;
    setCurrentRelease("loading");
    try {
      const result = await getCurrentContentRelease(request.signal);
      if (!request.signal.aborted) setCurrentRelease(result);
    } catch {
      if (!request.signal.aborted) setCurrentRelease("error");
    }
  }, []);
  useEffect(() => {
    void refreshCurrentRelease();
    return () => currentReleaseRequest.current?.abort();
  }, [refreshCurrentRelease]);
  const [packageFile, setPackageFile] = useState<File | null>(null);
  const [backupReceipt, setBackupReceipt] = useState<Record<string, unknown> | null>(null);
  const [confirmedRemovals, setConfirmedRemovals] = useState<string[]>([]);
  const [retainedRemovals, setRetainedRemovals] = useState<string[]>([]);
  const [replacements, setReplacements] = useState<Record<string, string>>({});
  const decisions = { confirmed_removals: confirmedRemovals, retained_removals: retainedRemovals, replacements };
  const needsRemovalRecheck = Boolean(deployment && deployment.removals == null &&
    ["preflight_passed", "install_failed", "validation_required", "validation_failed", "ready_to_activate"].includes(deployment.status));
  const removalsReady = !needsRemovalRecheck && (deployment?.removals || []).every(item =>
    (confirmedRemovals.includes(item.asset_key) || (item.asset_type === "knowledge" &&
      (item.retain_by_default || retainedRemovals.includes(item.asset_key)))) &&
    unresolvedRemovalBlockers(item, replacements).length === 0) &&
    [...confirmedRemovals, ...retainedRemovals].every(key => deployment?.removals?.some(item => item.asset_key === key));
  useEffect(() => {
    setConfirmedRemovals(deployment?.target_decisions?.confirmed_removals || []);
    setRetainedRemovals(deployment?.target_decisions?.retained_removals || []);
    setReplacements(deployment?.target_decisions?.replacements || {});
    setMaintenanceConfirmed(false);
  }, [deployment?.deployment_id, deployment?.target_decisions, deployment?.removals]);
  const [maintenanceConfirmed, setMaintenanceConfirmed] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [recoveryFiles, setRecoveryFiles] = useState<Record<string, Record<string, unknown> | null>>({ handoff: null, backup_receipt: null, restore_result: null });

  const [candidates, setCandidates] = useState<ContentReleaseCandidates | null>(null);
  const [candidateError, setCandidateError] = useState("");
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [selectedAssets, setSelectedAssets] = useState<Set<string>>(new Set());
  const [sourceQuery, setSourceQuery] = useState("");
  const [targetEnvironment, setTargetEnvironment] = useState("");
  const [targetCommit, setTargetCommit] = useState("");
  const [sourceRelease, setSourceRelease] = useState<ContentReleaseRecord | null>(null);
  const [sourceReceiptFile, setSourceReceiptFile] = useState<File | null>(null);

  const refreshDeployment = useCallback(async (id?: string, afterRecoveryOperation = false) => {
    if (recoveryOperation.current && !afterRecoveryOperation) return;
    const readVersion = detailReadVersion.current;
    const confirmDeployment = afterRecoveryOperation || deploymentUnconfirmed;
    const deploymentId = id || deployment?.deployment_id || (typeof window !== "undefined" ? localStorage.getItem(DEPLOYMENT_STORAGE_KEY) : null);
    if (!deploymentId) return;
    try {
      const next = await getContentDeployment(deploymentId);
      if (readVersion !== detailReadVersion.current) return;
      setDeployment(next);
      setDeploymentUnconfirmed(false);
      if (!afterRecoveryOperation && deployment && (next.deployment_id !== deployment.deployment_id || next.status !== deployment.status)) {
        void refreshCurrentRelease();
      }
      setViewedStep((previous) => confirmDeployment ? next.ui_step : Math.min(previous, next.ui_step) || next.ui_step);
      if (!confirmDeployment) setError(null);
    } catch (caught) {
      if (readVersion !== detailReadVersion.current || confirmDeployment) return;
      if (!deployment) localStorage.removeItem(DEPLOYMENT_STORAGE_KEY);
      setError(errorText(caught));
    }
  }, [deployment, deploymentUnconfirmed, refreshCurrentRelease]);

  const startRecoverySensitiveOperation = useCallback(() => {
    recoveryOperation.current = true;
    detailReadVersion.current++;
  }, []);

  const rereadAfterRecoveryOperation = useCallback(async (deploymentId: string) => {
    setDeploymentUnconfirmed(true);
    await Promise.all([refreshDeployment(deploymentId, true), refreshCurrentRelease()]);
  }, [refreshDeployment, refreshCurrentRelease]);

  async function loadCandidates() {
    setLoadingCandidates(true); setCandidateError("");
    try {
      const value = await getContentReleaseCandidates();
      setCandidates(value);
      setTargetCommit((previous) => previous || value.suggested_target_git_commit || "");
    } catch {
      setCandidates(null);
      setCandidateError("加载资产候选失败，可能是权限已变化或网络异常，请刷新重试。");
    } finally { setLoadingCandidates(false); }
  }

  async function downloadAsset(path: string, filename: string) {
    setError(null);
    try { await downloadContentAsset(path, filename); }
    catch { setError("下载文件失败，可能是权限已变化或网络异常，请点击原下载按钮重试。"); }
  }

  async function downloadRestoreHandoff(deploymentId: string) {
    if (recoveryOperation.current || deploymentUnconfirmed) return;
    startRecoverySensitiveOperation();
    setBusy("restore-handoff");
    setError(null);
    setTechnicalError(null);
    try {
      await downloadContentAsset(`/skill-assets/content-deployments/${deploymentId}/restore-handoff`, "restore-handoff.json", "POST");
    } catch {
      setError("下载文件失败，可能是权限已变化或网络异常，请点击原下载按钮重试。");
    } finally {
      await rereadAfterRecoveryOperation(deploymentId);
      recoveryOperation.current = false;
      setBusy(null);
    }
  }

  useEffect(() => {
    void refreshDeployment();
    const releaseId = localStorage.getItem(RELEASE_STORAGE_KEY);
    if (releaseId) {
      import("@/lib/api").then(({ getContentRelease }) => getContentRelease(releaseId).then(setSourceRelease).catch(() => localStorage.removeItem(RELEASE_STORAGE_KEY)));
    }
    void loadCandidates();
    // Initial hydration only; later refreshes are explicit or status-polled.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!deployment || !["installing", "indexing", "activating", "activated_pending_smoke"].includes(deployment.status)) return;
    const timer = window.setInterval(() => void refreshDeployment(deployment.deployment_id), 1800);
    return () => window.clearInterval(timer);
  }, [deployment, refreshDeployment]);

  const currentStep = deployment?.ui_step || 1;
  useEffect(() => {
    if (viewedStep > currentStep) setViewedStep(currentStep);
  }, [currentStep, viewedStep]);

  const selectedCandidates = useMemo(() => {
    const all = candidates?.groups.flatMap((group) => group.items) || [];
    return all.filter((item) => selectedAssets.has(item.asset_key));
  }, [candidates, selectedAssets]);
  const visibleCandidateGroups = useMemo(() => {
    const needle = sourceQuery.trim().toLocaleLowerCase();
    return (candidates?.groups || []).map((group) => ({
      ...group,
      visibleItems: group.items.filter((item) => {
        if (selectedAssets.has(item.asset_key)) return true;
        if (!needle) return false;
        return `${item.label} ${item.detail || ""} ${item.asset_key}`.toLocaleLowerCase().includes(needle);
      }).slice(0, 24),
    }));
  }, [candidates, selectedAssets, sourceQuery]);

  const run = useCallback(async (name: string, action: () => Promise<ContentDeployment>) => {
    if (recoveryOperation.current || deploymentUnconfirmed) return null;
    const activationId = name === "activate" ? deployment?.deployment_id : undefined;
    if (activationId) startRecoverySensitiveOperation();
    let rereadDeploymentAndSummary = false;
    setBusy(name);
    setError(null);
    setTechnicalError(null);
    const changesCurrentRelease = CHANGES_CURRENT_RELEASE.has(name);
    if (changesCurrentRelease) {
      currentReleaseRequest.current?.abort();
      setCurrentRelease("loading");
    }
    try {
      const next = await action();
      setDeployment(next);
      setViewedStep(next.ui_step);
      localStorage.setItem(DEPLOYMENT_STORAGE_KEY, next.deployment_id);
      return next;
    } catch (caught) {
      const failure = caught as { error_code?: string; raw_detail?: { removals?: ContentDeploymentRemoval[] } };
      if (["managed_asset_removal_confirmation_mismatch", "managed_asset_removal_confirmation_required", "managed_asset_retention_invalid"].includes(failure?.error_code || "") &&
          Array.isArray(failure.raw_detail?.removals)) {
        const removals = failure.raw_detail.removals;
        setDeployment(previous => previous ? { ...previous, removals,
          target_decisions: { ...previous.target_decisions, confirmed_removals: [], retained_removals: [] } } : previous);
        setConfirmedRemovals([]);
        setRetainedRemovals([]);
      }
      const message = errorText(caught);
      setError(message);
      if (failure?.error_code) setTechnicalError(failure.error_code);
      toast.error(message);
      // These errors are definitive pre-activation rejections. Keep the new
      // checklist from the error response so the user can confirm it again.
      if (activationId && !ACTIVATION_DECISION_ERRORS.has(failure?.error_code || "")) {
        rereadDeploymentAndSummary = true;
        await rereadAfterRecoveryOperation(activationId);
      }
      return null;
    } finally {
      if (activationId) recoveryOperation.current = false;
      setBusy(null);
      if (changesCurrentRelease && !rereadDeploymentAndSummary) void refreshCurrentRelease();
    }
  }, [deployment?.deployment_id, deploymentUnconfirmed, rereadAfterRecoveryOperation, refreshCurrentRelease, startRecoverySensitiveOperation]);

  async function uploadPackage() {
    if (!packageFile) return setError("请先选择内容发布 ZIP");
    await run("upload", () => uploadContentDeployment(packageFile, crypto.randomUUID()));
  }

  async function preflight() {
    if (!deployment) return;
    await run("preflight", () => preflightContentDeployment(deployment.deployment_id, backupReceipt));
  }

  async function install() {
    if (!deployment || !maintenanceConfirmed) return setError("安装会进入维护窗口，请先确认已通知院内用户并完成必要备份");
    if (!removalsReady) return setError("请先逐项确认将下线的全部资产，并处理阻断原因");
    await run("install", () => installContentDeployment(deployment.deployment_id, decisions));
  }

  async function validateAll() {
    if (!deployment) return;
    setBusy("validate");
    setError(null);
    try {
      let next = deployment;
      for (const item of next.items) {
        if (item.status === "validated") continue;
        if (item.family === "general_skill" || item.target_refs.source_payload) continue;
        let proofRunId: string | null = null;
        if (item.family === "general_workflow_v2") {
          const skillId = String(item.target_refs.skill_id || "");
          const versionId = String(item.target_refs.skill_version_id || "");
          const inputs = (item.target_refs.validation_inputs || {}) as Record<string, string>;
          proofRunId = await runContentWorkflowValidation(skillId, versionId, inputs);
        }
        next = await validateContentDeploymentAsset(next.deployment_id, item.asset_key, proofRunId);
      }
      setDeployment(next);
      setViewedStep(next.ui_step);
      toast.success(next.status === "ready_to_activate" ? "全部院内验证已通过" : "验证结果已保存");
    } catch (caught) {
      const message = errorText(caught);
      setError(message);
      toast.error(message);
      await refreshDeployment(deployment.deployment_id);
    } finally {
      setBusy(null);
    }
  }

  async function buildSourceRelease() {
    if (!candidates || selectedCandidates.length === 0) return setError("请至少选择一项要发布的资产");
    if (!targetEnvironment.trim()) return setError("请填写院内目标环境标识");
    if (!/^[0-9a-f]{40}$/.test(targetCommit)) return setError("目标应用构建必须填写 40 位 Git SHA");
    setBusy("source-export");
    setError(null);
    try {
      let release = sourceRelease;
      if (!release || release.status === "exported") {
        release = await createContentRelease({
          source_environment_key: candidates.source_environment_key,
          target_environment_key: targetEnvironment.trim(),
          target_git_commit_sha: targetCommit,
          target_schema_capabilities: ["content_release_v1", ...(selectedCandidates.some(item => item.family === "general_skill") ? ["content_release_general_skills_v1"] : [])],
          selections: selectedCandidates.map((item) => item.selection),
        }, crypto.randomUUID());
      }
      release = await preflightContentRelease(release.release_id);
      if (release.blockers.length) {
        setSourceRelease(release);
        throw new Error(release.blockers[0]?.detail || release.blockers[0]?.code || "发布前检查未通过");
      }
      release = await exportContentRelease(release.release_id);
      setSourceRelease(release);
      localStorage.setItem(RELEASE_STORAGE_KEY, release.release_id);
      toast.success("完整内容发布包已生成");
    } catch (caught) {
      const message = errorText(caught);
      setError(message);
      toast.error(message);
    } finally {
      setBusy(null);
    }
  }

  async function importReceipt() {
    if (!sourceReceiptFile) return setError("请选择从院内带回的部署回执 JSON");
    setBusy("receipt-import");
    try {
      await importContentReceipt(await readJsonFile(sourceReceiptFile));
      toast.success("院内状态回执已接入，下一包会自动以它为增量基线");
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(null);
    }
  }

  async function reconcileRestore() {
    if (!deployment) return;
    const { handoff, backup_receipt, restore_result } = recoveryFiles;
    if (!handoff || !backup_receipt || !restore_result) return setError("请上传恢复交接、备份回执和恢复结果三个 JSON 文件");
    await run("restore-reconcile", () => reconcileContentRestoreEvidence(deployment.target_environment_key, { handoff, backup_receipt, restore_result }));
  }

  const deploymentActionsDisabled = Boolean(busy) || deploymentUnconfirmed;
  const currentAction = !deployment
    ? "upload"
    : deployment.allowed_actions.includes("preflight")
      ? "preflight"
      : deployment.allowed_actions.includes("install")
        ? "install"
        : deployment.allowed_actions.includes("prepare_batch") && deployment.items.filter(i => i.family === "general_skill").every(i => i.status === "validated")
          ? "prepare_batch"
        : deployment.allowed_actions.includes("validate")
          ? "validate"
          : deployment.allowed_actions.includes("activate")
            ? "activate"
            : deployment.allowed_actions.includes("smoke_retry")
              ? "smoke"
              : deployment.allowed_actions.includes("restore_handoff")
                ? "restore"
                : deployment.allowed_actions.includes("download_receipt")
                  ? "receipt"
                  : "wait";

  const evidenceTitle = STEPS[viewedStep - 1];
  const statusLabel = deployment ? STATUS_LABELS[deployment.error_code || ""] || STATUS_LABELS[deployment.status] || "发布状态待确认" : "尚未上传发布包";
  const isFailed = Boolean(deployment?.error_code) || Boolean(deployment?.blockers?.length) || ["install_failed", "validation_failed", "publish_failed", "batch_prepare_failed", "activated_degraded", "restore_required"].includes(deployment?.status || "");
  const isDone = deployment?.status === "activated";
  const checkExplanation = releaseErrorLabel(deployment?.error_code) || deployment?.error_detail
    || (isDone ? "本次内容已启用，启用后检查与回执均已完成。"
      : deployment?.status === "activated_degraded" ? "可以重试启用后检查，或下载恢复交接文件退出维护窗口。"
      : currentAction === "upload" && !packageFile ? "请选择从测试平台导出的发布包。" : null);

  return (
    <>
      <Header fixed />
      <Main className="space-y-4 pb-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <PageHeader title="内容发布" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]}
            description="将能力与所需资料打包，送入目标环境，验证后启用。" />
          <div className="inline-flex rounded-md border border-border bg-muted/40 p-1" aria-label="工作模式">
            <Button size="sm" variant={mode === "deploy" ? "default" : "ghost"} onClick={() => setMode("deploy")}>院内部署</Button>
            <Button size="sm" variant={mode === "export" ? "default" : "ghost"} onClick={() => setMode("export")}>测试平台导出</Button>
          </div>
        </div>

        <CurrentReleaseCard view={currentRelease} onRefresh={() => void refreshCurrentRelease()} />

        {deploymentUnconfirmed ? <p role="status" className="text-sm text-muted-foreground">
          {busy ? "正在确认本次发布状态…" : "本次发布状态暂未确认，请在发布详情中刷新后再操作。"}
        </p> : null}
        {error ? <Alert variant="destructive"><AlertTriangle className="size-4" /><AlertTitle>当前操作未完成</AlertTitle><AlertDescription className="break-words">{error}{technicalError ? <ReleaseTechnicalDetails>{technicalError}</ReleaseTechnicalDetails> : null}</AlertDescription></Alert> : null}

        {mode === "export" ? (
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
            <section className="rounded-lg border border-border bg-card">
              <div className="border-b border-border px-5 py-4"><h2 className="font-semibold">选择本次完整资产</h2><p className="mt-1 text-sm text-muted-foreground">每次都生成完整目标状态；导回上次院内回执后，系统自动形成增量链。</p></div>
              <div className="space-y-5 p-5">
                <div><Label htmlFor="source-asset-query">查找资产</Label><Input id="source-asset-query" className="mt-1.5" value={sourceQuery} onChange={(event) => setSourceQuery(event.target.value)} placeholder="输入名称、code 或资产标识；已选资产始终保留" /></div>
                {loadingCandidates ? <p role="status">正在加载资产候选…</p> : candidateError ? <div role="alert" className="text-sm text-danger-fg">{candidateError}<Button variant="outline" size="sm" onClick={() => void loadCandidates()}>刷新资产候选</Button></div> : candidates && !candidates.groups.some((group) => group.items.length) ? <p className="text-sm text-muted-foreground">没有符合发布条件的资产。</p> : null}
                {visibleCandidateGroups.map((group) => (
                  <div key={group.family}>
                    <div className="mb-2 flex items-center justify-between"><h3 className="text-sm font-medium">{FAMILY_LABELS[group.family] || group.label}</h3><span className="text-xs text-muted-foreground">可选 {group.items.length}</span></div>
                    <div className="grid gap-2 md:grid-cols-2">
                      {group.visibleItems.map((item) => (
                        <label key={item.asset_key} className="flex cursor-pointer items-start gap-3 rounded-md border border-border px-3 py-3 hover:bg-muted/40">
                          <Checkbox disabled={Boolean(item.unavailable_reason)} checked={selectedAssets.has(item.asset_key)} onCheckedChange={(checked) => {
                            setSelectedAssets((previous) => { const next = new Set(previous); if (checked === true) next.add(item.asset_key); else next.delete(item.asset_key); return next; });
                            setSourceRelease(null);
                          }} />
                          <span className="min-w-0"><span className="block truncate text-sm font-medium">{item.label}</span><span className="block break-all text-xs text-muted-foreground">{item.detail || item.asset_key} · 版本 {item.selection.skill_version_id || item.selection.version_id || "-"}</span>
                            {item.unavailable_reason ? <span className="block text-xs text-destructive">{item.unavailable_reason}</span> : null}
                            {item.family === "general_skill" ? <span className="block text-xs text-muted-foreground">内容校验值 {shortHash(item.content_hash)} · 所需资料和自动批量一起入包</span> : null}
                          </span>
                        </label>
                      ))}
                      {!group.visibleItems.length ? <div className="rounded-md border border-dashed border-border px-3 py-4 text-sm text-muted-foreground">{group.items.length ? "输入关键词查找，或查看已选资产" : "没有符合发布条件的资产"}</div> : null}
                    </div>
                  </div>
                ))}
              </div>
            </section>
            <aside className="space-y-4">
              <section className="rounded-lg border border-border bg-card p-5">
                <h2 className="font-semibold">发布设置</h2>
                <div className="mt-4 space-y-4">
                  <div><Label htmlFor="target-env">院内环境标识</Label><Input id="target-env" className="mt-1.5" value={targetEnvironment} onChange={(event) => { setTargetEnvironment(event.target.value); setSourceRelease(null); }} placeholder="例如 hospital-a-prod" /></div>
                  <div><Label htmlFor="target-commit">目标应用 Git SHA</Label><Input id="target-commit" className="mt-1.5 font-mono text-xs" value={targetCommit} onChange={(event) => { setTargetCommit(event.target.value.trim()); setSourceRelease(null); }} /></div>
                  <div className="rounded-md bg-muted/45 px-3 py-2 text-sm">已选 <strong>{selectedCandidates.length}</strong> 项 · 来源 {candidates?.source_environment_key ? environmentName(candidates.source_environment_key, "本环境") : "—"}</div>
                  {selectedCandidates.filter(i => i.family === "general_skill").map(item => <details key={item.asset_key} className="rounded-md border p-3 text-xs"><summary>{item.label}：核对随包资料和自动批量（{item.dependencies?.length || 0} 项）</summary><p className="mt-2 break-all">发布快照校验值：{item.snapshot_digest}</p>{item.dependencies?.map(dep => <p className="mt-2 break-all" key={dep.asset_key}>{dep.label} · {dep.source_refs.skill_version_id || dep.source_refs.doc_id} · 校验值 {dep.source_sha256 || dep.content_hash}</p>)}</details>)}
                  {selectedCandidates.some(i => i.family === "general_skill") ? <p className="text-xs text-muted-foreground">目标环境须支持普通能力内容发布；自动检查会核对是否兼容。</p> : null}
                  <Button className="w-full" onClick={() => void buildSourceRelease()} disabled={Boolean(busy) || loadingCandidates || !candidates}>{busy === "source-export" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <FileCheck2 className="mr-2 size-4" />}生成完整发布包</Button>
                  {sourceRelease?.download_ready ? <div className="grid grid-cols-2 gap-2"><Button variant="outline" onClick={() => void downloadAsset(`/skill-assets/content-releases/${sourceRelease.release_id}/download`, `yxdp2-content-release-${sourceRelease.release_id}.zip`)}><Download className="mr-2 size-4" />ZIP</Button><Button variant="outline" onClick={() => void downloadAsset(`/skill-assets/content-releases/${sourceRelease.release_id}/checksum`, `yxdp2-content-release-${sourceRelease.release_id}.zip.sha256`)}><Download className="mr-2 size-4" />SHA256</Button></div> : null}
                </div>
              </section>
              <section className="rounded-lg border border-border bg-card p-5">
                <h2 className="font-semibold">接入院内部署回执</h2><p className="mt-1 text-sm text-muted-foreground">以后扩充前执行一次；重复回执会幂等处理。</p>
                <Input className="mt-4" type="file" accept="application/json,.json" onChange={(event) => setSourceReceiptFile(event.target.files?.[0] || null)} />
                <Button className="mt-3 w-full" variant="outline" disabled={!sourceReceiptFile || Boolean(busy)} onClick={() => void importReceipt()}>{busy === "receipt-import" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Upload className="mr-2 size-4" />}导入回执</Button>
              </section>
            </aside>
          </div>
        ) : (
          <>
            <Stepper current={currentStep} viewed={viewedStep} onView={setViewedStep} />
            {deployment ? <PackageStrip deployment={deployment} onDetails={() => setDetailsOpen(true)} /> : (
              <section className="flex min-h-[104px] items-center gap-4 rounded-lg border border-dashed border-border bg-card px-5 py-4"><div className="grid size-11 place-items-center rounded-md bg-muted"><FileArchive className="size-5 text-muted-foreground" /></div><div><h2 className="font-semibold">等待内容发布包</h2></div></section>
            )}

            <div className="grid min-h-[360px] gap-4 xl:grid-cols-[minmax(0,64fr)_minmax(320px,36fr)]">
              <section className="min-w-0 rounded-lg border border-border bg-card">
                <div className="flex items-center justify-between border-b border-border px-5 py-4"><div><h2 className="font-semibold">{evidenceTitle}</h2></div>{deployment ? <Button size="sm" variant="ghost" disabled={busy === "activate" || busy === "restore-handoff"} onClick={() => void refreshDeployment(deployment.deployment_id)}><RefreshCw className="mr-2 size-4" />刷新</Button> : null}</div>
                <div className="max-h-[430px] space-y-4 overflow-y-auto p-5">
                  {viewedStep === 1 ? <div className="space-y-3"><Label htmlFor="package-file">内容发布 ZIP</Label><Input id="package-file" type="file" accept="application/zip,.zip" onChange={(event) => setPackageFile(event.target.files?.[0] || null)} /><p className="text-sm text-muted-foreground">上传后会检查发布包是否可用，检查通过后才能安装。</p><ReleaseTechnicalDetails>检查路径穿越、压缩炸弹、清单和逐文件哈希。</ReleaseTechnicalDetails></div> : null}
                  {viewedStep === 2 ? <div className="space-y-3"><div className="grid gap-2 sm:grid-cols-2"><div className="rounded-md border p-3"><div className="text-xs text-muted-foreground">目标环境</div><div className="mt-1 break-all text-sm font-medium">{deployment ? environmentName(deployment.target_environment_key) : "—"}</div></div><div className="rounded-md border p-3"><ReleaseTechnicalDetails>目标状态校验值 {shortHash(deployment?.desired_state_hash)}</ReleaseTechnicalDetails></div></div><div><Label htmlFor="backup-receipt">增量备份回执（首包无需）</Label><Input id="backup-receipt" className="mt-1.5" type="file" accept="application/json,.json" onChange={(event) => { const file = event.target.files?.[0]; if (file) void readJsonFile(file).then(setBackupReceipt).catch((caught) => setError(errorText(caught))); }} /></div>{currentAction === "install" ? <label className="flex items-start gap-3 rounded-md border border-border p-4"><Checkbox checked={maintenanceConfirmed} onCheckedChange={(value) => setMaintenanceConfirmed(Boolean(value))} /><span><span className="block text-sm font-medium">已确认维护窗口和必要备份</span><span className="mt-1 block text-xs text-muted-foreground">确认后才允许进入暂存安装。</span></span></label> : null}{deployment?.blockers.map((blocker) => <Alert key={blocker.code} variant="destructive"><AlertTriangle className="size-4" /><AlertTitle>{releaseErrorLabel(blocker.code) || "自动检查未通过"}</AlertTitle><AlertDescription>{releaseErrorLabel(blocker.code) ? <ReleaseTechnicalDetails>{blocker.code} · {blocker.detail}</ReleaseTechnicalDetails> : <>{blocker.detail}<ReleaseTechnicalDetails>{blocker.code}</ReleaseTechnicalDetails></>}</AlertDescription></Alert>)}</div> : null}
                  {needsRemovalRecheck ? <Alert><AlertTriangle className="size-4" /><AlertTitle>请重新预检下线清单</AlertTitle>
                    <AlertDescription>此部署在升级前已完成预检，需要补查待下线资产；已安装内容和验证结果会保留。</AlertDescription>
                    <Button variant="outline" disabled={deploymentActionsDisabled} onClick={() => void preflight()}>重新预检下线清单</Button>
                  </Alert> : null}
                  {deployment && ([2, 5].includes(viewedStep) ||
                    (viewedStep === currentStep && ["install", "activate"].includes(currentAction || ""))) ? <ContentTargetDecisions
                    deployment={deployment} confirmedRemovals={confirmedRemovals} retainedRemovals={retainedRemovals} replacements={replacements}
                    disabled={deploymentActionsDisabled || !["preflight_passed", "preflight_failed", "install_failed", "ready_to_activate"].includes(deployment.status)}
                    onConfirmedRemovalsChange={setConfirmedRemovals} onRetainedRemovalsChange={setRetainedRemovals}
                    onReplacementsChange={setReplacements} /> : null}
                  {viewedStep === 3 ? <div className="space-y-3"><label className="flex items-start gap-3 rounded-md border border-border p-4"><Checkbox checked={maintenanceConfirmed} onCheckedChange={(value) => setMaintenanceConfirmed(Boolean(value))} /><span><span className="block text-sm font-medium">已确认维护窗口和必要备份</span><span className="mt-1 block text-xs leading-5 text-muted-foreground">从安装开始阻断新的业务写入；知识索引完成前不会进入正式启用。</span></span></label>{deployment?.items.map((item) => <ItemStatus key={item.asset_key} item={item} />)}</div> : null}
                  {viewedStep === 4 ? <div className="space-y-3">
                    {deployment?.items.map(item => <div key={`${deployment.deployment_id}:${item.asset_key}:${item.target_refs.skill_version_id || "pending"}`}><ItemStatus item={item} />
                      {(item.family === "general_skill" || (item.family === "general_workflow_v2" && Boolean(item.target_refs.source_payload))) ? <ContentGeneralValidation deploymentId={deployment.deployment_id} item={item} disabled={deploymentActionsDisabled} onChange={next => { setDeployment(next); setViewedStep(next.ui_step); }} /> : null}
                    </div>)}
                    {currentAction === "prepare_batch" ? <p className="rounded-md border p-3 text-sm">单对象验证已通过。下一步会正式发布该单对象版本，再生成绑定此版本的批量能力；批量验证通过后才能完成启用。</p> : null}
                  </div> : null}
                  {viewedStep === 5 ? <div className="space-y-3">{deployment?.items.map((item) => <ItemStatus key={item.asset_key} item={item} />)}{deployment?.receipt ? <div className="rounded-md border border-emerald-600/30 bg-emerald-500/5 p-4"><div className="flex items-center gap-2 text-sm font-medium text-emerald-700"><ShieldCheck className="size-4" />部署回执已生成</div><ReleaseTechnicalDetails>回执校验值 {String(deployment.receipt.receipt_hash || "")}</ReleaseTechnicalDetails></div> : null}{deployment?.status === "restore_required" ? <div className="space-y-3 rounded-md border border-amber-500/35 bg-amber-500/5 p-4"><div className="text-sm font-medium">恢复后对账</div>{(["handoff", "backup_receipt", "restore_result"] as const).map((key) => <div key={key}><Label>{key === "handoff" ? "恢复交接" : key === "backup_receipt" ? "备份回执" : "宿主机恢复结果"}</Label><Input className="mt-1" type="file" accept="application/json,.json" onChange={(event) => { const file = event.target.files?.[0]; if (file) void readJsonFile(file).then((value) => setRecoveryFiles((previous) => ({ ...previous, [key]: value }))).catch((caught) => setError(errorText(caught))); }} /></div>)}<Button variant="outline" onClick={() => void reconcileRestore()} disabled={deploymentActionsDisabled}>上传并验证恢复证据</Button></div> : null}</div> : null}
                </div>
              </section>

              <aside className="flex min-w-0 flex-col rounded-lg border border-border bg-card">
                <div className="border-b border-border px-5 py-4"><h2 className="font-semibold">检查结论</h2></div>
                <div className="flex flex-1 flex-col p-5">
                  <div className={`rounded-md border p-4 ${isFailed ? "border-destructive/35 bg-destructive/5" : isDone ? "border-emerald-600/35 bg-emerald-500/5" : "border-border bg-muted/35"}`}>
                    <div className="flex items-start gap-3">{isFailed ? <AlertTriangle className="mt-0.5 size-5 text-destructive" /> : isDone ? <CheckCircle2 className="mt-0.5 size-5 text-emerald-600" /> : <ShieldCheck className="mt-0.5 size-5 text-primary" />}<div><div className="font-medium">{statusLabel}</div>{checkExplanation && <p className="mt-1 break-words text-sm leading-6 text-muted-foreground">{checkExplanation}</p>}</div></div>
                  </div>
                  {viewedStep !== currentStep ? <Button className="mt-auto" onClick={() => setViewedStep(currentStep)}>回到当前第 {currentStep} 步</Button> : (
                    <div className="mt-auto space-y-2 pt-5">
                      {currentAction === "upload" ? <Button className="w-full" onClick={() => void uploadPackage()} disabled={!packageFile || deploymentActionsDisabled}>{busy === "upload" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Upload className="mr-2 size-4" />}上传并登记发布包</Button> : null}
                      {currentAction === "preflight" ? <Button className="w-full" onClick={() => void preflight()} disabled={deploymentActionsDisabled}>{busy === "preflight" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <ShieldCheck className="mr-2 size-4" />}开始自动检查</Button> : null}
                      {currentAction === "install" ? <Button className="w-full" onClick={() => void install()} disabled={!maintenanceConfirmed || !removalsReady || deploymentActionsDisabled}>{busy === "install" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <PackageOpen className="mr-2 size-4" />}安装到暂存区</Button> : null}
                      {currentAction === "validate" ? <Button className="w-full" onClick={() => void validateAll()} disabled={deploymentActionsDisabled}>{busy === "validate" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <FileCheck2 className="mr-2 size-4" />}核对资料与临床验证</Button> : null}
                      {currentAction === "prepare_batch" && deployment ? <Button className="w-full" disabled={deploymentActionsDisabled} onClick={() => void run("prepare-batch", () => prepareContentGeneralBatch(deployment.deployment_id))}>发布单对象并准备批量</Button> : null}
                      {currentAction === "activate" && deployment ? <Button className="w-full" onClick={() => void run("activate", () => activateContentDeployment(deployment.deployment_id, decisions))} disabled={!removalsReady || deploymentActionsDisabled}>{busy === "activate" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <CheckCircle2 className="mr-2 size-4" />}正式启用</Button> : null}
                      {currentAction === "smoke" && deployment ? <Button className="w-full" onClick={() => void run("smoke", () => retryContentDeploymentSmoke(deployment.deployment_id))} disabled={deploymentActionsDisabled}><RefreshCw className="mr-2 size-4" />重试启用后检查</Button> : null}
                      {deployment?.allowed_actions.includes("restore_handoff") ? <Button className="w-full" variant="destructive" disabled={deploymentActionsDisabled} onClick={() => void downloadRestoreHandoff(deployment.deployment_id)}><RotateCcw className="mr-2 size-4" />下载恢复交接文件</Button> : null}
                      {currentAction === "receipt" && deployment ? <><Button className="w-full" onClick={() => void downloadAsset(`/skill-assets/content-deployments/${deployment.deployment_id}/receipt`, "content-deployment-receipt.json")}><Download className="mr-2 size-4" />下载部署回执</Button><Button className="w-full" variant="outline" onClick={() => void downloadAsset(`/skill-assets/content-environments/${encodeURIComponent(deployment.target_environment_key)}/state-receipt`, "content-state-receipt.json")}><Download className="mr-2 size-4" />下载增量备份锚点</Button></> : null}
                      {currentAction === "wait" ? <Button className="w-full" variant="secondary" disabled><Loader2 className="mr-2 size-4 animate-spin" />等待后台任务完成</Button> : null}
                    </div>
                  )}
                </div>
              </aside>
            </div>
          </>
        )}
      </Main>

      <Dialog open={detailsOpen} onOpenChange={setDetailsOpen}>
        <DialogContent className="max-w-2xl"><DialogHeader><DialogTitle>发布包资产明细</DialogTitle><DialogDescription>这里只展示清单与目标映射，不改变部署状态。</DialogDescription></DialogHeader><div className="max-h-[60vh] space-y-2 overflow-y-auto pr-1">{deployment?.archive_sha256 ? <ReleaseTechnicalDetails>发布包校验值 {deployment.archive_sha256}</ReleaseTechnicalDetails> : null}{deployment?.items.map((item) => <ItemStatus key={item.asset_key} item={item} />)}</div></DialogContent>
      </Dialog>
    </>
  );
}
