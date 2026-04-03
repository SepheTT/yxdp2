"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import {
  getSkillDetail,
  listSkillVersions,
  createSkillVersion,
  publishSkillVersion,
  updateSkillMeta,
  revalidateSkillVersion,
} from "@/lib/api";
import type { SkillItem, SkillVersion } from "@/lib/api";
import {
  useSkillEditorState,
  applySkillScopeToDraft,
  versionToEditorDraft,
  editorDraftToPayload,
  createEmptyEditorDraft,
} from "./useSkillEditorState";
import {
  CAPABILITY_TYPE_SUGGESTIONS,
  createDefaultRunContract,
} from "./types";
import EditorHeader from "./EditorHeader";
import PromptEditor from "./PromptEditor";
import SchemaEditor from "./SchemaEditor";
import ModelConfigPanel from "./ModelConfigPanel";
import FormPreview from "./FormPreview";
import TestRunner from "./TestRunner";
import SkillResourcePanel from "./SkillResourcePanel";
import { RunContractPanel } from "./RunContractPanel";
import { SkillConfigPanel } from "./SkillConfigPanel";
import { FlaskConical, Loader2, Sparkles } from "lucide-react";

// ─── Types ───────────────────────────────────────────────────────────

type SkillEditorPageProps = {
  skillId: string;
  backHref?: string;
};

// ─── Component ───────────────────────────────────────────────────────

