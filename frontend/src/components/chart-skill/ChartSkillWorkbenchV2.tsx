"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { ArrowLeft, BookOpenText, ChevronDown, ChevronRight, Loader2, Upload, AlertTriangle } from "lucide-react";
import {
  chartStudioGetAuthoring,
  chartStudioUpdateAuthoring,
  chartStudioValidate,
  chartStudioImportPreview,
  chartStudioImportConfirm,
  type ChartAuthoringResponse,
  type ChartValidationResult,
  type ImportPreviewResult,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

// Unit-first components
import { ReasoningUnitList, UnitNavigator, createEmptySchema, normalizeReasoningSchema } from "@/components/reasoning-unit";
import type { ReasoningSchema, ValidationIssue } from "@/components/reasoning-unit";

// Reused global panels
import { CaseReadingPanel } from "./CaseReadingPanel";
import { FactBuildingPanel } from "./FactBuildingPanel";
import { InputAssetsPanel } from "./InputAssetsPanel";
import { DraftGeneratorCard } from "./DraftGeneratorCard";
import { DraftPipelineSidebar } from "./DraftPipelineSidebar";
import { ClinicalEventConfigPanel } from "./ClinicalEventConfigPanel";
import { UnitDryRunPanel } from "./UnitDryRunPanel";
import { ChartRulePreviewButton } from "./ChartRulePreviewButton";
import { VersionHistoryPanel } from "@/components/observation/VersionHistoryPanel";

type Props = {
  skillId: string;
  backHref?: string;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function ChartSkillWorkbenchV2({ skillId, backHref }: Props) {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [authoring, setAuthoring] = useState<ChartAuthoringResponse | null>(null);
  const [validation, setValidation] = useState<ChartValidationResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Draft fields
  const [clinicalIntent, setClinicalIntent] = useState("");
  const [logicNotes, setLogicNotes] = useState("");
  const [enabledExtensions, setEnabledExtensions] = useState<string[]>([]);
  const [requiredCaseViews, setRequiredCaseViews] = useState<string[]>([]);
  const [eventTrigger, setEventTrigger] = useState<Record<string, unknown>>({});
  const [inputSchema, setInputSchema] = useState<Record<string, unknown>>({});
  const [dirty, setDirty] = useState(false);

  // Reasoning schema state
  const [reasoningSchema, setReasoningSchema] = useState<ReasoningSchema>(createEmptySchema());

  // Section collapse state
  const [overviewExpanded, setOverviewExpanded] = useState(true);
  const [globalExpanded, setGlobalExpanded] = useState(false);
  const [activeUnitId, setActiveUnitId] = useState<string | null>(null);
  const isClinicalEvent = authoring?.clinical_mode === "clinical_event";

  const buildInputSchemaPayload = useCallback(() => {
    const fields = Array.isArray(inputSchema.fields)
      ? inputSchema.fields.filter((item) => item && typeof item === "object")
      : [];
    return {
      ...inputSchema,
      schema_id: typeof inputSchema.schema_id === "string" && inputSchema.schema_id.trim()
        ? inputSchema.schema_id
        : "clinical_event_input_v1",
      source: typeof inputSchema.source === "string" && inputSchema.source.trim()
        ? inputSchema.source
        : "general",
      fields,
    } as Record<string, unknown>;
  }, [inputSchema]);

  const buildEventTriggerPayload = useCallback(() => {
    const supportedEventTypes = Array.isArray(eventTrigger.supported_event_types)
      ? eventTrigger.supported_event_types
          .map((item) => String(item || "").trim())
          .filter(Boolean)
      : [];
    return {
      ...eventTrigger,
      trigger_type: typeof eventTrigger.trigger_type === "string" && eventTrigger.trigger_type.trim()
        ? eventTrigger.trigger_type
        : "manual_event",
      dispatch_mode: typeof eventTrigger.dispatch_mode === "string" && eventTrigger.dispatch_mode.trim()
        ? eventTrigger.dispatch_mode
        : "manual",
      summary_field: typeof eventTrigger.summary_field === "string" && eventTrigger.summary_field.trim()
        ? eventTrigger.summary_field
        : "event_summary",
      supported_event_types: supportedEventTypes,
    } as Record<string, unknown>;
  }, [eventTrigger]);

  // ── Load ──
  const loadAuthoring = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await chartStudioGetAuthoring(skillId);
      setAuthoring(data);
      setClinicalIntent(data.version.clinical_intent || "");
      setLogicNotes(data.version.logic_notes || "");
      setEnabledExtensions(data.enabled_extensions || []);
      setRequiredCaseViews(data.required_case_views || []);
      setEventTrigger(data.event_trigger && typeof data.event_trigger === "object" ? data.event_trigger : {});
      setInputSchema(data.input_schema && typeof data.input_schema === "object" ? data.input_schema : {});

      // Load reasoning_schema if exists, otherwise init empty
      // For now, reasoning_schema is stored inline or mock
      // TODO: load from reasoning_schema_json when backend supports it
      // Load reasoning_schema from API response
      if (data.reasoning_schema && typeof data.reasoning_schema === "object") {
        setReasoningSchema(normalizeReasoningSchema(data.reasoning_schema));
      } else {
        setReasoningSchema(createEmptySchema());
      }

      const hasContent = data.version.clinical_intent || data.enabled_extensions?.length;
      setOverviewExpanded(!hasContent);
      setGlobalExpanded(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load authoring data");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => { loadAuthoring(); }, [loadAuthoring]);

  // Warn on page leave
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  // ── Save ──
  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      const currentContract = (authoring?.authoring.facts_contract ?? {}) as Record<string, unknown>;
      const updatedContract = { ...currentContract, enabled_extensions: enabledExtensions };
      const currentMeta = (authoring?.authoring.authoring_meta ?? {}) as Record<string, unknown>;
      const updatedMeta = { ...currentMeta };
      const currentSectionSchema = (authoring?.authoring.section_schema ?? undefined) as Record<string, unknown> | undefined;
      const currentReportTemplate = (authoring?.authoring.report_template ?? undefined) as Record<string, unknown> | undefined;
      const eventPayload = isClinicalEvent
        ? {
            input_schema: buildInputSchemaPayload(),
            event_trigger: buildEventTriggerPayload(),
          }
        : {};

      await chartStudioUpdateAuthoring(skillId, {
        clinical_intent: clinicalIntent,
        logic_notes: logicNotes,
        section_schema: currentSectionSchema,
        facts_contract: updatedContract,
        report_template: currentReportTemplate,
        authoring_meta: updatedMeta,
        required_case_views: requiredCaseViews,
        reasoning_schema: reasoningSchema.reasoning_units.length > 0 ? (reasoningSchema as unknown as Record<string, unknown>) : null,
        ...eventPayload,
      });
      toast.success("已保存");
      await loadAuthoring();
      setDirty(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [skillId, clinicalIntent, logicNotes, enabledExtensions, requiredCaseViews, reasoningSchema, authoring, loadAuthoring, isClinicalEvent, buildInputSchemaPayload, buildEventTriggerPayload]);

  // ── Validate ──
  const handleValidate = useCallback(async () => {
    try {
      const eventPayload = isClinicalEvent
        ? {
            input_schema: buildInputSchemaPayload(),
            event_trigger: buildEventTriggerPayload(),
          }
        : {};
      const result = await chartStudioValidate(skillId, {
        reasoning_schema: reasoningSchema.reasoning_units.length > 0
          ? (reasoningSchema as unknown as Record<string, unknown>)
          : null,
        ...eventPayload,
      });
      setValidation(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "校验失败");
    }
  }, [skillId, reasoningSchema, isClinicalEvent, buildInputSchemaPayload, buildEventTriggerPayload]);

  useEffect(() => { if (authoring) handleValidate(); }, [authoring, handleValidate]);

  // ── Publish ──
  const handlePublish = useCallback(async () => {
    if (!authoring || dirty) {
      toast.error("请先保存草稿再发布");
      return;
    }
    setPublishing(true);
    try {
      const { chartStudioPublish } = await import("@/lib/api");
      const result = await chartStudioPublish(skillId);
      if (result.warnings?.length) {
        toast.warning(`已发布，但有 ${result.warnings.length} 条警告`);
      } else {
        toast.success("已发布");
      }
      await loadAuthoring();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }, [skillId, authoring, dirty, loadAuthoring]);

  // ── Extension toggle ──
  const handleExtensionToggle = useCallback((extensionId: string, enabled: boolean) => {
    setEnabledExtensions((prev) =>
      enabled ? (prev.includes(extensionId) ? prev : [...prev, extensionId]) : prev.filter((id) => id !== extensionId),
    );
    setDirty(true);
  }, []);

  // ── Reasoning schema change ──
  const handleSchemaChange = useCallback((schema: ReasoningSchema) => {
    setReasoningSchema(normalizeReasoningSchema(schema));
    setDirty(true);
  }, []);

  // ── Validation issues (local, for reasoning units) ──
  const unitIssues = useMemo<ValidationIssue[]>(() => {
    const issues: ValidationIssue[] = [];
    if (reasoningSchema.reasoning_units.length === 0) {
      issues.push({ level: "blocker", message: "至少需要 1 个审查单元" });
    }
    for (const unit of reasoningSchema.reasoning_units) {
      if (unit.unit_type === "review" && unit.checkpoints.length === 0) {
        issues.push({ level: "blocker", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有检查点` });
      }
      if (
        unit.unit_type === "review" &&
        unit.section_selectors.length === 0 &&
        unit.fact_selectors.length === 0
      ) {
        issues.push({ level: "blocker", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有数据依赖` });
      }
      if (unit.unit_type === "review" && unit.evidence_plan.intents.length === 0) {
        issues.push({ level: "warning", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有证据意图` });
      }
      if (!unit.task_template.trim()) {
        issues.push({ level: "warning", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有任务说明` });
      }
    }
    return issues;
  }, [reasoningSchema]);

  // ── Loading / Error ──
  if (loading) {
    return (
      <div className="flex h-96 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error || !authoring) {
    return (
      <div className="flex h-96 flex-col items-center justify-center gap-4">
        <p className="text-sm text-destructive">{error || "加载失败"}</p>
        <Button variant="outline" onClick={loadAuthoring}>重试</Button>
      </div>
    );
  }

  const chartCatalog = asRecord(authoring.version.chart_qc_catalog);
  const catalogId = String(chartCatalog?.catalog_id || authoring.version.catalog_id || "").trim();
  const catalogRuleCount =
    typeof chartCatalog?.rule_count === "number" ? chartCatalog.rule_count : authoring.version.rule_count;

  return (
    <div className="flex h-full flex-col">
      {/* ── Top bar ── */}
      <div className="flex items-center gap-3 border-b px-4 py-3">
        <Button variant="ghost" size="sm" onClick={() => router.push(backHref || "/skill-studio")}>
          <ArrowLeft className="mr-1 h-4 w-4" />返回
        </Button>
        <div className="flex-1">
          <h1 className="text-lg font-semibold">{authoring.skill_name}</h1>
          <p className="text-xs text-muted-foreground">
            {authoring.skill_code} &middot; {authoring.version.version_label}
            {authoring.version.is_published && (
              <span className="ml-1.5 inline-flex items-center rounded-full bg-green-100 px-1.5 py-0.5 text-[10px] font-medium text-green-700">
                已发布
              </span>
            )}
          </p>
        </div>
        {dirty && <span className="text-xs text-amber-600">● 未保存</span>}
        <ChartRulePreviewButton skillId={skillId} skillName={authoring.skill_name} />
        <ImportCheckpointsButton skillId={skillId} dirty={dirty} onImported={() => { void loadAuthoring(); }} />
        <Button size="sm" variant={dirty ? "default" : "outline"} disabled={!dirty || saving} onClick={handleSave}>
          {saving && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}保存草稿
        </Button>
        <Button size="sm" disabled={dirty || saving || publishing || authoring.version.is_published} onClick={handlePublish}>
          {publishing && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
          {authoring.version.is_published ? "已发布" : "发布"}
        </Button>
      </div>

      {/* ── Unit navigator ── */}
      {reasoningSchema.reasoning_units.length > 0 && (
        <UnitNavigator
          units={reasoningSchema.reasoning_units}
          activeUnitId={activeUnitId}
          issues={unitIssues}
          onSelect={(id) => {
            setActiveUnitId(id);
            document.getElementById(`unit-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
          }}
        />
      )}

      {/* ── Main content ── */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left — 3 sections */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">

          {/* ━━━ Section 1: 技能概要 ━━━ */}
          <Card>
            <CardHeader
              className="py-3 px-4 cursor-pointer hover:bg-secondary"
              onClick={() => setOverviewExpanded(!overviewExpanded)}
            >
              <div className="flex items-center gap-2">
                {overviewExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                <CardTitle className="text-base">技能概要</CardTitle>
              </div>
            </CardHeader>
            {overviewExpanded && (
              <CardContent className="space-y-4 pt-0">
                <div className="space-y-1.5">
                  <Label className="text-xs">临床意图</Label>
                  <Textarea
                    rows={2}
                    className="text-sm resize-none"
                    placeholder="这条技能要做什么？如：对脑卒中住院患者的用药方案进行合理性点评"
                    value={clinicalIntent}
                    onChange={(e) => { setClinicalIntent(e.target.value); setDirty(true); }}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label className="text-xs">技能说明</Label>
                  <Textarea
                    rows={3}
                    className="text-sm resize-y"
                    placeholder="技能的详细说明，如重点审查的方向、覆盖的维度..."
                    value={logicNotes}
                    onChange={(e) => { setLogicNotes(e.target.value); setDirty(true); }}
                  />
                </div>
                {isClinicalEvent && (
                  <ClinicalEventConfigPanel
                    eventTrigger={eventTrigger}
                    inputSchema={inputSchema}
                    onEventTriggerChange={(next) => {
                      setEventTrigger(next);
                      setDirty(true);
                    }}
                    onInputSchemaChange={(next) => {
                      setInputSchema(next);
                      setDirty(true);
                    }}
                  />
                )}
                <InputAssetsPanel
                  skillId={skillId}
                  kbBindings={authoring.kb_bindings}
                  onBindingsChanged={loadAuthoring}
                />
                <DraftGeneratorCard
                  skillId={skillId}
                  clinicalIntent={clinicalIntent}
                  skillDescription={logicNotes}
                  onApplySuggestions={(draft, selectedItems) => {
                    const draftAny = draft as Record<string, unknown>;
                    const allUnits = (draftAny.suggested_reasoning_units || []) as Array<Record<string, unknown>>;
                    if (allUnits.length > 0 && selectedItems) {
                      // Filter units: keep only those whose category has selected items
                      const filteredUnits = allUnits.filter((u) => {
                        const unitName = String(u.unit_name || "");
                        const selectedIds = selectedItems.get(unitName);
                        return selectedIds && selectedIds.size > 0;
                      }).map((u) => {
                        // Also filter checkpoints within each unit
                        const unitName = String(u.unit_name || "");
                        const selectedIds = selectedItems.get(unitName);
                        if (!selectedIds) return u;
                        const allCps = (u.checkpoints || []) as Array<Record<string, unknown>>;
                        const filteredCps = allCps.filter((cp) => selectedIds.has(String(cp.id || "")));
                        return { ...u, checkpoints: filteredCps };
                      });
                      setReasoningSchema((prev) => ({
                        ...prev,
                        reasoning_units: filteredUnits as unknown as import("@/components/reasoning-unit").ReasoningUnit[],
                      }));
                      setDirty(true);
                      const totalCps = filteredUnits.reduce((s, u) => s + ((u.checkpoints as unknown[]) || []).length, 0);
                      toast.success(`已采纳 ${filteredUnits.length} 个审查单元（${totalCps} 个检查点）`);
                    } else if (allUnits.length > 0) {
                      // No selection info — adopt all
                      setReasoningSchema((prev) => ({
                        ...prev,
                        reasoning_units: allUnits as unknown as import("@/components/reasoning-unit").ReasoningUnit[],
                      }));
                      setDirty(true);
                      toast.success(`已采纳 ${allUnits.length} 个审查单元`);
                    }
                    if (draftAny.suggested_extensions) {
                      setEnabledExtensions(draftAny.suggested_extensions as string[]);
                    }
                  }}
                />
              </CardContent>
            )}
          </Card>

          {/* ━━━ Section 2: 审查单元区 ━━━ */}
          <div>
            <h2 className="text-sm font-semibold text-muted-foreground mb-3 px-1">审查单元</h2>
            {catalogId ? (
              <Alert className="mb-3 bg-secondary/40">
                <BookOpenText className="h-4 w-4" />
                <AlertTitle>规则库驱动的质控 skill</AlertTitle>
                <AlertDescription>
                  <p>
                    当前绑定 <span className="font-mono text-foreground">{catalogId}</span>
                    {catalogRuleCount ? `，共 ${catalogRuleCount} 条结构化规则` : ""}。审查单元只负责把规则按临床工作流组织执行；
                    完整规则请通过「规则依据/清单」查看，不需要、也不应该为每一条规则单独创建审查单元。
                  </p>
                </AlertDescription>
              </Alert>
            ) : null}
            <ReasoningUnitList
              schema={reasoningSchema}
              issues={unitIssues}
              onSchemaChange={handleSchemaChange}
            />

            {/* Phase A.5: Unit dry-run */}
            <UnitDryRunPanel
              skillId={skillId}
              versionId={authoring?.version?.version_id}
              units={reasoningSchema.reasoning_units.filter((u) => u.unit_type === "review")}
            />
          </div>

          {/* ━━━ Section 3: 全局设置 ━━━ */}
          <Card>
            <CardHeader
              className="py-3 px-4 cursor-pointer hover:bg-secondary"
              onClick={() => setGlobalExpanded(!globalExpanded)}
            >
              <div className="flex items-center gap-2">
                {globalExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                <CardTitle className="text-base">全局设置</CardTitle>
              </div>
            </CardHeader>
            {globalExpanded && (
              <CardContent className="space-y-4 pt-0">
                {isClinicalEvent ? (
                  <Alert>
                    <AlertTriangle className="h-4 w-4" />
                    <AlertDescription className="text-xs">
                      事件触发型技能不使用病例切分与事实扩展配置；请在上方维护事件 trigger 与输入 schema。
                    </AlertDescription>
                  </Alert>
                ) : (
                  <>
                    <CaseReadingPanel
                      authoring={authoring.authoring}
                      resolvedSources={authoring.resolved_sources}
                      onSectionSchemaChange={(schema) => {
                        setAuthoring((prev) =>
                          prev ? { ...prev, authoring: { ...prev.authoring, section_schema: schema } } : prev,
                        );
                        setDirty(true);
                      }}
                    />
                    <FactBuildingPanel
                      enabledExtensions={enabledExtensions}
                      onToggle={handleExtensionToggle}
                    />
                  </>
                )}
              </CardContent>
            )}
          </Card>

          {/* ━━━ Section 4: 版本快照历史 ━━━ */}
          <Card>
            <CardHeader className="py-3 px-4">
              <CardTitle className="text-base">版本快照</CardTitle>
            </CardHeader>
            <CardContent className="px-4 pb-4 pt-0">
              <VersionHistoryPanel skillId={skillId} />
            </CardContent>
          </Card>
        </div>

        {/* Right sidebar */}
        <DraftPipelineSidebar
          authoring={authoring}
          validation={validation}
          enabledExtensionCount={enabledExtensions.length}
          kbBindingCount={authoring.kb_bindings.length}
          hasLocalPolicy={false}
          requiredCaseViews={requiredCaseViews}
          onRequiredCaseViewsChange={(views) => { setRequiredCaseViews(views); setDirty(true); }}
          onValidate={handleValidate}
        />
      </div>
    </div>
  );
}


// ── Import Checkpoints Dialog ──

function ImportCheckpointsButton({ skillId, dirty, onImported }: { skillId: string; dirty?: boolean; onImported: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<"pick" | "preview" | "confirming">("pick");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [fileName, setFileName] = useState("");
  const [fileContent, setFileContent] = useState("");
  const [sourceFormat, setSourceFormat] = useState<"markdown" | "json">("markdown");
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [strategy, setStrategy] = useState<"append" | "replace_standard">("append");

  const reset = () => {
    setStep("pick");
    setLoading(false);
    setError("");
    setFileName("");
    setFileContent("");
    setPreview(null);
    setStrategy("append");
  };

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    const fmt = file.name.endsWith(".json") ? "json" : "markdown";
    setSourceFormat(fmt as "markdown" | "json");
    const text = await file.text();
    setFileContent(text);
    setError("");
    setLoading(true);
    try {
      const res = await chartStudioImportPreview(skillId, {
        source_format: fmt,
        file_name: file.name,
        content: text,
      });
      setPreview(res.preview);
      // Default to replace if same standard already exists
      if (res.preview.existing_standard) {
        setStrategy("replace_standard");
      }
      setStep("preview");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
    // Reset file input
    if (fileRef.current) fileRef.current.value = "";
  };

  const handleConfirm = async () => {
    if (!preview) return;
    setStep("confirming");
    setLoading(true);
    try {
      const res = await chartStudioImportConfirm(skillId, {
        source_format: sourceFormat,
        file_name: fileName,
        content: fileContent,
        conflict_strategy: strategy,
        base_version_id: preview.base_version_id,
      });
      toast.success(
        `已导入 ${res.imported.checkpoints_created} 个检查点到 ${res.imported.units_created} 个单元` +
        `（新版本：${res.imported.version_id.slice(0, 8)}…）`
      );
      setOpen(false);
      reset();
      onImported();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
      setStep("preview");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(v) => {
      if (v && dirty) {
        if (!window.confirm("当前有未保存的修改，导入将基于已保存版本创建。确定继续？")) return;
      }
      setOpen(v);
      if (!v) reset();
    }}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          <Upload className="mr-1 h-3.5 w-3.5" />导入标准
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>导入质控标准</DialogTitle>
          <DialogDescription>上传 Markdown 或 JSON 格式的质控标准文件</DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription className="text-xs">{error}</AlertDescription>
          </Alert>
        )}

        {step === "pick" && (
          <div className="space-y-3 py-2">
            <p className="text-sm text-muted-foreground">
              支持 <code>.md</code>（Markdown DSL）和 <code>.json</code> 两种格式
            </p>
            <input ref={fileRef} type="file" accept=".md,.json,.txt" className="text-sm" onChange={handleFileSelect} />
            {loading && <div className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className="h-3 w-3 animate-spin" />解析中...</div>}
          </div>
        )}

        {step === "preview" && preview && (
          <div className="space-y-3 py-2 text-sm">
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div>标准名称：<strong>{preview.standard_name}</strong></div>
              <div>格式：{preview.source_format}</div>
              <div>新增单元：{preview.units_to_create}</div>
              <div>新增检查点：{preview.checkpoints_to_create}</div>
            </div>

            {preview.existing_standard && (
              <Alert>
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription className="text-xs">已存在相同标准的导入记录（{preview.affected_unit_ids.length} 个单元）</AlertDescription>
              </Alert>
            )}

            {preview.id_conflicts.length > 0 && (
              <div className="text-xs">
                <span className="font-medium">ID 冲突（已自动重命名）：</span>
                {preview.id_conflicts.map((id) => (
                  <Badge key={id} variant="outline" className="ml-1 text-[10px]">
                    {id} → {preview.id_renamed[id]}
                  </Badge>
                ))}
              </div>
            )}

            {preview.warnings.length > 0 && (
              <div className="space-y-1">
                {preview.warnings.map((w, i) => (
                  <p key={i} className="text-xs text-amber-600">⚠ {w}</p>
                ))}
              </div>
            )}

            {preview.existing_standard && (
              <div className="flex gap-3 text-xs">
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="strategy" value="append" checked={strategy === "append"} onChange={() => setStrategy("append")} />
                  追加
                </label>
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="strategy" value="replace_standard" checked={strategy === "replace_standard"} onChange={() => setStrategy("replace_standard")} />
                  替换该标准
                </label>
              </div>
            )}
          </div>
        )}

        {(step === "preview" || step === "confirming") && (
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => { reset(); }}>取消</Button>
            <Button size="sm" disabled={loading || step === "confirming"} onClick={handleConfirm}>
              {loading && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
              确认导入
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
