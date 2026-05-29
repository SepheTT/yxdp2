"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, KeyRound, Loader2, Play, ShieldCheck, X } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  createAdminExternalExposure,
  createExternalSkillRunJson,
  createExternalSkillRunMultipart,
  cancelExternalSkillRun,
  failAdminExternalRun,
  getExternalExposureReadiness,
  getAdminExternalExposure,
  inspectAdminExternalRun,
  listAdminExternalRuns,
  materializeExternalExposureProfile,
  retryAdminExternalRun,
  rotateAdminExternalExposureKey,
  updateAdminExternalExposure,
  validateAdminExternalExposureRequest,
} from "@/lib/api";
import type {
  AdminExternalExposure,
  AdminExternalRunInspection,
  AdminExternalRunSummary,
  AdminExternalExposureValidationResult,
  ExternalExposureReadiness,
  SkillItem,
  SkillVersion,
} from "@/lib/api";
import {
  buildExternalCurlExample,
  buildExternalRequestPayload,
  canCreateExternalExposure,
  defaultPrescriptionReviewInput,
  externalReadinessLabel,
  filePolicySummary,
  suggestedClientTimeoutSeconds,
} from "@/lib/external-facade";
import { ExternalRunResultView } from "@/components/external-runs/ExternalRunResultView";

type ExternalApiPanelProps = {
  skill: SkillItem;
  selectedVersion: SkillVersion | null;
};

const READINESS_DEBOUNCE_MS = 300;
const BYTES_PER_MB = 1024 * 1024;
const DEFAULT_EXTERNAL_TENANT_ID = "hospital-a";

function tenantStorageKey(skillId: string): string {
  return `external-api-panel:selected-tenant:${skillId}`;
}

function readStoredExternalTenantId(skillId: string): string {
  if (typeof window === "undefined") return DEFAULT_EXTERNAL_TENANT_ID;
  try {
    return window.localStorage.getItem(tenantStorageKey(skillId)) || DEFAULT_EXTERNAL_TENANT_ID;
  } catch {
    return DEFAULT_EXTERNAL_TENANT_ID;
  }
}

function writeStoredExternalTenantId(skillId: string, tenantId: string): void {
  if (typeof window === "undefined") return;
  const normalized = tenantId.trim();
  if (!normalized) return;
  try {
    window.localStorage.setItem(tenantStorageKey(skillId), normalized);
  } catch {
    // Ignore storage failures; the input still works for the current session.
  }
}

function statusBadgeVariant(status: string | undefined): "default" | "secondary" | "destructive" | "outline" {
  if (status === "ready") return "default";
  if (status === "setup_required") return "secondary";
  if (status === "blocked") return "destructive";
  return "outline";
}

function runBadgeVariant(status: string | null | undefined): "default" | "secondary" | "destructive" | "outline" {
  if (status === "succeeded") return "default";
  if (status === "failed") return "destructive";
  if (status === "cancelled") return "outline";
  if (status === "running") return "secondary";
  return "outline";
}

function exposureStatusLabel(status: string | null | undefined): string {
  if (status === "active") return "已开放";
  if (status === "suspended") return "已停用";
  if (status === "archived") return "已归档";
  return status || "-";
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
    return { context: {}, error: "病例补充信息必须是 JSON 对象，或直接留空。" };
  } catch {
    return { context: {}, error: "病例补充信息格式不正确，请填写 JSON 对象或留空。" };
  }
}

function parseJsonObject(value: string, label: string): { value: Record<string, unknown>; error: string | null } {
  try {
    const parsed = JSON.parse(value);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return { value: parsed as Record<string, unknown>, error: null };
    }
    return { value: {}, error: `${label} 必须是 JSON 对象。` };
  } catch {
    return { value: {}, error: `${label} 格式不正确，请填写 JSON 对象。` };
  }
}

function fileMatchesAllowedTypes(file: File, allowedTypes: string[]): boolean {
  if (!allowedTypes.length) return true;
  const normalized = allowedTypes.map((item) => item.toLowerCase());
  const type = file.type.toLowerCase();
  if (type && normalized.includes(type)) return true;
  const name = file.name.toLowerCase();
  if (normalized.includes("application/pdf") && name.endsWith(".pdf")) return true;
  if (normalized.includes("text/csv") && name.endsWith(".csv")) return true;
  if (
    normalized.includes("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    && name.endsWith(".xlsx")
  ) return true;
  if (normalized.includes("application/vnd.ms-excel") && name.endsWith(".xls")) return true;
  return false;
}

const BLOCKER_MESSAGE_CN: Record<string, string> = {
  SKILL_VERSION_NOT_FOUND: "没有找到这个技能版本。",
  SKILL_VERSION_NOT_PUBLISHED: "当前固定的技能版本还没有发布。",
  SKILL_NOT_PUBLISHED: "这个技能还没有发布或未处于可用状态。",
  RUNTIME_NOT_READY: "这个技能版本的运行时还没有准备好。",
  BUNDLE_NOT_READY: "这个技能版本的 bundle 还没有准备好。",
  EXTERNAL_PROFILE_NOT_MATERIALIZED: "系统已识别该技能可以开放为 API，但还需要先准备开放契约。",
  EXTERNAL_INPUT_CONTRACT_MISSING: "这个技能版本还没有开放 API 输入契约。",
  EXTERNAL_INPUT_CONTRACT_INVALID: "这个技能版本的开放 API 输入契约无效。",
  EXTERNAL_INTERFACE_PROFILE_DRIFT: "已物化的开放 API 契约和当前 profile 不一致，请先检查 drift 报告再修改开放配置。",
  EXTERNAL_INTERFACE_UNSUPPORTED: "当前开放 API 契约还没有可用适配器支持。",
  ADAPTER_NOT_IMPLEMENTED: "当前适配器还没有实现。",
  EXECUTION_PROFILE_MISMATCH: "单 PDF 病历质控开放 API 需要 medical_strict 执行 profile。",
  FACADE_USER_NOT_FOUND: "该租户尚未完成外部 API 租户或 facade 用户配置。",
  FACADE_USER_INACTIVE: "该租户的 facade 用户未启用。",
  FACADE_USER_VALIDATION_FAILED: "该租户的 facade 用户还没有准备好。",
  GENERAL_SKILL_INSTALL_VALIDATION_FAILED: "该租户的 facade 用户还不能运行这个通用技能。",
  SKILL_INSTALL_REQUIRED: "该租户的 facade 用户还没有安装这个技能。",
  CASE_REVIEW_KB_ALLOWLIST_REQUIRED: "创建临床开放 API 配置前，需要在“创建与测试”中确认开放 API 可用知识库文档范围。",
  EXTERNAL_SKILL_ID_ALREADY_EXPOSED: "该租户下已有一个 active 开放配置使用了这个建议的外部技能 ID。",
};

const BLOCKER_TITLE_CN: Record<string, string> = {
  EXTERNAL_PROFILE_NOT_MATERIALIZED: "需要准备开放 API",
  FACADE_USER_NOT_FOUND: "租户未准备",
  FACADE_USER_INACTIVE: "租户未启用",
  FACADE_USER_VALIDATION_FAILED: "租户未准备",
  CASE_REVIEW_KB_ALLOWLIST_REQUIRED: "需要确认开放 API 可用知识库文档",
};

const SETUP_FIELD_LABEL_CN: Record<string, string> = {
  kb_doc_ids: "开放 API 可用知识库文档",
};

function blockerTitle(blocker: { code: string }): string {
  return BLOCKER_TITLE_CN[blocker.code] ?? blocker.code;
}

function blockerMessage(blocker: { code: string; message?: string }): string {
  return BLOCKER_MESSAGE_CN[blocker.code] ?? blocker.message ?? "";
}

function setupFieldLabels(fields: string[] | undefined): string {
  return (fields ?? []).map((field) => SETUP_FIELD_LABEL_CN[field] ?? field).join("、");
}

function isFacadeUserBlocker(code: string | null | undefined): boolean {
  return String(code || "").startsWith("FACADE_USER_");
}

function interfaceLabel(label: string | null | undefined): string {
  if (label === "Text JSON API") return "文本 JSON API";
  if (label === "File Task API") return "文件任务 API";
  if (label === "Single PDF Case Review API") return "单 PDF 病历质控 API";
  if (label === "Clinical Prescription JSON Review API") return "临床处方 JSON 点评 API";
  if (label === "Clinical Table Batch API") return "临床表格批量点评 API";
  return label || "-";
}

function guaranteeLabel(value: string | null | undefined): string {
  if (value === "guaranteed") return "保证";
  if (value === "best_effort") return "尽力而为";
  if (value === "none") return "不保证";
  return value || "-";
}

function runStatusLabel(value: string | null | undefined): string {
  if (value === "accepted") return "已受理";
  if (value === "running") return "运行中";
  if (value === "succeeded") return "已成功";
  if (value === "failed") return "已失败";
  if (value === "cancelled") return "已取消";
  return value || "-";
}

function skillDisplayName(skill: SkillItem): string {
  return (skill.skill_name || skill.skill_code || "当前技能").trim();
}

function skillExampleSlug(skill: SkillItem): string {
  const raw = (skill.skill_code || skill.capability_type || "").toLowerCase();
  return raw
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48) || `skill-${skill.skill_id.replace(/[^a-zA-Z0-9]/g, "").slice(0, 8) || "example"}`;
}

