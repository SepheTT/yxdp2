"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { ArrowLeft, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import {
  chartStudioGetAuthoring,
  chartStudioUpdateAuthoring,
  chartStudioValidate,
  type ChartAuthoringResponse,
  type ChartValidationResult,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";

// Unit-first components
import { ReasoningUnitList, UnitNavigator, createEmptySchema } from "@/components/reasoning-unit";
import type { ReasoningSchema, ValidationIssue } from "@/components/reasoning-unit";

// Reused global panels
import { CaseReadingPanel } from "./CaseReadingPanel";
import { FactBuildingPanel } from "./FactBuildingPanel";
import { InputAssetsPanel } from "./InputAssetsPanel";
import { DraftGeneratorCard } from "./DraftGeneratorCard";
import { DraftPipelineSidebar } from "./DraftPipelineSidebar";

type Props = {
  skillId: string;
  backHref?: string;
};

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
  const [dirty, setDirty] = useState(false);

  // Reasoning schema state
  const [reasoningSchema, setReasoningSchema] = useState<ReasoningSchema>(createEmptySchema());

  // Section collapse state
  const [overviewExpanded, setOverviewExpanded] = useState(true);
  const [globalExpanded, setGlobalExpanded] = useState(false);
  const [activeUnitId, setActiveUnitId] = useState<string | null>(null);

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

      // Load reasoning_schema if exists, otherwise init empty
      // For now, reasoning_schema is stored inline or mock
      // TODO: load from reasoning_schema_json when backend supports it
      // Load reasoning_schema from API response
      if (data.reasoning_schema && typeof data.reasoning_schema === "object") {
        setReasoningSchema(data.reasoning_schema as unknown as ReasoningSchema);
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

      await chartStudioUpdateAuthoring(skillId, {
        clinical_intent: clinicalIntent,
        logic_notes: logicNotes,
        section_schema: currentSectionSchema,
        facts_contract: updatedContract,
        report_template: currentReportTemplate,
        authoring_meta: updatedMeta,
        required_case_views: requiredCaseViews,
        reasoning_schema: reasoningSchema.reasoning_units.length > 0 ? (reasoningSchema as unknown as Record<string, unknown>) : null,
      });
      toast.success("已保存");
      await loadAuthoring();
      setDirty(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [skillId, clinicalIntent, logicNotes, enabledExtensions, requiredCaseViews, reasoningSchema, authoring, loadAuthoring]);

  // ── Validate ──
  const handleValidate = useCallback(async () => {
    try {
      const result = await chartStudioValidate(skillId, {
        reasoning_schema: reasoningSchema.reasoning_units.length > 0
          ? (reasoningSchema as unknown as Record<string, unknown>)
          : null,
      });
      setValidation(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "校验失败");
    }
  }, [skillId, reasoningSchema]);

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
    setReasoningSchema(schema);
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
      if (unit.section_selectors.length === 0 && unit.fact_selectors.length === 0) {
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
              <span className="ml-1.5 inline-flex items-center rounded-full bg-green-100 px-1.5 py-0.5 text-[10px] font-medium text-green-700 dark:bg-green-900/30 dark:text-green-400">
                已发布
              </span>
            )}
          </p>
        </div>
        {dirty && <span className="text-xs text-amber-600 dark:text-amber-400">● 未保存</span>}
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
              className="py-3 px-4 cursor-pointer hover:bg-muted/30"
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
            <ReasoningUnitList
              schema={reasoningSchema}
              issues={unitIssues}
              onSchemaChange={handleSchemaChange}
            />
          </div>

          {/* ━━━ Section 3: 全局设置 ━━━ */}
          <Card>
            <CardHeader
              className="py-3 px-4 cursor-pointer hover:bg-muted/30"
              onClick={() => setGlobalExpanded(!globalExpanded)}
            >
              <div className="flex items-center gap-2">
                {globalExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                <CardTitle className="text-base">全局设置</CardTitle>
              </div>
            </CardHeader>
            {globalExpanded && (
              <CardContent className="space-y-4 pt-0">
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
              </CardContent>
            )}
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
