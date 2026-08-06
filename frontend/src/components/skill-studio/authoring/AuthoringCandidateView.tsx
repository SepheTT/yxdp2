"use client";

/**
 * Right-column candidate view for the authoring session.
 *
 * Skill drafts render the frozen four groups (logic / files & knowledge /
 * environment & credentials / validation — the latter two live in the panel).
 * Workflow drafts render the readable step list plus an advanced canvas.
 *
 * The canvas edits a *local* copy and only reaches the server when the user
 * explicitly saves, which goes through `PUT /candidate` — the same validator,
 * CAS and revision counter the chat turns use.  There is never a second draft.
 */

import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { submitGeneralAuthoringCandidate, type GeneralAuthoringSession } from "@/lib/api";
import { GeneralWorkflowCanvas } from "@/components/skill-editor/workflow-mode/GeneralWorkflowCanvas";
import type { GeneralWorkflowDefinition } from "@/components/skill-editor/workflow-mode/general-workflow-definition";

import { generalAuthoringSessionReasonMessage } from "./general-authoring-ui-state";

type CandidateRecord = Record<string, unknown>;

function asRecord(value: unknown): CandidateRecord | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as CandidateRecord) : null;
}

function SkillCandidateView({ candidate }: { candidate: CandidateRecord }) {
  const spec = asRecord(candidate.skill_spec);
  const inputSchema = asRecord(spec?.input_schema);
  const outputSchema = asRecord(spec?.output_schema);
  const contract = asRecord(outputSchema?.result_contract);
  const inputFields = Array.isArray(inputSchema?.fields) ? (inputSchema?.fields as CandidateRecord[]) : [];
  const bundleFiles = Array.isArray(spec?.bundle_files) ? (spec?.bundle_files as CandidateRecord[]) : [];
  const env = Array.isArray(candidate.environment_requirements)
    ? (candidate.environment_requirements as CandidateRecord[])
    : [];

  if (!spec) {
    return <p className="text-xs text-muted-foreground">尚未生成 Skill 配置。</p>;
  }

  return (
    <div className="space-y-4" data-testid="authoring-skill-candidate">
      <div>
        <h4 className="text-xs font-medium text-muted-foreground">逻辑</h4>
        <p className="mt-1 text-sm font-medium">{String(candidate.display_name ?? "")}</p>
        <p className="text-xs text-muted-foreground">{String(candidate.description ?? "")}</p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Badge variant="secondary">
            运行方式：{String(spec.runtime_mode ?? "") === "deep_agent" ? "deep_agent（隔离沙箱执行）" : "default（纯 Prompt）"}
          </Badge>
          {contract ? <Badge variant="outline">输出：{String(contract.kind ?? "")}</Badge> : null}
        </div>
        {spec.prompt_template ? (
          <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2 text-xs">
            {String(spec.prompt_template)}
          </pre>
        ) : null}
        {spec.system_prompt ? (
          <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-2 text-xs">
            {String(spec.system_prompt)}
          </pre>
        ) : null}
      </div>

      <div>
        <h4 className="text-xs font-medium text-muted-foreground">输入输出</h4>
        <ul className="mt-1 space-y-1 text-xs">
          {inputFields.length === 0 ? (
            <li className="text-muted-foreground">未声明输入字段</li>
          ) : (
            inputFields.map((field, index) => (
              <li key={`${String(field.key)}-${index}`}>
                {String(field.label ?? field.key)}（{String(field.key)}·{String(field.type)}
                {field.required ? "·必填" : ""}）
              </li>
            ))
          )}
        </ul>
        {contract?.description ? (
          <p className="mt-1 text-xs text-muted-foreground">结果约定：{String(contract.description)}</p>
        ) : null}
      </div>

      {bundleFiles.length > 0 ? (
        <div>
          <h4 className="text-xs font-medium text-muted-foreground">包内文件</h4>
          <ul className="mt-1 space-y-1 text-xs">
            {bundleFiles.map((file, index) => (
              <li key={`${String(file.path)}-${index}`}>{String(file.path)}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div>
        <h4 className="text-xs font-medium text-muted-foreground">环境与凭据</h4>
        {env.length === 0 ? (
          <p className="mt-1 text-xs text-muted-foreground">无非敏感环境变量声明。密钥值不会进入草稿或版本。</p>
        ) : (
          <ul className="mt-1 space-y-1 text-xs">
            {env.map((item, index) => (
              <li key={`${String(item.name)}-${index}`}>
                {String(item.name)}
                {item.required ? "（必填）" : ""} — {String(item.purpose ?? "")}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function WorkflowCandidateView({
  session,
  candidate,
  onSessionChange,
}: {
  session: GeneralAuthoringSession;
  candidate: CandidateRecord;
  onSessionChange: (next: GeneralAuthoringSession) => void;
}) {
  const spec = asRecord(candidate.workflow_spec);
  const serverDefinition = asRecord(spec?.workflow_definition) as GeneralWorkflowDefinition | null;
  const [mode, setMode] = useState<"steps" | "canvas">("steps");
  const [localDefinition, setLocalDefinition] = useState<GeneralWorkflowDefinition | null>(serverDefinition);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // A committed revision (chat turn, undo, another tab) replaces local edits.
  useEffect(() => {
    setLocalDefinition(serverDefinition);
    setDirty(false);
  }, [session.revision, serverDefinition]);

  const nodes = useMemo(
    () => (Array.isArray(localDefinition?.nodes) ? localDefinition!.nodes : []),
    [localDefinition],
  );

  if (!spec || !serverDefinition) {
    return <p className="text-xs text-muted-foreground">尚未生成 Workflow 图。</p>;
  }

  async function saveCanvas() {
    if (!localDefinition) return;
    setSaving(true);
    setError(null);
    try {
      const next = await submitGeneralAuthoringCandidate(session.session_id, {
        expected_revision: session.revision,
        candidate: {
          ...candidate,
          workflow_spec: { ...(spec as CandidateRecord), workflow_definition: localDefinition },
        },
      });
      onSessionChange(next);
      setDirty(false);
    } catch (exc) {
      setError(generalAuthoringSessionReasonMessage(exc instanceof Error ? exc.message : String(exc)));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-3" data-testid="authoring-workflow-candidate">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-xs font-medium text-muted-foreground">
          {mode === "steps" ? "简单步骤" : "高级画布"}
        </h4>
        <div className="flex items-center gap-2">
          {dirty ? (
            <Button size="sm" onClick={() => void saveCanvas()} disabled={saving}>
              {saving ? "保存中…" : "保存到草稿"}
            </Button>
          ) : null}
          <Button size="sm" variant="outline" onClick={() => setMode(mode === "steps" ? "canvas" : "steps")}>
            {mode === "steps" ? "高级画布" : "简单步骤"}
          </Button>
        </div>
      </div>

      {dirty ? (
        <p className="text-xs text-amber-700" data-testid="authoring-canvas-dirty">
          画布有未保存修改；保存后才会提交到草稿并重新校验。
        </p>
      ) : null}
      {error ? <p className="text-xs text-destructive">{error}</p> : null}

      {mode === "steps" ? (
        <ol className="space-y-1 text-xs" data-testid="authoring-workflow-steps">
          {nodes.length === 0 ? (
            <li className="text-muted-foreground">图中没有节点</li>
          ) : (
            nodes.map((node, index) => (
              <li key={String(node.id)}>
                {index + 1}. {String(node.type)}
                {node.data && typeof node.data === "object" && "label" in node.data
                  ? ` · ${String((node.data as CandidateRecord).label ?? "")}`
                  : ""}
              </li>
            ))
          )}
        </ol>
      ) : (
        <div className="h-[26rem] overflow-hidden rounded-md border">
          <GeneralWorkflowCanvas
            definition={localDefinition as GeneralWorkflowDefinition}
            onChange={(next) => {
              setLocalDefinition(next);
              setDirty(true);
            }}
          />
        </div>
      )}
    </div>
  );
}

export function AuthoringCandidateView({
  session,
  onSessionChange,
}: {
  session: GeneralAuthoringSession;
  onSessionChange: (next: GeneralAuthoringSession) => void;
}) {
  const candidate = asRecord(session.current);
  if (!candidate) {
    return (
      <p className="text-xs text-muted-foreground" data-testid="authoring-empty-candidate">
        还没有有效草稿。先在左侧描述你想要的能力；本轮失败不会创建任何对象。
      </p>
    );
  }
  return session.object_type === "workflow" ? (
    <WorkflowCandidateView session={session} candidate={candidate} onSessionChange={onSessionChange} />
  ) : (
    <SkillCandidateView candidate={candidate} />
  );
}