function defaultInputTextForSkill(skill: SkillItem): string {
  const name = skillDisplayName(skill);
  if (skill.capability_type === "chart_qc" || name.includes("病历质控")) {
    return `请基于上传病历材料执行「${name}」质控审查，并返回结构化结果。`;
  }
  return `请基于上传材料执行「${name}」，并返回结构化结果。`;
}

function defaultCaseNameForSkill(skill: SkillItem): string {
  return `${skillDisplayName(skill)}测试病例`;
}

function defaultPrescriptionJsonForSkill(skill: SkillItem): string {
  return JSON.stringify(defaultPrescriptionReviewInput(skillDisplayName(skill)), null, 2);
}

export function ExternalApiPanel({ skill, selectedVersion }: ExternalApiPanelProps) {
  const exampleSlug = skillExampleSlug(skill);
  const defaultIdempotencyKey = `${exampleSlug}-case-001`;
  const [tenantId, setTenantId] = useState(() => readStoredExternalTenantId(skill.skill_id));
  const [debouncedTenantId, setDebouncedTenantId] = useState(() => readStoredExternalTenantId(skill.skill_id));
  const [readiness, setReadiness] = useState<ExternalExposureReadiness | null>(null);
  const [loading, setLoading] = useState(false);
  const [readinessError, setReadinessError] = useState<string | null>(null);
  const [externalSkillId, setExternalSkillId] = useState("");
  const [inputText, setInputText] = useState(() => defaultInputTextForSkill(skill));
  const [caseName, setCaseName] = useState(() => defaultCaseNameForSkill(skill));
  const [patientIdMasked, setPatientIdMasked] = useState("masked-001");
  const [patientContextJson, setPatientContextJson] = useState("");
  const [prescriptionJson, setPrescriptionJson] = useState(() => defaultPrescriptionJsonForSkill(skill));
  const [idempotencyKey, setIdempotencyKey] = useState(defaultIdempotencyKey);
  const [clientReferenceId, setClientReferenceId] = useState(defaultIdempotencyKey);
  const [filePolicyMaxFiles, setFilePolicyMaxFiles] = useState("");
  const [filePolicyAllowedTypes, setFilePolicyAllowedTypes] = useState("");
  const [filePolicyMaxSizeMb, setFilePolicyMaxSizeMb] = useState("");
  const [selectedKbDocIds, setSelectedKbDocIds] = useState<string[]>([]);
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
  const [recentRuns, setRecentRuns] = useState<AdminExternalRunSummary[]>([]);
  const [recentRunsLoading, setRecentRunsLoading] = useState(false);
  const [recentRunInspection, setRecentRunInspection] = useState<AdminExternalRunInspection | null>(null);
  const [recentRunInspectingId, setRecentRunInspectingId] = useState<string | null>(null);
  const [adminRunActionLoading, setAdminRunActionLoading] = useState<"cancel" | "fail" | "retry" | null>(null);
  const [exposureStatusLoading, setExposureStatusLoading] = useState<"active" | "suspended" | "archived" | null>(null);
  const [materializingProfile, setMaterializingProfile] = useState(false);
  const [failReason, setFailReason] = useState("管理员手动标记失败");

  useEffect(() => {
    const storedTenantId = readStoredExternalTenantId(skill.skill_id);
    setTenantId(storedTenantId);
    setDebouncedTenantId(storedTenantId);
    setExposure(null);
    setReadiness(null);
    setApiKey(null);
    setApiKeyNotice(null);
    setValidationResult(null);
    setRunResult(null);
    setRunInspection(null);
  }, [skill.skill_id]);

  useEffect(() => {
    setInputText(defaultInputTextForSkill(skill));
    setCaseName(defaultCaseNameForSkill(skill));
    setPrescriptionJson(defaultPrescriptionJsonForSkill(skill));
    setIdempotencyKey(defaultIdempotencyKey);
    setClientReferenceId(defaultIdempotencyKey);
  }, [defaultIdempotencyKey, skill.skill_code, skill.skill_id, skill.skill_name, skill.capability_type]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedTenantId(tenantId);
    }, READINESS_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [tenantId]);

  useEffect(() => {
    writeStoredExternalTenantId(skill.skill_id, debouncedTenantId);
  }, [debouncedTenantId, skill.skill_id]);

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
        setReadinessError(error instanceof Error ? error.message : "加载开放 API 状态失败");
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

  const existingExposureId = readiness?.existing_exposure?.exposure_id || "";

  useEffect(() => {
    if (!existingExposureId) {
      setExposure(null);
      return;
    }
    let cancelled = false;
    void getAdminExternalExposure(existingExposureId)
      .then((result) => {
        if (cancelled) return;
        setExposure(result.exposure);
        if (result.exposure.status !== "archived") {
          setExternalSkillId(result.exposure.external_skill_id);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          toast.error(error instanceof Error ? error.message : "加载已开放配置失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [existingExposureId]);

  async function loadRecentRuns(): Promise<void> {
    setRecentRunsLoading(true);
    try {
      const result = await listAdminExternalRuns({ skill_id: skill.skill_id, limit: 10 });
      setRecentRuns(result.runs);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载最近外部调用失败");
    } finally {
      setRecentRunsLoading(false);
    }
  }

  async function inspectRecentRun(externalRunId: string): Promise<void> {
    setRecentRunInspectingId(externalRunId);
    try {
      setRecentRunInspection(await inspectAdminExternalRun(externalRunId));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "检查最近外部调用失败");
    } finally {
      setRecentRunInspectingId(null);
    }
  }

  useEffect(() => {
    void loadRecentRuns();
  }, [skill.skill_id]);

  const adapterKind = readiness?.interface?.adapter_kind ?? null;
  const isClinicalPrescriptionReview = adapterKind === "clinical_prescription_review";
  const usesClinicalKbSetup =
    adapterKind === "case_review_pdf"
    || adapterKind === "clinical_table_batch"
    || adapterKind === "clinical_prescription_review";
  const acceptsFiles = Boolean(readiness?.suggested_file_policy)
    || adapterKind === "general_file_skill"
    || adapterKind === "case_review_pdf"
    || adapterKind === "clinical_table_batch";
  const parsedPatientContext = useMemo(() => parsePatientContextJson(patientContextJson), [patientContextJson]);
  const patientContextError = adapterKind === "case_review_pdf" ? parsedPatientContext.error : null;
  const parsedPrescriptionInput = useMemo(
    () => parseJsonObject(prescriptionJson, "处方 JSON"),
    [prescriptionJson],
  );
  const prescriptionJsonError = isClinicalPrescriptionReview ? parsedPrescriptionInput.error : null;
  const needsKbSetup = Boolean(
    readiness?.blockers?.some((blocker) => blocker.setup_fields?.includes("kb_doc_ids")),
  );
  const hasProfileMaterializationBlocker = Boolean(
    readiness?.blockers?.some((blocker) => blocker.code === "EXTERNAL_PROFILE_NOT_MATERIALIZED"),
  );
  const kbDocOptions = readiness?.setup_options?.kb_doc_ids ?? [];
  const kbDocOptionIdsKey = kbDocOptions.map((item) => item.doc_id).filter(Boolean).join("\u001f");
  const selectedKbDocIdSet = useMemo(() => new Set(selectedKbDocIds), [selectedKbDocIds]);
  const currentExposureStatus = exposure?.status || readiness?.existing_exposure?.status || null;
  const hasCurrentExposure = Boolean(
    (exposure?.exposure_id || readiness?.existing_exposure?.exposure_id) && currentExposureStatus !== "archived",
  );
  const effectiveStatusLabel = hasCurrentExposure
    ? exposureStatusLabel(currentExposureStatus)
    : externalReadinessLabel(readiness?.status);
  const effectiveStatusVariant = hasCurrentExposure
    ? currentExposureStatus === "active" ? "default" : "secondary"
    : statusBadgeVariant(readiness?.status);
  const usesCustomExternalSkillId = Boolean(
    externalSkillId
      && readiness?.suggested_external_skill_id
      && externalSkillId !== readiness.suggested_external_skill_id,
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
        prescriptionReviewInput: parsedPrescriptionInput.error ? undefined : parsedPrescriptionInput.value,
        skillName: skillDisplayName(skill),
        clientReferenceId,
        apiKeyPlaceholder: apiKey ? "<shown-once-api-key>" : "<external-api-key>",
        idempotencyKeyPlaceholder: idempotencyKey || defaultIdempotencyKey,
      }),
    [
      adapterKind,
      apiKey,
      caseName,
      clientReferenceId,
      defaultIdempotencyKey,
      externalSkillId,
      idempotencyKey,
      inputText,
      patientIdMasked,
      parsedPatientContext,
      parsedPrescriptionInput,
      readiness?.suggested_external_skill_id,
      skill.skill_code,
      skill.skill_id,
      skill.skill_name,
      skill.capability_type,
    ],
  );

  useEffect(() => {
    if (!usesClinicalKbSetup || !needsKbSetup) {
      setSelectedKbDocIds([]);
      return;
    }
    setSelectedKbDocIds(kbDocOptionIdsKey ? kbDocOptionIdsKey.split("\u001f") : []);
  }, [
    debouncedTenantId,
    kbDocOptionIdsKey,
    needsKbSetup,
    readiness?.interface?.adapter_kind,
    selectedVersion?.skill_version_id,
    skill.skill_id,
    usesClinicalKbSetup,
  ]);

  useEffect(() => {
    if (!acceptsFiles && files.length > 0) {
      setFiles([]);
    }
  }, [acceptsFiles, files.length]);

  const creatableWithSetup =
    usesClinicalKbSetup && needsKbSetup && selectedKbDocIds.length > 0;
  const kbSetupSatisfiedInForm = creatableWithSetup;
  const tenantReadinessBlocker = (readiness?.blockers ?? []).find((blocker) =>
    isFacadeUserBlocker(blocker.code),
  );
  const showClinicalKbSetup = usesClinicalKbSetup && needsKbSetup && !tenantReadinessBlocker;
  const visibleBlockers = (readiness?.blockers ?? []).filter(
    (blocker) =>
      !(kbSetupSatisfiedInForm && blocker.code === "CASE_REVIEW_KB_ALLOWLIST_REQUIRED")
      && !((hasCurrentExposure || usesCustomExternalSkillId) && blocker.code === "EXTERNAL_SKILL_ID_ALREADY_EXPOSED"),
  );
  const effectiveCreateDisabled =
    hasCurrentExposure
    || !selectedVersion
    || creating
    || materializingProfile
    || hasProfileMaterializationBlocker
    || (!canCreateExternalExposure(readiness) && !creatableWithSetup);
  const maxFiles = readiness?.suggested_file_policy?.max_files ?? null;
  const maxFileSizeBytes = readiness?.suggested_file_policy?.max_file_size_bytes ?? null;
  const allowedContentTypes = readiness?.suggested_file_policy?.allowed_content_types ?? [];
  const acceptsSpreadsheetFiles = allowedContentTypes.some((type) =>
    type.includes("spreadsheet")
    || type.includes("excel")
    || type === "text/csv",
  );
  const fileInputLabel = adapterKind === "clinical_table_batch" || acceptsSpreadsheetFiles ? "表格文件" : "PDF 文件";
  const fileAccept = acceptsSpreadsheetFiles
    ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,text/csv,.xlsx,.xls,.csv"
    : "application/pdf,.pdf";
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
    fileCountExceeded
    || fileCountBelowMinimum
    || fileSizeViolations.length > 0
    || fileTypeViolations.length > 0
    || (!acceptsFiles && files.length > 0);
  const externalRunId = typeof runResult?.external_run_id === "string" ? runResult.external_run_id : "";
  const runStatus = runInspection?.run?.status ?? (typeof runResult?.status === "string" ? runResult.status : null);
  const selectedVersionLabel = selectedVersion?.version_label ?? "-";
  const selectedVersionId = selectedVersion?.skill_version_id ?? "";

  function toggleKbDocSelection(docId: string, checked: boolean): void {
    setSelectedKbDocIds((current) => {
      if (checked) {
        return current.includes(docId) ? current : [...current, docId];
      }
      return current.filter((item) => item !== docId);
    });
  }

  function handleTenantIdChange(value: string): void {
    setTenantId(value);
    setReadiness(null);
    setReadinessError(null);
    setExposure(null);
    setApiKey(null);
    setApiKeyNotice(null);
    setValidationResult(null);
    setRunResult(null);
    setRunInspection(null);
  }

  function currentRequestPayload(): Record<string, unknown> {
    return buildExternalRequestPayload({
      externalSkillId,
      adapterKind,
      inputText,
      caseReviewInput: {
        caseName,
        patientIdMasked,
        patientContext: parsedPatientContext.error ? {} : parsedPatientContext.context,
      },
      prescriptionReviewInput: parsedPrescriptionInput.error ? undefined : parsedPrescriptionInput.value,
      skillName: skillDisplayName(skill),
      clientReferenceId,
      idempotencyKeyPlaceholder: defaultIdempotencyKey,
    });
  }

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
          usesClinicalKbSetup
            ? { selected_skill_ids: [skill.skill_id], kb_doc_ids: selectedKbDocIds }
            : undefined,
      });
      setExposure({
        ...result.exposure,
        active_key_prefix: result.exposure.active_key_prefix || result.api_key?.key_prefix || null,
      });
      setApiKey(result.api_key?.plain_key || null);
      setApiKeyNotice(result.api_key?.message || null);
      toast.success("开放 API 配置已创建");
      if (result.api_key?.reuse_existing) {
        toast.info("该租户已有可用 API key；只有需要新的明文 key 时才需要轮换。");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建开放配置失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleMaterializeProfile(): Promise<void> {
    if (!selectedVersion) return;
    setMaterializingProfile(true);
    setReadinessError(null);
    try {
      const result = await materializeExternalExposureProfile(
        skill.skill_id,
        selectedVersion.skill_version_id,
        tenantId.trim() || undefined,
      );
      if (!result.readiness) {
        const message = "开放契约已准备完成，但状态刷新失败，请稍后刷新本页面。";
        console.warn("External API readiness refresh failed after materialization", result.readiness_error);
        setReadiness(null);
        setReadinessError(message);
        toast.warning(message);
        return;
      }
      const refreshedReadiness = result.readiness;
      setReadiness(refreshedReadiness);
      setExternalSkillId((current) => current || refreshedReadiness.suggested_external_skill_id || "");
      toast.success("开放 API 已准备好，请继续确认知识库范围并创建开放配置");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "准备开放 API 失败");
    } finally {
      setMaterializingProfile(false);
    }
  }

  async function handleValidateRequest() {
    if (!exposure) {
      toast.error("请先创建开放配置，再校验请求");
      return;
    }
    if (patientContextError) {
      toast.error(patientContextError);
      return;
    }
    if (prescriptionJsonError) {
      toast.error(prescriptionJsonError);
      return;
    }
    if (hasFileContractError) {
      toast.error("文件不符合开放 API 契约");
      return;
    }
    setValidating(true);
    try {
      const result = await validateAdminExternalExposureRequest(exposure.exposure_id, {
        idempotency_key: idempotencyKey,
        request: currentRequestPayload(),
        files: (acceptsFiles ? files : []).map((file, index) => ({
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
      toast.error("请先确认会消耗 LLM 额度");
      return;
    }
    if (!apiKey) {
      toast.error("API key 只在创建或轮换时显示一次；请先创建开放配置或轮换 key");
      return;
    }
    if (patientContextError) {
      toast.error(patientContextError);
      return;
    }
    if (prescriptionJsonError) {
      toast.error(prescriptionJsonError);
      return;
    }
    if (hasFileContractError) {
      toast.error("文件不符合开放 API 契约");
      return;
    }
    setRunning(true);
    try {
      const payload = currentRequestPayload();
      const result = acceptsFiles
        ? await createExternalSkillRunMultipart(apiKey, idempotencyKey, payload, files)
        : await createExternalSkillRunJson(apiKey, idempotencyKey, payload);
      setRunResult(result);
      setRunInspection(null);
      if (result.idempotency_mismatch) {
        toast.warning("这个 Idempotency-Key 被不同请求体重复使用；当前显示首次请求的响应。");
      } else {
        toast.success(`外部 run 已创建：${result.external_run_id}`);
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
      toast.error(error instanceof Error ? error.message : "刷新外部 run 状态失败");
    } finally {
      setInspectingRun(false);
    }
  }

  async function handleRotateKey(): Promise<void> {
    if (!exposure) return;
    if (
      !window.confirm(
        `确定轮换租户 "${exposure.tenant_id || tenantId}" 的 API key？这会撤销该租户下所有开放配置当前使用的 key，旧客户端会收到 401。`,
      )
    ) return;
    try {
      const result = await rotateAdminExternalExposureKey(exposure.exposure_id);
      setApiKey(result.api_key.plain_key || null);
      setExposure({ ...exposure, active_key_prefix: result.api_key.key_prefix });
      setApiKeyNotice("新的 API key 已轮换完成，并且只会显示这一次。");
      toast.success("API key 已轮换");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "轮换 API key 失败");
    }
  }

  async function handleUpdateExposureStatus(status: "active" | "suspended" | "archived"): Promise<void> {
    if (!exposure) return;
    const actionLabel = status === "active" ? "恢复开放" : status === "suspended" ? "停用开放" : "归档开放配置";
    if (!window.confirm(`确定要${actionLabel} ${exposure.external_skill_id}？`)) return;
    setExposureStatusLoading(status);
    try {
      const result = await updateAdminExternalExposure(exposure.exposure_id, { status });
      setExposure(result.exposure);
      setReadiness((current) =>
        current
          ? {
              ...current,
              existing_exposure: {
                ...(current.existing_exposure ?? {}),
                exposure_id: result.exposure.exposure_id,
                external_skill_id: result.exposure.external_skill_id,
                display_name: result.exposure.display_name,
                adapter_kind: result.exposure.adapter_kind,
                status: result.exposure.status,
                active_key_prefix: result.exposure.active_key_prefix ?? null,
                updated_at: result.exposure.updated_at,
              },
            }
          : current,
      );
      toast.success(`${actionLabel}已完成`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `${actionLabel}失败`);
    } finally {
      setExposureStatusLoading(null);
    }
  }

  async function handleFailRun(): Promise<void> {
    if (!externalRunId) return;
    if (!window.confirm(`确定把外部 run ${externalRunId} 标记为失败？`)) return;
    setAdminRunActionLoading("fail");
    try {
      const result = await failAdminExternalRun(externalRunId, failReason.trim() || "管理员手动标记失败");
      setRunInspection(result);
      setRunResult((current) => ({ ...(current ?? {}), external_run_id: externalRunId, status: result.run.status }));
      toast.success("外部 run 已标记为失败");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "标记外部 run 失败");
    } finally {
      setAdminRunActionLoading(null);
    }
  }

  async function handleCancelRun(): Promise<void> {
    if (!externalRunId || !apiKey) return;
    if (!window.confirm(`确定按外部调用方路径取消 run ${externalRunId}？`)) return;
    setAdminRunActionLoading("cancel");
    try {
      const result = await cancelExternalSkillRun(apiKey, externalRunId);
      setRunResult((current) => ({ ...(current ?? {}), ...result }));
      await refreshRunInspection(externalRunId);
      toast.success("已请求取消外部 run");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "取消外部 run 失败");
    } finally {
      setAdminRunActionLoading(null);
    }
  }

  async function handleRetryRun(): Promise<void> {
    if (!externalRunId) return;
    if (!window.confirm(`确定重试外部 run ${externalRunId}？它会被重置为 accepted 状态。`)) return;
    setAdminRunActionLoading("retry");
    try {
      const result = await retryAdminExternalRun(externalRunId);
      setRunInspection(result);
      setRunResult((current) => ({ ...(current ?? {}), external_run_id: externalRunId, status: result.run.status }));
      toast.success("外部 run 已重试");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试外部 run 失败");
    } finally {
      setAdminRunActionLoading(null);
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
          <TabsTrigger value="status">状态与配置</TabsTrigger>
          <TabsTrigger value="wizard">创建与测试</TabsTrigger>
          <TabsTrigger value="runs">最近外部调用</TabsTrigger>
        </TabsList>

        <TabsContent value="status" className="mt-4 space-y-4">
          <div className="rounded-lg border border-border-faint bg-background p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-foreground">开放 API 状态</h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  系统根据当前发布版本判断适配器、开放条件和阻断项。
                </p>
              </div>
              <Badge variant={effectiveStatusVariant}>
                {loading ? "加载中" : effectiveStatusLabel}
              </Badge>
            </div>
            {readinessError ? (
              <div className="mt-3 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
                {readinessError}
              </div>
            ) : null}
            <div className="mt-4 grid gap-3 md:grid-cols-2">
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">推荐接口</div>
                  <div className="mt-1 text-sm font-medium">{interfaceLabel(readiness?.interface?.label)}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">固定版本</div>
                <div className="mt-1 break-all text-sm font-medium">
                  {selectedVersionLabel}
                  {selectedVersion?.is_published ? <Badge className="ml-2" variant="secondary">已发布</Badge> : null}
                </div>
                <div className="mt-1 break-all font-mono text-[11px] text-muted-foreground">{selectedVersionId || "-"}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">输入摘要</div>
                <div className="mt-1 text-sm">{filePolicySummary(readiness)}</div>
              </div>
              <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                <div className="text-xs text-muted-foreground">取消保障</div>
                <div className="mt-1 space-y-1 text-sm">
                  <div>已受理阶段：{guaranteeLabel(readiness?.cancel_guarantee?.accepted)}</div>
                  <div>运行中数据库状态：{guaranteeLabel(readiness?.cancel_guarantee?.running_db_state)}</div>
                  <div>运行中计算：{guaranteeLabel(readiness?.cancel_guarantee?.running_compute)}</div>
                </div>
              </div>
            </div>
            <div className="mt-4 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              建议客户端超时：{suggestedClientTimeoutSeconds(readiness)} 秒。相同防重复请求键若配了不同请求体，会返回首次请求的响应。
            </div>
          </div>

          {exposure || readiness?.existing_exposure ? (
            <div className="rounded-lg border border-border-faint bg-background p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h3 className="text-sm font-semibold text-foreground">已开放配置</h3>
                  <p className="mt-1 text-xs text-muted-foreground">
                    这是当前租户和当前发布版本已经创建的开放 API 配置。
                  </p>
                </div>
                <Badge variant={(exposure?.status || readiness?.existing_exposure?.status) === "active" ? "default" : "outline"}>
                  {exposureStatusLabel(exposure?.status || readiness?.existing_exposure?.status)}
                </Badge>
              </div>
              <div className="mt-3 grid gap-3 md:grid-cols-2">
                <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                  <div className="text-xs text-muted-foreground">外部技能 ID</div>
                  <div className="mt-1 break-all font-mono text-sm">
                    {exposure?.external_skill_id || readiness?.existing_exposure?.external_skill_id || "-"}
                  </div>
                </div>
                <div className="rounded-md border border-border-faint bg-card px-3 py-3">
                  <div className="text-xs text-muted-foreground">当前租户 key 前缀</div>
                  <div className="mt-1 break-all font-mono text-sm">
                    {exposure?.active_key_prefix || readiness?.existing_exposure?.active_key_prefix || "-"}
                  </div>
                </div>
              </div>
              {exposure ? (
                <div className="mt-4 flex flex-wrap gap-2">
                  {exposure.status === "active" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void handleUpdateExposureStatus("suspended")}
                      disabled={exposureStatusLoading !== null}
                    >
                      {exposureStatusLoading === "suspended" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                      停用开放
                    </Button>
                  ) : exposure.status === "suspended" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void handleUpdateExposureStatus("active")}
                      disabled={exposureStatusLoading !== null}
                    >
                      {exposureStatusLoading === "active" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                      恢复开放
                    </Button>
                  ) : null}
                  {exposure.status !== "archived" ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void handleUpdateExposureStatus("archived")}
                      disabled={exposureStatusLoading !== null}
                    >
                      {exposureStatusLoading === "archived" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                      归档并释放 ID
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          <div className="rounded-lg border border-border-faint bg-background p-4">
            <h3 className="text-sm font-semibold text-foreground">待处理项</h3>
            <div className="mt-3 space-y-2">
              {loading ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" /> 正在加载开放状态
                </div>
              ) : visibleBlockers.length ? (
                visibleBlockers.map((blocker) => (
                  <div key={blocker.code} className="flex gap-2 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <div>
                      <div className="font-semibold">{blockerTitle(blocker)}</div>
                      <div>{blockerMessage(blocker)}</div>
                      {blocker.setup_fields?.length ? (
                        <div className="mt-1">需要配置：{setupFieldLabels(blocker.setup_fields)}</div>
                      ) : null}
                      {blocker.code === "EXTERNAL_PROFILE_NOT_MATERIALIZED" ? (
                        <div className="mt-2 space-y-2">
                          <div className="text-danger-fg/80">
                            点击后会为当前已发布版本生成开放契约；完成后即可在本弹窗里选择知识库并创建开放配置。
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => void handleMaterializeProfile()}
                            disabled={!selectedVersion || materializingProfile}
                          >
                            {materializingProfile ? (
                              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                            ) : (
                              <ShieldCheck className="mr-2 h-4 w-4" />
                            )}
                            准备开放 API
                          </Button>
                        </div>
                      ) : null}
                    </div>
                  </div>
                ))
              ) : hasCurrentExposure ? (
                <div className="flex gap-2 rounded-md border border-success-border bg-success-bg px-3 py-2 text-xs text-success-fg">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <div>
                    <div className="font-semibold">当前开放配置已生效</div>
                    <div>
                      调用方可以使用上方外部技能 ID 和该租户 API key 调用；需要停止时点击“停用开放”。
                    </div>
                  </div>
                </div>
              ) : kbSetupSatisfiedInForm ? (
                <div className="flex gap-2 rounded-md border border-success-border bg-success-bg px-3 py-2 text-xs text-success-fg">
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <div>
                    <div className="font-semibold">知识库范围已确认</div>
                    <div>当前表单已选择 {selectedKbDocIds.length} 个开放 API 可用知识库文档。点击“创建开放配置”后生效。</div>
                  </div>
                </div>
              ) : (
                <div className="flex items-center gap-2 text-sm text-success-fg">
                  <CheckCircle2 className="h-4 w-4" /> 当前没有待处理项
                </div>
              )}
            </div>
          </div>

        </TabsContent>

        <TabsContent value="runs" className="mt-4 space-y-4">
          <div className="rounded-lg border border-border-faint bg-background p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold text-foreground">最近外部调用</h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  最近 10 条使用当前 skill 的外部 API run；这里展示的是安全投影后的 result。
                </p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => void loadRecentRuns()} disabled={recentRunsLoading}>
                  {recentRunsLoading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  刷新
                </Button>
                <Button size="sm" variant="ghost" asChild>
                  <Link href={`/external-apis?skill_id=${encodeURIComponent(skill.skill_id)}`}>查看全部</Link>
                </Button>
              </div>
            </div>

            <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,0.95fr)_minmax(360px,1.05fr)]">
              <div className="min-w-0">
                {recentRuns.length ? (
                  <div className="max-h-[560px] space-y-2 overflow-y-auto pr-1">
                    {recentRuns.map((run) => {
                      const selected = recentRunInspection?.run.external_run_id === run.external_run_id;
                      return (
                        <div
                          key={run.external_run_id}
                          className={`rounded-md border p-3 ${
                            selected
                              ? "border-primary bg-primary/5"
                              : "border-border-faint bg-card"
                          }`}
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="min-w-0">
                              <div className="break-all font-mono text-xs text-foreground">{run.external_run_id}</div>
                              <div className="mt-1 text-xs text-muted-foreground">
                                {run.created_at || "-"} · {run.external_skill_id || "-"}
                              </div>
                            </div>
                            <div className="flex items-center gap-2">
                              <Badge variant={runBadgeVariant(run.status)}>{run.status}</Badge>
                              <Button
                                size="sm"
                                variant={selected ? "default" : "outline"}
                                onClick={() => void inspectRecentRun(run.external_run_id)}
                                disabled={recentRunInspectingId === run.external_run_id}
                              >
                                {recentRunInspectingId === run.external_run_id ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                                Inspect
                              </Button>
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-md border border-border-faint bg-muted p-4 text-sm text-muted-foreground">
                    {recentRunsLoading ? "正在加载最近外部调用..." : "暂无最近外部调用。"}
                  </div>
                )}
              </div>

              <div className="min-w-0 rounded-md border border-border-faint bg-background p-3">
                {recentRunInspection ? (
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Inspect result</div>
                        <div className="mt-1 break-all font-mono text-xs">{recentRunInspection.run.external_run_id}</div>
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge variant={runBadgeVariant(recentRunInspection.run.status)}>{recentRunInspection.run.status}</Badge>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7"
                          onClick={() => setRecentRunInspection(null)}
                          aria-label="关闭 inspect 详情"
                          title="关闭详情"
                        >
                          <X className="h-4 w-4" />
                        </Button>
                      </div>
                    </div>
                    <div className="grid gap-2 text-xs md:grid-cols-2">
                      <div><span className="text-muted-foreground">request files: </span>{recentRunInspection.request_summary?.file_count ?? 0}</div>
                      <div><span className="text-muted-foreground">has patient context: </span>{String(Boolean(recentRunInspection.request_summary?.has_patient_context))}</div>
                    </div>
                    <div className="max-h-[480px] overflow-y-auto pr-1">
                      <ExternalRunResultView result={recentRunInspection.result} />
                    </div>
                  </div>
                ) : (
                  <div className="flex min-h-[220px] items-center justify-center rounded-md border border-dashed border-border-faint bg-muted/40 p-6 text-center text-sm text-muted-foreground">
                    选择左侧任一 run 的 Inspect，在这里查看该次外部调用的安全投影结果。
                  </div>
                )}
              </div>
            </div>
          </div>
        </TabsContent>

        <TabsContent value="wizard" className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-3 rounded-lg border border-border-faint bg-background p-4">
              <div className="flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-info-fg" />
                <h3 className="text-sm font-semibold text-foreground">创建开放配置</h3>
              </div>
              <div className="space-y-2">
                <Label className="text-xs" htmlFor="external-tenant-id">租户 ID</Label>
                <Input id="external-tenant-id" value={tenantId} onChange={(event) => handleTenantIdChange(event.target.value)} />
              </div>
              <div className="space-y-2">
                <Label className="text-xs" htmlFor="external-skill-id">外部技能 ID</Label>
                <Input id="external-skill-id" value={externalSkillId} onChange={(event) => setExternalSkillId(event.target.value)} />
              </div>
              {readiness?.suggested_file_policy ? (
                <div className="grid gap-3 rounded-md border border-border-faint bg-card p-3 md:grid-cols-3">
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-policy-max-files">最多文件数</Label>
                    <Input
                      id="external-policy-max-files"
                      inputMode="numeric"
                      value={filePolicyMaxFiles}
                      onChange={(event) => setFilePolicyMaxFiles(event.target.value)}
                    />
                  </div>
                  <div className="space-y-2 md:col-span-2">
                    <Label className="text-xs" htmlFor="external-policy-types">允许的文件类型</Label>
                    <Input
                      id="external-policy-types"
                      value={filePolicyAllowedTypes}
                      onChange={(event) => setFilePolicyAllowedTypes(event.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-policy-size">单文件上限 MB</Label>
                    <Input
                      id="external-policy-size"
                      inputMode="numeric"
                      value={filePolicyMaxSizeMb}
                      onChange={(event) => setFilePolicyMaxSizeMb(event.target.value)}
                    />
                  </div>
                  <div className="md:col-span-2 self-end text-xs text-muted-foreground">
                    这些值只能收紧当前版本契约，不能放宽。
                  </div>
                </div>
              ) : null}
              {tenantReadinessBlocker ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  <div className="font-semibold">{blockerTitle(tenantReadinessBlocker)}</div>
                  <div className="mt-1">
                    {blockerMessage(tenantReadinessBlocker)}
                    当前租户 ID 为 <span className="font-mono">{tenantId.trim() || "-"}</span>；请先创建并启用该租户的外部 API 配置用户，或切回已配置租户。
                  </div>
                  <Button asChild variant="outline" size="sm" className="mt-2 h-7">
                    <Link href={`/external-tenants?tenant_id=${encodeURIComponent(tenantId.trim())}`}>
                      去租户管理创建/修复
                    </Link>
                  </Button>
                </div>
              ) : null}
              {showClinicalKbSetup ? (
                <div className="space-y-2 rounded-md border border-border-faint bg-card p-3">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <Label className="text-xs">开放 API 可用知识库文档</Label>
                      <div className="mt-1 text-xs text-muted-foreground">
                        默认勾选当前技能已绑定、且该租户可读的知识库文档；取消勾选只会收紧外部调用范围。
                        如果列表与预期不符，请检查技能知识库绑定是否启用 reference 角色，以及租户知识库权限。
                      </div>
                    </div>
                    <Badge variant="outline">{selectedKbDocIds.length}/{kbDocOptions.length}</Badge>
                  </div>
                  {kbDocOptions.length ? (
                    <div className="max-h-56 space-y-2 overflow-auto rounded-md border border-border-faint bg-background p-2">
                      {kbDocOptions.map((doc) => (
                        <label
                          key={doc.doc_id}
                          className="flex cursor-pointer items-start gap-3 rounded-md px-2 py-2 hover:bg-muted"
                        >
                          <Checkbox
                            className="mt-0.5"
                            checked={selectedKbDocIdSet.has(doc.doc_id)}
                            onCheckedChange={(checked) => toggleKbDocSelection(doc.doc_id, checked === true)}
                          />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-sm font-medium text-foreground">
                              {doc.doc_title || doc.doc_id}
                            </span>
                            <span className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                              {doc.doc_type ? <span>{doc.doc_type}</span> : null}
                              {doc.version_label ? <span>{doc.version_label}</span> : null}
                              <span>优先级 {doc.priority ?? 0}</span>
                            </span>
                            <span className="mt-1 block break-all font-mono text-[11px] text-muted-foreground">
                              {doc.doc_id}
                            </span>
                          </span>
                        </label>
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                      没有找到当前技能已绑定、且该租户可读的知识库文档。请先确认技能知识库绑定和租户知识库权限。
                    </div>
                  )}
                  <div className="text-xs text-muted-foreground">
                    外部调用方只能在这里选定的知识库范围内检索，不能在请求里自行增加文档。
                  </div>
                </div>
              ) : null}
              <Button size="sm" onClick={handleCreateExposure} disabled={effectiveCreateDisabled}>
                {creating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <KeyRound className="mr-2 h-4 w-4" />}
                {hasCurrentExposure ? "已创建开放配置" : "创建开放配置"}
              </Button>
              {!canCreateExternalExposure(readiness) && !creatableWithSetup ? (
                <p className="text-xs text-muted-foreground">当前状态为阻断或不支持时，不能创建开放配置。</p>
              ) : null}
              {apiKey ? (
                <div className="rounded-md border border-warning-border bg-warning-bg p-3">
                  <div className="text-xs font-semibold text-warning-fg">API key 只显示一次</div>
                  <code className="mt-2 block break-all rounded bg-background px-2 py-2 text-xs">{apiKey}</code>
                </div>
              ) : exposure?.active_key_prefix ? (
                <div className="space-y-1 text-xs text-muted-foreground">
                  <div>当前租户 key 前缀：{exposure.active_key_prefix}</div>
                  {apiKeyNotice ? <div>{apiKeyNotice}</div> : null}
                </div>
              ) : null}
              {exposure ? (
                <div className="space-y-1">
                  <Button size="sm" variant="outline" onClick={() => void handleRotateKey()}>
                    <KeyRound className="mr-2 h-4 w-4" />
                    轮换租户 key
                  </Button>
                  <div className="text-xs text-muted-foreground">
                    轮换会撤销租户 {exposure.tenant_id || tenantId} 下所有开放配置正在使用的 key。
                  </div>
                </div>
              ) : null}
            </div>

            <div className="space-y-3 rounded-lg border border-border-faint bg-background p-4">
              <h3 className="text-sm font-semibold text-foreground">生成的 curl 示例</h3>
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
                      <Label className="text-xs" htmlFor="external-case-name">病例名称</Label>
                      <Input id="external-case-name" value={caseName} onChange={(event) => setCaseName(event.target.value)} />
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs" htmlFor="external-patient-id">脱敏患者 ID</Label>
                      <Input id="external-patient-id" value={patientIdMasked} onChange={(event) => setPatientIdMasked(event.target.value)} />
                    </div>
                    <div className="space-y-2">
                      <Label className="text-xs" htmlFor="external-patient-context">病例补充信息（可选）</Label>
                      <Textarea
                        id="external-patient-context"
                        rows={3}
                        value={patientContextJson}
                        onChange={(event) => setPatientContextJson(event.target.value)}
                        aria-invalid={Boolean(patientContextError)}
                        placeholder={'可留空；例如 {"department":"消化科","focus":"重点检查 PPI 使用合理性"}'}
                      />
                      <div className="text-xs text-muted-foreground">
                        主输入仍是上传的病历 PDF；这里只放外部系统已有的科室、就诊类型、关注点等结构化补充信息。
                      </div>
                      {patientContextError ? (
                        <div className="text-xs text-danger-fg">{patientContextError}</div>
                      ) : null}
                    </div>
                  </div>
                ) : isClinicalPrescriptionReview ? (
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-prescription-json">请求处方 JSON</Label>
                    <Textarea
                      id="external-prescription-json"
                      rows={16}
                      value={prescriptionJson}
                      onChange={(event) => setPrescriptionJson(event.target.value)}
                      aria-invalid={Boolean(prescriptionJsonError)}
                      className="font-mono text-xs leading-5"
                    />
                    <div className="text-xs text-muted-foreground">
                      该接口不接收 Excel/PDF；调用方直接提交 records[] 处方数组，系统按当前技能的 PPI 规则、知识库证据和 record_findings_v1 输出协议返回逐处方点评。
                    </div>
                    {prescriptionJsonError ? (
                      <div className="text-xs text-danger-fg">{prescriptionJsonError}</div>
                    ) : null}
                  </div>
                ) : (
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-input-text">请求 input_text</Label>
                    <Textarea id="external-input-text" rows={4} value={inputText} onChange={(event) => setInputText(event.target.value)} />
                  </div>
                )}
                <div className="space-y-2">
                  <Label className="text-xs" htmlFor="external-idempotency-key">防重复请求键</Label>
                  <Input
                    id="external-idempotency-key"
                    value={idempotencyKey}
                    onChange={(event) => {
                      const next = event.target.value;
                      setIdempotencyKey(next);
                      setClientReferenceId((current) => (current === idempotencyKey ? next : current));
                    }}
                  />
                  <div className="text-xs text-muted-foreground">
                    同一次外部请求重试时保持不变，系统用它避免网络重试造成重复创建 run。换了请求内容就换一个值。
                  </div>
                </div>
                <div className="space-y-2">
                  <Label className="text-xs" htmlFor="external-client-reference-id">客户端业务单号（可选）</Label>
                  <Input
                    id="external-client-reference-id"
                    value={clientReferenceId}
                    onChange={(event) => setClientReferenceId(event.target.value)}
                  />
                  <div className="text-xs text-muted-foreground">
                    外部系统自己的病例号、工单号或流水号，用来对账和查找结果；不参与防重复。
                  </div>
                </div>
                {acceptsFiles ? (
                  <div className="space-y-2">
                    <Label className="text-xs" htmlFor="external-files">{fileInputLabel}</Label>
                    <Input
                      id="external-files"
                      type="file"
                      multiple
                      accept={fileAccept}
                      onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
                    />
                    <div className="text-xs text-muted-foreground">已选择 {files.length} 个文件</div>
                    {fileCountExceeded ? (
                      <div className="text-xs text-danger-fg">选择的文件数超过 max_files 契约（{maxFiles}）。</div>
                    ) : null}
                    {fileCountBelowMinimum ? (
                      <div className="text-xs text-danger-fg">
                        该适配器至少需要 {Math.max(minFiles, 1)} 个文件。
                      </div>
                    ) : null}
                    {fileSizeViolations.length ? (
                      <div className="text-xs text-danger-fg">
                        文件大小超过 max_file_size_bytes 策略：{fileSizeViolations.map((file) => file.name).join(", ")}。
                      </div>
                    ) : null}
                    {fileTypeViolations.length ? (
                      <div className="text-xs text-danger-fg">
                        文件类型不在允许范围内：{fileTypeViolations.map((file) => file.name).join(", ")}。
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <div className="rounded-md border border-border-faint bg-muted px-3 py-2 text-xs text-muted-foreground">
                    当前适配器不接收外部文件；请求体必须通过 JSON 传入。
                  </div>
                )}
              </div>

              <div className="space-y-3">
                <Button
                  size="sm"
                  onClick={handleValidateRequest}
                  disabled={validating || !exposure || hasFileContractError || Boolean(patientContextError)}
                >
                  {validating ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-2 h-4 w-4" />}
                  校验请求
                </Button>
                {validationResult ? (
                  <div className={`rounded-md border px-3 py-2 text-xs ${validationResult.valid ? "border-success-border bg-success-bg text-success-fg" : "border-danger-border bg-danger-bg text-danger-fg"}`}>
                    <div className="font-semibold">{validationResult.valid ? "请求有效" : "校验失败"}</div>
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
                  <span>这会真实运行模型，可能消耗 LLM 额度。</span>
                </label>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={handleRealRun}
                  disabled={running || !costConfirmed || !exposure || hasFileContractError || Boolean(patientContextError)}
                >
                  {running ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Play className="mr-2 h-4 w-4" />}
                  创建真实试跑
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
                            <div className="font-semibold text-foreground">管理员 run 检查</div>
                            <div className="text-muted-foreground">状态：{runStatusLabel(runStatus)}</div>
                          </div>
                          <Button size="sm" variant="outline" onClick={() => void refreshRunInspection()} disabled={inspectingRun}>
                            {inspectingRun ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                            刷新
                          </Button>
                        </div>
                        {runInspection ? (
                          <pre className="max-h-[180px] overflow-auto rounded-md bg-muted p-3">
                            {JSON.stringify(runInspection, null, 2)}
                          </pre>
                        ) : null}
                        <div className="grid gap-2 border-t border-border-faint pt-2">
                          <Label className="text-xs" htmlFor="external-run-fail-reason">失败原因</Label>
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
                              onClick={() => void handleCancelRun()}
                              disabled={adminRunActionLoading !== null || isTerminalExternalRunStatus(runStatus) || !apiKey}
                            >
                              {adminRunActionLoading === "cancel" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                              取消
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => void handleFailRun()}
                              disabled={adminRunActionLoading !== null || isTerminalExternalRunStatus(runStatus)}
                            >
                              {adminRunActionLoading === "fail" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                              标记失败
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => void handleRetryRun()}
                              disabled={adminRunActionLoading !== null || !(runStatus === "failed" || runStatus === "cancelled")}
                            >
                              {adminRunActionLoading === "retry" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                              重试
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
