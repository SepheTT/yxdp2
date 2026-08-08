"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, CheckCircle2, Loader2, MessageSquare, Play, Save, Send } from "lucide-react";
import { toast } from "sonner";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import TestRunner from "@/components/skill-editor/TestRunner";
import EnhancedFilePicker, { type SelectedFileWithRole } from "@/components/skill-editor/EnhancedFilePicker";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  ApiRequestError,
  createSkillVersion,
  getFeatureFlags,
  getSkillDetail,
  type SavedVersionPreviewDetail,
  listSkillVersions,
  publishSkillVersion,
  upgradeWorkflowV1ToV2,
  type SkillItem,
  type SkillVersion,
} from "@/lib/api";
import { GeneralWorkflowCanvas } from "./GeneralWorkflowCanvas";
import {
  normalizeGeneralWorkflowDefinition,
  validateGeneralWorkflowForCanvas,
  type GeneralWorkflowDefinition,
} from "./general-workflow-definition";

export function GeneralWorkflowEditorPage({ skillId }: { skillId?: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedVersionId = searchParams.get("version_id");
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [definition, setDefinition] = useState<GeneralWorkflowDefinition | null>(null);
  const [savedDefinitionText, setSavedDefinitionText] = useState("");
  const [loading, setLoading] = useState(Boolean(skillId));
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewInputs, setPreviewInputs] = useState<Record<string, string>>({});
  const [previewFiles, setPreviewFiles] = useState<SelectedFileWithRole[]>([]);
  const [previewFilePickerOpen, setPreviewFilePickerOpen] = useState(false);
  const [previewRun, setPreviewRun] = useState<{
    runId: string | null;
    running: boolean;
    detail: SavedVersionPreviewDetail | null;
  } | null>(null);

  const selectedVersion = versions.find((version) => version.skill_version_id === selectedVersionId) ?? null;
  const [workflowV2Enabled, setWorkflowV2Enabled] = useState(false);
  const [upgrading, setUpgrading] = useState(false);
  const [upgradeConfirmOpen, setUpgradeConfirmOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    void getFeatureFlags()
      .then((flags) => { if (alive) setWorkflowV2Enabled(Boolean(flags.general_workflow_v2)); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, []);

  async function upgradeToV2() {
    if (!skillId || !selectedVersion) return;
    setUpgrading(true);
    setError(null);
    try {
      const result = await upgradeWorkflowV1ToV2(skillId, selectedVersion.skill_version_id);
      setUpgradeConfirmOpen(false);
      toast.success("已创建新的未发布新版流程草稿，请先测试再发布");
      // Open the new draft explicitly by its own version id, so the editor
      // dispatches on that version's format rather than the newest one's.
      router.push(`/skill-studio/flow/${skillId}?version_id=${encodeURIComponent(result.version_id)}`);
    } catch (caught) {
      const detail = caught instanceof ApiRequestError
        ? (caught.detail as { message?: string; error?: string } | undefined)
        : undefined;
      setError(detail?.message || detail?.error || (caught instanceof Error ? caught.message : "升级没有完成"));
      setUpgradeConfirmOpen(false);
    } finally {
      setUpgrading(false);
    }
  }
  const issues = useMemo(() => definition ? validateGeneralWorkflowForCanvas(definition) : ["未加载 Workflow 定义"], [definition]);
  const dirty = definition ? JSON.stringify(definition) !== savedDefinitionText : false;
  const inputFields = useMemo(() => {
    const start = definition?.nodes.find((node) => node.type === "start_input");
    return Array.isArray(start?.data.fields)
      ? (start.data.fields as Array<Record<string, unknown>>).filter((field) => typeof field.key === "string" && field.key)
      : [];
  }, [definition]);

  useEffect(() => {
    setPreviewInputs((current) => Object.fromEntries(inputFields.map((field) => {
      const key = String(field.key);
      return [key, current[key] ?? (field.type === "boolean" ? "false" : "")];
    })));
  }, [inputFields]);

  const adoptVersion = useCallback((version: SkillVersion) => {
    const normalized = normalizeGeneralWorkflowDefinition(version.compiled_dsl);
    if (!normalized) {
      setError("该版本不是 general_workflow_v1，无法用通用画布打开。");
      return;
    }
    setSelectedVersionId(version.skill_version_id);
    setDefinition(normalized);
    setSavedDefinitionText(JSON.stringify(normalized));
    setPreviewRun(null);
    setError(null);
  }, []);

  const reload = useCallback(async (preferredVersionId?: string) => {
    if (!skillId) return;
    setLoading(true);
    try {
      const [nextSkill, nextVersions] = await Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]);
      const generalVersions = nextVersions.filter((version) => normalizeGeneralWorkflowDefinition(version.compiled_dsl));
      setSkill(nextSkill);
      setVersions(generalVersions);
      const next = generalVersions.find((version) => version.skill_version_id === preferredVersionId)
        ?? generalVersions[0];
      if (next) adoptVersion(next);
      else setError("没有可编辑的 general_workflow_v1 版本。");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Workflow 加载失败");
    } finally {
      setLoading(false);
    }
  }, [adoptVersion, skillId]);

  useEffect(() => {
    if (!skillId) {
      router.replace("/skill-studio/ai-create?kind=workflow");
      return;
    }
    // Apply deep-links to the exact new unpublished Version; reload() already
    // falls back to the newest general version when it is gone or invisible.
    void reload(requestedVersionId ?? undefined);
  }, [reload, requestedVersionId, router, skillId]);

  async function saveVersion() {
    if (!skillId || !definition || !selectedVersion || issues.length) return;
    setSaving(true);
    setError(null);
    try {
      const result = await createSkillVersion(skillId, {
        version_label: `workflow-draft-${new Date().toISOString().slice(0, 16).replace(/[T:]/g, "-")}`,
        clinical_intent: selectedVersion.clinical_intent ?? skill?.skill_name ?? "通用 Workflow",
        logic_notes: selectedVersion.logic_notes ?? "通过通用 Workflow 画布编辑",
        input_schema: selectedVersion.input_schema,
        output_schema: selectedVersion.output_schema,
        authoring_meta: selectedVersion.authoring_meta ?? undefined,
        runtime_mode: "workflow",
        runtime_adapter: "workflow",
        workflow_definition: definition,
        rule_templates: [],
        risk_mapping_rules: [],
      });
      await reload(result.version_id);
      toast.success("已保存新的未发布版本");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function publish() {
    if (!skillId || !selectedVersion || dirty || issues.length) return;
    if (!window.confirm(`确认发布版本 ${selectedVersion.version_label}？发布后才可用于正式运行。`)) return;
    setPublishing(true);
    setError(null);
    try {
      await publishSkillVersion(skillId, selectedVersion.skill_version_id, "通用 Workflow 画布确认发布");
      await reload(selectedVersion.skill_version_id);
      toast.success("Workflow 已发布");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }

  if (!skillId || loading || !definition || !selectedVersion) {
    return <Main><div className="flex min-h-[60vh] items-center justify-center text-sm text-muted-foreground"><Loader2 className="mr-2 h-5 w-5 animate-spin" />{skillId ? "正在加载 Workflow…" : "正在进入 Workflow 创建向导…"}</div></Main>;
  }

  return (
    <>
      <Header className="border-b bg-background/95 backdrop-blur">
        <div className="flex w-full items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <Button size="icon" variant="ghost" asChild><Link href="/my-skills"><ArrowLeft className="h-4 w-4" /></Link></Button>
            <div className="min-w-0"><h1 className="truncate text-base font-semibold">{skill?.skill_name ?? "Workflow"} · 高级画布</h1><p className="text-xs text-muted-foreground">执行顺序由连线决定；拖动节点只改变画布位置。</p></div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Badge variant={selectedVersion.is_published ? "default" : "secondary"}>{selectedVersion.is_published ? "已发布" : "未发布"}</Badge>
            <select className="h-9 max-w-48 rounded-md border bg-background px-2 text-xs" value={selectedVersionId} onChange={(event) => { const version = versions.find((item) => item.skill_version_id === event.target.value); if (version) adoptVersion(version); }}>
              {versions.map((version) => <option key={version.skill_version_id} value={version.skill_version_id}>{version.version_label}{version.is_published ? " · 已发布" : ""}</option>)}
            </select>
            <Button
              variant="outline"
              title="以当前选中版本为基线创建临时会话；应用更改只会创建新的未发布版本"
              onClick={() => {
                if (dirty) return setError("请先保存当前画布，再用对话修改。");
                router.push(
                  `/skill-studio/ai-create?mode=revise&object_type=workflow&skill_id=${encodeURIComponent(skillId)}&version_id=${encodeURIComponent(selectedVersion.skill_version_id)}`,
                );
              }}
            >
              <MessageSquare className="mr-2 h-4 w-4" />用对话修改
            </Button>
            {/* Explicit upgrade. It creates a *new unpublished* 新版流程 version;
                this version and its published state are not touched, and the
                new one has to be tested on its own before it can be published. */}
            {workflowV2Enabled ? (
              <Button
                variant="outline"
                data-action="upgrade-to-v2"
                disabled={upgrading || !selectedVersion}
                title="以当前选中版本为蓝本，创建一个新的未发布新版流程；当前版本保持不变"
                onClick={() => setUpgradeConfirmOpen(true)}
              >
                {upgrading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}升级为新版流程
              </Button>
            ) : null}
            <Button variant="outline" onClick={() => { if (dirty) return setError("请先保存当前画布，再运行 Preview。"); setPreviewOpen(true); }}><Play className="mr-2 h-4 w-4" />Preview</Button>
            <Button variant="outline" disabled={!dirty || saving || issues.length > 0} onClick={() => void saveVersion()}>{saving ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Save className="mr-2 h-4 w-4" />}保存新版本</Button>
            <Button disabled={dirty || publishing || issues.length > 0 || selectedVersion.is_published} onClick={() => void publish()}>{publishing ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Send className="mr-2 h-4 w-4" />}发布</Button>
          </div>
        </div>
      </Header>
      <Main className="space-y-3 px-4 pb-4 pt-3">
        {error ? <div className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</div> : null}
        {issues.length ? <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-800">{issues.join("；")}</div> : <div className="flex items-center gap-2 px-1 text-xs text-emerald-700"><CheckCircle2 className="h-4 w-4" />本地结构校验通过；保存时服务端会校验资源、变量和 Skill 版本。</div>}
        <GeneralWorkflowCanvas
          definition={definition}
          onChange={(next) => {
            setDefinition(next);
            setPreviewRun(null);
          }}
          runtimeSnapshot={previewRun ? {
            running: previewRun.running,
            trace: previewRun.detail?.workflow_trace ?? null,
            events: previewRun.detail?.events ?? null,
          } : null}
        />
      </Main>

      <Dialog open={upgradeConfirmOpen} onOpenChange={setUpgradeConfirmOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader><DialogTitle>升级为新版流程</DialogTitle></DialogHeader>
          <div className="space-y-2 text-sm text-muted-foreground">
            <p>会以当前选中的版本为蓝本，创建一个<strong className="text-foreground">新的未发布</strong>新版流程草稿。</p>
            <p>当前版本和它的发布状态保持不变，之前的测试记录也不会带过去；新草稿需要重新完整测试后才能发布。</p>
            <p>如果这个流程里有条件分支，或者输出会根据分支取不同来源，需要在新版里重新搭一次那一段。</p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setUpgradeConfirmOpen(false)}>取消</Button>
            <Button disabled={upgrading} onClick={() => void upgradeToV2()}>
              {upgrading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}创建新版流程草稿
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={previewOpen} onOpenChange={setPreviewOpen}>
        <DialogContent className="max-h-[90vh] max-w-4xl overflow-y-auto">
          <DialogHeader><DialogTitle>真实 Runtime Preview</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              {inputFields.map((field) => {
                const key = String(field.key);
                const label = String(field.label || key);
                const type = String(field.type || "text");
                return (
                  <label key={key} className="block space-y-2 text-sm">
                    <span className="font-medium">{label}{field.required ? " *" : ""}</span>
                    {type === "boolean" ? (
                      <select className="h-10 w-full rounded-md border bg-background px-3" value={previewInputs[key] ?? "false"} onChange={(event) => setPreviewInputs((current) => ({ ...current, [key]: event.target.value }))}>
                        <option value="true">是 / true</option><option value="false">否 / false</option>
                      </select>
                    ) : type === "file" ? (
                      <div className="flex gap-2"><select className="h-10 min-w-0 flex-1 rounded-md border bg-background px-3" value={previewInputs[key] ?? ""} onChange={(event) => setPreviewInputs((current) => ({ ...current, [key]: event.target.value }))}><option value="">选择文件</option>{previewFiles.map((item) => <option key={item.file.file_id} value={item.file.file_id}>{item.file.original_name}</option>)}</select><Button type="button" variant="outline" onClick={() => setPreviewFilePickerOpen(true)}>添加</Button></div>
                    ) : type === "text" && inputFields.length === 1 ? (
                      <Textarea rows={5} value={previewInputs[key] ?? ""} onChange={(event) => setPreviewInputs((current) => ({ ...current, [key]: event.target.value }))} placeholder="输入一条会经过当前 Workflow 的真实测试内容" />
                    ) : (
                      <Input type={type === "number" ? "number" : "text"} value={previewInputs[key] ?? ""} onChange={(event) => setPreviewInputs((current) => ({ ...current, [key]: event.target.value }))} />
                    )}
                  </label>
                );
              })}
            </div>
            <TestRunner
              promptTemplate=""
              inputs={previewInputs}
              inputFiles={previewFiles.map((item) => item.file.file_id)}
              modelConfig={{ model: "", temperature: 0, max_tokens: 512 }}
              skillId={skillId}
              skillVersionId={selectedVersion.skill_version_id}
              runtimeMode="workflow"
              inlineArtifacts
              savedVersionPreview
              onSavedVersionRunChange={setPreviewRun}
            />
          </div>
        </DialogContent>
      </Dialog>
      <EnhancedFilePicker
        open={previewFilePickerOpen}
        onClose={() => setPreviewFilePickerOpen(false)}
        onConfirm={(selected) => {
          setPreviewFiles((current) => {
            const byId = new Map(current.map((item) => [item.file.file_id, item]));
            for (const item of selected) byId.set(item.file.file_id, item);
            return [...byId.values()];
          });
          const firstFile = selected[0]?.file.file_id;
          if (firstFile) {
            const firstEmptyFileField = inputFields.find((field) => field.type === "file" && !previewInputs[String(field.key)]);
            if (firstEmptyFileField) setPreviewInputs((current) => ({ ...current, [String(firstEmptyFileField.key)]: firstFile }));
          }
          setPreviewFilePickerOpen(false);
        }}
        excludeFileIds={new Set(previewFiles.map((item) => item.file.file_id))}
      />
    </>
  );
}
