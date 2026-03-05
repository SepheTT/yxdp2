"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Separator } from "@/components/ui/separator";
import {
  getSkillDetail,
  listSkillVersions,
  createSkillVersion,
  publishSkillVersion,
  updateSkillMeta,
} from "@/lib/api";
import type { SkillItem, SkillVersion } from "@/lib/api";
import {
  useSkillEditorState,
  versionToEditorDraft,
  editorDraftToPayload,
} from "./useSkillEditorState";
import EditorHeader from "./EditorHeader";
import PromptEditor from "./PromptEditor";
import SchemaEditor from "./SchemaEditor";
import ModelConfigPanel from "./ModelConfigPanel";
import FormPreview from "./FormPreview";
import TestRunner from "./TestRunner";
import { Loader2 } from "lucide-react";

// ─── Types ───────────────────────────────────────────────────────────

type SkillEditorPageProps = {
  skillId: string;
  backHref?: string;
};

// ─── Component ───────────────────────────────────────────────────────

export function SkillEditorPage({ skillId, backHref = "/skills" }: SkillEditorPageProps) {
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [skillName, setSkillName] = useState("");
  const [previewValues, setPreviewValues] = useState<Record<string, string>>(
    {}
  );
  const [toastMessage, setToastMessage] = useState<{
    type: "success" | "error";
    text: string;
  } | null>(null);

  const { draft, dispatch } = useSkillEditorState();

  // Toast helper
  const showToast = useCallback(
    (type: "success" | "error", text: string) => {
      setToastMessage({ type, text });
      setTimeout(() => setToastMessage(null), 3000);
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

        const targetVersion = nextVersionId
          ? versionList.find((v) => v.skill_version_id === nextVersionId)
          : versionList[0];

        if (targetVersion) {
          setSelectedVersionId(targetVersion.skill_version_id);
          dispatch({
            type: "LOAD_FROM_VERSION",
            payload: targetVersion,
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

  // ─── Version Switch ──────────────────────────────────────────────

  const handleVersionChange = useCallback(
    (versionId: string) => {
      setSelectedVersionId(versionId);
      const version = versions.find(
        (v) => v.skill_version_id === versionId
      );
      if (version) {
        dispatch({ type: "LOAD_FROM_VERSION", payload: version });
      }
    },
    [versions, dispatch]
  );

  // ─── Save ────────────────────────────────────────────────────────

  const handleSave = useCallback(async () => {
    setSaving(true);
    try {
      // Persist name change if modified
      if (skill && skillName.trim() && skillName.trim() !== skill.skill_name) {
        await updateSkillMeta(skillId, { skill_name: skillName.trim() });
      }
      const payload = editorDraftToPayload(draft);
      const result = await createSkillVersion(skillId, payload);
      showToast("success", `版本已保存: ${result.version_id.slice(0, 8)}`);
      await loadData(result.version_id);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [draft, skillId, skill, skillName, showToast, loadData]);

  // ─── Publish ─────────────────────────────────────────────────────

  const handlePublish = useCallback(async () => {
    if (!selectedVersionId) return;
    setPublishing(true);
    try {
      await publishSkillVersion(skillId, selectedVersionId);
      showToast("success", "发布成功");
      await loadData(selectedVersionId);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Derived State ───────────────────────────────────────────────

  const variables = draft.input_schema.map((f) => ({
    key: f.key,
    label: f.label,
  }));

  const isMedicalStrict = skill?.execution_profile === "medical_strict";

  // ─── Loading / Error States ──────────────────────────────────────

  if (loading) {
    return (
      <div className="flex items-center justify-center h-screen">
        <Loader2 className="h-8 w-8 animate-spin text-zinc-400" />
      </div>
    );
  }

  if (error || !skill) {
    return (
      <div className="flex items-center justify-center h-screen">
        <div className="text-center space-y-2">
          <p className="text-lg text-zinc-600">
            {error || "Skill 不存在"}
          </p>
          <a href="/skills" className="text-sm text-blue-600 hover:underline">
            返回 Skill 列表
          </a>
        </div>
      </div>
    );
  }

  // ─── Render ──────────────────────────────────────────────────────

  return (
    <div className="flex flex-col h-screen bg-zinc-50">
      {/* Toast */}
      {toastMessage && (
        <div
          className={`fixed top-4 right-4 z-50 px-4 py-2.5 rounded-lg shadow-lg text-sm animate-in slide-in-from-top-2 ${
            toastMessage.type === "success"
              ? "bg-green-50 text-green-700 border border-green-200"
              : "bg-red-50 text-red-700 border border-red-200"
          }`}
        >
          {toastMessage.text}
        </div>
      )}

      {/* Header */}
      <EditorHeader
        skill={skill}
        versions={versions}
        selectedVersionId={selectedVersionId}
        onVersionChange={handleVersionChange}
        onSave={handleSave}
        onPublish={handlePublish}
        saving={saving}
        publishing={publishing}
        skillName={skillName}
        onNameChange={setSkillName}
        backHref={backHref}
      />

      {/* Main Content */}
      <div className="flex-1 flex overflow-hidden">
        {/* Left Panel — Editor Tabs (55%) */}
        <div className="w-[55%] border-r border-zinc-200 overflow-y-auto">
          <div className="p-4">
            <Tabs defaultValue="prompt" className="w-full">
              <TabsList className="w-full justify-start">
                <TabsTrigger value="prompt">Prompt</TabsTrigger>
                <TabsTrigger value="fields">输入字段</TabsTrigger>
                <TabsTrigger value="model">模型配置</TabsTrigger>
                {isMedicalStrict && (
                  <>
                    <TabsTrigger value="rules">规则</TabsTrigger>
                    <TabsTrigger value="kb">KB</TabsTrigger>
                  </>
                )}
              </TabsList>

              {/* Prompt Tab */}
              <TabsContent value="prompt" className="mt-4">
                <div className="space-y-3">
                  {/* Clinical intent */}
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium text-zinc-500">
                      临床意图
                    </label>
                    <textarea
                      className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm resize-none focus:outline-none focus:ring-1 focus:ring-zinc-400"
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
                  {/* Prompt editor */}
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
              <TabsContent value="fields" className="mt-4">
                <SchemaEditor
                  fields={draft.input_schema}
                  onChange={(fields) =>
                    dispatch({ type: "SET_SCHEMA", payload: fields })
                  }
                />
              </TabsContent>

              {/* Model Config Tab */}
              <TabsContent value="model" className="mt-4">
                <ModelConfigPanel
                  config={draft.model_config}
                  onChange={(config) =>
                    dispatch({ type: "SET_MODEL_CONFIG", payload: config })
                  }
                />
              </TabsContent>

              {/* Rules Tab (medical only) */}
              {isMedicalStrict && (
                <TabsContent value="rules" className="mt-4">
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-sm">规则模板</CardTitle>
                    </CardHeader>
                    <CardContent>
                      <textarea
                        className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm font-mono resize-none focus:outline-none focus:ring-1 focus:ring-zinc-400"
                        rows={12}
                        placeholder="规则模板 JSON (数组)..."
                        value={JSON.stringify(
                          draft.rule_templates ?? [],
                          null,
                          2
                        )}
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
                      <CardTitle className="text-sm">
                        风险映射规则
                      </CardTitle>
                    </CardHeader>
                    <CardContent>
                      <textarea
                        className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm font-mono resize-none focus:outline-none focus:ring-1 focus:ring-zinc-400"
                        rows={8}
                        placeholder="风险映射规则 JSON (数组)..."
                        value={JSON.stringify(
                          draft.risk_mapping_rules ?? [],
                          null,
                          2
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

              {/* KB Tab (medical only) */}
              {isMedicalStrict && (
                <TabsContent value="kb" className="mt-4">
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-sm">
                        知识库绑定
                      </CardTitle>
                    </CardHeader>
                    <CardContent>
                      <p className="text-sm text-zinc-500">
                        KB 绑定管理请访问{" "}
                        <a
                          href={`/skills/${skillId}/edit`}
                          className="text-blue-600 hover:underline"
                        >
                          经典编辑器
                        </a>
                        ，后续版本将集成到此处。
                      </p>
                    </CardContent>
                  </Card>
                </TabsContent>
              )}
            </Tabs>
          </div>
        </div>

        {/* Right Panel — Preview + Test (45%) */}
        <div className="w-[45%] overflow-y-auto bg-white">
          <div className="p-4 space-y-4">
            {/* Form Preview */}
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

            {/* Test Runner */}
            <Card>
              <CardHeader className="py-3">
                <CardTitle className="text-sm">测试运行</CardTitle>
              </CardHeader>
              <CardContent>
                <TestRunner
                  promptTemplate={draft.prompt_template}
                  inputs={previewValues}
                  modelConfig={draft.model_config}
                />
              </CardContent>
            </Card>

            {/* Contraindication notes (if medical) */}
            {isMedicalStrict && (
              <Card>
                <CardHeader className="py-3">
                  <CardTitle className="text-sm">禁忌说明</CardTitle>
                </CardHeader>
                <CardContent>
                  <textarea
                    className="w-full rounded-md border border-zinc-200 px-3 py-2 text-sm resize-none focus:outline-none focus:ring-1 focus:ring-zinc-400"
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
    </div>
  );
}
