"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type ChangeEvent, useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import {
  ApiRequestError,
  type KbBinding,
  type RuleCollectionOption,
  type SkillItem,
  type SkillDataTable,
  type SkillRunConfigV2,
  type SkillRunDetail,
  type SkillRunEvent,
  createUnifiedSkillRun,
  getSkillRunConfigV2,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunEvents,
  listSkillBindings,
  listSkillDataTables,
  listSkills,
  listRuleCollections,
  uploadFiles,
} from "@/lib/api";
import type { FieldSchema } from "@/components/skill-editor/types";
import {
  filterRuleCollectionsForSkill,
  pruneSelectedRuleCollectionIds,
} from "./ruleCollectionFilters";
import { Checkbox } from "@/components/ui/checkbox";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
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
import { AlertTriangle, FileText, Loader2, RefreshCw, Shield, Upload } from "lucide-react";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { PilotStatusBanner, isTableBatchPilotReport, isTableBatchPilotSchema } from "@/components/PilotStatusBanner";
import { RunReportTableBatch } from "@/components/RunReportTableBatch";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { CheckpointOutcomesPanel, type CheckpointOutcome, type OutcomeSummary } from "@/components/observation/CheckpointOutcomesPanel";
import { SkillRunsMaintenanceNotice, useSkillRunsMaintenanceStatus } from "./SkillRunsMaintenanceNotice";
import {
  getSkillRunEventStatusMeta,
  getSkillRunStatusMeta,
  isTerminalSkillRunStatus,
} from "./skillRunStatus";

type GeneralInputValue = string | boolean;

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
    if (field.type === "switch") {
      defaults[field.key] = Boolean(field.defaultValue);
      continue;
    }
    defaults[field.key] = String(field.defaultValue ?? "");
  }
  return defaults;
}