export function SkillEditorPage({ skillId, backHref = "/skills" }: SkillEditorPageProps) {
  const leaveIntentRef = useRef<"back" | "history" | null>(null);
  const suppressNextPopStateRef = useRef(false);
  const allowHistoryLeaveRef = useRef(false);
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [revalidating, setRevalidating] = useState(false);
  const [versionSwitchConfirmOpen, setVersionSwitchConfirmOpen] = useState(false);
  const [pendingVersionId, setPendingVersionId] = useState<string | null>(null);
  const [leaveConfirmOpen, setLeaveConfirmOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [skillName, setSkillName] = useState("");
  const [skillScope, setSkillScope] = useState<"case" | "general">("case");
  const [capabilityType, setCapabilityType] = useState("");
  const [previewValues, setPreviewValues] = useState<Record<string, string>>(
    {}
  );

  const { draft, dispatch } = useSkillEditorState();

  const showToast = useCallback(
    (type: "success" | "error", text: string) => {
      if (type === "success") {
        toast.success(text);
        return;
      }
      toast.error(text);
    },
    []
  );

  // ─── Data Loading ────────────────────────────────────────────────

  const loadData = useCallback(
    async (nextVersionId?: string) => {
      try {
        const [skillData, versionList] = await Promise.all([
          getSkillDetail(skillId),
          listSkillVersions(skillId),
        ]);
        setSkill(skillData);
        setVersions(versionList);
        setSkillName(skillData.skill_name);
        setSkillScope(skillData.skill_scope === "general" ? "general" : "case");
        setCapabilityType(skillData.capability_type ?? "");

        const targetVersion = nextVersionId
          ? versionList.find((v) => v.skill_version_id === nextVersionId)
          : versionList.find((v) => v.is_published) ?? versionList[0];

        if (targetVersion) {
          setSelectedVersionId(targetVersion.skill_version_id);
          dispatch({
            type: "LOAD_FROM_VERSION",
            payload: targetVersion,
          });
        } else {
          setSelectedVersionId("");
          dispatch({
            type: "RESET_EMPTY_DRAFT_FOR_SCOPE",
            payload: skillData?.skill_scope ?? "case",
          });
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载失败");
      } finally {
        setLoading(false);
      }
    },
    [skillId, dispatch]
  );

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const selectedVersion = versions.find((v) => v.skill_version_id === selectedVersionId);
  const baselineDraft = useMemo(() => {
    if (selectedVersion) return versionToEditorDraft(selectedVersion);
    // Zero-version skill: compare against scope-aware empty draft
    const empty = createEmptyEditorDraft(skillScope);
    return {
      ...empty,
      run_contract: createDefaultRunContract(skillScope),
      _rawSkillConfig: {},
    };
  }, [selectedVersion, skillScope]);
  const draftForPersistence = useMemo(
    () => applySkillScopeToDraft(draft, skillScope),
    [draft, skillScope],
  );
  const hasSkillNameChange = Boolean(skill && skillName.trim() !== skill.skill_name);
  const hasSkillScopeChange = Boolean(skill && skillScope !== (skill.skill_scope === "general" ? "general" : "case"));
  const hasCapabilityTypeChange = Boolean(
    skill && capabilityType.trim() !== String(skill.capability_type ?? "").trim(),
  );
  const hasDraftChanges = Boolean(
    JSON.stringify(draftForPersistence) !== JSON.stringify(baselineDraft),
  );
  const hasMetaChanges = hasSkillNameChange || hasSkillScopeChange || hasCapabilityTypeChange;
  const hasUnsavedDraftChanges = hasMetaChanges || hasDraftChanges;

  // ─── Version Switch ──────────────────────────────────────────────

  const handleVersionChange = useCallback(
    (versionId: string) => {
      if (versionId === selectedVersionId) {
        return;
      }
      const version = versions.find((v) => v.skill_version_id === versionId);
      if (!version) {
        return;
      }
      if (hasUnsavedDraftChanges) {
        setPendingVersionId(versionId);
        setVersionSwitchConfirmOpen(true);
        return;
      }
      setSelectedVersionId(versionId);
      dispatch({ type: "LOAD_FROM_VERSION", payload: version });
    },
    [dispatch, hasUnsavedDraftChanges, selectedVersionId, versions]
  );

  // ─── Save ────────────────────────────────────────────────────────

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      let updatedMeta = false;
      if (skill && (hasMetaChanges || hasDraftChanges)) {
        const metaPayload: {
          skill_name?: string;
          skill_scope?: "case" | "general";
          capability_type?: string | null;
        } = {};
        if (skillName.trim() && skillName.trim() !== skill.skill_name) {
          metaPayload.skill_name = skillName.trim();
        }
        if (skillScope !== (skill.skill_scope === "general" ? "general" : "case")) {
          metaPayload.skill_scope = skillScope;
        }
        if (capabilityType.trim() !== String(skill.capability_type ?? "").trim()) {
          metaPayload.capability_type = capabilityType.trim() || null;
        }
        if (Object.keys(metaPayload).length > 0) {
          await updateSkillMeta(skillId, metaPayload);
          updatedMeta = true;
        }
      }
      if (hasDraftChanges) {
        const payload = editorDraftToPayload(draftForPersistence);
        const result = await createSkillVersion(skillId, payload);
        showToast("success", `版本已保存: ${result.version_id.slice(0, 8)}`);
        await loadData(result.version_id);
      } else if (updatedMeta) {
        showToast("success", "技能元数据已保存");
        await loadData(selectedVersionId || undefined);
      } else {
        showToast("success", "当前没有需要保存的改动");
      }
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [
    capabilityType,
    draftForPersistence,
    hasDraftChanges,
    hasMetaChanges,
    loadData,
    selectedVersionId,
    showToast,
    skill,
    skillId,
    skillName,
    skillScope,
  ]);

  // ─── Publish ─────────────────────────────────────────────────────

  const handlePublish = useCallback(async () => {
    if (!selectedVersionId) return;
    setPublishing(true);
    try {
      const result = await publishSkillVersion(skillId, selectedVersionId);
      const warnings = result.warnings ?? [];
      if (warnings.length > 0) {
        showToast("error", `发布成功，但有警告: ${warnings.join("; ")}`);
      } else {
        showToast("success", "发布成功");
      }
      await loadData(selectedVersionId);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Revalidate Runtime ───────────────────────────────────────────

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
      await loadData(selectedVersionId);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "验证失败");
    } finally {
      setRevalidating(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Derived State ───────────────────────────────────────────────

  const variables = draft.input_schema.map((f) => ({
    key: f.key,
    label: f.label,
  }));

  const isMedicalStrict = skill?.execution_profile === "medical_strict";
  const isGeneralFlexible = skill?.execution_profile === "general_flexible";

  function confirmVersionSwitch() {
    if (!pendingVersionId) {
      setVersionSwitchConfirmOpen(false);
      return;
    }
    const nextVersion = versions.find((version) => version.skill_version_id === pendingVersionId);
    setVersionSwitchConfirmOpen(false);
    setPendingVersionId(null);
    if (!nextVersion) {
      return;
    }
    setSelectedVersionId(nextVersion.skill_version_id);
    dispatch({ type: "LOAD_FROM_VERSION", payload: nextVersion });
  }

  function requestLeaveEditor() {
    if (hasUnsavedDraftChanges) {
      leaveIntentRef.current = "back";
      setLeaveConfirmOpen(true);
      return;
    }
    leaveIntentRef.current = null;
    window.location.href = backHref;
  }

  function confirmLeaveEditor() {
    setLeaveConfirmOpen(false);
    if (leaveIntentRef.current === "history") {
      allowHistoryLeaveRef.current = true;
      window.history.back();
      leaveIntentRef.current = null;
      return;
    }
    leaveIntentRef.current = null;
    window.location.href = backHref;
  }

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedDraftChanges) {
        return;
      }
      event.preventDefault();
      event.returnValue = "";
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [hasUnsavedDraftChanges]);

  useEffect(() => {
    const handlePopState = () => {
      if (allowHistoryLeaveRef.current) {
        allowHistoryLeaveRef.current = false;
        return;
      }
      if (suppressNextPopStateRef.current) {
        suppressNextPopStateRef.current = false;
        return;
      }
      if (!hasUnsavedDraftChanges) {
        return;
      }

      leaveIntentRef.current = "history";
      setLeaveConfirmOpen(true);
      suppressNextPopStateRef.current = true;
      window.history.go(1);
    };

    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [hasUnsavedDraftChanges]);

  // ─── Loading / Error States ──────────────────────────────────────

  if (loading) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "创作中心", href: hasUnsavedDraftChanges ? undefined : backHref },
            { label: "Prompt 编辑" },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </Main>
      </>
    );
  }

  if (error || !skill) {
    return (
      <>
        <Header
          breadcrumbs={[
            { label: "创作中心", href: hasUnsavedDraftChanges ? undefined : backHref },
            { label: "Prompt 编辑" },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <div className="space-y-2 text-center">
            <p className="text-lg text-foreground">{error || "Skill 不存在"}</p>
            <Link href={backHref} className="text-sm text-info-fg hover:underline">
              返回上一级
            </Link>
          </div>
        </Main>
      </>
    );
  }

  // ─── Render ──────────────────────────────────────────────────────

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "创作中心", href: hasUnsavedDraftChanges ? undefined : backHref },
          { label: "Prompt 编辑" },
        ]}
      />
      <Main fixed className="gap-6">
        <section className="shrink-0 rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.12),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.15fr_0.85fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="bg-background/70">
                  Prompt Studio
                </Badge>
                <Badge
                  variant={skill.execution_profile === "medical_strict" ? "destructive" : "secondary"}
                  className="bg-background/80"
                >
                  {skill.execution_profile === "medical_strict" ? "医学" : "通用"}
                </Badge>
                <Badge variant="secondary" className="bg-background/80">
                  版本 {versions.length} 个
                </Badge>
                {selectedVersion ? (
                  <Badge variant="secondary" className="bg-background/80">
                    当前 {selectedVersion.version_label}
                  </Badge>
                ) : null}
                <Badge variant={hasUnsavedDraftChanges ? "warning" : "secondary"} className="bg-background/80">
                  {hasUnsavedDraftChanges ? "有未保存修改" : "已同步"}
                </Badge>
              </div>

              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  {skill.skill_name}
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  聚合 Prompt、输入字段、运行时和测试预览，方便在同一个工作台里完成配置、预览和试跑。
                </p>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  输入字段
                </div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">
                  {draft.input_schema.length}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  表单预览会同步读取当前 schema。
                </div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/85 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  测试模式
                </div>
                <div className="mt-2 flex items-center gap-2 text-lg font-semibold tracking-tight text-foreground">
                  <FlaskConical className="h-4 w-4 text-info-fg" />
                  {draft.runtime_mode ?? "default"}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  右侧面板可以直接试跑当前草稿。
                </div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">
                  发布状态
                </div>
                <div className="mt-2 flex items-center gap-2 text-lg font-semibold tracking-tight text-foreground">
                  <Sparkles className="h-4 w-4 text-success-fg" />
                  {skill.status}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  通过顶部版本切换可查看历史版本。
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-[28px] border border-border/70 bg-card shadow-sm">
          <EditorHeader
            skill={skill}
            versions={versions}
            selectedVersionId={selectedVersionId}
            onVersionChange={handleVersionChange}
            onSave={handleSave}
            onPublish={handlePublish}
            onReload={() => void loadData()}
            saving={saving}
            publishing={publishing}
            skillName={skillName}
            onNameChange={setSkillName}
            backHref={backHref}
            onBackClick={requestLeaveEditor}
          />

          <div className="flex min-h-0 flex-1 overflow-hidden">
            <div className="w-[55%] overflow-y-auto border-r border-border">
              <div className="p-4">
                <Tabs defaultValue="prompt" className="w-full">
                  <TabsList className="w-full justify-start">
                    <TabsTrigger value="prompt">Prompt</TabsTrigger>
                    <TabsTrigger value="fields">输入字段</TabsTrigger>
                    <TabsTrigger value="model">模型配置</TabsTrigger>
                    <TabsTrigger value="resources">资源</TabsTrigger>
                    {isGeneralFlexible && (
                      <TabsTrigger value="runtime">运行时</TabsTrigger>
                    )}
                    {isMedicalStrict && (
                      <TabsTrigger value="rules">规则</TabsTrigger>
                    )}
                  </TabsList>

                  <TabsContent value="prompt" className="mt-4">
                    <div className="space-y-3">
                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-muted-foreground">
                          临床意图
                        </label>
                        <Textarea
                          className="resize-none text-sm"
                          rows={2}
                          placeholder="描述此 Skill 的临床用途..."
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

                  <TabsContent value="fields" className="mt-4">
                    <SchemaEditor
                      fields={draft.input_schema}
                      onChange={(fields) =>
                        dispatch({ type: "SET_SCHEMA", payload: fields })
                      }
                    />
                  </TabsContent>

                  <TabsContent value="model" className="mt-4">
                    <ModelConfigPanel
                      config={draft.model_config}
                      onChange={(config) =>
                        dispatch({ type: "SET_MODEL_CONFIG", payload: config })
                      }
                    />
                  </TabsContent>

                  {isGeneralFlexible && (
                    <TabsContent value="runtime" className="mt-4">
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
                                className="resize-none font-mono text-sm"
                                rows={6}
                                placeholder='{"sandbox_image": "skill-runtime:latest", "allow_code_execution": true, "allowed_paths": ["/input", "/work", "/output"], "max_steps": 20, "timeout_seconds": 300}'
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
                                    // invalid JSON — user can fix and re-blur
                                  }
                                }}
                              />
                            </div>
                          )}

                          {selectedVersion && (
                            <div className="space-y-2 rounded-md border border-border p-3">
                              <div className="text-xs font-medium text-muted-foreground">
                                当前版本运行时状态
                              </div>
                              <div className="flex items-center gap-2">
                                <span className="text-sm">
                                  模式:{" "}
                                  <code className="rounded bg-muted px-1">
                                    {selectedVersion.runtime_mode ?? "default"}
                                  </code>
                                </span>
                                {selectedVersion.runtime_mode === "deep_agent" ? (
                                  <span className="text-sm flex items-center gap-1">
                                    协议:{" "}
                                    <select
                                      value={draft.execution_protocol ?? "code_block_v1"}
                                      onChange={(e) => dispatch({ type: "SET_EXECUTION_PROTOCOL", payload: e.target.value })}
                                      className="rounded border border-border bg-muted px-1.5 py-0.5 text-xs"
                                    >
                                      <option value="code_block_v1">code_block_v1（代码块）</option>
                                      <option
                                        value="tool_runtime_v1"
                                        disabled={!selectedVersion.has_bundle}
                                      >
                                        tool_runtime_v1（工具调用）{!selectedVersion.has_bundle ? " — 需要 bundle" : ""}
                                      </option>
                                    </select>
                                  </span>
                                ) : null}
                                {selectedVersion.runtime_mode === "deep_agent" && (
                                  <span
                                    className={`rounded-full px-2 py-0.5 text-xs ${
                                      selectedVersion.runtime_status === "ready"
                                        ? "bg-success-bg text-success-fg"
                                        : selectedVersion.runtime_status === "failed"
                                          ? "bg-danger-bg text-danger-fg"
                                          : "bg-warning-bg text-warning-fg"
                                    }`}
                                  >
                                    {selectedVersion.runtime_status ?? "pending"}
                                  </span>
                                )}
                              </div>
                              {selectedVersion.runtime_error_text && (
                                <pre className="whitespace-pre-wrap rounded bg-danger-bg p-2 text-xs text-danger-fg">
                                  {selectedVersion.runtime_error_text}
                                </pre>
                              )}
                              {selectedVersion.runtime_mode === "deep_agent" &&
                              selectedVersion.runtime_status !== "ready" ? (
                                <Button
                                  size="sm"
                                  className="h-7 text-xs"
                                  disabled={revalidating}
                                  onClick={handleRevalidate}
                                >
                                  {revalidating ? "验证中..." : "重新验证运行时"}
                                </Button>
                              ) : null}
                            </div>
                          )}
                        </CardContent>
                      </Card>
                    </TabsContent>
                  )}

                  {isMedicalStrict && (
                    <TabsContent value="rules" className="mt-4">
                      <Card>
                        <CardHeader>
                          <CardTitle className="text-sm">规则模板</CardTitle>
                        </CardHeader>
                        <CardContent>
                          <Textarea
                            className="resize-none font-mono text-sm"
                            rows={12}
                            placeholder="规则模板 JSON (数组)..."
                            value={JSON.stringify(draft.rule_templates ?? [], null, 2)}
                            onChange={(e) => {
                              try {
                                const parsed = JSON.parse(e.target.value);
                                dispatch({
                                  type: "SET_RULES",
                                  payload: parsed,
                                });
                              } catch {
                                // Let user finish typing
                              }
                            }}
                          />
                        </CardContent>
                      </Card>
                      <Card className="mt-3">
                        <CardHeader>
                          <CardTitle className="text-sm">风险映射规则</CardTitle>
                        </CardHeader>
                        <CardContent>
                          <Textarea
                            className="resize-none font-mono text-sm"
                            rows={8}
                            placeholder="风险映射规则 JSON (数组)..."
                            value={JSON.stringify(
                              draft.risk_mapping_rules ?? [],
                              null,
                              2,
                            )}
                            onChange={(e) => {
                              try {
                                const parsed = JSON.parse(e.target.value);
                                dispatch({
                                  type: "SET_RISK_MAPPING",
                                  payload: parsed,
                                });
                              } catch {
                                // Let user finish typing
                              }
                            }}
                          />
                        </CardContent>
                      </Card>
                    </TabsContent>
                  )}

                  <TabsContent value="resources" className="mt-4">
                    <SkillResourcePanel
                      skillId={skillId}
                      executionProfile={skill?.execution_profile}
                      dataSourceActive={
                        draft.required_assets.includes("data_source")
                        || draft.run_contract.needs_data_source
                      }
                      showToast={showToast}
                    />
                  </TabsContent>
                </Tabs>
              </div>
            </div>

            <div className="w-[45%] overflow-y-auto bg-card">
              <div className="space-y-4 p-4">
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

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">Skill 基础信息</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="space-y-1.5">
                      <Label htmlFor="editor-skill-scope" className="text-xs font-medium text-muted-foreground">
                        Skill Scope
                      </Label>
                      <Select
                        value={skillScope}
                        onValueChange={(value) => {
                          const nextScope = value as "case" | "general";
                          setSkillScope(nextScope);
                          dispatch({ type: "APPLY_SKILL_SCOPE_RULES", payload: nextScope });
                        }}
                      >
                        <SelectTrigger id="editor-skill-scope" className="text-sm">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="case">case</SelectItem>
                          <SelectItem value="general">general</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1.5">
                      <Label htmlFor="editor-capability-type" className="text-xs font-medium text-muted-foreground">
                        Capability Type
                      </Label>
                      <Input
                        id="editor-capability-type"
                        value={capabilityType}
                        onChange={(e) => setCapabilityType(e.target.value)}
                        list="editor-capability-type-options"
                        placeholder="例如 chart_qc"
                      />
                      <datalist id="editor-capability-type-options">
                        {CAPABILITY_TYPE_SUGGESTIONS.map((item) => (
                          <option key={item} value={item} />
                        ))}
                      </datalist>
                      <p className="text-xs text-muted-foreground">
                        可自由输入，建议优先复用现有能力类型：`chart_qc`、`medication_analysis`、`directory_query`。
                      </p>
                    </div>
                  </CardContent>
                </Card>

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">运行配置</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <RunContractPanel
                      value={draft.run_contract}
                      skillScope={skillScope}
                      onChange={(updated) => dispatch({ type: "SET_RUN_CONTRACT", payload: updated })}
                      saving={saving}
                    />
                  </CardContent>
                </Card>

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">Skill Config</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <SkillConfigPanel
                      skillScope={skillScope}
                      requiredCaseViews={draft.required_case_views}
                      requiredAssets={draft.required_assets}
                      derivedViews={draft.derived_views}
                      onRequiredCaseViewsChange={(value) =>
                        dispatch({ type: "SET_REQUIRED_CASE_VIEWS", payload: value })
                      }
                      onRequiredAssetsChange={(value) =>
                        dispatch({ type: "SET_REQUIRED_ASSETS", payload: value })
                      }
                      onDerivedViewsChange={(value) =>
                        dispatch({ type: "SET_DERIVED_VIEWS", payload: value })
                      }
                      saving={saving}
                    />
                  </CardContent>
                </Card>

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
                      agentPolicyText={draft.agent_policy_text}
                      runtimeStatus={selectedVersion?.runtime_status}
                      runtimeErrorText={selectedVersion?.runtime_error_text}
                    />
                  </CardContent>
                </Card>

                {isMedicalStrict && (
                  <Card>
                    <CardHeader className="py-3">
                      <CardTitle className="text-sm">禁忌说明</CardTitle>
                    </CardHeader>
                    <CardContent>
                      <Textarea
                        className="resize-none text-sm"
                        rows={4}
                        placeholder="填写禁忌症相关说明..."
                        value={draft.contraindication_notes ?? ""}
                        onChange={(e) =>
                          dispatch({
                            type: "SET_CONTRAINDICATION",
                            payload: e.target.value,
                          })
                        }
                      />
                    </CardContent>
                  </Card>
                )}
              </div>
            </div>
          </div>
        </section>
      </Main>
      <AlertDialog
        open={versionSwitchConfirmOpen}
        onOpenChange={(open) => {
          setVersionSwitchConfirmOpen(open);
          if (!open) {
            setPendingVersionId(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>切换版本会丢失当前未保存的 Prompt 修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前编辑区里还有未保存的 Prompt、字段或运行时修改。继续切换版本后，这些改动会被放弃。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在当前版本</AlertDialogCancel>
            <AlertDialogAction onClick={confirmVersionSwitch}>放弃修改并切换</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={leaveConfirmOpen}
        onOpenChange={(open) => {
          setLeaveConfirmOpen(open);
          if (!open) {
            leaveIntentRef.current = null;
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>离开编辑器会丢失当前未保存的 Prompt 修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前编辑区里还有未保存的 Prompt、字段或运行时修改。如果现在离开，这些内容不会自动保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在这里</AlertDialogCancel>
            <AlertDialogAction onClick={confirmLeaveEditor}>放弃修改并离开</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
