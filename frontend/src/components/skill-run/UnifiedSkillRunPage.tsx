"use client";

import Link from "next/link";
import { type ChangeEvent, useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import {
  type RuleCollectionOption,
  type SkillRunConfigV2,
  type SkillRunDetail,
  type SkillRunEvent,
  createUnifiedSkillRun,
  getSkillRunConfigV2,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunEvents,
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
import { FileText, Loader2, RefreshCw, Shield, Upload } from "lucide-react";

type GeneralInputValue = string | boolean;

const TERMINAL_STATUSES = new Set(["success", "failed", "blocked"]);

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

export function UnifiedSkillRunPage({ skillId }: { skillId: string }): JSX.Element {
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

  const [submitting, setSubmitting] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<SkillRunDetail | null>(null);
  const [runEvents, setRunEvents] = useState<SkillRunEvent[]>([]);
  const [refreshTick, setRefreshTick] = useState(0);

  const generalFields = useMemo(() => parseInputFields(config?.input_schema), [config?.input_schema]);
  const skillConfig = useMemo(() => asRecord(config?.skill_config_json), [config]);
  const runContract = useMemo(() => asRecord(skillConfig.run_contract), [skillConfig]);
  const derivedViews = useMemo(() => asRecord(skillConfig.derived_views), [skillConfig]);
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
  const needsRuleSelector = config?.skill_scope === "case" && Boolean(runContract.needs_rule_selector);
  const needsKbSelector = config?.skill_scope === "case" && Boolean(runContract.needs_kb_selector);
  const hasExistingCase = Boolean(caseId.trim());
  const uploadedFileNames = useMemo(() => selectedFiles.map((file) => file.name), [selectedFiles]);
  const missingGeneralFields = useMemo(
    () => generalFields.filter((field) => field.required && !isGeneralInputFilled(generalInputs[field.key])),
    [generalFields, generalInputs],
  );
  const matchingRuleCollections = useMemo(
    () => filterRuleCollectionsForSkill(ruleCollections, config?.capability_type),
    [config?.capability_type, ruleCollections],
  );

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
    if (!needsRuleSelector) {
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
  }, [needsRuleSelector]);

  useEffect(() => {
    if (!needsRuleSelector) {
      return;
    }
    setSelectedRuleCollectionIds((current) =>
      pruneSelectedRuleCollectionIds(current, matchingRuleCollections),
    );
  }, [matchingRuleCollections, needsRuleSelector]);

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
        if (!TERMINAL_STATUSES.has(String(detail.status))) {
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

  const updateGeneralInput = useCallback((field: FieldSchema, value: GeneralInputValue) => {
    setGeneralInputs((current) => ({
      ...current,
      [field.key]: value,
    }));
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

    const uploadedFileIds = selectedFiles.length > 0 ? await uploadFiles(selectedFiles) : [];

    return {
      skill_id: skillId,
      input_files: uploadedFileIds,
      general_input: Object.keys(normalizedInputs).length > 0 ? normalizedInputs : undefined,
      input_text: Object.keys(normalizedInputs).length === 0 ? generalFallbackText.trim() : undefined,
      runtime_options: {
        safe_mode: safeMode,
        options: {},
      },
    };
  }, [generalFallbackText, generalFields, generalInputs, missingGeneralFields, safeMode, selectedFiles, skillId]);

  const buildCasePayload = useCallback(async () => {
    if (!hasExistingCase && selectedFiles.length === 0) {
      throw new Error("case skill 需要填写已有 case_id，或先上传至少一个病例文件");
    }

    const uploadedFileIds = !hasExistingCase && selectedFiles.length > 0
      ? await uploadFiles(selectedFiles)
      : [];

    return {
      skill_id: skillId,
      case_id: hasExistingCase ? caseId.trim() : undefined,
      input_files: !hasExistingCase ? uploadedFileIds : undefined,
      rule_scope: selectedRuleCollectionIds.length > 0
        ? { collection_ids: selectedRuleCollectionIds }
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
    selectedRuleCollectionIds,
    selectedFiles,
    skillId,
    sourceType,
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
      const message = error instanceof Error ? error.message : "提交运行失败";
      toast.error(message);
    } finally {
      setSubmitting(false);
    }
  }, [buildCasePayload, buildGeneralPayload, config]);

  const refreshRun = useCallback(() => {
    if (!activeRunId) {
      return;
    }
    setRefreshTick((current) => current + 1);
  }, [activeRunId]);

  if (loading) {
    return (
      <>
        <Header fixed />
        <Main>
          <div className="space-y-6">
            <Skeleton className="h-28 w-full rounded-[28px]" />
            <div className="grid gap-6 lg:grid-cols-[1.1fr_0.9fr]">
              <Skeleton className="h-[420px] w-full rounded-[28px]" />
              <Skeleton className="h-[420px] w-full rounded-[28px]" />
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

  const generalOutput = asRecord(runDetail?.analysis_result).output;
  const generalArtifacts = Array.isArray(asRecord(runDetail?.analysis_result).artifacts)
    ? (asRecord(runDetail?.analysis_result).artifacts as Array<Record<string, unknown>>)
    : [];
  const generalWarnings = Array.isArray(asRecord(runDetail?.analysis_result).warnings)
    ? (asRecord(runDetail?.analysis_result).warnings as string[])
    : [];
  const caseWarnings = Array.isArray(runDetail?.warnings)
    ? runDetail.warnings
    : [];
  const needsCase = Boolean(runContract.needs_case);
  const supportsCaseUpload = Boolean(runContract.supports_case_upload);
  const needsDataSource = Boolean(runContract.needs_data_source);

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-6" data-testid="unified-skill-run-page">
          <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(14,165,233,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={config.skill_scope === "case" ? "warning" : "info"}
                    data-testid="skill-scope-badge"
                  >
                    {config.skill_scope === "case" ? "Case Runner" : "General Runner"}
                  </Badge>
                  {config.capability_type ? (
                    <Badge variant="outline">{config.capability_type}</Badge>
                  ) : null}
                  {config.selected_version_label ? (
                    <Badge variant="outline">版本 {config.selected_version_label}</Badge>
                  ) : null}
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
              </div>
              <div className="min-w-[240px] rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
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
                </div>
              </div>
            </div>
          </section>

          <div className="grid gap-6 lg:grid-cols-[1.05fr_0.95fr]">
            <Card className="rounded-[28px] border-border/70 shadow-sm">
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

                <div className="space-y-2">
                  <Label>输出 Schema</Label>
                  <pre className="max-h-[260px] overflow-auto rounded-2xl border border-border/70 bg-muted/20 p-4 text-xs leading-6 text-muted-foreground">
                    {formatJson(config.output_schema_json) || "{}"}
                  </pre>
                </div>
              </CardContent>
            </Card>

            <Card className="rounded-[28px] border-border/70 shadow-sm">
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
                              <div className="flex min-h-10 items-center rounded-xl border border-border/70 px-3">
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
                        multiple
                        onChange={handleFileChange}
                      />
                      {uploadedFileNames.length > 0 ? (
                        <p className="text-xs leading-5 text-muted-foreground">
                          已选择 {uploadedFileNames.join("、")}
                        </p>
                      ) : null}
                    </div>

                    <div className="flex items-center justify-between rounded-2xl border border-border/70 bg-muted/20 px-4 py-3">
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

                    {needsRuleSelector ? (
                      <div className="space-y-2 rounded-2xl border border-border/70 bg-muted/20 px-4 py-4">
                        <div className="space-y-1">
                          <div className="text-sm font-medium">规则集选择</div>
                          <p className="text-xs leading-5 text-muted-foreground">
                            可选填。若不选，后端会按当前 skill 的默认规则解析逻辑兜底。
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
                            当前没有可用的已发布 case 规则集。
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
                                  className="flex cursor-pointer items-start gap-3 rounded-xl border border-border/70 bg-background px-3 py-3"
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
                      </div>
                    ) : null}

                    {needsKbSelector ? (
                      <div className="rounded-2xl border border-dashed border-border px-4 py-3 text-xs leading-5 text-muted-foreground">
                        当前 Skill 需要知识库，但这一版仍以 skill 已绑定知识库为主，暂不提供按 collection 精确选择的交互。
                      </div>
                    ) : null}

                    {(needsDataSource || requiredAssets.includes("data_source")) ? (
                      <div className="rounded-2xl border border-dashed border-border px-4 py-3 text-xs leading-5 text-muted-foreground">
                        当前 Skill 会使用已绑定在 Skill 上的数据表作为 `data_source`。这一版运行页暂不提供按 table 精确选择的交互；如需调整数据源，请先回编辑器确认或更新 Skill 绑定的数据表。
                      </div>
                    ) : null}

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
                        multiple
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
                  <Button data-testid="create-run-button" onClick={handleSubmit} disabled={submitting}>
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
            <Card className="rounded-[28px] border-border/70 shadow-sm" data-testid="skill-run-status-card">
              <CardHeader>
                <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                  <div className="space-y-2">
                    <CardTitle>运行状态</CardTitle>
                    <CardDescription>
                      run_id: <span className="font-mono text-xs">{activeRunId}</span>
                    </CardDescription>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant={statusBadgeVariant(runDetail?.status)} data-testid="skill-run-status-badge">
                      {runDetail?.status || "queued"}
                    </Badge>
                    {runDetail?.runner_scope === "case" ? (
                      <Link href={`/reviews/${activeRunId}`} data-testid="open-review-detail-link">
                        <Button variant="outline" size="sm">
                          <FileText className="mr-2 h-4 w-4" />
                          打开病例详情
                        </Button>
                      </Link>
                    ) : null}
                    <Button variant="outline" size="sm" onClick={refreshRun}>
                      <RefreshCw className="mr-2 h-4 w-4" />
                      刷新
                    </Button>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="space-y-6">
                <div className="grid gap-4 md:grid-cols-4">
                  <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-3">
                    <div className="text-xs text-muted-foreground">创建时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.created_at)}</div>
                  </div>
                  <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-3">
                    <div className="text-xs text-muted-foreground">开始时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.started_at)}</div>
                  </div>
                  <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-3">
                    <div className="text-xs text-muted-foreground">结束时间</div>
                    <div className="mt-1 text-sm font-medium">{formatDateTime(runDetail?.ended_at)}</div>
                  </div>
                  <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-3">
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

                {runDetail?.runner_scope === "general" && generalOutput ? (
                  <div className="space-y-2">
                    <Label>输出结果</Label>
                    <pre className="max-h-[360px] overflow-auto rounded-2xl border border-border/70 bg-muted/20 p-4 text-sm leading-6">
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
                          className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-3 text-sm"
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

                {runDetail?.runner_scope === "case" && caseWarnings.length > 0 ? (
                  <div className="space-y-2">
                    <Label>运行警告</Label>
                    <div className="space-y-2">
                      {caseWarnings.map((warning, index) => {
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

                {runDetail?.runner_scope === "case" && runDetail.analysis_result ? (
                  <div className="space-y-2">
                    <Label>分析结果快照</Label>
                    <pre className="max-h-[360px] overflow-auto rounded-2xl border border-border/70 bg-muted/20 p-4 text-xs leading-6 text-muted-foreground">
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
                    <pre className="max-h-[300px] overflow-auto rounded-2xl border border-border/70 bg-muted/20 p-4 text-xs leading-6 text-muted-foreground">
                      {formatJson(runDetail.derived_views)}
                    </pre>
                  </div>
                ) : null}

                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-3">
                    <Label>运行事件</Label>
                    <span className="text-xs text-muted-foreground">{runEvents.length} 条</span>
                  </div>
                  {runEvents.length > 0 ? (
                    <div className="space-y-3">
                      {runEvents.map((event) => (
                        <div
                          key={event.event_id}
                          className="rounded-2xl border border-border/70 bg-background px-4 py-3 shadow-sm"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={statusBadgeVariant(event.status)}>{event.status}</Badge>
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
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-2xl border border-dashed border-border/70 px-4 py-6 text-sm text-muted-foreground">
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
