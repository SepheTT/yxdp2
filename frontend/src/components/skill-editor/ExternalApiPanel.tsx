"use client";

import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, KeyRound, Loader2, Play, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  createAdminExternalExposure,
  createExternalSkillRunMultipart,
  cleanupExternalArtifactOrphans,
  failAdminExternalRun,
  getExternalExposureReadiness,
  inspectAdminExternalRun,
  retryAdminExternalRun,
  rotateAdminExternalExposureKey,
  validateAdminExternalExposureRequest,
} from "@/lib/api";
import type {
  AdminExternalExposure,
  AdminExternalRunInspection,
  AdminExternalExposureValidationResult,
  ExternalExposureReadiness,
  SkillItem,
  SkillVersion,
} from "@/lib/api";
import {
  buildExternalCurlExample,
  canCreateExternalExposure,
  externalReadinessLabel,
  filePolicySummary,
  suggestedClientTimeoutSeconds,
} from "@/lib/external-facade";

type ExternalApiPanelProps = {
  skill: SkillItem;
  selectedVersion: SkillVersion | null;
};

const READINESS_DEBOUNCE_MS = 300;
const BYTES_PER_MB = 1024 * 1024;

function statusBadgeVariant(status: string | undefined): "default" | "secondary" | "destructive" | "outline" {
  if (status === "ready") return "default";
  if (status === "setup_required") return "secondary";
  if (status === "blocked") return "destructive";
  return "outline";
}

function requestPayload(
  externalSkillId: string,
  inputText: string,
  clientReferenceId: string,
  adapterKind?: string | null,
  caseReviewInput?: { caseName: string; patientIdMasked: string; patientContextJson: string },
): Record<string, unknown> {
  const patientContext = parsePatientContextJson(caseReviewInput?.patientContextJson ?? "").context;
  const input =
    adapterKind === "case_review_pdf"
      ? {
          case_name: caseReviewInput?.caseName || "External chart QC case",
          patient_id_masked: caseReviewInput?.patientIdMasked || "masked-001",
          patient_context: patientContext,
        }
      : { input_text: inputText };
  return {
    external_skill_id: externalSkillId,
    input,
    options: { mode: "production", client_reference_id: clientReferenceId || "case-001" },
  };
}

function buildRequestedFilePolicy(
  readiness: ExternalExposureReadiness | null,
  maxFilesText: string,
  allowedTypesText: string,
  maxSizeMbText: string,
): Record<string, unknown> | undefined {
  const suggested = readiness?.suggested_file_policy;
  if (!suggested) return undefined;
  const maxFiles = Number.parseInt(maxFilesText, 10);
  const maxSizeMb = Number.parseInt(maxSizeMbText, 10);
  const allowedTypes = allowedTypesText
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
  return {
    max_files: Number.isFinite(maxFiles) && maxFiles > 0 ? maxFiles : suggested.max_files,
    allowed_content_types: allowedTypes.length ? allowedTypes : suggested.allowed_content_types,
    max_file_size_bytes:
      Number.isFinite(maxSizeMb) && maxSizeMb > 0
        ? maxSizeMb * BYTES_PER_MB
        : suggested.max_file_size_bytes,
  };
}

