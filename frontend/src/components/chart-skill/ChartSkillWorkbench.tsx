"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { ArrowLeft, Loader2 } from "lucide-react";
import {
  chartStudioGetAuthoring,
  chartStudioUpdateAuthoring,
  chartStudioValidate,
  type ChartAuthoringResponse,
  type ChartDraftResponse,
  type ChartValidationResult,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { IntentPanel } from "./IntentPanel";
import { CaseReadingPanel } from "./CaseReadingPanel";
import { FactsContractPanel } from "./FactsContractPanel";
import { InputAssetsPanel } from "./InputAssetsPanel";
import { FactBuildingPanel } from "./FactBuildingPanel";
import { ClinicalLogicPanel } from "./ClinicalLogicPanel";
import { ReportDesignPanel } from "./ReportDesignPanel";
import { DraftGeneratorCard } from "./DraftGeneratorCard";
import { ValidationPanel } from "./ValidationPanel";
import { DraftPipelineSidebar } from "./DraftPipelineSidebar";

type Props = {
  skillId: string;
  backHref?: string;
};

export function ChartSkillWorkbench({ skillId, backHref }: Props) {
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
  const [localPolicyNotes, setLocalPolicyNotes] = useState("");
  const [requiredCaseViews, setRequiredCaseViews] = useState<string[]>([]);
  const [dirty, setDirty] = useState(false);

  const loadAuthoring = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await chartStudioGetAuthoring(skillId);
      setAuthoring(data);
      setClinicalIntent(data.version.clinical_intent || "");
      setLogicNotes(data.version.logic_notes || "");
      setEnabledExtensions(data.enabled_extensions || []);
      setLocalPolicyNotes(data.local_policy_notes || "");
      setRequiredCaseViews(data.required_case_views || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load authoring data");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    loadAuthoring();
  }, [loadAuthoring]);

  // Warn on page leave with unsaved changes
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (dirty) {
        e.preventDefault();
      }
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      // Build facts_contract update with enabled_extensions
      const currentContract = (authoring?.authoring.facts_contract ?? {}) as Record<string, unknown>;
      const updatedContract = { ...currentContract, enabled_extensions: enabledExtensions };

      // Build authoring_meta update with local_policy_notes
      const currentMeta = (authoring?.authoring.authoring_meta ?? {}) as Record<string, unknown>;
      const updatedMeta = { ...currentMeta, local_policy_notes: localPolicyNotes };

      // Build section_schema and report_template from current authoring state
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
      });
      toast.success("已保存");
      await loadAuthoring();
      setDirty(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [skillId, clinicalIntent, logicNotes, enabledExtensions, localPolicyNotes, authoring, loadAuthoring]);

  const handleValidate = useCallback(async () => {
    try {
      const result = await chartStudioValidate(skillId);
      setValidation(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "校验失败");
    }
  }, [skillId]);

  useEffect(() => {
    if (authoring) {
      handleValidate();
    }
  }, [authoring, handleValidate]);

  const handleExtensionToggle = useCallback((extensionId: string, enabled: boolean) => {
    setEnabledExtensions((prev) => {
      if (enabled) {
        return prev.includes(extensionId) ? prev : [...prev, extensionId];
      }
      return prev.filter((id) => id !== extensionId);
    });
    setDirty(true);
  }, []);

  const handlePublish = useCallback(async () => {
    if (!authoring) return;
    if (dirty) {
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

  const handleApplyDraft = useCallback((draft: ChartDraftResponse, selectedItems?: Map<string, Set<string>>) => {
    if (draft.suggested_extensions) {
      setEnabledExtensions(draft.suggested_extensions);
    }
    // Apply checklist items — filter by selected items per category
    if (draft.suggested_facts_contract && selectedItems) {
      const allOutputs = ((draft.suggested_facts_contract as Record<string, unknown>).outputs || []) as Array<Record<string, unknown>>;

      // Filter outputs: only include categories that have at least 1 selected item
      const filteredOutputs: Array<Record<string, unknown>> = [];
      let adoptedCount = 0;
      for (const output of allOutputs) {
        const catName = String(output.checklist_category || "");
        const selectedIds = selectedItems.get(catName);
        if (!selectedIds || selectedIds.size === 0) continue;

        const checklist = (output.checklist || {}) as Record<string, unknown>;
        const allItems = (checklist.items || []) as Array<Record<string, unknown>>;
        const keptItems = allItems.filter((it) => selectedIds.has(String(it.id || "")));
        if (keptItems.length === 0) continue;

        filteredOutputs.push({
          ...output,
          checklist: { ...checklist, items: keptItems },
        });
        adoptedCount += keptItems.length;
      }

      setAuthoring((prev) => {
        if (!prev) return prev;
        const currentContract = (prev.authoring.facts_contract ?? {}) as Record<string, unknown>;
        const existingOutputs = (currentContract.outputs || []) as Array<Record<string, unknown>>;
        const newCategoryNames = new Set(filteredOutputs.map((o) => String(o.checklist_category || "")));
        const keptOutputs = existingOutputs.filter((o) => !newCategoryNames.has(String(o.checklist_category || "")));
        return {
          ...prev,
          authoring: {
            ...prev.authoring,
            facts_contract: {
              ...currentContract,
              outputs: [...keptOutputs, ...filteredOutputs],
            },
          },
        };
      });

      toast.success(`已采纳 ${adoptedCount} 个检查项，请保存`);
    }
    // Apply report template
    if (draft.suggested_report_template) {
      setAuthoring((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          authoring: {
            ...prev.authoring,
            report_template: draft.suggested_report_template,
          },
        };
      });
    }
    setDirty(true);
  }, []);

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
        <Button variant="outline" onClick={loadAuthoring}>
          重试
        </Button>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      {/* Top bar */}
      <div className="flex items-center gap-3 border-b px-4 py-3">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => router.push(backHref || "/skill-studio")}
        >
          <ArrowLeft className="mr-1 h-4 w-4" />
          返回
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
        {dirty && (
          <span className="text-xs text-amber-600 dark:text-amber-400">● 未保存</span>
        )}
        <Button
          size="sm"
          variant={dirty ? "default" : "outline"}
          disabled={!dirty || saving}
          onClick={handleSave}
        >
          {saving ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : null}
          保存草稿
        </Button>
        <Button
          size="sm"
          disabled={dirty || saving || publishing || authoring.version.is_published}
          onClick={handlePublish}
        >
          {publishing ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : null}
          {authoring.version.is_published ? "已发布" : "发布"}
        </Button>
      </div>

      {/* Main content area */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left panels */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          <IntentPanel
            clinicalIntent={clinicalIntent}
            logicNotes={logicNotes}
            onIntentChange={(v) => { setClinicalIntent(v); setDirty(true); }}
            onNotesChange={(v) => { setLogicNotes(v); setDirty(true); }}
          />

          <DraftGeneratorCard
            skillId={skillId}
            clinicalIntent={clinicalIntent}
            onApplySuggestions={handleApplyDraft}
          />

          <CaseReadingPanel
            authoring={authoring.authoring}
            resolvedSources={authoring.resolved_sources}
            onSectionSchemaChange={(schema) => {
              setAuthoring((prev) =>
                prev ? { ...prev, authoring: { ...prev.authoring, section_schema: schema } } : prev
              );
              setDirty(true);
            }}
          />

          <FactsContractPanel
            authoring={authoring.authoring}
            resolvedSources={authoring.resolved_sources}
            onFactsContractChange={(contract) => {
              setAuthoring((prev) =>
                prev ? { ...prev, authoring: { ...prev.authoring, facts_contract: contract } } : prev
              );
              setDirty(true);
            }}
            severityOptions={
              ((authoring.authoring.report_template as Record<string, unknown> | null)?.severity_order as string[]) || []
            }
          />

          <FactBuildingPanel
            enabledExtensions={enabledExtensions}
            onToggle={handleExtensionToggle}
          />

          <InputAssetsPanel
            skillId={skillId}
            kbBindings={authoring.kb_bindings}
            onBindingsChanged={loadAuthoring}
          />

          <ClinicalLogicPanel
            localPolicyNotes={localPolicyNotes}
            onChange={(v) => { setLocalPolicyNotes(v); setDirty(true); }}
          />

          <ReportDesignPanel
            authoring={authoring.authoring}
            resolvedSources={authoring.resolved_sources}
            onReportTemplateChange={(template) => {
              setAuthoring((prev) =>
                prev ? { ...prev, authoring: { ...prev.authoring, report_template: template } } : prev
              );
              setDirty(true);
            }}
          />

        </div>

        {/* Right sidebar */}
        <DraftPipelineSidebar
          authoring={authoring}
          validation={validation}
          enabledExtensionCount={enabledExtensions.length}
          kbBindingCount={authoring.kb_bindings.length}
          hasLocalPolicy={localPolicyNotes.trim().length > 0}
          requiredCaseViews={requiredCaseViews}
          onRequiredCaseViewsChange={(views) => { setRequiredCaseViews(views); setDirty(true); }}
          onValidate={handleValidate}
        />
      </div>
    </div>
  );
}
