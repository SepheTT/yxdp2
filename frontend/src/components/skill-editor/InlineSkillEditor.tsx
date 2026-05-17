"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Separator } from "@/components/ui/separator";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  getSkillDetail,
  getSkillPackage,
  listSkillVersions,
  createSkillVersion,
  publishSkillVersion,
  revalidateSkillVersion,
} from "@/lib/api";
import type { SkillItem, SkillPackage, SkillVersion } from "@/lib/api";
import {
  useSkillEditorState,
  versionToEditorDraft,
  editorDraftToPayload,
} from "./useSkillEditorState";
import { buildCanonicalVersionFields } from "./canonicalFields";
import type { EditorDraft } from "./types";
import PromptEditor from "./PromptEditor";
import SchemaEditor from "./SchemaEditor";
import ModelConfigPanel from "./ModelConfigPanel";
import FormPreview from "./FormPreview";
import TestRunner from "./TestRunner";
import FileBindingsPanel from "./FileBindingsPanel";
import { SkillPackageInfoCard } from "./SkillPackageInfoCard";
import { PlatformAuthoringPanel } from "./PlatformAuthoringPanel";
import { SandboxGatePanel } from "./SandboxGatePanel";
import ScriptPanel from "./ScriptPanel";
import { RunContractPanel } from "./RunContractPanel";
import { LaunchContractPanel } from "./LaunchContractPanel";
import { EntryShellPolicyPanel } from "./EntryShellPolicyPanel";
import DecisionTreeEditorPanel from "./DecisionTreeEditorPanel";
import WeightedScoringEditorPanel from "./WeightedScoringEditorPanel";
import { skillVersionArchetype } from "./archetypeBundle";
import { Loader2, Save, Upload, ExternalLink, Check } from "lucide-react";

// ─── Types ───────────────────────────────────────────────────────────

type InlineSkillEditorProps = {
  skillId: string;
  refreshTrigger: number;
  fullEditorHref?: string;
  onDirtyChange?: (dirty: boolean) => void;
};

type LoadDataOptions = {
  nextVersionId?: string;
  preserveDraftSnapshot?: string;
};

// ─── Dirty detection ─────────────────────────────────────────────────

function draftSnapshot(d: EditorDraft): string {
  return JSON.stringify(d);
}

// ─── Component ───────────────────────────────────────────────────────