function parseListInput(value: string): string[] {
  return value
    .split(/[\n,]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function isTerminalExternalRunStatus(status: string | null | undefined): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

function parsePatientContextJson(value: string): { context: Record<string, unknown>; error: string | null } {
  if (!value.trim()) return { context: {}, error: null };
  try {
    const parsed = JSON.parse(value);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return { context: parsed as Record<string, unknown>, error: null };
    }
    return { context: {}, error: "Patient context must be a JSON object." };
  } catch {
    return { context: {}, error: "Patient context JSON is invalid." };
  }
}

function fileMatchesAllowedTypes(file: File, allowedTypes: string[]): boolean {
  if (!allowedTypes.length) return true;
  const normalized = allowedTypes.map((item) => item.toLowerCase());
  const type = file.type.toLowerCase();
  if (type && normalized.includes(type)) return true;
  return normalized.includes("application/pdf") && file.name.toLowerCase().endsWith(".pdf");
}

export function ExternalApiPanel({ skill, selectedVersion }: ExternalApiPanelProps) {
  const [tenantId, setTenantId] = useState("hospital-a");
  const [debouncedTenantId, setDebouncedTenantId] = useState("hospital-a");
  const [readiness, setReadiness] = useState<ExternalExposureReadiness | null>(null);
  const [loading, setLoading] = useState(false);
  const [readinessError, setReadinessError] = useState<string | null>(null);
  const [externalSkillId, setExternalSkillId] = useState("");
  const [inputText, setInputText] = useState("请基于上传材料生成医保申诉要点。");
  const [caseName, setCaseName] = useState("External chart QC case");
  const [patientIdMasked, setPatientIdMasked] = useState("masked-001");
  const [patientContextJson, setPatientContextJson] = useState("{}");
  const [idempotencyKey, setIdempotencyKey] = useState("case-001");
  const [clientReferenceId, setClientReferenceId] = useState("case-001");
  const [filePolicyMaxFiles, setFilePolicyMaxFiles] = useState("");
  const [filePolicyAllowedTypes, setFilePolicyAllowedTypes] = useState("");
  const [filePolicyMaxSizeMb, setFilePolicyMaxSizeMb] = useState("");
  const [kbDocIdsText, setKbDocIdsText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [exposure, setExposure] = useState<AdminExternalExposure | null>(null);
  const [apiKey, setApiKey] = useState<string | null>(null);
  const [apiKeyNotice, setApiKeyNotice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [validating, setValidating] = useState(false);
  const [validationResult, setValidationResult] = useState<AdminExternalExposureValidationResult | null>(null);
  const [costConfirmed, setCostConfirmed] = useState(false);
  const [running, setRunning] = useState(false);
  const [runResult, setRunResult] = useState<Record<string, unknown> | null>(null);
  const [runInspection, setRunInspection] = useState<AdminExternalRunInspection | null>(null);
  const [inspectingRun, setInspectingRun] = useState(false);
  const [adminRunActionLoading, setAdminRunActionLoading] = useState<"fail" | "retry" | null>(null);
  const [failReason, setFailReason] = useState("marked failed by admin");
  const [janitorRunning, setJanitorRunning] = useState(false);
  const [janitorResult, setJanitorResult] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedTenantId(tenantId);
    }, READINESS_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [tenantId]);

  useEffect(() => {
    if (!selectedVersion?.skill_version_id) {
      setReadiness(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setReadinessError(null);
    void getExternalExposureReadiness(skill.skill_id, selectedVersion.skill_version_id, debouncedTenantId || undefined)
      .then((result) => {
        if (cancelled) return;
        setReadiness(result);
        setExternalSkillId((current) => current || result.suggested_external_skill_id || "");
      })
      .catch((error) => {
        if (cancelled) return;
        setReadiness(null);
        setReadinessError(error instanceof Error ? error.message : "加载 External API readiness 失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedVersion?.skill_version_id, skill.skill_id, debouncedTenantId]);

  useEffect(() => {
    const suggested = readiness?.suggested_file_policy;
    if (!suggested) {
      setFilePolicyMaxFiles("");
      setFilePolicyAllowedTypes("");
      setFilePolicyMaxSizeMb("");
      return;
    }
    setFilePolicyMaxFiles(String(suggested.max_files ?? ""));
    setFilePolicyAllowedTypes((suggested.allowed_content_types ?? []).join(", "));
    setFilePolicyMaxSizeMb(
      suggested.max_file_size_bytes
        ? String(Math.round(suggested.max_file_size_bytes / BYTES_PER_MB))
        : "",
    );
  }, [readiness]);

  const adapterKind = readiness?.interface?.adapter_kind ?? null;
  const caseReviewInput = { caseName, patientIdMasked, patientContextJson };
  const parsedPatientContext = useMemo(() => parsePatientContextJson(patientContextJson), [patientContextJson]);
  const patientContextError = adapterKind === "case_review_pdf" ? parsedPatientContext.error : null;
  const needsKbSetup = Boolean(
    readiness?.blockers?.some((blocker) => blocker.setup_fields?.includes("kb_doc_ids")),
  );
  const curlExample = useMemo(
    () =>
      buildExternalCurlExample({
        externalSkillId: externalSkillId || readiness?.suggested_external_skill_id || "external_skill.v1",
        adapterKind,
        inputText,
        caseReviewInput: {
          caseName,
          patientIdMasked,
          patientContext: parsedPatientContext.error ? {} : parsedPatientContext.context,
        },
        clientReferenceId,
        apiKeyPlaceholder: apiKey ? "<shown-once-api-key>" : "<external-api-key>",
        idempotencyKeyPlaceholder: idempotencyKey || "case-001",
      }),
    [
      adapterKind,
      apiKey,
      caseName,
      clientReferenceId,
      externalSkillId,
      idempotencyKey,
      inputText,
      patientIdMasked,
      parsedPatientContext,
      readiness?.suggested_external_skill_id,
    ],
  );

  const creatableWithSetup =
    adapterKind === "case_review_pdf" && needsKbSetup && parseListInput(kbDocIdsText).length > 0;
  const effectiveCreateDisabled =
    !selectedVersion || creating || (!canCreateExternalExposure(readiness) && !creatableWithSetup);
  const maxFiles = readiness?.suggested_file_policy?.max_files ?? null;
  const maxFileSizeBytes = readiness?.suggested_file_policy?.max_file_size_bytes ?? null;
  const allowedContentTypes = readiness?.suggested_file_policy?.allowed_content_types ?? [];
  const fileCountExceeded = typeof maxFiles === "number" && files.length > maxFiles;
  const minFiles = readiness?.contract && typeof readiness.contract === "object"
    ? Number((readiness.contract as { file_count?: { min?: number } }).file_count?.min ?? 0)
    : 0;
  const filesRequired = Boolean((readiness?.contract as { files_required?: boolean } | null | undefined)?.files_required);
  const fileCountBelowMinimum = (filesRequired || minFiles > 0) && files.length < Math.max(minFiles, 1);
  const fileSizeViolations = typeof maxFileSizeBytes === "number"
    ? files.filter((file) => file.size > maxFileSizeBytes)
    : [];
  const fileTypeViolations = files.filter((file) => !fileMatchesAllowedTypes(file, allowedContentTypes));
  const hasFileContractError =
    fileCountExceeded || fileCountBelowMinimum || fileSizeViolations.length > 0 || fileTypeViolations.length > 0;
  const externalRunId = typeof runResult?.external_run_id === "string" ? runResult.external_run_id : "";
  const runStatus = runInspection?.run?.status ?? (typeof runResult?.status === "string" ? runResult.status : null);
  const selectedVersionLabel = selectedVersion?.version_label ?? "-";
  const selectedVersionId = selectedVersion?.skill_version_id ?? "";

  async function handleCreateExposure() {
    if (!selectedVersion || !readiness) return;
    setCreating(true);
    setValidationResult(null);
    try {
      const result = await createAdminExternalExposure({
        tenant_id: tenantId.trim() || null,
        skill_id: skill.skill_id,
        skill_version_id: selectedVersion.skill_version_id,
        external_skill_id: externalSkillId,
        display_name: skill.skill_name,
        file_policy: buildRequestedFilePolicy(
          readiness,
          filePolicyMaxFiles,
          filePolicyAllowedTypes,
          filePolicyMaxSizeMb,
        ),
        runtime_options:
          adapterKind === "case_review_pdf"
            ? { selected_skill_ids: [skill.skill_id], kb_doc_ids: parseListInput(kbDocIdsText) }
            : undefined,
      });
      setExposure({
        ...result.exposure,
        active_key_prefix: result.exposure.active_key_prefix || result.api_key?.key_prefix || null,
      });
      setApiKey(result.api_key?.plain_key || null);
      setApiKeyNotice(result.api_key?.message || null);
      toast.success("External exposure 已创建");
      if (result.api_key?.reuse_existing) {
        toast.info("Tenant already has an active key; use rotate-key when a new plain key is needed.");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建 exposure 失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleValidateRequest() {
    if (!exposure) {
      toast.error("请先创建 exposure，再校验请求");
      return;
    }
    if (patientContextError) {
      toast.error(patientContextError);
      return;
    }
    if (hasFileContractError) {
      toast.error("文件不符合 external interface contract");
      return;
    }
    setValidating(true);
    try {
      const result = await validateAdminExternalExposureRequest(exposure.exposure_id, {
        idempotency_key: idempotencyKey,
        request: requestPayload(externalSkillId, inputText, clientReferenceId, adapterKind, caseReviewInput),
        files: files.map((file, index) => ({
          client_file_id: `file_${index + 1}`,
          original_name: file.name,
          content_type: file.type || "application/octet-stream",
          size_bytes: file.size,
        })),
      });
      setValidationResult(result);
      toast[result.valid ? "success" : "error"](result.valid ? "请求格式校验通过" : "请求格式校验未通过");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "校验请求失败");
    } finally {
      setValidating(false);
    }
  }

  async function handleRealRun() {
    if (!costConfirmed) {
      toast.error("请先确认会消耗 LLM credits");
      return;
    }
    if (!apiKey) {
      toast.error("API key 只在创建或轮换时显示一次；请先创建 exposure 或轮换 key");
      return;
    }
    if (patientContextError) {
      toast.error(patientContextError);
      return;
    }
    if (hasFileContractError) {
      toast.error("文件不符合 external interface contract");
      return;
    }
    setRunning(true);
    try {
      const result = await createExternalSkillRunMultipart(
        apiKey,
        idempotencyKey,
        requestPayload(externalSkillId, inputText, clientReferenceId, adapterKind, caseReviewInput),
        files,
      );
      setRunResult(result);
      setRunInspection(null);
      if (result.idempotency_mismatch) {
        toast.warning("Idempotency-Key was reused with a different body; showing the first run response.");
      } else {
        toast.success(`External run 已创建: ${result.external_run_id}`);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建真实 run 失败");
    } finally {
      setRunning(false);
    }
  }

  async function refreshRunInspection(runId = externalRunId): Promise<void> {
    if (!runId) return;
    setInspectingRun(true);
    try {
      const result = await inspectAdminExternalRun(runId);
      setRunInspection(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "刷新 external run 状态失败");
    } finally {
      setInspectingRun(false);
    }
  }

  async function handleRotateKey(): Promise<void> {
    if (!exposure) return;
    if (
      !window.confirm(
        `Rotate the API key for tenant "${exposure.tenant_id || tenantId}"? This revokes the active key for ALL exposures of this tenant. Existing clients will receive 401.`,
      )
    ) return;
    try {
      const result = await rotateAdminExternalExposureKey(exposure.exposure_id);
      setApiKey(result.api_key.plain_key || null);
      setExposure({ ...exposure, active_key_prefix: result.api_key.key_prefix });
      setApiKeyNotice("New API key was rotated and is shown once.");
      toast.success("API key rotated");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "轮换 API key 失败");
    }
  }

  async function handleFailRun(): Promise<void> {
    if (!externalRunId) return;
    if (!window.confirm(`Mark external run ${externalRunId} as failed?`)) return;
    setAdminRunActionLoading("fail");
    try {
      const result = await failAdminExternalRun(externalRunId, failReason.trim() || "marked failed by admin");
      setRunInspection(result);
      setRunResult((current) => ({ ...(current ?? {}), external_run_id: externalRunId, status: result.run.status }));
      toast.success("External run marked failed");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "标记 external run 失败");
    } finally {
      setAdminRunActionLoading(null);
    }
  }

  async function handleRetryRun(): Promise<void> {
    if (!externalRunId) return;
    if (!window.confirm(`Retry external run ${externalRunId}? This resets the run to accepted.`)) return;
    setAdminRunActionLoading("retry");
    try {
      const result = await retryAdminExternalRun(externalRunId);
      setRunInspection(result);
      setRunResult((current) => ({ ...(current ?? {}), external_run_id: externalRunId, status: result.run.status }));
      toast.success("External run retried");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试 external run 失败");
    } finally {
      setAdminRunActionLoading(null);
    }
  }

  async function handleArtifactJanitor(dryRun: boolean): Promise<void> {
    if (!dryRun && !window.confirm("Delete external artifact orphan candidates from disk? Run dry-run first if unsure.")) return;
    setJanitorRunning(true);
    try {
      const result = await cleanupExternalArtifactOrphans({ dry_run: dryRun });
      setJanitorResult(result);
      toast.success(dryRun ? "Artifact janitor dry-run completed" : "Artifact janitor cleanup completed");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "运行 artifact janitor 失败");
    } finally {
      setJanitorRunning(false);
    }
  }

  useEffect(() => {
    if (!externalRunId || isTerminalExternalRunStatus(runStatus)) return;
    let cancelled = false;
    async function poll() {
      if (cancelled) return;
      try {
        const result = await inspectAdminExternalRun(externalRunId);
        if (!cancelled) setRunInspection(result);
      } catch {
        // The manual refresh button surfaces errors; background polling stays quiet.
      }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), 4000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [externalRunId, runStatus]);

  return (
    <div className="space-y-4">
      <Tabs defaultValue="status" className="w-full">
        <TabsList className="w-full justify-start">
          <TabsTrigger value="status">Status & Setup</TabsTrigger>
          <TabsTrigger value="wizard">Wizard & Test</TabsTrigger>
        </TabsList>

        <TabsContent value="status" className="mt-4 space-y-4">
          <div className="rounded-lg border border-border-faint bg-background p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-foreground">External API readiness</h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  Resolver owns adapter choice and exposure blockers.
                </p>
              </div>
              <Badge variant={statusBadgeVariant(readiness?.status)}>
                {loading ? "Loading" : externalReadinessLabel(readiness?.status)}
              </Badge>
            </div>
            {readinessError ? (
              <div className="mt-3 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
                {readinessError}
              </div>
            ) : null}
            <div className="mt-4 grid gap-3 md:grid-cols-2">
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">Recommended interface</div>
                <div className="mt-1 text-sm font-medium">{readiness?.interface?.label ?? "-"}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">Pinned version</div>
                <div className="mt-1 break-all text-sm font-medium">
                  {selectedVersionLabel}
                  {selectedVersion?.is_published ? <Badge className="ml-2" variant="secondary">published</Badge> : null}
                </div>
                <div className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{selectedVersionId || "-"}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">Input summary</div>
                <div className="mt-1 text-sm">{filePolicySummary(readiness)}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">Cancel guarantee</div>
                <div className="mt-1 space-y-1 text-sm">
                  <div>accepted: {readiness?.cancel_guarantee?.accepted ?? "-"}</div>
                  <div>running DB state: {readiness?.cancel_guarantee?.running_db_state ?? "-"}</div>
                  <div>running compute: {readiness?.cancel_guarantee?.running_compute ?? "-"}</div>
                </div>
              </div>
            </div>
            <div className="mt-4 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              Suggested client timeout: {suggestedClientTimeoutSeconds(readiness)}s. Reusing an Idempotency-Key with a different body returns the first response.
            </div>
          </div>

          <div className="rounded-lg border border-border-faint bg-background p-4">
            <h3 className="text-sm font-semibold text-foreground">Blockers</h3>
            <div className="mt-3 space-y-2">
              {loading ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" /> Loading readiness
                </div>
              ) : readiness?.blockers?.length ? (
                readiness.blockers.map((blocker) => (
                  <div key={blocker.code} className="flex gap-2 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <div>
                      <div className="font-semibold">{blocker.code}</div>
                      <div>{blocker.message}</div>
                      {blocker.setup_fields?.length ? (
                        <div className="mt-1">Setup fields: {blocker.setup_fields.join(", ")}</div>
                      ) : null}
                    </div>
                  </div>
                ))
              ) : (
                <div className="flex items-center gap-2 text-sm text-success-fg">
                  <CheckCircle2 className="h-4 w-4" /> No resolver blockers
                </div>
              )}
            </div>
          </div>

          <div className="rounded-lg border border-border-faint bg-background p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-foreground">Artifact janitor</h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  Dry-run before deleting stale external facade artifact files.
                </p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(true)} disabled={janitorRunning}>
                  {janitorRunning ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  Dry-run
                </Button>
                <Button size="sm" variant="outline" onClick={() => void handleArtifactJanitor(false)} disabled={janitorRunning}>
                  Cleanup
                </Button>
              </div>
            </div>
            {janitorResult ? (
              <pre className="mt-3 max-h-[220px] overflow-auto rounded-md bg-muted p-3 text-xs">
                {JSON.stringify(janitorResult, null, 2)}
              </pre>
            ) : null}
          </div>
        </TabsContent>

        <TabsContent value="wizard" className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-3 rounded-lg border border-border-faint bg-background p-4">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-info-fg" />
                <h3 className="text-sm font-semibold text-foreground">Create exposure</h3>
              </div>
              <div className="space-y-2">
                <Label className="text-xs" htmlFor="external-tenant-id">Tenant ID</Label>
                <Input id="external-tenant-id" value={tenantId} onChange={(event) => setTenantId(event.target.value)} />
              </div>
              <div className="space-y-2">
                <Label className="text-xs" htmlFor="external-skill-id">External skill ID</Label>
                <Input id="external-skill-id" value={externalSkillId} onChange={(event) => setExternalSkillId(event.target.value)} />
              </div>
              {readiness?.suggested_file_policy ? (
                <div className="grid gap-3 rounded-md border border-border-faint bg-card p-3 md:grid-cols-3">
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-policy-max-files">Max files</Label>
                    <Input
                      id="external-policy-max-files"
                      inputMode="numeric"
                      value={filePolicyMaxFiles}
                      onChange={(event) => setFilePolicyMaxFiles(event.target.value)}
                    />
                  </div>
                  <div className="space-y-2 md:col-span-2">
                    <Label className="text-xs" htmlFor="external-policy-types">Allowed content types</Label>
                    <Input
                      id="external-policy-types"
                      value={filePolicyAllowedTypes}
                      onChange={(event) => setFilePolicyAllowedTypes(event.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-policy-size">Max MB/file</Label>
                    <Input
                      id="external-policy-size"
                      inputMode="numeric"
                      value={filePolicyMaxSizeMb}
                      onChange={(event) => setFilePolicyMaxSizeMb(event.target.value)}
                    />
                  </div>
                  <div className="md:col-span-2 self-end text-xs text-muted-foreground">
                    These values may only tighten the version contract.
                  </div>
                </div>
              ) : null}
              {adapterKind === "case_review_pdf" && needsKbSetup ? (
                <div className="space-y-2 rounded-md border border-border-faint bg-card p-3">
                  <Label className="text-xs" htmlFor="external-kb-doc-ids">KB document IDs</Label>
                  <Textarea
                    id="external-kb-doc-ids"
                    rows={3}
                    value={kbDocIdsText}
                    onChange={(event) => setKbDocIdsText(event.target.value)}
                    placeholder="One doc_id per line, or comma-separated"
                  />
                  <div className="text-xs text-muted-foreground">
                    Used as admin runtime_options for case_review_pdf; external callers cannot override it.
                  </div>
                </div>
              ) : null}
              <Button size="sm" onClick={handleCreateExposure} disabled={effectiveCreateDisabled}>
                {creating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <KeyRound className="mr-2 h-4 w-4" />}
                Create exposure
              </Button>
              {!canCreateExternalExposure(readiness) && !creatableWithSetup ? (
                <p className="text-xs text-muted-foreground">Blocked/unsupported readiness cannot create an exposure.</p>
              ) : null}
              {apiKey ? (
                <div className="rounded-md border border-warning-border bg-warning-bg p-3">
                  <div className="text-xs font-semibold text-warning-fg">API key is shown once</div>
                  <code className="mt-2 block break-all rounded bg-background px-2 py-2 text-xs">{apiKey}</code>
                </div>
              ) : exposure?.active_key_prefix ? (
                <div className="space-y-1 text-xs text-muted-foreground">
                  <div>Active tenant key prefix: {exposure.active_key_prefix}</div>
                  {apiKeyNotice ? <div>{apiKeyNotice}</div> : null}
                </div>
              ) : null}
              {exposure ? (
                <div className="space-y-1">
                  <Button size="sm" variant="outline" onClick={() => void handleRotateKey()}>
                    <KeyRound className="mr-2 h-4 w-4" />
                    Rotate tenant key
                  </Button>
                  <div className="text-xs text-muted-foreground">
                    Rotation revokes the active key for all exposures under tenant {exposure.tenant_id || tenantId}.
                  </div>
                </div>
              ) : null}
            </div>

            <div className="space-y-3 rounded-lg border border-border-faint bg-background p-4">
              <h3 className="text-sm font-semibold text-foreground">Generated curl</h3>
              <pre className="max-h-[260px] overflow-auto rounded-md bg-muted p-3 text-xs leading-5">
                {curlExample}
              </pre>
            </div>
          </div>

          <div className="rounded-lg border border-border-faint bg-background p-4">
            <div className="grid gap-4 lg:grid-cols-[1fr_0.8fr]">
              <div className="space-y-3">
                {adapterKind === "case_review_pdf" ? (
                  <div className="space-y-3 rounded-md border border-border-faint bg-card p-3">
                    <div className="space-y-2">
                      <Label className="text-xs" htmlFor="external-case-name">Case name</Label>
                      <Input id="external-case-name" value={caseName} onChange={(event) => setCaseName(event.target.value)} />
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs" htmlFor="external-patient-id">Masked patient ID</Label>
                      <Input id="external-patient-id" value={patientIdMasked} onChange={(event) => setPatientIdMasked(event.target.value)} />
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs" htmlFor="external-patient-context">Patient context JSON</Label>
                      <Textarea
                        id="external-patient-context"
                        rows={4}
                        value={patientContextJson}
                        onChange={(event) => setPatientContextJson(event.target.value)}
                        aria-invalid={Boolean(patientContextError)}
                      />
                      {patientContextError ? (
                        <div className="text-xs text-danger-fg">{patientContextError}</div>
                      ) : null}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-input-text">Request input_text</Label>
                    <Textarea id="external-input-text" rows={4} value={inputText} onChange={(event) => setInputText(event.target.value)} />
                  </div>
                )}
                <div className="space-y-2">
                  <Label className="text-xs" htmlFor="external-idempotency-key">Idempotency-Key</Label>
                  <Input
                    id="external-idempotency-key"
                    value={idempotencyKey}
                    onChange={(event) => {
                      const next = event.target.value;
                      setIdempotencyKey(next);
                      setClientReferenceId((current) => (current === idempotencyKey ? next : current));
                    }}
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs" htmlFor="external-client-reference-id">Client reference ID</Label>
                  <Input
                    id="external-client-reference-id"
                    value={clientReferenceId}
                    onChange={(event) => setClientReferenceId(event.target.value)}
                  />
                </div>
                <div className="space-y-2">
                  <Label className="text-xs" htmlFor="external-files">PDF files</Label>
                  <Input
                    id="external-files"
                    type="file"
                    multiple
                    accept="application/pdf,.pdf"
                    onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
                  />
                  <div className="text-xs text-muted-foreground">{files.length} file(s) selected</div>
                  {fileCountExceeded ? (
                    <div className="text-xs text-danger-fg">Selected files exceed the max_files contract ({maxFiles}).</div>
                  ) : null}
                  {fileCountBelowMinimum ? (
                    <div className="text-xs text-danger-fg">
                      This adapter requires at least {Math.max(minFiles, 1)} file(s).
                    </div>
                  ) : null}
                  {fileSizeViolations.length ? (
                    <div className="text-xs text-danger-fg">
                      File size exceeds the max_file_size_bytes policy: {fileSizeViolations.map((file) => file.name).join(", ")}.
                    </div>
                  ) : null}
                  {fileTypeViolations.length ? (
                    <div className="text-xs text-danger-fg">
                      File content type is outside the allowed policy: {fileTypeViolations.map((file) => file.name).join(", ")}.
                    </div>
                  ) : null}
                </div>
              </div>

              <div className="space-y-3">
                <Button
                  size="sm"
                  onClick={handleValidateRequest}
                  disabled={validating || !exposure || hasFileContractError || Boolean(patientContextError)}
                >
                  {validating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-2 h-4 w-4" />}
                  Validate request
                </Button>
                {validationResult ? (
                  <div className={`rounded-md border px-3 py-2 text-xs ${validationResult.valid ? "border-success-border bg-success-bg text-success-fg" : "border-danger-border bg-danger-bg text-danger-fg"}`}>
                    <div className="font-semibold">{validationResult.valid ? "Valid request" : "Validation failed"}</div>
                    {validationResult.errors.length ? (
                      <ul className="mt-2 space-y-1">
                        {validationResult.errors.map((error) => (
                          <li key={`${error.code}:${error.message}`}>{error.code}: {error.message}</li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ) : null}

                <label className="flex items-start gap-2 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={costConfirmed}
                    onChange={(event) => setCostConfirmed(event.target.checked)}
                  />
                  <span>This will run the model and may consume LLM credits.</span>
                </label>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleRealRun}
                  disabled={running || !costConfirmed || !exposure || hasFileContractError || Boolean(patientContextError)}
                >
                  {running ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Play className="mr-2 h-4 w-4" />}
                  Create real test run
                </Button>
                {runResult ? (
                  <div className="space-y-2">
                    {runResult.idempotency_mismatch ? (
                      <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                        X-Idempotency-Mismatch: true
                      </div>
                    ) : null}
                    <pre className="max-h-[160px] overflow-auto rounded-md bg-muted p-3 text-xs">
                      {JSON.stringify(runResult, null, 2)}
                    </pre>
                    {externalRunId ? (
                      <div className="space-y-2 rounded-md border border-border-faint bg-card p-3 text-xs">
                        <div className="flex items-center justify-between gap-2">
                          <div>
                            <div className="font-semibold text-foreground">Admin run inspection</div>
                            <div className="text-muted-foreground">status: {runStatus || "-"}</div>
                          </div>
                          <Button size="sm" variant="outline" onClick={() => void refreshRunInspection()} disabled={inspectingRun}>
                            {inspectingRun ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                            Refresh
                          </Button>
                        </div>
                        {runInspection ? (
                          <pre className="max-h-[180px] overflow-auto rounded-md bg-muted p-3">
                            {JSON.stringify(runInspection, null, 2)}
                          </pre>
                        ) : null}
                        <div className="grid gap-2 border-t border-border-faint pt-2">
                          <Label className="text-xs" htmlFor="external-run-fail-reason">Fail reason</Label>
                          <Textarea
                            id="external-run-fail-reason"
                            rows={2}
                            value={failReason}
                            onChange={(event) => setFailReason(event.target.value)}
                          />
                          <div className="flex flex-wrap gap-2">
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => void handleFailRun()}
                              disabled={adminRunActionLoading !== null || isTerminalExternalRunStatus(runStatus)}
                            >
                              {adminRunActionLoading === "fail" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                              Mark failed
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => void handleRetryRun()}
                              disabled={adminRunActionLoading !== null || !(runStatus === "failed" || runStatus === "cancelled")}
                            >
                              {adminRunActionLoading === "retry" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                              Retry
                            </Button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </div>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
