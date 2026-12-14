"use client";


import { PilotStatusBanner,isTableBatchPilotReport,isTableBatchPilotSchema } from "@/components/PilotStatusBanner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { type CheckpointOutcome,type OutcomeSummary } from "@/components/observation/CheckpointOutcomesPanel";
import { RecordRefreshNotice } from '@/components/patient-records/RecordRefreshNotice';
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { SkillOverviewPanel } from "@/components/skill-editor/SkillOverviewPanel";
import { runConfigToOverview } from "@/components/skill-editor/skillOverview";
import type { FieldSchema } from "@/components/skill-editor/types";
import { Alert,AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card,CardContent,CardDescription,CardHeader,CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
Select,
SelectContent,
SelectItem,
SelectTrigger,
SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import type { PatientRecordRefresh } from '@/lib/api';
import {
ApiRequestError,
createUnifiedSkillRun,
getSkillRunConfigV2,
getUnifiedSkillRunDetail,
listRuntimeRuleCollections,
listSkillBindings,
listSkillDataTables,
listSkills,
uploadCaseFiles,
type KbBinding,
type RuleCollectionOption,
type SkillDataTable,
type SkillItem,
type SkillRunConfigV2,
type SkillRunDetail,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { prepareRecordInputs } from '@/lib/patient-record-refresh';
import { formatVersionDisplay } from "@/lib/version-label";
import { AlertTriangle,Loader2,RefreshCw,Upload } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback,useEffect,useMemo,useState,type ChangeEvent } from "react";
import { toast } from "sonner";
import { type EncounterInput } from "./EncounterSelector";
import { SkillRunsMaintenanceNotice,useSkillRunsMaintenanceStatus } from "./SkillRunsMaintenanceNotice";
import { type SupplementarySelection } from "./SupplementaryFilesControl";
import {
filterRuleCollectionsForSkill,
pruneSelectedRuleCollectionIds,
} from "./ruleCollectionFilters";
import {
getSkillRunStatusMeta,
isTerminalSkillRunStatus
} from "./skillRunStatus";
import type { WorkflowV2Resources } from './workflow-v2-run-form';
import {
isWorkflowV2RunConfig,
workflowV2DefaultValues,
workflowV2FileFields,
workflowV2InvalidNumberFields,
workflowV2MissingFields,
workflowV2RunFields,
workflowV2ValueFields,
type WorkflowV2FileSelection,
type WorkflowV2FormValues
} from "./workflow-v2-run-form";

type GeneralInputValue = string | boolean | EncounterInput;

const PIPELINE_STEP_LABELS: Record<string, string> = {
  ingest_case: "接收病例",
  parse_pdf: "解析文件",
  chunk_and_index: "整理文本",
  extract_patient_facts: "提取病例事实",
  load_skill_version: "加载能力版本",
  gate_rules: "筛选规则",
  pre_retrieve_kb: "检索知识库",
  run_skill_reasoning: "执行能力推理",
  aggregate_findings: "汇总发现",
  strategy_review: "复核策略",
  apply_guardrails: "应用安全校验",
  generate_report: "生成报告",
  finalize: "完成运行",
};

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asRecord(value: unknown): Record<string, unknown> {
  return isObjectRecord(value) ? value : {};
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .map((item) => String(item ?? "").trim())
    .filter(Boolean);
}

function asPositiveNumber(value: unknown): number | null {
  if (typeof value !== "number" || Number.isNaN(value) || value <= 0) {
    return null;
  }
  return value;
}

function fileExtension(fileName: string): string {
  const dot = fileName.lastIndexOf(".");
  return dot >= 0 ? fileName.slice(dot + 1).trim().toLowerCase() : "";
}

function fileNameOnly(value: unknown): string {
  const text = String(value ?? "").trim();
  if (!text) {
    return "";
  }
  const parts = text.replace(/\\/g, "/").split("/").filter(Boolean);
  return parts[parts.length - 1] || text;
}

function asRecordArray(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(isObjectRecord);
}

function parseSelectorIds(value: string): string[] {
  const seen = new Set<string>();
  return value
    .split(/[\s,，\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .filter((item) => {
      if (seen.has(item)) {
        return false;
      }
      seen.add(item);
      return true;
    });
}

function parseInputFields(
  schema: SkillRunConfigV2["input_schema"] | null | undefined,
): FieldSchema[] {
  if (!schema) return [];
  if (Array.isArray(schema)) return schema as FieldSchema[];
  if (Array.isArray(schema.fields)) return schema.fields as FieldSchema[];
  return [];
}

function buildGeneralDefaults(fields: FieldSchema[]): Record<string, GeneralInputValue> {
  const defaults: Record<string, GeneralInputValue> = {};
  for (const field of fields) {
    if (field.type === "encounter") continue;
    if (field.type === "switch") {
      defaults[field.key] = Boolean(field.defaultValue);
      continue;
    }
    defaults[field.key] = String(field.defaultValue ?? "");
  }
  return defaults;
}

function isGeneralInputFilled(value: GeneralInputValue | undefined): boolean {
  if (typeof value === "object" && value !== null) return Boolean(value.encounter_id && value.version_id);
  if (typeof value === "boolean") {
    return true;
  }
  return Boolean(String(value ?? "").trim());
}

function normalizeFieldInputs(
  fields: FieldSchema[],
  values: Record<string, GeneralInputValue>,
): Record<string, unknown> {
  const normalized: Record<string, unknown> = {};
  for (const field of fields) {
    const rawValue = values[field.key];
    if (field.type === "encounter") {
      if (rawValue && typeof rawValue === "object") normalized[field.key] = rawValue;
      continue;
    }
    if (field.type === "switch") {
      normalized[field.key] = Boolean(rawValue);
      continue;
    }
    const value = String(rawValue ?? "").trim();
    if (value) {
      normalized[field.key] = value;
    }
  }
  return normalized;
}

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatDuration(durationMs?: number | null): string {
  if (typeof durationMs !== "number" || Number.isNaN(durationMs) || durationMs < 0) {
    return "-";
  }
  if (durationMs < 1000) {
    return `${durationMs} ms`;
  }
  return `${(durationMs / 1000).toFixed(1)} s`;
}

function formatJson(value: unknown): string {
  if (value == null) {
    return "";
  }
  if (typeof value === "string") {
    return value;
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function outcomeBadgeVariant(
  outcome?: string | null,
): "secondary" | "success" | "warning" | "danger" | "info" | "outline" {
  switch (outcome) {
    case "ok":
    case "normal":
      return "success";
    case "issue":
      return "danger";
    case "review_needed":
      return "warning";
    case "blocked":
      return "warning";
    case "insufficient_info":
      return "secondary";
    default:
      return "outline";
  }
}

function outcomeLabel(outcome?: string | null): string {
  switch (outcome) {
    case "ok":
      return "全部符合";
    case "issue":
      return "存在问题";
    case "review_needed":
      return "需人工复核";
    case "normal":
      return "正常完成";
    case "blocked":
      return "已阻断";
    case "insufficient_info":
      return "信息不足";
    default:
      return outcome || "-";
  }
}


function riskBadgeVariant(
  risk?: string | null,
): "secondary" | "success" | "warning" | "danger" | "info" | "outline" {
  switch (risk) {
    case "high":
      return "danger";
    case "medium":
      return "warning";
    case "low":
      return "success";
    default:
      return "outline";
  }
}

function listLabel(items: string[], emptyLabel: string): JSX.Element {
  if (items.length === 0) {
    return <span className="text-sm text-muted-foreground">{emptyLabel}</span>;
  }
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((item) => (
        <Badge key={item} variant="outline">
          {item}
        </Badge>
      ))}
    </div>
  );
}

function pipelineStepLabel(step: string): string {
  const key = String(step || "").trim();
  return PIPELINE_STEP_LABELS[key] ?? key;
}

function pipelineScopeLabel(scope: string): string {
  return scope === "shared" ? "共享" : "当前能力";
}

export function resultSurfaceLabel(value: unknown): string {
  const key = String(value ?? "").trim();
  if (key === "chat_session") return "对话回复和过程记录";
  if (key === "workspace_editor") return "可继续编辑的内容";
  if (key === "artifact_preview" || key === "table_batch_report") return "可预览或下载的结果文件";
  if (key === "review_detail") return "结构化审查结果";
  return "结果摘要和必要的产出文件";
}

function canonicalBadgeValues(config: SkillRunConfigV2 | null): string[] {
  if (!config) {
    return [];
  }
  const values = [
    config.skill_kind ? `kind:${config.skill_kind}` : null,
    config.domain_engine ? `domain:${config.domain_engine}` : null,
    config.runtime_adapter ? `runtime:${config.runtime_adapter}` : null,
    config.capability_family ? `family:${config.capability_family}` : null,
  ];
  return values.filter((value): value is string => Boolean(value));
}

function pipelineStepRows(plan: Record<string, unknown>): Array<{
  step: string;
  sequenceNo: number;
  scope: string;
}> {
  return asRecordArray(plan.steps)
    .map((step, index) => ({
      step: String(step.step ?? "").trim(),
      sequenceNo: Number(step.sequence_no ?? index),
      scope: String(step.scope ?? "per_skill").trim() || "per_skill",
    }))
    .filter((step) => step.step)
    .sort((left, right) => left.sequenceNo - right.sequenceNo || left.step.localeCompare(right.step));
}

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim().toLowerCase();
  if (!value) {
    return null;
  }
  switch (value) {
    case "github":
      return "GitHub";
    case "upload_file":
      return "上传文件";
    case "studio":
      return "Studio";
    case "api":
      return "API";
    default:
      return sourceType ?? null;
  }
}

type KbBindingCollection = {
  collectionId: string;
  label: string;
  docIds: string[];
  docCount: number;
};

function groupKbBindingsByCollection(bindings: KbBinding[]): KbBindingCollection[] {
  const groups = new Map<string, { label: string; docIds: string[] }>();
  for (const binding of bindings) {
    const collectionId = String(binding.folder_id || "").trim();
    if (!collectionId) {
      continue;
    }
    const label = String(binding.folder_name || "").trim() || collectionId;
    const current = groups.get(collectionId) ?? { label, docIds: [] };
    if (!current.docIds.includes(binding.doc_id)) {
      current.docIds.push(binding.doc_id);
    }
    groups.set(collectionId, current);
  }
  return Array.from(groups.entries())
    .map(([collectionId, item]) => ({
      collectionId,
      label: item.label,
      docIds: item.docIds,
      docCount: item.docIds.length,
    }))
    .sort((left, right) => left.label.localeCompare(right.label, "zh-CN"));
}

export function CaseSkillRunPage({
  skillId,
  versionId = null,
  preselectedFileId = null,
  fixedEncounter = null,
  batchSelectionKey = null,
  batchInitiallyOpen = false,
  versionMovedNotice,
}: {
  skillId: string;
  /** Said when 「再跑一次」 moved from a version no longer published to the one published now. */
  versionMovedNotice?: string;
  /**
   * Exact published version this page was opened on (publish handoff).
   * It reaches the host on both the config read and the run submit, so the
   * form the user fills in and the version that executes are the same one.
   */
  versionId?: string | null;
  /** A file handed over from Chat; the table preparation surface opens with it selected. */
  preselectedFileId?: string | null;
  fixedEncounter?: EncounterInput | null;
  batchSelectionKey?: string | null;
  batchInitiallyOpen?: boolean;
}): JSX.Element {
  const router = useRouter();
  const { user } = useAuth();
  const [config, setConfig] = useState<SkillRunConfigV2 | null>(null);
  const [generalInputs, setGeneralInputs] = useState<Record<string, GeneralInputValue>>({});
  const [generalFallbackText, setGeneralFallbackText] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [caseId, setCaseId] = useState("");
  const [caseName, setCaseName] = useState("");
  const [patientIdMasked, setPatientIdMasked] = useState("");
  const [sourceType, setSourceType] = useState("inpatient");
  const [visitDate, setVisitDate] = useState("");
  const [chiefComplaint, setChiefComplaint] = useState("");
  const [knownAllergies, setKnownAllergies] = useState("");
  const [comorbiditiesText, setComorbiditiesText] = useState("");
  const [manualNotes, setManualNotes] = useState("");
  const [safeMode, setSafeMode] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [supplementaryBusy, setSupplementaryBusy] = useState(false);
  const [supplementaryFiles, setSupplementaryFiles] = useState<SupplementarySelection[]>([]);
  const [recordReadiness, setRecordReadiness] = useState<Record<string, boolean>>({});
  const [workflowValues, setWorkflowValues] = useState<WorkflowV2FormValues>({});
  const [workflowResources, setWorkflowResources] = useState<WorkflowV2Resources>({});
  const [workflowFiles, setWorkflowFiles] = useState<WorkflowV2FileSelection>({});
  const [ruleDirectoryResult, setRuleDirectoryResult] = useState<{
    config: SkillRunConfigV2;
    items?: RuleCollectionOption[];
    error?: string;
  } | null>(null);
  const [selectedRuleCollectionIds, setSelectedRuleCollectionIds] = useState<string[]>([]);
  const [ruleIdsText, setRuleIdsText] = useState("");
  const [kbBindings, setKbBindings] = useState<KbBinding[]>([]);
  const [kbBindingsLoading, setKbBindingsLoading] = useState(false);
  const [kbBindingsError, setKbBindingsError] = useState<string | null>(null);
  const [selectedKbCollectionIds, setSelectedKbCollectionIds] = useState<string[]>([]);
  const [selectedKbDocIds, setSelectedKbDocIds] = useState<string[]>([]);
  const [dataTables, setDataTables] = useState<SkillDataTable[]>([]);
  const [dataTablesLoading, setDataTablesLoading] = useState(false);
  const [dataTablesError, setDataTablesError] = useState<string | null>(null);
  const [selectedTableIds, setSelectedTableIds] = useState<string[]>([]);
  const [caseSkillOptions, setCaseSkillOptions] = useState<SkillItem[]>([]);
  const [caseSkillOptionsLoading, setCaseSkillOptionsLoading] = useState(false);
  const [caseSkillOptionsError, setCaseSkillOptionsError] = useState<string | null>(null);
  const [selectedCompanionSkillIds, setSelectedCompanionSkillIds] = useState<string[]>([]);

  const [submitting, setSubmitting] = useState(false);
  const [refreshResults, setRefreshResults] = useState<PatientRecordRefresh[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<SkillRunDetail | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const maintenanceStatus = useSkillRunsMaintenanceStatus();
  const baseRunStatusMeta = getSkillRunStatusMeta(runDetail?.status);
  const runStatusMeta = runDetail?.error_stage === "provider_quota_exhausted" ? { ...baseRunStatusMeta, label: "已暂停" } : baseRunStatusMeta;
  const currentUserRole = user?.role ?? null;
  const currentUserCanCreateRun = currentUserRole === "admin" || currentUserRole === "member";
  const runOverview = useMemo(
    () => (config ? runConfigToOverview(config, currentUserRole) : null),
    [config, currentUserRole],
  );


  // Only a version the host actually resolved may be submitted. If the pin did
  // not resolve, `can_run` is already false and the page shows the host's block
  // message instead of silently running the currently published version.
  const selectedVersionId = config?.skill_id === skillId
    && (versionId ? config.selected_version_id === versionId : !config.version_pinned)
    ? config.selected_version_id : null;

  // A flow is a flow because the host said so, and it brings its own run form:
  // the start step's fields. None of the generic Skill surfaces below apply to
  // it — a flow has no rule set, no free knowledge narrowing, no data tables
  // and no deep-agent safe mode to offer.
  const isWorkflowRun = isWorkflowV2RunConfig(config);
  const workflowFields = useMemo(() => workflowV2RunFields(config), [config]);
  const workflowValueFields = useMemo(() => workflowV2ValueFields(workflowFields), [workflowFields]);
  const workflowFileFields = useMemo(() => workflowV2FileFields(workflowFields), [workflowFields]);
  const workflowMissingFields = useMemo(
    () => workflowV2MissingFields(workflowFields, workflowValues, workflowFiles, workflowResources),
    [workflowFields, workflowFiles, workflowValues, workflowResources],
  );
  const workflowInvalidNumberFields = useMemo(
    () => workflowV2InvalidNumberFields(workflowFields, workflowValues),
    [workflowFields, workflowValues],
  );
  // The flow's own fields are rendered by the flow form below, never by the
  // generic Skill form: they carry the flow's type vocabulary, which the
  // generic renderer would flatten into text boxes.
  const generalFields = useMemo(
    () => (isWorkflowRun ? [] : parseInputFields(config?.input_schema)),
    [config?.input_schema, isWorkflowRun],
  );
  const hasEncounterInput = generalFields.some((field) => field.type === "encounter");
  const skillConfig = useMemo(() => asRecord(config?.skill_config_json), [config]);
  const runContract = useMemo(() => asRecord(skillConfig.run_contract), [skillConfig]);
  const launchContract = useMemo(() => asRecord(config?.launch_contract), [config?.launch_contract]);
  const derivedViews = useMemo(() => asRecord(skillConfig.derived_views), [skillConfig]);
  const pipelinePlan = useMemo(() => asRecord(skillConfig.pipeline_plan), [skillConfig]);
  const pipelineSteps = useMemo(() => pipelineStepRows(pipelinePlan), [pipelinePlan]);
  const pipelinePlanStatus = String(skillConfig.pipeline_plan_status ?? "").trim()
    || (pipelineSteps.length > 0 ? (pipelinePlan.is_valid === false ? "invalid" : "valid") : "");
  const requiredCaseViews = useMemo(
    () => asStringArray(skillConfig.required_case_views),
    [skillConfig],
  );
  const requiredAssets = useMemo(
    () => asStringArray(skillConfig.required_assets),
    [skillConfig],
  );
  const optionalDerivedViews = useMemo(
    () => asStringArray(derivedViews.optional_views),
    [derivedViews],
  );
  const acceptsFileTypes = useMemo(
    () => asStringArray(launchContract.accepts_file_types).map((item) => item.replace(/^\./, "").toLowerCase()),
    [launchContract],
  );
  const isTableBatchLaunch = acceptsFileTypes.some((item) => ["xlsx", "xls", "csv"].includes(item))
    && launchContract.needs_case_pdf === false;
  const requiresRuntimeUpload = launchContract.requires_upload === true;
  const requiresTableUpload = requiresRuntimeUpload && isTableBatchLaunch;
  const maxFilesPerRun = asPositiveNumber(launchContract.max_files_per_run);
  const maxFileSizeMb = asPositiveNumber(launchContract.max_file_size_mb);
  const uploadAcceptAttr = acceptsFileTypes.length > 0
    ? acceptsFileTypes.map((item) => `.${item}`).join(",")
    : undefined;
  const supportsInlineCaseInput = config?.skill_scope === "case"
    && generalFields.length > 0
    && (
      String(launchContract.input_mode || "").trim() === "json_text"
      || (
        !requiresRuntimeUpload
        && launchContract.needs_case_pdf === false
        && acceptsFileTypes.length === 0
      )
    );
  const needsRuleSelector = config?.skill_scope === "case" && (
    Boolean(runContract.needs_rule_selector) || Boolean(launchContract.needs_rule_assets)
  );
  const needsKbSelector = config?.skill_scope === "case" && (
    Boolean(runContract.needs_kb_selector) || Boolean(launchContract.needs_kb_docs)
  );
  const needsDataSource = config?.skill_scope === "case" && Boolean(runContract.needs_data_source);
  const ruleScopeKey = config?.capability_family || config?.capability_type || null;
  const supportsRuleScope = !isWorkflowRun && Boolean(ruleScopeKey) && (
    config?.skill_scope === "general"
      ? true
      : (needsRuleSelector || requiredAssets.includes("rule_assets"))
  );
  const ruleDirectoryVersionId = supportsRuleScope && currentUserCanCreateRun && config?.can_run === true
    ? selectedVersionId : null;
  const ruleDirectory = ruleDirectoryVersionId && ruleDirectoryResult?.config === config
    ? ruleDirectoryResult : null;
  const ruleCollectionsLoading = Boolean(ruleDirectoryVersionId && !ruleDirectory);
  const supportsKbScope = !isWorkflowRun && Boolean(config) && (
    config?.skill_scope === "general"
      ? true
      : (needsKbSelector || requiredAssets.includes("reference_kb"))
  );
  const supportsDataSourceScope = !isWorkflowRun && Boolean(config) && (
    config?.skill_scope === "general"
      ? true
      : (needsDataSource || requiredAssets.includes("data_source"))
  );
  const hasExistingCase = Boolean(caseId.trim());
  const uploadedFileNames = useMemo(() => selectedFiles.map((file) => file.name), [selectedFiles]);
  const generalInputCanUseFile = Boolean(
    config?.skill_scope === "general"
      && acceptsFileTypes.length > 0
      && !requiresRuntimeUpload,
  );
  const generalInputSatisfiedByFile = generalInputCanUseFile && selectedFiles.length > 0;
  const missingGeneralFields = useMemo(
    () => generalFields.filter(
      (field) => field.required
        && !generalInputSatisfiedByFile
        && !isGeneralInputFilled(generalInputs[field.key]),
    ),
    [generalFields, generalInputSatisfiedByFile, generalInputs],
  );
  const matchingRuleCollections = useMemo(
    () => filterRuleCollectionsForSkill(ruleDirectory?.items ?? [], {
      capabilityFamily: config?.capability_family,
      capabilityType: config?.capability_type,
    }),
    [config?.capability_family, config?.capability_type, ruleDirectory?.items],
  );
  const selectableKbBindings = useMemo(
    () => kbBindings.filter((item) => item.enabled !== false),
    [kbBindings],
  );
  const selectableKbCollections = useMemo(
    () => groupKbBindingsByCollection(selectableKbBindings),
    [selectableKbBindings],
  );
  const selectedRuleIds = useMemo(() => parseSelectorIds(ruleIdsText), [ruleIdsText]);
  const createRunBlockedMessage = !currentUserRole
    ? "当前用户权限未确认，暂不能创建运行。"
    : !currentUserCanCreateRun
      ? "当前用户没有运行权限，需要 member 或 admin 权限。"
      : config?.can_run === false
        ? (config.block_message || config.block_reason || "当前能力还没有满足运行条件。")
        : maintenanceStatus?.create_accept === false
          ? "当前处于运行维护状态，暂不接受新运行。"
          : supportsRuleScope && !ruleDirectory?.items
            ? ruleDirectory?.error ?? (ruleCollectionsLoading
              ? "正在确认当前版本是否可用。"
              : "无法确认当前技能版本，请重新加载配置。")
            : "";

  const loadConfig = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const v2 = await getSkillRunConfigV2(skillId, versionId);
      setConfig(v2);
      const workflowRun = isWorkflowV2RunConfig(v2);
      const defaults = buildGeneralDefaults(workflowRun ? [] : parseInputFields(v2.input_schema));
      setGeneralInputs(defaults);
      setWorkflowValues(workflowV2DefaultValues(workflowV2RunFields(v2)));
      setWorkflowFiles({});
      setWorkflowResources({});
      setGeneralFallbackText("");
      setRunDetail(null);
      setActiveRunId(null);
      setSelectedFiles([]);
      setSupplementaryFiles([]);
      setSelectedRuleCollectionIds([]);
      setRuleIdsText("");
      setSelectedKbCollectionIds([]);
      setSelectedKbDocIds([]);
      setSelectedTableIds([]);
      setSelectedCompanionSkillIds([]);
      setSafeMode(false);

      if (v2.skill_scope !== "general") {
        setCaseName(v2.skill_name || "");
        setPatientIdMasked("");
        setSourceType("inpatient");
        setVisitDate("");
        setChiefComplaint("");
        setKnownAllergies("");
        setComorbiditiesText("");
        setManualNotes("");
        setCaseId("");
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "加载运行配置失败";
      setLoadError(message);
    } finally {
      setLoading(false);
    }
  }, [skillId, versionId]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  useEffect(() => {
    setRuleDirectoryResult(null);
    setSelectedRuleCollectionIds([]);
    setRuleIdsText("");
    if (!ruleDirectoryVersionId || !config) return;

    let cancelled = false;
    void listRuntimeRuleCollections(skillId, ruleDirectoryVersionId).then(items => {
      if (!cancelled) setRuleDirectoryResult({ config, items });
    }).catch(error => {
      if (cancelled) return;
      const unavailable = error instanceof ApiRequestError && [403, 404].includes(error.status);
      setRuleDirectoryResult({ config, error: unavailable
        ? "当前技能版本无法使用，请选择可用版本后再试。"
        : "暂时无法确认当前版本是否可用，请重新加载配置。" });
    });
    return () => { cancelled = true; };
  }, [config, skillId, ruleDirectoryVersionId, versionId]);

  useEffect(() => {
    if (!supportsRuleScope) {
      return;
    }
    setSelectedRuleCollectionIds((current) =>
      pruneSelectedRuleCollectionIds(current, matchingRuleCollections),
    );
  }, [matchingRuleCollections, supportsRuleScope]);

  useEffect(() => {
    if (!supportsKbScope) {
      setKbBindings([]);
      setKbBindingsError(null);
      setKbBindingsLoading(false);
      setSelectedKbCollectionIds([]);
      setSelectedKbDocIds([]);
      return;
    }

    let cancelled = false;
    const loadKbBindings = async () => {
      setKbBindingsLoading(true);
      setKbBindingsError(null);
      try {
        const items = await listSkillBindings(skillId);
        if (cancelled) {
          return;
        }
        setKbBindings(items);
      } catch (error) {
        if (cancelled) {
          return;
        }
        setKbBindings([]);
        setKbBindingsError(error instanceof Error ? error.message : "加载知识库绑定失败");
      } finally {
        if (!cancelled) {
          setKbBindingsLoading(false);
        }
      }
    };

    void loadKbBindings();
    return () => {
      cancelled = true;
    };
  }, [skillId, supportsKbScope]);

  useEffect(() => {
    if (!supportsKbScope) {
      return;
    }
    const availableDocIds = new Set(selectableKbBindings.map((item) => item.doc_id));
    setSelectedKbDocIds((current) => current.filter((item) => availableDocIds.has(item)));
    const availableCollectionIds = new Set(selectableKbCollections.map((item) => item.collectionId));
    setSelectedKbCollectionIds((current) => current.filter((item) => availableCollectionIds.has(item)));
  }, [selectableKbBindings, selectableKbCollections, supportsKbScope]);

  useEffect(() => {
    if (!supportsDataSourceScope) {
      setDataTables([]);
      setDataTablesError(null);
      setDataTablesLoading(false);
      setSelectedTableIds([]);
      return;
    }

    let cancelled = false;
    const loadDataTables = async () => {
      setDataTablesLoading(true);
      setDataTablesError(null);
      try {
        const response = await listSkillDataTables(skillId);
        if (cancelled) {
          return;
        }
        setDataTables(response.tables ?? []);
      } catch (error) {
        if (cancelled) {
          return;
        }
        setDataTables([]);
        setDataTablesError(error instanceof Error ? error.message : "加载数据表失败");
      } finally {
        if (!cancelled) {
          setDataTablesLoading(false);
        }
      }
    };

    void loadDataTables();
    return () => {
      cancelled = true;
    };
  }, [skillId, supportsDataSourceScope]);

  useEffect(() => {
    if (config?.skill_scope !== "case") {
      setCaseSkillOptions([]);
      setCaseSkillOptionsError(null);
      setCaseSkillOptionsLoading(false);
      setSelectedCompanionSkillIds([]);
      return;
    }

    let cancelled = false;
    const loadCaseSkillOptions = async () => {
      setCaseSkillOptionsLoading(true);
      setCaseSkillOptionsError(null);
      try {
        const items = await listSkills({ status: "published", include_run_summary: true });
        if (cancelled) {
          return;
        }
        setCaseSkillOptions(
          items
            .filter((item) => item.skill_id !== skillId)
            .filter((item) => (item.skill_scope ?? (item.applicable_review_type === "general_task" ? "general" : "case")) === "case")
            .filter((item) => item.execution_profile !== "general_flexible")
            .filter((item) => item.can_run !== false)
            .sort((left, right) => left.skill_name.localeCompare(right.skill_name, "zh-CN")),
        );
      } catch (error) {
        if (cancelled) {
          return;
        }
        setCaseSkillOptions([]);
        setCaseSkillOptionsError(error instanceof Error ? error.message : "加载可组合能力失败");
      } finally {
        if (!cancelled) {
          setCaseSkillOptionsLoading(false);
        }
      }
    };

    void loadCaseSkillOptions();
    return () => {
      cancelled = true;
    };
  }, [config?.skill_scope, skillId]);

  useEffect(() => {
    if (!supportsDataSourceScope) {
      return;
    }
    const availableTableIds = new Set(
      dataTables
        .map((item) => String(item.table_id || "").trim())
        .filter(Boolean),
    );
    setSelectedTableIds((current) => current.filter((item) => availableTableIds.has(item)));
  }, [dataTables, supportsDataSourceScope]);

  useEffect(() => {
    if (!activeRunId) {
      return;
    }

    let cancelled = false;
    let timer: number | null = null;
    let afterSeq = 0;

    const poll = async () => {
      try {
        const detail = await getUnifiedSkillRunDetail(activeRunId);
        if (cancelled) {
          return;
        }
        setRunDetail(detail);
        if (!isTerminalSkillRunStatus(detail.status)) {
          timer = window.setTimeout(() => {
            void poll();
          }, 2500);
        }
      } catch (error) {
        if (cancelled) {
          return;
        }
        timer = window.setTimeout(() => {
          void poll();
        }, 4000);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [activeRunId, refreshTick]);

  const handleFileChange = useCallback((event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files || []);
    setSelectedFiles(files);
  }, []);

  const validateFilesForLaunchContract = useCallback((files: File[]) => {
    if (files.length === 0 || acceptsFileTypes.length === 0) {
      return;
    }
    if (isTableBatchLaunch && maxFilesPerRun && files.length > maxFilesPerRun) {
      throw new Error(`本入口最多上传 ${maxFilesPerRun} 个文件`);
    }
    const accepted = new Set(acceptsFileTypes);
    const invalidFile = files.find((file) => !accepted.has(fileExtension(file.name)));
    if (invalidFile) {
      throw new Error(`文件类型不符合运行契约：${invalidFile.name}，仅支持 ${acceptsFileTypes.join(", ")}`);
    }
    if (isTableBatchLaunch && maxFileSizeMb) {
      const maxBytes = maxFileSizeMb * 1024 * 1024;
      const tooLarge = files.find((file) => file.size > maxBytes);
      if (tooLarge) {
        throw new Error(`文件超过 ${maxFileSizeMb} MB：${tooLarge.name}`);
      }
    }
  }, [acceptsFileTypes, isTableBatchLaunch, maxFileSizeMb, maxFilesPerRun]);

  const updateGeneralInput = useCallback((field: FieldSchema, value: GeneralInputValue) => {
    if (field.type === "encounter") setSupplementaryFiles((files) => files.map((f) => ({ ...f, association_confirmed: false })));
    setGeneralInputs((current) => ({
      ...current,
      [field.key]: value,
    }));
  }, []);

  const toggleCompanionSkill = useCallback((nextSkillId: string, checked: boolean) => {
    setSelectedCompanionSkillIds((current) => {
      if (checked) {
        return current.includes(nextSkillId) ? current : [...current, nextSkillId];
      }
      return current.filter((item) => item !== nextSkillId);
    });
  }, []);

  const buildCasePayload = useCallback(async () => {
    if (!selectedVersionId) throw new Error("请重新加载运行配置后再试。");
    const normalizedInputs = supportsInlineCaseInput
      ? normalizeFieldInputs(generalFields, generalInputs)
      : {};
    if (supportsInlineCaseInput && missingGeneralFields.length > 0) {
      throw new Error(
        `请先填写必填项：${missingGeneralFields.map((field) => field.label || field.key).join("、")}`,
      );
    }
    if (supportsInlineCaseInput && Object.keys(normalizedInputs).length === 0) {
      throw new Error("请先填写本次运行的 JSON 输入");
    }
    if (!supportsInlineCaseInput && !hasExistingCase && selectedFiles.length === 0) {
      throw new Error("病例能力需要选择已有病例，或先上传至少一个病例文件");
    }
    if (!supportsInlineCaseInput && !hasExistingCase) {
      validateFilesForLaunchContract(selectedFiles);
    }

    const uploadedFileIds = !supportsInlineCaseInput && !hasExistingCase && selectedFiles.length > 0
      ? await uploadCaseFiles(selectedFiles)
      : [];

    return {
      skill_id: skillId,
      skill_version_id: selectedVersionId,
      skill_ids: supportsInlineCaseInput ? [] : selectedCompanionSkillIds,
      case_id: hasExistingCase ? caseId.trim() : undefined,
      input_files: !hasExistingCase ? uploadedFileIds : undefined,
      general_input: supportsInlineCaseInput ? normalizedInputs : undefined,
      kb_scope: selectedKbCollectionIds.length > 0 || selectedKbDocIds.length > 0
        ? {
            collection_ids: selectedKbCollectionIds,
            doc_ids: selectedKbDocIds,
          }
        : undefined,
      rule_scope: selectedRuleCollectionIds.length > 0 || selectedRuleIds.length > 0
        ? {
            collection_ids: selectedRuleCollectionIds,
            rule_ids: selectedRuleIds,
          }
        : undefined,
      data_source_scope: selectedTableIds.length > 0
        ? { table_ids: selectedTableIds }
        : undefined,
      runtime_options: {
        stream: false,
        options: {
          case_name: caseName.trim(),
          patient_id_masked: patientIdMasked.trim(),
          source_type: sourceType,
          visit_date: visitDate || undefined,
          patient_context: {
            chief_complaint: chiefComplaint.trim(),
            known_allergies: knownAllergies.trim(),
            comorbidities: comorbiditiesText
              .split(/[\n,，]/)
              .map((item) => item.trim())
              .filter(Boolean),
            manual_notes: manualNotes.trim(),
          },
          strict_mode: true,
          evidence_detail_level: "full",
          allow_insufficient_judgement: true,
          inline_input: supportsInlineCaseInput ? normalizedInputs : undefined,
        },
      },
    };
  }, [
    caseId,
    caseName,
    chiefComplaint,
    comorbiditiesText,
    config,
    hasExistingCase,
    knownAllergies,
    manualNotes,
    patientIdMasked,
    selectedKbCollectionIds,
    selectedKbDocIds,
    selectedCompanionSkillIds,
    selectedRuleCollectionIds,
    selectedRuleIds,
    selectedFiles,
    selectedTableIds,
    skillId,
    selectedVersionId,
    sourceType,
    supportsInlineCaseInput,
    validateFilesForLaunchContract,
    visitDate,
    generalFields,
    generalInputs,
    missingGeneralFields,
  ]);

  const handleSubmit = useCallback(async () => {
    if (!config) {
      return;
    }
    if (createRunBlockedMessage) {
      toast.error(createRunBlockedMessage);
      return;
    }

    setSubmitting(true);
    try {
      const payload = await buildCasePayload();

      const checked = await prepareRecordInputs(payload.general_input);
      setRefreshResults(checked);
      if (checked.some(r => r.status === 'updated')) return;
      const result = await createUnifiedSkillRun(payload);
      setActiveRunId(result.run_id);
      setRunDetail(null);
      setRefreshTick((current) => current + 1);
      toast.success(
        isWorkflowRun
          ? "流程已开始运行"
          : config.skill_scope === "case"
            ? "病例运行已创建"
            : "通用任务已提交",
      );
    } catch (error) {
      if (
        error instanceof ApiRequestError
        && error.status === 503
        && error.error_code === "skill_runs_create_disabled"
      ) {
        router.push("/status/skill-runs-maintenance");
        return;
      }
      const message = error instanceof Error ? error.message : "提交运行失败";
      toast.error(message);
    } finally {
      setSubmitting(false);
    }
  }, [
    buildCasePayload,
    config,
    createRunBlockedMessage,
    isWorkflowRun,
    router,
  ]);

  const refreshRun = useCallback(() => {
    if (!activeRunId) {
      return;
    }
    setRefreshTick((current) => current + 1);
  }, [activeRunId]);

  const ruleScopeCard = ruleDirectoryVersionId ? (
    <div className="space-y-2 rounded-md border border-faint bg-surface-subtle px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm font-medium">规则范围选择</div>
          <Badge variant="secondary">{selectedRuleCollectionIds.length} 个规则集</Badge>
          <Badge variant="secondary">{selectedRuleIds.length} 个指定规则</Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">
          {config?.skill_scope === "case"
            ? "可选填。若不选，系统会使用该能力默认规则；如果填写规则 ID，会优先按指定规则收窄。"
            : "可选填。用于把本次运行收窄到指定规则集或指定规则，避免加载无关规则。"}
        </p>
      </div>

      {ruleCollectionsLoading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载规则集中...
        </div>
      ) : ruleDirectory?.error ? (
        null
      ) : matchingRuleCollections.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          当前没有可用的已发布规则集。
        </p>
      ) : (
        <div className="space-y-2">
          {matchingRuleCollections.map((collection) => {
            const checked = selectedRuleCollectionIds.includes(collection.collection_id);
            const id = `rule-collection-${collection.collection_id}`;
            return (
              <label
                key={collection.collection_id}
                htmlFor={id}
                className="flex cursor-pointer items-start gap-3 rounded-md border border-faint bg-surface px-3 py-3"
              >
                <Checkbox
                  id={id}
                  checked={checked}
                  onCheckedChange={(value) =>
                    setSelectedRuleCollectionIds((current) =>
                      value === true
                        ? [...current, collection.collection_id]
                        : current.filter((item) => item !== collection.collection_id),
                    )
                  }
                />
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{collection.collection_name}</span>
                    {collection.capability_type ? (
                      <Badge variant="outline">{collection.capability_type}</Badge>
                    ) : null}
                  </div>
                  <p className="text-xs leading-5 text-muted-foreground">
                    {collection.description || "未填写描述"}
                  </p>
                </div>
              </label>
            );
          })}
        </div>
      )}

      <div className="space-y-2">
        <Label htmlFor="rule-ids-input">指定规则 ID（高级）</Label>
        <Textarea
          id="rule-ids-input"
          value={ruleIdsText}
          onChange={(event) => setRuleIdsText(event.target.value)}
          placeholder="可选，按逗号、空格或换行输入规则 ID"
          rows={3}
        />
        <p className="text-xs leading-5 text-muted-foreground">
          仅在需要精确收窄规则时填写。留空表示由系统自动选择。
        </p>
      </div>
    </div>
  ) : null;

  const kbScopeCard = supportsKbScope ? (
    <div className="space-y-2 rounded-md border border-faint bg-surface-subtle px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm font-medium">知识库范围</div>
          <Badge variant="secondary">{selectedKbCollectionIds.length} 个目录</Badge>
          <Badge variant="secondary">
            {selectedKbDocIds.length} / {selectableKbBindings.length} 个文档
          </Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">
          现在支持“目录 + 文档”两级收窄。只选目录时会按目录限制可用文档；如果同时勾选文档，后端会优先按显式 doc_id 精确收窄。
        </p>
      </div>

      {kbBindingsLoading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载知识库绑定中...
        </div>
      ) : kbBindingsError ? (
        <p className="text-sm text-destructive">{kbBindingsError}</p>
      ) : selectableKbBindings.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          当前能力还没有可读的知识库文档。
        </p>
      ) : (
        <>
          {selectableKbCollections.length > 0 ? (
            <div className="space-y-2">
              <div className="text-badge text-muted-foreground">目录范围</div>
              <div className="space-y-2">
                {selectableKbCollections.map((collection) => {
                  const checked = selectedKbCollectionIds.includes(collection.collectionId);
                  const id = `kb-collection-${collection.collectionId}`;
                  return (
                    <label
                      key={collection.collectionId}
                      htmlFor={id}
                      className="flex cursor-pointer items-start gap-3 rounded-md border border-faint bg-surface px-3 py-3"
                    >
                      <Checkbox
                        id={id}
                        checked={checked}
                        onCheckedChange={(value) =>
                          setSelectedKbCollectionIds((current) =>
                            value === true
                              ? [...current, collection.collectionId]
                              : current.filter((item) => item !== collection.collectionId),
                          )
                        }
                      />
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-medium">{collection.label}</span>
                          <Badge variant="outline">{collection.docCount} 份文档</Badge>
                        </div>
                        <p className="text-xs leading-5 text-muted-foreground">
                          选择后会把本次运行的 reference KB 收窄到这个目录下已绑定且可读的文档。
                        </p>
                      </div>
                    </label>
                  );
                })}
              </div>
            </div>
          ) : null}

          <div className="space-y-2">
            <div className="text-badge text-muted-foreground">文档范围</div>
            <div className="space-y-2">
              {selectableKbBindings.map((binding) => {
                const checked = selectedKbDocIds.includes(binding.doc_id);
                const id = `kb-doc-${binding.doc_id}`;
                return (
                  <label
                    key={binding.binding_id}
                    htmlFor={id}
                    className="flex cursor-pointer items-start gap-3 rounded-md border border-faint bg-surface px-3 py-3"
                  >
                    <Checkbox
                      id={id}
                      checked={checked}
                      onCheckedChange={(value) =>
                        setSelectedKbDocIds((current) =>
                          value === true
                            ? [...current, binding.doc_id]
                            : current.filter((item) => item !== binding.doc_id),
                        )
                      }
                    />
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-medium">{binding.doc_title}</span>
                        {binding.version_label ? (
                          <Badge variant="outline">{binding.version_label}</Badge>
                        ) : null}
                        {binding.folder_name ? (
                          <Badge variant="secondary">{binding.folder_name}</Badge>
                        ) : null}
                      </div>
                      <p className="text-xs leading-5 text-muted-foreground">
                        {binding.doc_type} · index: {binding.index_status}
                      </p>
                    </div>
                  </label>
                );
              })}
            </div>
          </div>
        </>
      )}
    </div>
  ) : null;

  const dataSourceCard = supportsDataSourceScope ? (
    <div className="space-y-2 rounded-md border border-faint bg-surface-subtle px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm font-medium">数据表范围</div>
          <Badge variant="secondary">
            已选 {selectedTableIds.length} / {dataTables.length}
          </Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">
          默认会使用该能力当前启用的全部数据表；勾选后可按表格精确收窄。
        </p>
      </div>

      {dataTablesLoading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载数据表中...
        </div>
      ) : dataTablesError ? (
        <p className="text-sm text-destructive">{dataTablesError}</p>
      ) : dataTables.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          当前能力还没有启用的数据表。
        </p>
      ) : (
        <div className="space-y-2">
          {dataTables.map((table) => {
            const checked = selectedTableIds.includes(table.table_id);
            const id = `data-table-${table.table_id}`;
            return (
              <label
                key={table.table_id}
                htmlFor={id}
                className="flex cursor-pointer items-start gap-3 rounded-md border border-faint bg-surface px-3 py-3"
              >
                <Checkbox
                  id={id}
                  checked={checked}
                  onCheckedChange={(value) =>
                    setSelectedTableIds((current) =>
                      value === true
                        ? [...current, table.table_id]
                        : current.filter((item) => item !== table.table_id),
                    )
                  }
                />
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{table.original_name}</span>
                    {table.sheet_name ? (
                      <Badge variant="outline">{table.sheet_name}</Badge>
                    ) : null}
                  </div>
                  <p className="text-xs leading-5 text-muted-foreground">
                    {table.pg_table_name} · {table.row_count} 行
                  </p>
                </div>
              </label>
            );
          })}
        </div>
      )}
    </div>
  ) : null;

  if (loading) {
    return (
      <>
        <Header fixed />
        <Main>
          <div className="space-y-6">
            <Skeleton className="h-28 w-full rounded-md" />
            <div className="grid gap-6 lg:grid-cols-[1.1fr_0.9fr]">
              <Skeleton className="h-[420px] w-full rounded-md" />
              <Skeleton className="h-[420px] w-full rounded-md" />
            </div>
          </div>
        </Main>
      </>
    );
  }

  if (loadError || !config) {
    return (
      <>
        <Header fixed />
        <Main>
          <Alert variant="destructive">
            <AlertDescription>{loadError || "运行配置加载失败"}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const analysisResult = asRecord(runDetail?.analysis_result);
  const generalOutput = analysisResult.output;
  const hasGeneralOutput = generalOutput !== undefined && generalOutput !== null
    && (typeof generalOutput !== "string" || generalOutput.trim().length > 0);
  const generalArtifacts = Array.isArray(analysisResult.artifacts)
    ? (analysisResult.artifacts as Array<Record<string, unknown>>)
    : [];
  const generalWarnings = Array.isArray(analysisResult.warnings)
    ? (analysisResult.warnings as string[])
    : [];
  const caseWarnings = Array.isArray(runDetail?.warnings) ? runDetail.warnings : [];
  const caseReport = asRecord(analysisResult.report);
  const tableBatchReport = asRecord(analysisResult.table_batch_report || caseReport.table_batch_report);
  const isTableBatchPilot = isTableBatchPilotSchema(runDetail?.result_schema_version)
    || isTableBatchPilotReport(tableBatchReport);
  const caseFinalOutcome = typeof caseReport.final_outcome === "string" ? caseReport.final_outcome : "";
  const caseOverallRisk = typeof caseReport.overall_risk_level === "string" ? caseReport.overall_risk_level : "";
  const caseOverallSummary = typeof caseReport.overall_summary === "string" ? caseReport.overall_summary : "";
  const platformDocumentOutputs = asRecordArray(analysisResult.platform_document_outputs);
  const platformWarnings = caseWarnings.filter((warning) => asRecord(warning).node === "run_reasoning_units");
  const otherCaseWarnings = caseWarnings.filter((warning) => asRecord(warning).node !== "run_reasoning_units");
  const needsCase = !supportsInlineCaseInput && (
    launchContract.runner_scope === "case" || Boolean(runContract.needs_case)
  );
  const supportsCaseUpload = Boolean(runContract.supports_case_upload)
    || (!supportsInlineCaseInput && launchContract.runner_scope === "case" && acceptsFileTypes.length > 0);
  const canonicalBadges = canonicalBadgeValues(config);
  const packageSource = packageSourceLabel(config.package_source_type);
  const packageLocation = [config.package_source_repo, config.package_source_path]
    .filter((value): value is string => Boolean(String(value ?? "").trim()))
    .join(" · ");
  const workflowTrace = Array.isArray(runDetail?.workflow_trace)
    ? runDetail.workflow_trace
    : Array.isArray(analysisResult.workflow_trace)
      ? (analysisResult.workflow_trace as Array<Record<string, unknown>>)
      : [];
  const runTrace = isObjectRecord(runDetail?.trace)
    ? asRecord(runDetail.trace)
    : isObjectRecord(analysisResult.trace)
      ? asRecord(analysisResult.trace)
      : null;
  const traceVersion = runDetail?.trace_version ?? (runTrace && typeof runTrace.trace_version === "string" ? runTrace.trace_version : null);
  const traceSteps = runTrace && Array.isArray(runTrace.steps) ? runTrace.steps : [];
  const retrievalTrace = runTrace && Array.isArray(runTrace.retrieval_trace) ? runTrace.retrieval_trace : [];
  const llmEvents = runTrace && Array.isArray(runTrace.llm_events) ? runTrace.llm_events : [];
  const traceWarnings = runTrace && Array.isArray(runTrace.warnings) ? runTrace.warnings : [];
  const traceErrors = runTrace && Array.isArray(runTrace.errors) ? runTrace.errors : [];
  const traceFlags = runTrace && isObjectRecord(runTrace.flags) ? runTrace.flags : null;
  const unitOutcomes = runTrace && Array.isArray(runTrace.unit_outcomes) ? runTrace.unit_outcomes as CheckpointOutcome[] : null;
  const outcomeSummary = runTrace && isObjectRecord(runTrace.outcome_summary) ? runTrace.outcome_summary as unknown as OutcomeSummary : null;
  // A flow has one entry — this page — so the chat-first hint never applies; nor does
  // it to record or table skills, which run here (and in their batch entries).
  const generalPrimaryInputLabel = generalFields[0]?.label || "输入内容";
  const generalUploadTypeLabel = acceptsFileTypes.length > 0 ? acceptsFileTypes.join(", ") : "文件";
  const preparationItems = isWorkflowRun
    ? [
      workflowValueFields.length > 0 ? `填写 ${workflowValueFields.length} 项内容` : null,
      workflowFileFields.length > 0 ? `为 ${workflowFileFields.length} 处选择文件` : null,
    ].filter((item): item is string => Boolean(item))
    : [
      needsCase ? "病例资料" : null,
      supportsInlineCaseInput ? "处方或病例 JSON" : null,
      requiresTableUpload ? "数据表文件" : null,
      generalFields.length > 0
        ? (missingGeneralFields.length > 0 ? "必填输入内容" : "可按需填写输入内容")
        : null,
      needsRuleSelector ? "规则范围（可选）" : null,
      needsKbSelector ? "知识库范围（可选）" : null,
    ].filter((item): item is string => Boolean(item));
  // What a flow returns is its output step's own fields, projected by the host.
  const workflowResultItems = isWorkflowRun
    ? asRecordArray(asRecord(config.output_schema_json).fields)
      .map((field) => String(field.label ?? field.key ?? "").trim())
      .filter(Boolean)
    : [];
  const uploadReadinessItems = isWorkflowRun
    ? workflowFileFields.map((field) => field.label)
    : [
      acceptsFileTypes.length > 0 ? `支持 ${acceptsFileTypes.map((item) => item.toUpperCase()).join(" / ")}` : null,
      maxFilesPerRun ? `最多 ${maxFilesPerRun} 个文件` : null,
      maxFileSizeMb ? `单个不超过 ${maxFileSizeMb} MB` : null,
    ].filter((item): item is string => Boolean(item));
  const scopeOptionItems = [
    supportsRuleScope ? "可收窄规则范围" : null,
    supportsKbScope ? "可收窄知识库范围" : null,
    supportsDataSourceScope ? "可选择数据表" : null,
  ].filter((item): item is string => Boolean(item));
  const configDebugItems = [
    { label: "能力代码", value: config.skill_code },
    { label: "能力类型", value: config.capability_type },
    { label: "能力家族", value: config.capability_family },
    { label: "能力类型", value: config.skill_kind },
    { label: "领域引擎", value: config.domain_engine },
    { label: "运行适配器", value: config.runtime_adapter },
    { label: "启动模式", value: config.launch_contract?.mode },
    { label: "结果视图", value: config.launch_contract?.result_surface },
    { label: "Package ID", value: config.package_id, copyable: true },
    { label: "Package 来源", value: packageSource },
    { label: "Package 位置", value: packageLocation },
    { label: "Package 格式", value: config.package_pack_format },
    { label: "Package 导入状态", value: config.package_import_status },
    { label: "Package 分支", value: config.package_source_branch },
    { label: "Package 引用", value: config.package_source_ref, copyable: true },
    { label: "Canonical badges", value: canonicalBadges.join(", ") },
    { label: "required_case_views", value: requiredCaseViews.join(", ") },
    { label: "required_assets", value: requiredAssets.join(", ") },
    { label: "optional_derived_views", value: optionalDerivedViews.join(", ") },
  ];
  const configRawItems = [
    { label: "output_schema_json", value: config.output_schema_json },
    { label: "input_schema", value: config.input_schema },
    { label: "launch_contract", value: config.launch_contract },
  ];
  const runDebugItems = [
    { label: "运行编号", value: activeRunId, copyable: true },
    { label: "运行范围", value: runDetail?.runner_scope },
    { label: "能力 ID", value: runDetail?.primary_skill_id, copyable: true },
    { label: "能力范围", value: runDetail?.skill_scope },
    { label: "能力类型", value: runDetail?.capability_type },
    { label: "运行模式", value: runTrace && typeof runTrace.runtime_mode === "string" ? runTrace.runtime_mode : null },
    { label: "运行类型", value: runTrace && typeof runTrace.run_type === "string" ? runTrace.run_type : null },
    { label: "轨迹版本", value: traceVersion },
    { label: "处理步骤", value: traceSteps.length || null },
    { label: "检索记录", value: retrievalTrace.length || null },
    { label: "模型事件", value: llmEvents.length || null },
    { label: "轨迹警告", value: traceWarnings.length || null },
    { label: "轨迹错误", value: traceErrors.length || null },
  ];
  const runRawItems = [
    { label: "analysis_result", value: runDetail?.analysis_result },
    { label: "derived_views", value: runDetail?.derived_views },
    { label: "trace", value: runTrace },
    { label: "trace_flags", value: traceFlags },
    { label: "workflow_trace", value: workflowTrace },
  ];
  const resultKindLabel = isTableBatchPilot
      ? "表格批量报告"
      : runDetail?.runner_scope === "case"
        ? "病例结论"
        : hasGeneralOutput
          ? "通用输出"
          : "等待结果";
  const resultWarningCount = runDetail?.runner_scope === "case"
    ? caseWarnings.length
    : generalWarnings.length;
  const resultEvidenceNote = runDetail?.runner_scope === "case"
    ? "运行完成不等于证据成立；病例结论仍以 findings、evidence 和 blocked 状态为准。"
    : "通用运行成功只代表任务完成，不自动代表医学证据成立。";


  const versionConfig: typeof config & { selected_version_created_at?: string | null } = config;
  const abilityVersionLabel = formatVersionDisplay({ versionNumber: config?.selected_version_number, createdAt: versionConfig?.selected_version_created_at });

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-6" data-testid="unified-skill-run-page">
          <SkillRunsMaintenanceNotice status={maintenanceStatus} />
          {versionMovedNotice ? <p role="note" className="text-sm text-muted-foreground">{versionMovedNotice}</p> : null}
          <RecordRefreshNotice results={refreshResults} />
          <section className="rounded-md border border-faint bg-surface px-6 py-6">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={config.skill_scope === "case" ? "warning" : "info"}
                    data-testid="skill-scope-badge"
                  >
                    {isWorkflowRun ? "流程运行" : config.skill_scope === "case" ? "病例运行" : "通用运行"}
                  </Badge>
                  {abilityVersionLabel && <Badge variant="outline">{abilityVersionLabel}</Badge>}
                  {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
                </div>
                <div>
                  <h1 className="text-page-title">{config.skill_name}</h1>
                  <p className="mt-1 text-sm text-muted-foreground">
                    选择输入和资源，创建运行并查看结果。
                  </p>
                </div>
                <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                  这里会根据当前能力的运行要求展示必要输入，提交后可在本页跟踪状态，也可以打开运行详情查看完整结果。
                </p>
                {isTableBatchPilot ? <PilotStatusBanner /> : null}
              </div>
              <div className="min-w-[240px] rounded-md border border-faint bg-surface-subtle px-4 py-4">
                <div className="text-sm font-medium">运行需求</div>
                {isWorkflowRun ? (
                  // A flow's requirements are its own start step's, not the
                  // generic Skill ones: no case, no data tables, no launch
                  // contract file types.
                  <div className="mt-3 space-y-2 text-sm text-muted-foreground" data-testid="workflow-run-requirements">
                    <div className="flex items-center justify-between gap-3">
                      <span>需要填写</span>
                      <Badge variant={workflowValueFields.length > 0 ? "info" : "secondary"}>
                        {workflowValueFields.length > 0 ? `${workflowValueFields.length} 项` : "无"}
                      </Badge>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <span>需要文件</span>
                      <Badge variant={workflowFileFields.length > 0 ? "info" : "secondary"}>
                        {workflowFileFields.length > 0 ? `${workflowFileFields.length} 处` : "否"}
                      </Badge>
                    </div>
                  </div>
                ) : (
                <div className="mt-3 space-y-2 text-sm text-muted-foreground">
                  <div className="flex items-center justify-between gap-3">
                    <span>需要病例</span>
                    <Badge variant={needsCase ? "warning" : "secondary"}>
                      {needsCase ? "是" : "否"}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>支持上传病例</span>
                    <Badge variant={supportsCaseUpload ? "info" : "secondary"}>
                      {supportsCaseUpload ? "是" : "否"}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>需要数据表</span>
                    <Badge variant={(needsDataSource || requiresTableUpload) ? "info" : "secondary"}>
                      {(needsDataSource || requiresTableUpload) ? "是" : "否"}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>文件类型</span>
                    <Badge variant="outline">
                      {acceptsFileTypes.length > 0 ? acceptsFileTypes.join(", ") : "-"}
                    </Badge>
                  </div>
                </div>
                )}
              </div>
            </div>
          </section>

          {runOverview ? (
            <SkillOverviewPanel overview={runOverview} />
          ) : null}

          <div className="grid gap-6 lg:grid-cols-[1.05fr_0.95fr]">
            <Card className="rounded-md border-faint">
              <CardHeader>
                <CardTitle>运行前准备</CardTitle>
                <CardDescription>
                  先确认输入、上传文件和可选范围；排障字段已收进高级诊断。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-6">
                <div className="space-y-2">
                  <Label>你需要准备</Label>
                  {listLabel(preparationItems, "直接填写需求即可开始。")}
                </div>

                <div className="space-y-2">
                  <Label>可以上传</Label>
                  {listLabel(uploadReadinessItems, "本能力不需要上传文件。")}
                </div>

                <div className="space-y-2">
                  <Label>运行后会得到</Label>
                  {isWorkflowRun
                    ? listLabel(workflowResultItems, "流程完成后的结果")
                    : listLabel([resultSurfaceLabel(config.launch_contract?.result_surface)], "结果摘要和必要的产出文件")}
                </div>

                {scopeOptionItems.length > 0 ? (
                  <div className="space-y-2">
                    <Label>可选范围</Label>
                    {listLabel(scopeOptionItems, "")}
                  </div>
                ) : null}

                {pipelineSteps.length > 0 ? (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-3">
                      <Label className="m-0">执行步骤</Label>
                      <Badge variant={pipelinePlanStatus === "valid" ? "success" : "warning"}>
                        {pipelinePlanStatus === "valid" ? "可运行" : "需检查"}
                      </Badge>
                    </div>
                    <div className="grid gap-2">
                      {pipelineSteps.map((step) => (
                        <div
                          key={`${step.sequenceNo}:${step.step}`}
                          className="flex min-h-9 items-center justify-between gap-3 rounded-[8px] border border-faint px-3 py-2"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="w-6 shrink-0 text-xs tabular-nums text-muted-foreground">
                              {step.sequenceNo + 1}
                            </span>
                            <span className="truncate text-sm">{pipelineStepLabel(step.step)}</span>
                          </div>
                          <Badge variant={step.scope === "shared" ? "secondary" : "outline"}>
                            {pipelineScopeLabel(step.scope)}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                <DebugInfoPanel
                  title="高级诊断"
                  description="能力代码、运行适配器、schema 和原始资源声明默认收起，需要排障时再展开。"
                  items={configDebugItems}
                  rawItems={configRawItems}
                />
              </CardContent>
            </Card>

            <Card className="rounded-md border-faint">
              <CardHeader>
                <CardTitle>发起运行</CardTitle>
                <CardDescription>
                  {isWorkflowRun
                    ? (workflowFields.length > 0
                      ? "填写流程开始时需要的内容，然后运行整个流程。"
                      : "这个流程不需要填写内容，直接运行即可。")
                    : supportsInlineCaseInput
                      ? "填写处方 JSON 后创建点评运行。"
                      : config.skill_scope === "case"
                        ? "可以复用已有病例，也可以上传新病例文件。"
                        : generalInputCanUseFile
                          ? `${generalPrimaryInputLabel} 与上传 ${generalUploadTypeLabel} 文件可任选其一。`
                          : "填写必要输入后创建通用任务运行。"}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5">
                {(<>
                    <Alert data-testid="case-run-alert">
                      <AlertDescription>
                        {supportsInlineCaseInput
                          ? "本能力使用下方 JSON 创建处方点评运行，不需要上传病例文件。"
                          : "如果填写 `case_id`，本次会复用已有病例；如果留空，则会用下方文件与病例信息创建新的 case run。"}
                      </AlertDescription>
                    </Alert>


                    {supportsInlineCaseInput ? (
                      <div className="grid gap-4" data-testid="case-inline-input-fields">
                        {generalFields.map((field) => (
                          <div key={field.key} className="space-y-2">
                            <Label htmlFor={`case-inline-${field.key}`}>
                              {field.label}
                              {field.required ? " *" : ""}
                            </Label>
                            {field.type === "textarea" ? (
                              <Textarea
                                id={`case-inline-${field.key}`}
                                value={String(generalInputs[field.key] ?? "")}
                                placeholder={field.placeholder || ""}
                                rows={12}
                                onChange={(event) => updateGeneralInput(field, event.target.value)}
                              />
                            ) : field.type === "select" ? (
                              <Select
                                value={String(generalInputs[field.key] ?? "")}
                                onValueChange={(value) => updateGeneralInput(field, value)}
                              >
                                <SelectTrigger id={`case-inline-${field.key}`}>
                                  <SelectValue placeholder={field.placeholder || "请选择"} />
                                </SelectTrigger>
                                <SelectContent>
                                  {(field.options || []).map((option) => (
                                    <SelectItem key={option.value} value={option.value}>
                                      {option.label}
                                    </SelectItem>
                                  ))}
                                </SelectContent>
                              </Select>
                            ) : field.type === "switch" ? (
                              <div className="flex min-h-10 items-center rounded-md border border-faint px-3">
                                <Switch
                                  checked={Boolean(generalInputs[field.key])}
                                  onCheckedChange={(checked) => updateGeneralInput(field, checked)}
                                />
                              </div>
                            ) : (
                              <Input
                                id={`case-inline-${field.key}`}
                                type={field.format || (field.type === "date" ? "date" : field.type === "number" ? "number" : "text")}
                                value={String(generalInputs[field.key] ?? "")}
                                placeholder={field.placeholder || ""}
                                onChange={(event) => updateGeneralInput(field, event.target.value)}
                              />
                            )}
                            {field.description ? (
                              <p className="text-xs leading-5 text-muted-foreground">{field.description}</p>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    ) : null}

                    {!supportsInlineCaseInput ? (
                      <div className="space-y-3 rounded-md border border-faint bg-surface-subtle px-4 py-4">
                        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                          <div>
                            <div className="text-sm font-medium text-foreground">组合运行能力</div>
                            <p className="mt-1 text-xs leading-5 text-muted-foreground">
                              当前能力会作为主能力运行；可额外选择同一病例上串行执行的病例能力。
                            </p>
                          </div>
                          <Badge variant="outline">{1 + selectedCompanionSkillIds.length} 个能力</Badge>
                        </div>

                      <div className="rounded-lg border border-faint bg-surface px-3 py-2">
                        <div className="flex items-center justify-between gap-3">
                          <div className="min-w-0">
                            <div className="truncate text-sm font-medium">{config.skill_name}</div>
                            <div className="text-badge text-muted-foreground">主 skill · {config.capability_type || "-"}</div>
                          </div>
                          <Badge variant="secondary">已选择</Badge>
                        </div>
                      </div>

                      {caseSkillOptionsLoading ? (
                        <div className="grid gap-2">
                          <Skeleton className="h-12 w-full" />
                          <Skeleton className="h-12 w-full" />
                        </div>
                      ) : caseSkillOptionsError ? (
                        <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                          <AlertTriangle className="h-4 w-4" />
                          <AlertDescription>{caseSkillOptionsError}</AlertDescription>
                        </Alert>
                      ) : caseSkillOptions.length === 0 ? (
                        <div className="rounded-lg border border-dashed border-faint bg-surface px-4 py-5 text-center text-sm text-muted-foreground">
                          暂无其他可组合 case skill
                        </div>
                      ) : (
                        <div className="grid gap-2 md:grid-cols-2">
                          {caseSkillOptions.map((item) => {
                            const checked = selectedCompanionSkillIds.includes(item.skill_id);
                            return (
                              <label
                                key={item.skill_id}
                                className="flex cursor-pointer items-start gap-3 rounded-lg border border-faint bg-surface px-3 py-3 transition-colors hover:bg-surface-subtle"
                              >
                                <Checkbox
                                  checked={checked}
                                  onCheckedChange={(nextChecked) => toggleCompanionSkill(item.skill_id, nextChecked === true)}
                                  aria-label={`选择 ${item.skill_name}`}
                                />
                                <span className="min-w-0 space-y-1">
                                  <span className="block truncate text-sm font-medium text-foreground">{item.skill_name}</span>
                                  <span className="block text-badge text-muted-foreground">
                                    {item.capability_type || item.applicable_review_type}
                                  </span>
                                </span>
                              </label>
                            );
                          })}
                        </div>
                      )}
                    </div>
                    ) : null}

                    {ruleScopeCard}
                    {kbScopeCard}
                    {dataSourceCard}

                    {!supportsInlineCaseInput ? (
                      <>
                        <div className="space-y-2">
                          <Label htmlFor="case-id">已有 Case ID</Label>
                          <Input
                            id="case-id"
                            data-testid="case-id-input"
                            value={caseId}
                            placeholder="可选，例如已有病例的 case_id"
                            onChange={(event) => setCaseId(event.target.value)}
                          />
                        </div>

                    <div className="space-y-2">
                      <Label htmlFor="case-files">病例文件</Label>
                      <Input
                        id="case-files"
                        data-testid="case-file-input"
                        type="file"
                        accept={uploadAcceptAttr}
                        multiple={!isTableBatchLaunch || !maxFilesPerRun || maxFilesPerRun > 1}
                        disabled={hasExistingCase}
                        onChange={handleFileChange}
                      />
                      {uploadedFileNames.length > 0 ? (
                        <p className="text-xs leading-5 text-muted-foreground">
                          已选择 {uploadedFileNames.join("、")}
                        </p>
                      ) : null}
                    </div>

                    <div className="grid gap-4 md:grid-cols-2">
                      <div className="space-y-2">
                        <Label htmlFor="case-name">病例名称</Label>
                        <Input
                          id="case-name"
                          value={caseName}
                          disabled={hasExistingCase}
                          onChange={(event) => setCaseName(event.target.value)}
                        />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="patient-id-masked">患者标识</Label>
                        <Input
                          id="patient-id-masked"
                          value={patientIdMasked}
                          placeholder="如 CASE-001"
                          disabled={hasExistingCase}
                          onChange={(event) => setPatientIdMasked(event.target.value)}
                        />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="source-type">来源类型</Label>
                        <Select
                          value={sourceType}
                          disabled={hasExistingCase}
                          onValueChange={setSourceType}
                        >
                          <SelectTrigger id="source-type">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="inpatient">住院</SelectItem>
                            <SelectItem value="outpatient">门诊</SelectItem>
                            <SelectItem value="other">其他</SelectItem>
                          </SelectContent>
                        </Select>
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor="visit-date">就诊日期</Label>
                        <Input
                          id="visit-date"
                          type="date"
                          value={visitDate}
                          disabled={hasExistingCase}
                          onChange={(event) => setVisitDate(event.target.value)}
                        />
                      </div>
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="chief-complaint">主诉</Label>
                      <Input
                        id="chief-complaint"
                        value={chiefComplaint}
                        disabled={hasExistingCase}
                        onChange={(event) => setChiefComplaint(event.target.value)}
                      />
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="known-allergies">已知过敏</Label>
                      <Input
                        id="known-allergies"
                        value={knownAllergies}
                        disabled={hasExistingCase}
                        onChange={(event) => setKnownAllergies(event.target.value)}
                      />
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="comorbidities">合并症</Label>
                      <Textarea
                        id="comorbidities"
                        value={comorbiditiesText}
                        disabled={hasExistingCase}
                        placeholder="支持逗号或换行分隔"
                        onChange={(event) => setComorbiditiesText(event.target.value)}
                      />
                    </div>

                    <div className="space-y-2">
                      <Label htmlFor="manual-notes">补充说明</Label>
                      <Textarea
                        id="manual-notes"
                        value={manualNotes}
                        disabled={hasExistingCase}
                        placeholder="可补充背景、风险点或运行备注"
                        onChange={(event) => setManualNotes(event.target.value)}
                      />
                    </div>
                    </>
                    ) : null}
                  </>
                )}

                <div className="flex flex-wrap items-center gap-3 pt-2">
                  <Button
                    data-testid="create-run-button"
                    onClick={handleSubmit}
                    disabled={submitting || Boolean(createRunBlockedMessage) ||
                      [...generalFields, ...workflowFields].some((field) =>
                        (field.type === 'encounter' || field.type === 'list<encounter>') && recordReadiness[field.key] !== true)}
                  >
                    {submitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
                    {isWorkflowRun ? "运行流程" : "创建运行"}
                  </Button>
                  <Button variant="outline" onClick={() => void loadConfig()} disabled={submitting}>
                    <RefreshCw className="mr-2 h-4 w-4" />
                    重新加载配置
                  </Button>
                </div>
                {createRunBlockedMessage ? (
                  <p className="text-xs leading-5 text-warning-fg">
                    {createRunBlockedMessage}
                  </p>
                ) : null}
              </CardContent>
            </Card>
          </div>


        </div>
      </Main>
    </>
  );
}