function isGeneralInputFilled(value: GeneralInputValue | undefined): boolean {
  if (typeof value === "boolean") {
    return true;
  }
  return Boolean(String(value ?? "").trim());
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

function statusBadgeVariant(
  status?: string | null,
): "secondary" | "success" | "warning" | "danger" | "info" | "outline" {
  switch (status) {
    case "success":
    case "ready":
      return "success";
    case "failed":
      return "danger";
    case "blocked":
    case "partial":
      return "warning";
    case "running":
      return "info";
    case "queued":
    case "skipped":
      return "secondary";
    default:
      return "outline";
  }
}

function outcomeBadgeVariant(
  outcome?: string | null,
): "secondary" | "success" | "warning" | "danger" | "info" | "outline" {
  switch (outcome) {
    case "normal":
      return "success";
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

export function UnifiedSkillRunPage({ skillId }: { skillId: string }): JSX.Element {
  const router = useRouter();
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
  const [ruleCollections, setRuleCollections] = useState<RuleCollectionOption[]>([]);
  const [ruleCollectionsLoading, setRuleCollectionsLoading] = useState(false);
  const [ruleCollectionsError, setRuleCollectionsError] = useState<string | null>(null);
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
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<SkillRunDetail | null>(null);
  const [runEvents, setRunEvents] = useState<SkillRunEvent[]>([]);
  const [refreshTick, setRefreshTick] = useState(0);
  const maintenanceStatus = useSkillRunsMaintenanceStatus();
  const runStatusMeta = getSkillRunStatusMeta(runDetail?.status);

  const generalFields = useMemo(() => parseInputFields(config?.input_schema), [config?.input_schema]);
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
  const maxFilesPerRun = asPositiveNumber(launchContract.max_files_per_run);
  const maxFileSizeMb = asPositiveNumber(launchContract.max_file_size_mb);
  const uploadAcceptAttr = acceptsFileTypes.length > 0
    ? acceptsFileTypes.map((item) => `.${item}`).join(",")
    : undefined;
  const needsRuleSelector = config?.skill_scope === "case" && (
    Boolean(runContract.needs_rule_selector) || Boolean(launchContract.needs_rule_assets)
  );
  const needsKbSelector = config?.skill_scope === "case" && (
    Boolean(runContract.needs_kb_selector) || Boolean(launchContract.needs_kb_docs)
  );
  const needsDataSource = config?.skill_scope === "case" && Boolean(runContract.needs_data_source);
  const ruleScopeKey = config?.capability_family || config?.capability_type || null;
  const supportsRuleScope = Boolean(ruleScopeKey) && (
    config?.skill_scope === "general"
      ? true
      : (needsRuleSelector || requiredAssets.includes("rule_assets"))
  );
  const supportsKbScope = Boolean(config) && (
    config?.skill_scope === "general"
      ? true
      : (needsKbSelector || requiredAssets.includes("reference_kb"))
  );
  const supportsDataSourceScope = Boolean(config) && (
    config?.skill_scope === "general"
      ? true
      : (needsDataSource || requiredAssets.includes("data_source"))
  );
  const hasExistingCase = Boolean(caseId.trim());
  const uploadedFileNames = useMemo(() => selectedFiles.map((file) => file.name), [selectedFiles]);
  const missingGeneralFields = useMemo(
    () => generalFields.filter((field) => field.required && !isGeneralInputFilled(generalInputs[field.key])),
    [generalFields, generalInputs],
  );
  const matchingRuleCollections = useMemo(
    () => filterRuleCollectionsForSkill(ruleCollections, {
      capabilityFamily: config?.capability_family,
      capabilityType: config?.capability_type,
    }),
    [config?.capability_family, config?.capability_type, ruleCollections],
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

  const loadConfig = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const v2 = await getSkillRunConfigV2(skillId);
      setConfig(v2);
      const defaults = buildGeneralDefaults(parseInputFields(v2.input_schema));
      setGeneralInputs(defaults);
      setGeneralFallbackText("");
      setRunDetail(null);
      setRunEvents([]);
      setActiveRunId(null);
      setSelectedFiles([]);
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
  }, [skillId]);

  useEffect(() => {
    void loadConfig();
  }, [loadConfig]);

  useEffect(() => {
    if (!supportsRuleScope) {
      setRuleCollections([]);
      setRuleCollectionsError(null);
      setRuleCollectionsLoading(false);
      setSelectedRuleCollectionIds([]);
      return;
    }

    let cancelled = false;
    const loadRuleCollections = async () => {
      setRuleCollectionsLoading(true);
      setRuleCollectionsError(null);
      try {
        const items = await listRuleCollections();
        if (cancelled) {
          return;
        }
        setRuleCollections(items);
      } catch (error) {
        if (cancelled) {
          return;
        }
        setRuleCollections([]);
        setRuleCollectionsError(error instanceof Error ? error.message : "加载规则集失败");
      } finally {
        if (!cancelled) {
          setRuleCollectionsLoading(false);
        }
      }
    };

    void loadRuleCollections();
    return () => {
      cancelled = true;
    };
  }, [supportsRuleScope]);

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
        setCaseSkillOptionsError(error instanceof Error ? error.message : "加载可组合技能失败");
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

    const poll = async () => {
      try {
        const [detail, eventsResponse] = await Promise.all([
          getUnifiedSkillRunDetail(activeRunId),
          getUnifiedSkillRunEvents(activeRunId),
        ]);
        if (cancelled) {
          return;
        }
        setRunDetail(detail);
        setRunEvents(eventsResponse.items ?? []);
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

  const buildGeneralPayload = useCallback(async () => {
    if (missingGeneralFields.length > 0) {
      throw new Error(
        `请先填写必填项：${missingGeneralFields.map((field) => field.label || field.key).join("、")}`,
      );
    }

    const normalizedInputs: Record<string, unknown> = {};
    for (const field of generalFields) {
      const rawValue = generalInputs[field.key];
      if (field.type === "switch") {
        normalizedInputs[field.key] = Boolean(rawValue);
        continue;
      }
      const value = String(rawValue ?? "").trim();
      if (value) {
        normalizedInputs[field.key] = value;
      }
    }

    if (Object.keys(normalizedInputs).length === 0 && !generalFallbackText.trim()) {
      throw new Error("请先填写本次 general skill 的输入内容");
    }

    validateFilesForLaunchContract(selectedFiles);
    const uploadedFileIds = selectedFiles.length > 0 ? await uploadFiles(selectedFiles) : [];

    return {
      skill_id: skillId,
      input_files: uploadedFileIds,
      general_input: Object.keys(normalizedInputs).length > 0 ? normalizedInputs : undefined,
      input_text: Object.keys(normalizedInputs).length === 0 ? generalFallbackText.trim() : undefined,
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
        safe_mode: safeMode,
        options: {},
      },
    };
  }, [generalFallbackText, generalFields, generalInputs, missingGeneralFields, safeMode, selectedFiles, selectedKbCollectionIds, selectedKbDocIds, selectedRuleCollectionIds, selectedRuleIds, selectedTableIds, skillId, validateFilesForLaunchContract]);

  const buildCasePayload = useCallback(async () => {
    if (!hasExistingCase && selectedFiles.length === 0) {
      throw new Error("case skill 需要填写已有 case_id，或先上传至少一个病例文件");
    }
    if (!hasExistingCase) {
      validateFilesForLaunchContract(selectedFiles);
    }

    const uploadedFileIds = !hasExistingCase && selectedFiles.length > 0
      ? await uploadFiles(selectedFiles)
      : [];

    return {
      skill_id: skillId,
      skill_ids: selectedCompanionSkillIds,
      case_id: hasExistingCase ? caseId.trim() : undefined,
      input_files: !hasExistingCase ? uploadedFileIds : undefined,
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
        },
      },
    };
  }, [
    caseId,
    caseName,
    chiefComplaint,
    comorbiditiesText,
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
    sourceType,
    validateFilesForLaunchContract,
    visitDate,
  ]);

  const handleSubmit = useCallback(async () => {
    if (!config) {
      return;
    }

    setSubmitting(true);
    try {
      const payload = config.skill_scope === "general"
        ? await buildGeneralPayload()
        : await buildCasePayload();

      const result = await createUnifiedSkillRun(payload);
      setActiveRunId(result.run_id);
      setRunDetail(null);
      setRunEvents([]);
      setRefreshTick((current) => current + 1);
      toast.success(config.skill_scope === "case" ? "病例运行已创建" : "通用任务已提交");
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
  }, [buildCasePayload, buildGeneralPayload, config, router]);

  const refreshRun = useCallback(() => {
    if (!activeRunId) {
      return;
    }
    setRefreshTick((current) => current + 1);
  }, [activeRunId]);

  const ruleScopeCard = supportsRuleScope ? (
    <div className="space-y-2 rounded-[12px] border border-border-faint bg-secondary px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm font-medium">规则范围选择</div>
          <Badge variant="secondary">{selectedRuleCollectionIds.length} 个规则集</Badge>
          <Badge variant="secondary">{selectedRuleIds.length} 个显式 rule_id</Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">
          {config?.skill_scope === "case"
            ? "可选填。若不选，后端会按当前 skill 的默认规则解析逻辑兜底；如果同时填写 rule_id，后端会优先按显式 rule_id 收窄。"
            : "可选填。用于把当前 general 运行收窄到指定规则集或指定 rule_id，便于 deep_agent / 精确引用链只加载本次需要的规则。"}
        </p>
      </div>

      {ruleCollectionsLoading ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载规则集中...
        </div>
      ) : ruleCollectionsError ? (
        <p className="text-sm text-destructive">{ruleCollectionsError}</p>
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
                className="flex cursor-pointer items-start gap-3 rounded-xl border border-border-faint bg-background px-3 py-3"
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
        <Label htmlFor="rule-ids-input">显式 Rule IDs</Label>
        <Textarea
          id="rule-ids-input"
          value={ruleIdsText}
          onChange={(event) => setRuleIdsText(event.target.value)}
          placeholder="可选，按逗号/空格/换行输入 rule_id，例如 rule-1, rule-2"
          rows={3}
        />
        <p className="text-xs leading-5 text-muted-foreground">
          适合在 collection 太大时做精确收窄。留空表示不指定。
        </p>
      </div>
    </div>
  ) : null;

  const kbScopeCard = supportsKbScope ? (
    <div className="space-y-2 rounded-[12px] border border-border-faint bg-secondary px-4 py-4">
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
          当前没有可读的 skill 绑定知识库文档。
        </p>
      ) : (
        <>
          {selectableKbCollections.length > 0 ? (
            <div className="space-y-2">
              <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">目录范围</div>
              <div className="space-y-2">
                {selectableKbCollections.map((collection) => {
                  const checked = selectedKbCollectionIds.includes(collection.collectionId);
                  const id = `kb-collection-${collection.collectionId}`;
                  return (
                    <label
                      key={collection.collectionId}
                      htmlFor={id}
                      className="flex cursor-pointer items-start gap-3 rounded-xl border border-border-faint bg-background px-3 py-3"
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
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">文档范围</div>
            <div className="space-y-2">
              {selectableKbBindings.map((binding) => {
                const checked = selectedKbDocIds.includes(binding.doc_id);
                const id = `kb-doc-${binding.doc_id}`;
                return (
                  <label
                    key={binding.binding_id}
                    htmlFor={id}
                    className="flex cursor-pointer items-start gap-3 rounded-xl border border-border-faint bg-background px-3 py-3"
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
    <div className="space-y-2 rounded-[12px] border border-border-faint bg-secondary px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <div className="text-sm font-medium">数据表范围</div>
          <Badge variant="secondary">
            已选 {selectedTableIds.length} / {dataTables.length}
          </Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">
          默认会使用该 skill 当前启用的全部数据表；勾选后可按 table 精确收窄。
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
          当前 skill 还没有启用的数据表。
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
                className="flex cursor-pointer items-start gap-3 rounded-xl border border-border-faint bg-background px-3 py-3"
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
            <Skeleton className="h-28 w-full rounded-[12px]" />
            <div className="grid gap-6 lg:grid-cols-[1.1fr_0.9fr]">
              <Skeleton className="h-[420px] w-full rounded-[12px]" />
              <Skeleton className="h-[420px] w-full rounded-[12px]" />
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
  const needsCase = launchContract.runner_scope === "case" || Boolean(runContract.needs_case);
  const supportsCaseUpload = Boolean(runContract.supports_case_upload)
    || (launchContract.runner_scope === "case" && acceptsFileTypes.length > 0);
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
  const runPrefersWorkspace = config.preferred_entry_shell === "chat";

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-6" data-testid="unified-skill-run-page">
          <SkillRunsMaintenanceNotice status={maintenanceStatus} />
          <section className="rounded-[12px] border border-border-faint bg-white px-6 py-6">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={config.skill_scope === "case" ? "warning" : "info"}
                    data-testid="skill-scope-badge"
                  >
                    {config.skill_scope === "case" ? "Case Runner" : "General Runner"}
                  </Badge>
                  {config.capability_family ? (
                    <Badge variant="outline">{config.capability_family}</Badge>
                  ) : config.capability_type ? (
                    <Badge variant="outline">{config.capability_type}</Badge>
                  ) : null}
                  {config.selected_version_label ? (
                    <Badge variant="outline">版本 {config.selected_version_label}</Badge>
                  ) : null}
                  {canonicalBadges.map((badge) => (
                    <Badge key={badge} variant="outline">
                      {badge}
                    </Badge>
                  ))}
                  {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
                </div>
                <div>
                  <h1 className="text-2xl font-semibold tracking-tight">{config.skill_name}</h1>
                  <p className="mt-1 text-sm text-muted-foreground">
                    {config.skill_code} · 统一入口走 `run-config-v2` + `/skill-runs`
                  </p>
                </div>
                <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                  这页先做 `V1.5` 的最小前端闭环：按新真源读取运行配置，用统一入口创建 run，并在页内轮询状态与结果。
                </p>
                {runPrefersWorkspace ? (
                  <div className="flex flex-wrap items-center gap-3 rounded-[12px] border border-border-faint bg-secondary px-4 py-3 text-caption text-muted-foreground">
                    <span>当前 Skill 的正式入口是对话壳，统一运行页保留为调试/兼容入口。</span>
                    <Link href={`/skills/${skillId}/chat`}>
                      <Button size="sm" variant="outline">
                        打开对话入口
                      </Button>
                    </Link>
                  </div>
                ) : null}
                {isTableBatchPilot ? <PilotStatusBanner /> : null}
              </div>
              <div className="min-w-[240px] rounded-[12px] border border-border-faint bg-secondary px-4 py-4">
                <div className="text-sm font-medium">运行契约摘要</div>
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
                    <Badge variant={needsDataSource ? "info" : "secondary"}>
                      {needsDataSource ? "是" : "否"}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>启动模式</span>
                    <Badge variant="outline">{config.launch_contract?.mode ?? "job"}</Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>结果视图</span>
                    <Badge variant="outline">{config.launch_contract?.result_surface ?? "review_detail"}</Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>文件类型</span>
                    <Badge variant="outline">
                      {acceptsFileTypes.length > 0 ? acceptsFileTypes.join(", ") : "-"}
                    </Badge>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span>输出对象</span>
                    <Badge variant="outline">
                      {(config.output_object_types ?? []).join(", ") || "-"}
                    </Badge>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <div className="grid gap-6 lg:grid-cols-[1.05fr_0.95fr]">
            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle>资源与配置</CardTitle>
                <CardDescription>
                  展示从 `skill_config_json` 解析出的最小运行约束，不把 `V1.5` 的 derived views 下沉到公共真源。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-6">
                <div className="space-y-2">
                  <Label>必需病例视图</Label>
                  {listLabel(requiredCaseViews, "当前版本没有声明 required_case_views")}
                </div>

                <div className="space-y-2">
                  <Label>必需资源</Label>
                  {listLabel(requiredAssets, "当前版本没有声明 required_assets")}
                </div>

                <div className="space-y-2">
                  <Label>可选草案视图</Label>
                  {listLabel(optionalDerivedViews, "当前版本没有开启 optional derived views")}
                </div>

                {pipelineSteps.length > 0 ? (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-3">
                      <Label className="m-0">Pipeline</Label>
                      <Badge variant={pipelinePlanStatus === "valid" ? "success" : "warning"}>
                        {pipelinePlanStatus || "unknown"}
                      </Badge>
                    </div>
                    <div className="grid gap-2">
                      {pipelineSteps.map((step) => (
                        <div
                          key={`${step.sequenceNo}:${step.step}`}
                          className="flex min-h-9 items-center justify-between gap-3 rounded-[8px] border border-border-faint px-3 py-2"
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="w-6 shrink-0 text-xs tabular-nums text-muted-foreground">
                              {step.sequenceNo + 1}
                            </span>
                            <span className="truncate font-mono text-xs">{step.step}</span>
                          </div>
                          <Badge variant={step.scope === "shared" ? "secondary" : "outline"}>
                            {step.scope}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                <div className="space-y-3 rounded-[12px] border border-border-faint bg-secondary p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Label className="m-0">来源 Package</Label>
                    {config.package_id ? (
                      <>
                        <Badge variant="secondary" className="font-mono text-[10px]">
                          {config.package_id}
                        </Badge>
                        {packageSource ? <Badge variant="outline">{packageSource}</Badge> : null}
                        {config.package_pack_format ? (
                          <Badge variant="outline">{config.package_pack_format}</Badge>
                        ) : null}
                        {config.package_import_status ? (
                          <Badge variant="outline">{config.package_import_status}</Badge>
                        ) : null}
                      </>
                    ) : null}
                  </div>
                  {config.package_id ? (
                    <div className="space-y-1 text-sm text-muted-foreground">
                      <div>{packageLocation || "当前版本已关联 package，但未记录 repo/path 摘要。"}</div>
                      {config.package_source_branch ? (
                        <div>分支：{config.package_source_branch}</div>
                      ) : null}
                      {config.package_source_ref ? (
                        <div className="break-all">来源引用：{config.package_source_ref}</div>
                      ) : null}
                    </div>
                  ) : (
                    <div className="text-sm text-muted-foreground">
                      当前版本没有绑定 package，说明它不是通过 Track A package substrate materialize 的版本。
                    </div>
                  )}
                </div>

                <div className="space-y-2">
                  <Label>输出 Schema</Label>
                  <pre className="max-h-[260px] overflow-auto rounded-[12px] border border-border-faint bg-secondary p-4 text-xs leading-6 text-muted-foreground">
                    {formatJson(config.output_schema_json) || "{}"}
                  </pre>
                </div>
              </CardContent>
            </Card>

            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle>发起运行</CardTitle>
                <CardDescription>
                  {config.skill_scope === "case"
                    ? "支持已有 case_id 复用，或上传新病例文件创建 case run。"
                    : "直接按 `run-config-v2` 的 input schema 渲染 general 输入表单，并通过统一 `/skill-runs` 提交。"}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5">
                {config.skill_scope === "general" ? (
                  <>
                    {generalFields.length > 0 ? (
                      <div className="grid gap-4 md:grid-cols-2" data-testid="general-input-fields">
                        {generalFields.map((field) => (
                          <div
                            key={field.key}
                            className={field.span === 2 ? "space-y-2 md:col-span-2" : "space-y-2"}
                          >
                            <Label htmlFor={field.key}>
                              {field.label}
                              {field.required ? " *" : ""}
                            </Label>
                            {field.type === "textarea" ? (
                              <Textarea
                                id={field.key}
                                value={String(generalInputs[field.key] ?? "")}
                                placeholder={field.placeholder || ""}
                                onChange={(event) => updateGeneralInput(field, event.target.value)}
                              />
                            ) : field.type === "select" ? (
                              <Select
                                value={String(generalInputs[field.key] ?? "")}
                                onValueChange={(value) => updateGeneralInput(field, value)}
                              >
                                <SelectTrigger id={field.key}>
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
                              <div className="flex min-h-10 items-center rounded-xl border border-border-faint px-3">
                                <Switch
                                  checked={Boolean(generalInputs[field.key])}
                                  onCheckedChange={(checked) => updateGeneralInput(field, checked)}
                                />
                              </div>
                            ) : (
                              <Input
                                id={field.key}
                                type={field.type === "date" ? "date" : field.type === "number" ? "number" : "text"}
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
                    ) : (
                      <div className="space-y-2" data-testid="general-fallback-input">
                        <Label htmlFor="general-input-text">输入内容</Label>
                        <Textarea
                          id="general-input-text"
                          value={generalFallbackText}
                          placeholder="输入本次 general skill 的查询或任务描述"
                          onChange={(event) => setGeneralFallbackText(event.target.value)}
                        />
                      </div>
                    )}

                    <div className="space-y-2">
                      <Label htmlFor="general-files">附加文件</Label>
                      <Input
                        id="general-files"
                        type="file"
                        accept={uploadAcceptAttr}
                        multiple={!isTableBatchLaunch || !maxFilesPerRun || maxFilesPerRun > 1}
                        onChange={handleFileChange}
                      />
                      {uploadedFileNames.length > 0 ? (
                        <p className="text-xs leading-5 text-muted-foreground">
                          已选择 {uploadedFileNames.join("、")}
                        </p>
                      ) : null}
                    </div>

                    {ruleScopeCard}
                    {kbScopeCard}
                    {dataSourceCard}

                    <div className="flex items-center justify-between rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                      <div className="space-y-1">
                        <div className="flex items-center gap-2 text-sm font-medium">
                          <Shield className="h-4 w-4" />
                          安全模式
                        </div>
                        <p className="text-xs leading-5 text-muted-foreground">
                          只影响 general path，用来避免需要代码执行能力的深代理运行。
                        </p>
                      </div>
                      <Switch checked={safeMode} onCheckedChange={setSafeMode} />
                    </div>
                  </>
                ) : (
                  <>
                    <Alert data-testid="case-run-alert">
                      <AlertDescription>
                        如果填写 `case_id`，本次会复用已有病例；如果留空，则会用下方文件与病例信息创建新的 case run。
                      </AlertDescription>
                    </Alert>

                    <div className="space-y-3 rounded-[12px] border border-border-faint bg-secondary px-4 py-4">
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                        <div>
                          <div className="text-sm font-medium text-foreground">组合运行技能</div>
                          <p className="mt-1 text-xs leading-5 text-muted-foreground">
                            当前 skill 会作为主 skill 运行；可额外选择同一病例上串行执行的 case skill。
                          </p>
                        </div>
                        <Badge variant="outline">{1 + selectedCompanionSkillIds.length} 个 skill</Badge>
                      </div>

                      <div className="rounded-lg border border-border-faint bg-card px-3 py-2">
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
                        <div className="rounded-lg border border-dashed border-border-faint bg-card px-4 py-5 text-center text-sm text-muted-foreground">
                          暂无其他可组合 case skill
                        </div>
                      ) : (
                        <div className="grid gap-2 md:grid-cols-2">
                          {caseSkillOptions.map((item) => {
                            const checked = selectedCompanionSkillIds.includes(item.skill_id);
                            return (
                              <label
                                key={item.skill_id}
                                className="flex cursor-pointer items-start gap-3 rounded-lg border border-border-faint bg-card px-3 py-3 transition-colors hover:bg-secondary"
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

                    {ruleScopeCard}
                    {kbScopeCard}
                    {dataSourceCard}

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
                )}

                <div className="flex flex-wrap items-center gap-3 pt-2">
                  <Button
                    data-testid="create-run-button"
                    onClick={handleSubmit}
                    disabled={submitting || maintenanceStatus?.create_accept === false}
                  >
                    {submitting ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Upload className="mr-2 h-4 w-4" />}
                    创建运行
                  </Button>
                  <Button variant="outline" onClick={() => void loadConfig()} disabled={submitting}>
                    <RefreshCw className="mr-2 h-4 w-4" />
                    重新加载配置
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>

          {activeRunId ? (
            <Card className="rounded-[12px] border-border-faint" data-testid="skill-run-status-card">
              <CardHeader>
                <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                  <div className="space-y-2">
                    <CardTitle>运行状态</CardTitle>
                    <CardDescription>
                      run_id: <span className="font-mono text-xs">{activeRunId}</span>
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={runStatusMeta.badge} data-testid="skill-run-status-badge">
                      {runStatusMeta.label}
                    </Badge>
                    <Link href={`/skill-runs/${activeRunId}`} data-testid="open-review-detail-link">
                      <Button variant="outline" size="sm">
                        <FileText className="mr-2 h-4 w-4" />
                        {runDetail?.runner_scope === "case" ? "打开运行详情" : "查看详情"}
                      </Button>
                    </Link>
                    <Button variant="outline" size="sm" onClick={refreshRun}>
                      <RefreshCw className="mr-2 h-4 w-4" />
                      刷新
                    </Button>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-6">
                <div className="grid gap-4 md:grid-cols-4">
                  <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-xs text-muted-foreground">创建时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.created_at)}</div>
                  </div>
                  <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-xs text-muted-foreground">开始时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.started_at)}</div>
                  </div>
                  <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-xs text-muted-foreground">结束时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.ended_at)}</div>
                  </div>
                  <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-xs text-muted-foreground">耗时</div>
                    <div className="mt-1 text-sm font-medium">{formatDuration(runDetail?.duration_ms)}</div>
                  </div>
                </div>

                {runDetail?.error ? (
                  <Alert variant="destructive">
                    <AlertDescription>
                      {runDetail.error_stage ? `${runDetail.error_stage}: ` : ""}
                      {runDetail.error}
                    </AlertDescription>
                  </Alert>
                ) : null}

                {runDetail?.runner_scope === "case" && (caseOverallSummary || caseFinalOutcome || caseOverallRisk) ? (
                  <div className="space-y-3">
                    <Label>病例结论总览</Label>
                    <div className="grid gap-4 md:grid-cols-3">
                      <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                        <div className="text-xs text-muted-foreground">最终结论</div>
                        <div className="mt-2">
                          <Badge variant={outcomeBadgeVariant(caseFinalOutcome)}>
                            {outcomeLabel(caseFinalOutcome)}
                          </Badge>
                        </div>
                      </div>
                      <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3">
                        <div className="text-xs text-muted-foreground">总体风险</div>
                        <div className="mt-2">
                          <Badge variant={riskBadgeVariant(caseOverallRisk)}>
                            {caseOverallRisk || "-"}
                          </Badge>
                        </div>
                      </div>
                      <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3 md:col-span-1">
                        <div className="text-xs text-muted-foreground">平台文档输出</div>
                        <div className="mt-1 text-sm font-medium">{platformDocumentOutputs.length} 个</div>
                      </div>
                    </div>
                    {caseOverallSummary ? (
                      <div className="rounded-[12px] border border-border-faint bg-background px-4 py-4 text-sm leading-6 text-muted-foreground">
                        {caseOverallSummary}
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {runDetail?.runner_scope === "general" && hasGeneralOutput ? (
                  <div className="space-y-2">
                    <Label>输出结果</Label>
                    <pre className="max-h-[360px] overflow-auto rounded-[12px] border border-border-faint bg-secondary p-4 text-sm leading-6">
                      {formatJson(generalOutput)}
                    </pre>
                  </div>
                ) : null}

                {generalArtifacts.length > 0 ? (
                  <div className="space-y-2">
                    <Label>输出产物</Label>
                    <div className="grid gap-3 md:grid-cols-2">
                      {generalArtifacts.map((artifact, index) => (
                        <div
                          key={`${artifact.name || "artifact"}-${index}`}
                          className="rounded-[12px] border border-border-faint bg-secondary px-4 py-3 text-sm"
                        >
                          <div className="font-medium">{String(artifact.name || "artifact")}</div>
                          <div className="mt-1 text-xs text-muted-foreground">
                            {String(artifact.path || "-")}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}

                {generalWarnings.length > 0 ? (
                  <div className="space-y-2">
                    <Label>运行警告</Label>
                    <div className="space-y-2">
                      {generalWarnings.map((warning, index) => (
                        <Alert key={`${warning}-${index}`}>
                          <AlertDescription>{warning}</AlertDescription>
                        </Alert>
                      ))}
                    </div>
                  </div>
                ) : null}

                {workflowTrace.length > 0 ? (
                  <WorkflowTracePanel trace={workflowTrace} mode="detail" defaultOpen />
                ) : null}

                {unitOutcomes && unitOutcomes.length > 0 ? (
                  <div className="space-y-2">
                    <Label>执行明细</Label>
                    <CheckpointOutcomesPanel
                      outcomes={unitOutcomes}
                      summary={outcomeSummary}
                      llmEvents={llmEvents as Array<Record<string, unknown>>}
                    />
                  </div>
                ) : null}

                {runTrace ? (
                  <div className="space-y-3">
                    <Label>统一 Trace / Observability</Label>
                    <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-4 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline">{traceVersion || "trace"}</Badge>
                        {typeof runTrace.run_type === "string" ? (
                          <Badge variant="outline">{runTrace.run_type}</Badge>
                        ) : null}
                        {typeof runTrace.runtime_mode === "string" ? (
                          <Badge variant="outline">{runTrace.runtime_mode}</Badge>
                        ) : null}
                        {traceSteps.length > 0 ? (
                          <Badge variant="secondary">{traceSteps.length} steps</Badge>
                        ) : null}
                        {retrievalTrace.length > 0 ? (
                          <Badge variant="secondary">{retrievalTrace.length} retrieval traces</Badge>
                        ) : null}
                        {llmEvents.length > 0 ? (
                          <Badge variant="secondary">{llmEvents.length} llm events</Badge>
                        ) : null}
                        {traceWarnings.length > 0 ? (
                          <Badge variant="warning">{traceWarnings.length} warnings</Badge>
                        ) : null}
                        {traceErrors.length > 0 ? (
                          <Badge variant="danger">{traceErrors.length} errors</Badge>
                        ) : null}
                      </div>
                      {traceFlags ? (
                        <div className="mt-3 flex flex-wrap gap-2">
                          {Object.entries(traceFlags).map(([key, value]) => (
                            <Badge key={key} variant="outline">
                              {key}:{String(value)}
                            </Badge>
                          ))}
                        </div>
                      ) : null}
                      <pre className="mt-3 max-h-[320px] overflow-auto rounded-[12px] border border-border-faint bg-secondary p-4 text-xs leading-6 text-muted-foreground">
                        {formatJson(runTrace)}
                      </pre>
                    </div>
                  </div>
                ) : null}

                {runDetail?.runner_scope === "case" && platformDocumentOutputs.length > 0 ? (
                  <div className="space-y-3">
                    <Label>平台文档输出</Label>
                    <div className="space-y-3">
                      {platformDocumentOutputs.map((doc, index) => {
                        const output = asRecord(doc.output);
                        const sections = asRecordArray(output.sections);
                        const keyPoints = asStringArray(output.key_points);
                        const safetyWarnings = asStringArray(output.safety_warnings);
                        const sourceQuotes = asStringArray(output.source_quotes);
                        const errorMessage = typeof doc.error === "string" ? doc.error : "";
                        const unitType = typeof doc.unit_type === "string" ? doc.unit_type : "summary";
                        return (
                          <div
                            key={`platform-doc-${index}`}
                            className="rounded-[12px] border border-border-faint bg-background px-4 py-4"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <div className="text-sm font-medium">
                                {String(doc.unit_name || output.title || `文档输出 ${index + 1}`)}
                              </div>
                              <Badge variant="outline">{unitType}</Badge>
                              {errorMessage ? <Badge variant="warning">校验未通过</Badge> : <Badge variant="success">已生成</Badge>}
                            </div>
                            {typeof output.title === "string" && output.title ? (
                              <p className="mt-2 text-sm text-muted-foreground">{output.title}</p>
                            ) : null}
                            {typeof output.summary === "string" && output.summary ? (
                              <div className="mt-3 rounded-xl border border-border-faint bg-secondary px-3 py-3 text-sm leading-6 text-muted-foreground">
                                {output.summary}
                              </div>
                            ) : null}
                            {typeof output.body === "string" && output.body ? (
                              <div className="mt-3 rounded-xl border border-border-faint bg-secondary px-3 py-3 text-sm leading-6 text-muted-foreground">
                                {output.body}
                              </div>
                            ) : null}
                            {sections.length > 0 ? (
                              <div className="mt-3 space-y-3">
                                {sections.map((section, sectionIndex) => (
                                  <div
                                    key={`platform-doc-${index}-section-${sectionIndex}`}
                                    className="rounded-xl border border-border-faint bg-secondary px-3 py-3"
                                  >
                                    <div className="text-sm font-medium">
                                      {String(section.heading || `章节 ${sectionIndex + 1}`)}
                                    </div>
                                    {typeof section.content === "string" && section.content ? (
                                      <p className="mt-2 text-sm leading-6 text-muted-foreground">{section.content}</p>
                                    ) : null}
                                    {typeof section.evidence_quote === "string" && section.evidence_quote ? (
                                      <div className="mt-2 rounded-lg border border-border-faint bg-secondary px-3 py-2 text-badge leading-5 text-muted-foreground">
                                        病历原文：{section.evidence_quote}
                                      </div>
                                    ) : null}
                                  </div>
                                ))}
                              </div>
                            ) : null}
                            {keyPoints.length > 0 ? (
                              <div className="mt-3 space-y-2">
                                <div className="text-xs font-medium text-muted-foreground">关键要点</div>
                                <div className="space-y-2">
                                  {keyPoints.map((point, pointIndex) => (
                                    <div
                                      key={`platform-doc-${index}-point-${pointIndex}`}
                                      className="rounded-xl border border-border-faint bg-secondary px-3 py-2 text-sm leading-6 text-muted-foreground"
                                    >
                                      {point}
                                    </div>
                                  ))}
                                </div>
                              </div>
                            ) : null}
                            {safetyWarnings.length > 0 ? (
                              <div className="mt-3 space-y-2">
                                <div className="text-xs font-medium text-muted-foreground">安全提醒</div>
                                <div className="space-y-2">
                                  {safetyWarnings.map((warning, warningIndex) => (
                                    <Alert key={`platform-doc-${index}-warning-${warningIndex}`}>
                                      <AlertDescription>{warning}</AlertDescription>
                                    </Alert>
                                  ))}
                                </div>
                              </div>
                            ) : null}
                            {sourceQuotes.length > 0 ? (
                              <div className="mt-3 space-y-2">
                                <div className="text-xs font-medium text-muted-foreground">病历原文引用</div>
                                <div className="space-y-2">
                                  {sourceQuotes.map((quote, quoteIndex) => (
                                    <div
                                      key={`platform-doc-${index}-quote-${quoteIndex}`}
                                      className="rounded-xl border border-border-faint bg-secondary px-3 py-2 text-badge leading-5 text-muted-foreground"
                                    >
                                      {quote}
                                    </div>
                                  ))}
                                </div>
                              </div>
                            ) : null}
                            {errorMessage ? (
                              <Alert className="mt-3" variant="destructive">
                                <AlertDescription>{errorMessage}</AlertDescription>
                              </Alert>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                {runDetail?.runner_scope === "case" && platformWarnings.length > 0 ? (
                  <div className="space-y-2">
                    <Label>平台执行校验</Label>
                    <div className="space-y-2">
                      {platformWarnings.map((warning, index) => {
                        const warningRecord = asRecord(warning);
                        const message = typeof warningRecord.message === "string"
                          ? warningRecord.message
                          : formatJson(warning);
                        return (
                          <Alert key={`platform-warning-${index}`}>
                            <AlertDescription>{message}</AlertDescription>
                          </Alert>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                {runDetail?.runner_scope === "case" && otherCaseWarnings.length > 0 ? (
                  <div className="space-y-2">
                    <Label>运行警告</Label>
                    <div className="space-y-2">
                      {otherCaseWarnings.map((warning, index) => {
                        const warningRecord = asRecord(warning);
                        const message = typeof warningRecord.message === "string"
                          ? warningRecord.message
                          : formatJson(warning);
                        return (
                          <Alert key={`case-warning-${index}`}>
                            <AlertDescription>{message}</AlertDescription>
                          </Alert>
                        );
                      })}
                    </div>
                  </div>
                ) : null}

                {runDetail?.runner_scope === "case" && tableBatchReport.schema_version === "v2" ? (
                  <div className="space-y-2">
                    <Label>表格批量报告</Label>
                    <RunReportTableBatch report={tableBatchReport} runId={activeRunId} />
                  </div>
                ) : null}

                {runDetail?.runner_scope === "case" && runDetail.analysis_result ? (
                  <div className="space-y-2">
                    <Label>分析结果快照</Label>
                    <pre className="max-h-[360px] overflow-auto rounded-[12px] border border-border-faint bg-secondary p-4 text-xs leading-6 text-muted-foreground">
                      {formatJson(runDetail.analysis_result)}
                    </pre>
                  </div>
                ) : null}

                {runDetail?.derived_views ? (
                  <div className="space-y-2">
                    <div className="flex items-center gap-2">
                      <Label>Derived Views</Label>
                      <Badge variant="secondary">AI 推断结果</Badge>
                      <Badge variant={statusBadgeVariant(runDetail.derived_views_status)}>
                        {runDetail.derived_views_status || "skipped"}
                      </Badge>
                    </div>
                    <pre className="max-h-[300px] overflow-auto rounded-[12px] border border-border-faint bg-secondary p-4 text-xs leading-6 text-muted-foreground">
                      {formatJson(runDetail.derived_views)}
                    </pre>
                  </div>
                ) : null}

                {runDetail?.platform_context && (
                  <PlatformContextSection context={runDetail.platform_context} />
                )}

                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-3">
                    <Label>运行事件</Label>
                    <span className="text-xs text-muted-foreground">{runEvents.length} 条</span>
                  </div>
                  {runEvents.length > 0 ? (
                    <div className="space-y-3">
                      {runEvents.map((event) => {
                        const eventStatusMeta = getSkillRunEventStatusMeta(event.status);
                        return (
                        <div
                          key={event.event_id}
                          className="rounded-[12px] border border-border-faint bg-background px-4 py-3"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={eventStatusMeta.badge}>{eventStatusMeta.label}</Badge>
                            <span className="text-sm font-medium">{event.label || event.event_type}</span>
                            <span className="text-xs text-muted-foreground">#{event.seq}</span>
                          </div>
                          {event.detail ? (
                            <p className="mt-2 text-sm leading-6 text-muted-foreground">{event.detail}</p>
                          ) : null}
                          {event.created_at ? (
                            <p className="mt-2 text-xs text-muted-foreground">{formatDateTime(event.created_at)}</p>
                          ) : null}
                        </div>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="rounded-[12px] border border-dashed border-border-faint px-4 py-6 text-sm text-muted-foreground">
                      暂无事件；如果任务仍在运行，可以点击“刷新”继续查看。
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          ) : null}
        </div>
      </Main>
    </>
  );
}