export default function InlineSkillEditor({
  skillId,
  refreshTrigger,
  fullEditorHref,
  onDirtyChange,
}: InlineSkillEditorProps) {
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [selectedVersion, setSelectedVersion] = useState<SkillVersion | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [revalidating, setRevalidating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewValues, setPreviewValues] = useState<Record<string, string>>({});
  const [toastMessage, setToastMessage] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);
  const [selectedPackage, setSelectedPackage] = useState<SkillPackage | null>(null);
  const [packageLoading, setPackageLoading] = useState(false);
  const [packageError, setPackageError] = useState<string | null>(null);

  const lastLoadedSnapshotRef = useRef<string>("");
  const [pendingRefresh, setPendingRefresh] = useState(false);
  const lastHandledTriggerRef = useRef(refreshTrigger);

  const [versionMeta, setVersionMeta] = useState<{
    runtime_status: string | null;
    runtime_error_text: string | null;
  }>({ runtime_status: null, runtime_error_text: null });

  const { draft, dispatch } = useSkillEditorState();
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const isDirty = !loading && Boolean(skill) && draftSnapshot(draft) !== lastLoadedSnapshotRef.current;

  const showToast = useCallback(
    (type: "success" | "error", text: string) => {
      setToastMessage({ type, text });
      setTimeout(() => setToastMessage(null), 3000);
    },
    []
  );

  // ─── Data Loading ────────────────────────────────────────────────

  const applyLoadedVersion = useCallback(
    (skillData: SkillItem, targetVersion?: SkillVersion) => {
      setSkill(skillData);
      setError(null);

      if (!targetVersion) {
        setSelectedVersion(null);
        return;
      }

      const nextDraft = versionToEditorDraft(targetVersion);
      setSelectedVersionId(targetVersion.skill_version_id);
      setSelectedVersion(targetVersion);
      dispatch({ type: "LOAD_FROM_VERSION", payload: targetVersion });
      lastLoadedSnapshotRef.current = draftSnapshot(nextDraft);
      setVersionMeta({
        runtime_status: targetVersion.runtime_status ?? null,
        runtime_error_text: targetVersion.runtime_error_text ?? null,
      });
    },
    [dispatch]
  );

  const loadData = useCallback(
    async ({ nextVersionId, preserveDraftSnapshot }: LoadDataOptions = {}) => {
      try {
        setError(null);
        const [skillData, versionList] = await Promise.all([
          getSkillDetail(skillId),
          listSkillVersions(skillId),
        ]);

        const targetVersion = nextVersionId
          ? versionList.find((v) => v.skill_version_id === nextVersionId)
          : versionList[0];

        if (preserveDraftSnapshot) {
          const currentSnapshot = draftSnapshot(draftRef.current);
          if (currentSnapshot !== preserveDraftSnapshot) {
            if (
              targetVersion &&
              currentSnapshot !== draftSnapshot(versionToEditorDraft(targetVersion))
            ) {
              setPendingRefresh(true);
            }
            return false;
          }
        }

        applyLoadedVersion(skillData, targetVersion);
        return true;
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载失败");
        return false;
      } finally {
        setLoading(false);
      }
    },
    [skillId, applyLoadedVersion]
  );

  // Initial load
  useEffect(() => {
    setLoading(true);
    setPendingRefresh(false);
    lastLoadedSnapshotRef.current = "";
    lastHandledTriggerRef.current = refreshTrigger;
    void loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skillId]);

  // Refresh trigger with dirty protection
  useEffect(() => {
    if (refreshTrigger === lastHandledTriggerRef.current) return;
    lastHandledTriggerRef.current = refreshTrigger;

    const isDirty = draftSnapshot(draft) !== lastLoadedSnapshotRef.current;
    if (isDirty) {
      setPendingRefresh(true);
    } else {
      const currentSnapshot = draftSnapshot(draft);
      void loadData({ preserveDraftSnapshot: currentSnapshot });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshTrigger]);

  const handleAcceptRefresh = useCallback(() => {
    setPendingRefresh(false);
    void loadData();
  }, [loadData]);

  const handleDismissRefresh = useCallback(() => {
    setPendingRefresh(false);
  }, []);

  // ─── Save (create new version draft) ────────────────────────────

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      const payload = {
        ...editorDraftToPayload(draft),
        ...buildCanonicalVersionFields({
          executionProfile:
            skill?.execution_profile === "general_flexible"
              ? "general_flexible"
              : "medical_strict",
          runtimeMode: draft.runtime_mode,
          runContract: draft.run_contract,
          entryShellPolicy: draft.entry_shell_policy,
          launchContract: draft.launch_contract,
        }),
      };
      const result = await createSkillVersion(skillId, payload);
      showToast("success", `已保存草稿: ${result.version_id.slice(0, 8)}`);
      await loadData({ nextVersionId: result.version_id });
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [draft, loadData, showToast, skill, skillId]);

  // ─── Publish ──────────────────────────────────────────────────

  const handlePublish = useCallback(async () => {
    if (!selectedVersionId) return;
    setPublishing(true);
    try {
      await publishSkillVersion(skillId, selectedVersionId);
      showToast("success", "已发布");
      await loadData({ nextVersionId: selectedVersionId });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "发布失败";
      if (msg.includes("sandbox") && msg.includes("pass")) {
        showToast("error", "发布被拒绝：当前版本尚未通过 Sandbox 验证。请先运行 Sandbox 测试。");
      } else {
        showToast("error", msg);
      }
    } finally {
      setPublishing(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Revalidate Runtime ─────────────────────────────────────────

  const handleRevalidate = useCallback(async () => {
    if (!selectedVersionId) return;
    setRevalidating(true);
    try {
      const result = await revalidateSkillVersion(skillId, selectedVersionId);
      showToast(
        result.runtime_status === "ready" ? "success" : "error",
        result.runtime_status === "ready"
          ? "运行时验证通过"
          : `运行时验证失败: ${result.runtime_error_text || "unknown"}`
      );
      await loadData({ nextVersionId: selectedVersionId });
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "验证失败");
    } finally {
      setRevalidating(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Derived State ─────────────────────────────────────────────

  const variables = draft.input_schema.map((f) => ({
    key: f.key,
    label: f.label,
  }));

  const isGeneralFlexible = skill?.execution_profile === "general_flexible";
  const isMedicalStrict = skill?.execution_profile === "medical_strict";
  const selectedVersionArchetype = skillVersionArchetype(selectedVersion);
  const isDecisionTree = selectedVersionArchetype === "decision_tree";
  const isWeightedScoring = selectedVersionArchetype === "weighted_scoring";
  const usesDedicatedArchetypeEditor = isDecisionTree || isWeightedScoring;

  useEffect(() => {
    const packageId = selectedVersion?.package_id;
    if (!packageId) {
      setSelectedPackage(null);
      setPackageError(null);
      setPackageLoading(false);
      return;
    }
    let cancelled = false;
    setSelectedPackage(null);
    setPackageError(null);
    setPackageLoading(true);
    void getSkillPackage(packageId)
      .then((pkg) => {
        if (cancelled) return;
        setSelectedPackage(pkg);
      })
      .catch((err) => {
        if (cancelled) return;
        setSelectedPackage(null);
        setPackageError(err instanceof Error ? err.message : "加载 package 详情失败");
      })
      .finally(() => {
        if (!cancelled) {
          setPackageLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [selectedVersion?.package_id]);

  useEffect(() => {
    onDirtyChange?.(isDirty);
  }, [isDirty, onDirtyChange]);

  useEffect(() => {
    return () => {
      onDirtyChange?.(false);
    };
  }, [onDirtyChange]);

  // ─── Loading / Error States ────────────────────────────────────

  if (loading) {
    return (
      <div className="flex items-center justify-center h-full">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error || !skill) {
    return (
      <div className="flex items-center justify-center h-full">
        <p className="text-sm text-muted-foreground">{error || "加载失败"}</p>
      </div>
    );
  }

  // ─── Render ────────────────────────────────────────────────────

  return (
    <div className="flex flex-col h-full bg-card">
      {/* Toast */}
      {toastMessage && (
        <div
          className={`fixed top-4 right-4 z-50 px-4 py-2.5 rounded-lg shadow-lg text-sm animate-in slide-in-from-top-2 ${
            toastMessage.type === "success"
              ? "bg-success-bg text-success-fg border border-success-border"
              : "bg-danger-bg text-danger-fg border border-danger-border"
          }`}
        >
          {toastMessage.text}
        </div>
      )}

      {/* Pending refresh bar */}
      {pendingRefresh && (
        <div className="px-3 py-2 bg-warning-bg border-b border-warning-border flex items-center justify-between text-xs text-warning-fg">
          <span>AI 已更新此技能，是否加载最新版本？（当前未保存的修改将丢失）</span>
          <div className="flex items-center gap-2 shrink-0 ml-2">
            <Button
              size="sm"
              className="h-7 bg-warning text-white hover:bg-warning/90"
              onClick={handleAcceptRefresh}
            >
              加载最新
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="h-7 border-warning-border hover:bg-warning-bg"
              onClick={handleDismissRefresh}
            >
              保留当前
            </Button>
          </div>
        </div>
      )}

      {/* Compact header */}
      <div className="flex items-center gap-2 px-3 py-2 border-b border-border bg-muted">
        <span className="text-sm font-medium text-foreground truncate">
          {skill.skill_name}
        </span>
        <Badge variant="secondary" className="text-xs shrink-0">
          {isGeneralFlexible ? "通用" : "医学"}
        </Badge>
        <div className="ml-auto flex items-center gap-2">
          <a
            href={fullEditorHref ?? `/skill-studio/prompt/${skillId}`}
            target="_blank"
            rel="noopener noreferrer"
            className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1"
          >
            <ExternalLink className="h-3 w-3" />
            完整编辑器
          </a>
          <Button
            variant="outline"
            size="sm"
            onClick={handleSave}
            disabled={saving || publishing || usesDedicatedArchetypeEditor}
            className={`h-7 text-xs ${
              isDirty && !saving && !usesDedicatedArchetypeEditor
                ? "border-warning-border text-warning-fg hover:bg-warning-bg"
                : ""
            }`}
            title={
              isDecisionTree
                ? "决策树版本请在“决策树”页签保存，避免误走通用 Prompt 版本路径"
                : isWeightedScoring
                  ? "加权评分版本请在“加权评分”页签预览，避免误走通用 Prompt 版本路径"
                : isDirty
                  ? "有未保存的修改"
                  : "所有修改已同步"
            }
          >
            {saving ? (
              <Loader2 className="h-3 w-3 mr-1 animate-spin" />
            ) : isDirty && !usesDedicatedArchetypeEditor ? (
              <Save className="h-3 w-3 mr-1" />
            ) : (
              <Check className="h-3 w-3 mr-1 text-success-fg" />
            )}
            {usesDedicatedArchetypeEditor ? "专用保存" : isDirty ? "保存" : "已同步"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={handlePublish}
            disabled={publishing || saving || !selectedVersionId || isWeightedScoring}
            className="h-7 text-xs"
            title={
              !selectedVersionId
                ? "请先选择一个版本"
                : isWeightedScoring
                  ? "加权评分版本仅在“加权评分”页签预览，不需要走通用发布按钮"
                : isMedicalStrict
                  ? "医学模式需先通过 Sandbox 验证才能发布"
                  : isDirty
                    ? "建议先保存再发布"
                    : "发布当前版本"
            }
          >
            {publishing ? (
              <Loader2 className="h-3 w-3 mr-1 animate-spin" />
            ) : (
              <Upload className="h-3 w-3 mr-1" />
            )}
            发布
          </Button>
        </div>
      </div>

      {/* Tabbed content */}
      <div className="flex-1 overflow-y-auto">
        <div className="p-3">
          <div className="mb-3">
            <SkillPackageInfoCard
              packageId={selectedVersion?.package_id}
              packageData={selectedPackage}
              loading={packageLoading}
              error={packageError}
            />
          </div>
          <Tabs defaultValue="prompt" className="w-full">
            <TabsList className="w-full justify-start">
              <TabsTrigger value="prompt" className="text-xs">Prompt</TabsTrigger>
              {isDecisionTree && (
                <TabsTrigger value="decision-tree" className="text-xs">决策树</TabsTrigger>
              )}
              {isWeightedScoring && (
                <TabsTrigger value="weighted-scoring" className="text-xs">加权评分</TabsTrigger>
              )}
              <TabsTrigger value="authoring" className="text-xs">平台草稿</TabsTrigger>
              <TabsTrigger value="fields" className="text-xs">字段</TabsTrigger>
              <TabsTrigger value="model" className="text-xs">模型</TabsTrigger>
              {isGeneralFlexible && (
                <TabsTrigger value="runtime" className="text-xs">运行时</TabsTrigger>
              )}
              {isGeneralFlexible && (
                <TabsTrigger value="scripts" className="text-xs">脚本</TabsTrigger>
              )}
              <TabsTrigger value="test" className="text-xs">测试</TabsTrigger>
            </TabsList>

            {/* Prompt Tab */}
            <TabsContent value="prompt" className="mt-3">
              <div className="space-y-3">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-muted-foreground">
                    用途说明
                  </label>
                  <Textarea
                    className="resize-none text-sm"
                    rows={2}
                    placeholder="描述此技能的用途..."
                    value={draft.clinical_intent ?? ""}
                    onChange={(e) =>
                      dispatch({
                        type: "SET_CLINICAL_INTENT",
                        payload: e.target.value,
                      })
                    }
                  />
                </div>
                <Separator />
                <PromptEditor
                  value={draft.prompt_template}
                  onChange={(val) =>
                    dispatch({ type: "SET_PROMPT", payload: val })
                  }
                  variables={variables}
                />
              </div>
            </TabsContent>

            {/* Fields Tab */}
            <TabsContent value="fields" className="mt-3">
              <SchemaEditor
                fields={draft.input_schema}
                onChange={(fields) =>
                  dispatch({ type: "SET_SCHEMA", payload: fields })
                }
              />
            </TabsContent>

            {isDecisionTree && (
              <TabsContent value="decision-tree" className="mt-3">
                <DecisionTreeEditorPanel
                  skillId={skillId}
                  version={selectedVersion}
                  showToast={showToast}
                  onSaved={async (versionId) => {
                    await loadData({ nextVersionId: versionId });
                  }}
                />
              </TabsContent>
            )}

            {isWeightedScoring && (
              <TabsContent value="weighted-scoring" className="mt-3">
                <WeightedScoringEditorPanel
                  skillId={skillId}
                  version={selectedVersion}
                  showToast={showToast}
                  onSaved={async (versionId) => {
                    await loadData({ nextVersionId: versionId });
                  }}
                />
              </TabsContent>
            )}

            <TabsContent value="authoring" className="mt-3">
              <PlatformAuthoringPanel
                sectionSchema={draft.section_schema}
                factsContract={draft.facts_contract}
                reportTemplate={draft.report_template}
                authoringMeta={draft.authoring_meta}
                inheritedValues={{
                  sectionSchema: selectedVersion?.section_schema,
                  factsContract: selectedVersion?.facts_contract,
                  reportTemplate: selectedVersion?.report_template,
                  authoringMeta: selectedVersion?.authoring_meta,
                }}
                onSectionSchemaChange={(value) =>
                  dispatch({ type: "SET_SECTION_SCHEMA", payload: value })
                }
                onFactsContractChange={(value) =>
                  dispatch({ type: "SET_FACTS_CONTRACT", payload: value })
                }
                onReportTemplateChange={(value) =>
                  dispatch({ type: "SET_REPORT_TEMPLATE", payload: value })
                }
                onAuthoringMetaChange={(value) =>
                  dispatch({ type: "SET_AUTHORING_META", payload: value })
                }
              />
            </TabsContent>

            {/* Model Config Tab */}
            <TabsContent value="model" className="mt-3">
              <ModelConfigPanel
                config={draft.model_config}
                onChange={(config) =>
                  dispatch({ type: "SET_MODEL_CONFIG", payload: config })
                }
              />
            </TabsContent>

            {/* Runtime Tab (general_flexible only) */}
            {isGeneralFlexible && (
              <TabsContent value="runtime" className="mt-3">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">运行模式</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">
                        Runtime Mode
                      </label>
                      <Select
                        value={draft.runtime_mode ?? "default"}
                        onValueChange={(val) =>
                          dispatch({
                            type: "SET_RUNTIME_MODE",
                            payload: val as "default" | "deep_agent" | "workflow",
                          })
                        }
                      >
                        <SelectTrigger className="text-sm">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="default">Default（纯 LLM）</SelectItem>
                          <SelectItem value="deep_agent">Deep Agent（沙箱执行）</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    {draft.runtime_mode === "deep_agent" && (
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-muted-foreground">
                          Agent Policy (JSON)
                        </label>
                        <Textarea
                          className="text-sm font-mono resize-none"
                          rows={6}
                          placeholder='{"sandbox_image": "skill-runtime:latest", ...}'
                          value={draft.agent_policy_text ?? ""}
                          onChange={(e) =>
                            dispatch({
                              type: "SET_AGENT_POLICY_TEXT",
                              payload: e.target.value,
                            })
                          }
                          onBlur={(e) => {
                            try {
                              const parsed = JSON.parse(e.target.value);
                              dispatch({ type: "SET_AGENT_POLICY", payload: parsed });
                            } catch {
                              // invalid JSON
                            }
                          }}
                        />
                      </div>
                    )}

                    {/* Deep Agent guidance */}
                    {draft.runtime_mode === "deep_agent" && (
                      <Card className="border-warning-border bg-warning-bg">
                        <CardContent className="py-3 space-y-2">
                          <p className="text-sm font-medium text-warning-fg">
                            Deep Agent 模式需要额外配置
                          </p>
                          <ul className="text-xs text-warning-fg space-y-1 list-disc pl-4">
                            <li>确保至少绑定一个参考依据或操作对象文件</li>
                            <li>配置 Agent Policy（沙箱参数、超时时间等）</li>
                            <li>建议先在"测试"标签页验证运行效果</li>
                          </ul>
                        </CardContent>
                      </Card>
                    )}

                    <Separator />

                    <RunContractPanel
                      value={draft.run_contract}
                      skillScope={skill.skill_scope ?? "case"}
                      onChange={(updated) =>
                        dispatch({ type: "SET_RUN_CONTRACT", payload: updated })
                      }
                      saving={saving}
                    />

                    <Separator />

                    <LaunchContractPanel
                      value={draft.launch_contract}
                      skillScope={skill.skill_scope ?? "case"}
                      runtimeMode={draft.runtime_mode}
                      runtimeAdapter={draft.runtime_adapter ?? selectedVersion?.runtime_adapter ?? null}
                      onChange={(updated) =>
                        dispatch({ type: "SET_LAUNCH_CONTRACT", payload: updated })
                      }
                      saving={saving}
                    />

                    <Separator />

                    <EntryShellPolicyPanel
                      value={draft.entry_shell_policy}
                      skillScope={skill.skill_scope ?? "case"}
                      runtimeMode={draft.runtime_mode}
                      launchContract={draft.launch_contract}
                      onChange={(updated) =>
                        dispatch({ type: "SET_ENTRY_SHELL_POLICY", payload: updated })
                      }
                      saving={saving}
                    />

                    {/* Runtime status */}
                    {draft.runtime_mode === "deep_agent" && (
                      <div className="rounded-md border border-border p-3 space-y-2">
                        <div className="text-xs font-medium text-muted-foreground">
                          运行时状态
                        </div>
                        <div className="flex items-center gap-2">
                          <span className={`text-xs px-2 py-0.5 rounded-full ${
                            versionMeta.runtime_status === "ready"
                              ? "bg-success-bg text-success-fg"
                              : versionMeta.runtime_status === "failed"
                              ? "bg-danger-bg text-danger-fg"
                              : "bg-warning-bg text-warning-fg"
                          }`}>
                            {versionMeta.runtime_status ?? "pending"}
                          </span>
                        </div>
                        {versionMeta.runtime_error_text && (
                          <pre className="text-xs bg-danger-bg text-danger-fg p-2 rounded whitespace-pre-wrap">
                            {versionMeta.runtime_error_text}
                          </pre>
                        )}
                        {versionMeta.runtime_status !== "ready" && (
                          <Button
                            size="sm"
                            className="text-xs h-7"
                            disabled={revalidating}
                            onClick={handleRevalidate}
                          >
                            {revalidating ? "验证中..." : "重新验证运行时"}
                          </Button>
                        )}
                      </div>
                    )}

                    {/* File bindings */}
                    <Separator />
                    <FileBindingsPanel
                      skillId={skillId}
                      showToast={showToast}
                    />
                  </CardContent>
                </Card>
              </TabsContent>
            )}

            {/* Scripts Tab */}
            {isGeneralFlexible && (
              <TabsContent value="scripts" className="mt-3">
                <ScriptPanel skillId={skillId} />
              </TabsContent>
            )}

            {/* Test Tab */}
            <TabsContent value="test" className="mt-3">
              <div className="space-y-4">
                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">表单预览</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <FormPreview
                      fields={draft.input_schema}
                      values={previewValues}
                      onChange={setPreviewValues}
                    />
                  </CardContent>
                </Card>

                {isMedicalStrict && selectedVersionId && (
                  <>
                    <Separator />
                    <SandboxGatePanel
                      skillVersionId={selectedVersionId}
                      showToast={showToast}
                    />
                  </>
                )}

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">测试运行</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <TestRunner
                      promptTemplate={draft.prompt_template}
                      inputs={previewValues}
                      modelConfig={draft.model_config}
                      skillId={skillId}
                      skillVersionId={selectedVersionId}
                      runtimeMode={draft.runtime_mode ?? "default"}
                      executionProtocol={
                        (draft.execution_protocol === "tool_runtime_v1"
                          ? "tool_runtime_v1"
                          : "code_block_v1")
                      }
                      agentPolicyText={draft.agent_policy_text}
                      capabilityType={skill?.capability_type ?? undefined}
                      sectionSchema={draft.section_schema}
                      factsContract={draft.facts_contract}
                      reportTemplate={draft.report_template}
                      authoringMeta={draft.authoring_meta}
                      runtimeStatus={versionMeta.runtime_status}
                      runtimeErrorText={versionMeta.runtime_error_text}
                      inlineArtifacts
                    />
                  </CardContent>
                </Card>
              </div>
            </TabsContent>
          </Tabs>
        </div>
      </div>
    </div>
  );
}
