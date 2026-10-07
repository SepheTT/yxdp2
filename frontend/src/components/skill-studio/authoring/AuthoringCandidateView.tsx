"use client";

/**
 * Right-column candidate view for the authoring session — the frozen step 3.
 *
 * This is the last screen before Apply creates a real object, so it has to show
 * enough that the draft can be judged and nothing an ordinary user should never
 * read. Both halves go through the shared business projections
 * (`authoring-candidate-review`), never through the raw candidate: a runtime key,
 * a prompt, a field key, a package path or an environment variable name is how
 * the platform wires the thing up, not what the user is approving.
 *
 * A Workflow draft may also be corrected here, before Apply, on the same
 * advanced canvas the editor uses. Those edits go through `PUT /candidate` — the
 * same validator, CAS and revision counter the chat turns use — so there is
 * never a second draft.
 */

import { EvidenceRequirementsEditor } from "./EvidenceRequirementsEditor";
import { useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  getWorkflowV2NodeCatalog,
  submitGeneralAuthoringCandidate,
  type ExternalOperationCatalog,
  type GeneralAuthoringSession,
} from "@/lib/api";
import { GeneralWorkflowCanvas } from "@/components/skill-editor/workflow-mode/GeneralWorkflowCanvas";
import type { GeneralWorkflowDefinition } from "@/components/skill-editor/workflow-mode/general-workflow-definition";
import { WorkflowV2Canvas } from "@/components/skill-editor/workflow-mode/v2/WorkflowV2Canvas";
import {
  buildCatalogIndex,
  normalizeWorkflowV2Definition,
  serializeWorkflowV2Definition,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
} from "@/components/skill-editor/workflow-mode/v2/workflow-v2-definition";

import { generalAuthoringSessionReasonMessage } from "./general-authoring-ui-state";
import {
  operationCatalogApplyBlocker,
  useOperationCatalog,
} from "./authoring-operation-catalog";
import {
  projectSkillCandidateReview,
  projectWorkflowCandidateReview,
  workflowExternalOperations,
  type WorkflowCandidateStep,
} from "./authoring-candidate-review";

type CandidateRecord = Record<string, unknown>;

function asRecord(value: unknown): CandidateRecord | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as CandidateRecord) : null;
}

function Group({ title, lines, testId }: { title: string; lines: string[]; testId?: string }) {
  return (
    <div data-testid={testId}>
      <h4 className="text-xs font-medium text-muted-foreground">{title}</h4>
      <ul className="mt-1 space-y-1 text-xs">
        {lines.length === 0 ? (
          <li className="text-muted-foreground">无</li>
        ) : (
          lines.map((line, index) => <li key={`${line}-${index}`}>{line}</li>)
        )}
      </ul>
    </div>
  );
}

/**
 * The frozen four groups: 逻辑 / 文件与知识 / 环境与凭据 / 验证.
 *
 * 验证 lives in the surrounding panel, which owns the host's blocking items and
 * the Apply button, so it is deliberately not repeated here.
 */
function SkillCandidateView({
  candidate,
  session,
  onApplyBlockerChange,
  onSessionChange,
  onDirtyChange,
  loadOperationCatalog,
}: {
  candidate: CandidateRecord;
  session: GeneralAuthoringSession;
  onApplyBlockerChange: (reason: string | null) => void;
  onSessionChange: (s: GeneralAuthoringSession) => void;
  onDirtyChange: (dirty: boolean) => void;
  loadOperationCatalog?: () => Promise<ExternalOperationCatalog>;
}) {
  const operations = useOperationCatalog(loadOperationCatalog);
  const review = useMemo(
    () => projectSkillCandidateReview(candidate, session, operations.names),
    [candidate, operations.names, session],
  );
  // While the catalog is unknown, "this operation is gone" and "we have not
  // looked yet" are the same on screen; only the status can tell them apart, so
  // it is what decides whether Apply may proceed.
  const blocker = operationCatalogApplyBlocker({
    bindingCount: review?.operationBindingCount ?? 0,
    unresolvedCount: review?.unresolvedOperationCount ?? 0,
    status: operations.status,
  });
  useEffect(() => { onApplyBlockerChange(blocker); }, [blocker, onApplyBlockerChange]);
  useEffect(() => () => onApplyBlockerChange(null), [onApplyBlockerChange]);
  if (!review) {
    return <p className="text-xs text-muted-foreground">尚未生成能力设置。</p>;
  }
  return (
    <div className="space-y-4" data-testid="authoring-skill-candidate">
      <div>
        <p className="text-sm font-medium">{review.displayName}</p>
        <p className="text-xs text-muted-foreground">{review.description}</p>
      </div>
      <EvidenceRequirementsEditor session={session} onSessionChange={onSessionChange} onDirtyChange={onDirtyChange} />
      <Group title="逻辑" lines={review.logic} testId="authoring-skill-logic" />
      <Group
        title="文件与知识"
        lines={review.filesAndKnowledge}
        testId="authoring-skill-knowledge"
      />
      {review.externalOperations.length > 0 ? (
        <Group
          title="会用到的外部系统"
          lines={review.externalOperations}
          testId="authoring-skill-operations"
        />
      ) : null}
      {/* Loading is said out loud rather than shown as a missing operation: the
          two look identical in a name list and mean opposite things. */}
      {blocker ? (
        <p className="text-xs text-amber-700" data-testid="authoring-skill-operations-pending" role="status">
          {blocker}
        </p>
      ) : null}
      {/* An unresolvable binding is a problem, not a fact: the host's validator
          reports the same thing as a blocking item, which is what actually stops
          Apply. This says which part of the draft it is about. */}
      {operations.status === "ready" && review.missingOperations.length > 0 ? (
        <ul className="space-y-1 text-xs text-destructive" data-testid="authoring-skill-operations-missing">
          {review.missingOperations.map((line) => <li key={line}>{line}</li>)}
        </ul>
      ) : null}
      <Group title="环境与凭据" lines={review.environment} testId="authoring-skill-environment" />
    </div>
  );
}

function WorkflowStepList({ steps, depth = 0 }: { steps: WorkflowCandidateStep[]; depth?: number }) {
  return (
    <ol className="space-y-1.5 text-xs" data-testid={depth === 0 ? "authoring-workflow-steps" : undefined}>
      {steps.length === 0 ? <li className="text-muted-foreground">还没有步骤</li> : null}
      {steps.map((step, index) => (
        <li key={step.nodeId} style={depth ? { marginLeft: depth * 12 } : undefined}>
          <div className="flex flex-wrap items-center gap-2">
            <span>{depth === 0 ? `${index + 1}. ` : "· "}{step.label || "未命名步骤"}</span>
            {step.kind === "iteration" ? <Badge variant="secondary">逐项处理</Badge> : null}
            {step.kind === "parallel" ? <Badge variant="secondary">并行</Badge> : null}
          </div>
          {step.config.map((line) => (
            <p key={line} className="mt-0.5 text-muted-foreground">{line}</p>
          ))}
          {step.missing.map((line) => (
            <p key={line} className="mt-0.5 text-destructive" data-testid="authoring-step-missing">
              {line}
            </p>
          ))}
          {step.branches.map((branch) => (
            <div key={branch.label} className="mt-1">
              <p className="text-muted-foreground">分支「{branch.label}」</p>
              <WorkflowStepList steps={branch.steps} depth={depth + 1} />
            </div>
          ))}
        </li>
      ))}
    </ol>
  );
}

/**
 * A V2 candidate is *not* a V1 graph.
 *
 * V2 nodes carry `config` / `node_version` / `error_policy`; the V1 canvas reads
 * `data`. Casting one to the other showed an empty canvas and a step list of raw
 * node types. This view projects the V2 candidate through the same business
 * projection the V2 editor uses, and edits go through the same candidate owner.
 */
function WorkflowV2CandidateView({
  session,
  candidate,
  onSessionChange,
  onDirtyChange,
  onApplyBlockerChange,
  loadOperationCatalog,
}: {
  session: GeneralAuthoringSession;
  candidate: CandidateRecord;
  onSessionChange: (next: GeneralAuthoringSession) => void;
  onDirtyChange: (dirty: boolean) => void;
  onApplyBlockerChange: (reason: string | null) => void;
  loadOperationCatalog?: () => Promise<ExternalOperationCatalog>;
}) {
  const spec = asRecord(candidate.workflow_spec);
  const serverDefinition = useMemo(
    () => normalizeWorkflowV2Definition(spec?.workflow_definition),
    [spec?.workflow_definition],
  );
  const [catalog, setCatalog] = useState<WorkflowV2Catalog | null>(null);
  const operations = useOperationCatalog(loadOperationCatalog);
  const operationNames = operations.names;
  const [mode, setMode] = useState<"steps" | "canvas">("steps");
  const [local, setLocal] = useState<WorkflowV2Definition | null>(serverDefinition);
  const [dirty, setDirty] = useState(false);
  const [evidenceDirty, setEvidenceDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // A committed revision (chat turn, undo, another tab) replaces local edits.
  useEffect(() => {
    setLocal(serverDefinition);
    setDirty(false);
  }, [session.revision, serverDefinition]);

  // Apply lives in the surrounding panel, so it has to be told: an edit that is
  // on screen but not committed must block Apply, or the object would be created
  // from the previous candidate.
  useEffect(() => {
    onDirtyChange(dirty || evidenceDirty);
  }, [dirty, evidenceDirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  useEffect(() => {
    let alive = true;
    void getWorkflowV2NodeCatalog()
      .then((raw) => { if (alive) setCatalog(buildCatalogIndex(raw)); })
      .catch(() => { if (alive) setCatalog(null); });
    return () => { alive = false; };
  }, []);

  const review = useMemo(
    () => (local && catalog ? projectWorkflowCandidateReview(local, catalog, session, operationNames) : null),
    [catalog, local, operationNames, session],
  );
  // Derived from the definition itself, never from `review`: the step projection
  // additionally needs the V2 *node* catalog, and while that second host read is
  // in flight (or after it fails) `review` is null — which would read as "this
  // flow calls nothing" and let Apply run on an unverified external write.
  const externalOperations = useMemo(
    () => workflowExternalOperations(local, operationNames),
    [local, operationNames],
  );
  // Same owner, same rule as the Skill review: one blocker, not two patches.
  const operationBlocker = operationCatalogApplyBlocker({
    bindingCount: externalOperations.bindingCount,
    unresolvedCount: externalOperations.unresolvedCount,
    status: operations.status,
  });
  useEffect(() => { onApplyBlockerChange(operationBlocker); }, [onApplyBlockerChange, operationBlocker]);
  useEffect(() => () => onApplyBlockerChange(null), [onApplyBlockerChange]);

  if (!serverDefinition) {
    return <p className="text-xs text-muted-foreground">尚未生成流程。</p>;
  }

  async function saveDraft() {
    if (!local) return;
    setSaving(true);
    setError(null);
    try {
      const next = await submitGeneralAuthoringCandidate(session.session_id, {
        expected_revision: session.revision,
        candidate: {
          ...candidate,
          workflow_spec: {
            ...(spec as CandidateRecord),
            workflow_definition: serializeWorkflowV2Definition(local),
          },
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
    <div className="space-y-3" data-testid="authoring-workflow-v2-candidate">
      <EvidenceRequirementsEditor session={session} onSessionChange={onSessionChange} onDirtyChange={setEvidenceDirty} disabled={dirty || saving} />
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-xs font-medium text-muted-foreground">
          {mode === "steps" ? "这次会生成的步骤" : "高级画布"}
        </h4>
        <div className="flex items-center gap-2">
          {dirty ? (
            <Button size="sm" data-action="save-candidate" onClick={() => void saveDraft()} disabled={saving}>
              {saving ? "保存中…" : "保存到草稿"}
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="outline"
            data-action="toggle-canvas"
            disabled={!catalog || evidenceDirty}
            onClick={() => setMode(mode === "steps" ? "canvas" : "steps")}
          >
            {mode === "steps" ? "高级画布" : "简单步骤"}
          </Button>
        </div>
      </div>

      {dirty ? (
        <p className="text-xs text-amber-700" data-testid="authoring-canvas-dirty">
          画布有未保存修改；保存后才会提交到草稿并重新校验。
        </p>
      ) : null}
      {error ? <p className="text-xs text-destructive" role="alert">{error}</p> : null}

      {mode === "steps" ? (
        <>
          {review?.complexReason ? (
            <p className="text-xs text-amber-700" data-testid="authoring-workflow-complex">
              {review.complexReason}
            </p>
          ) : null}
          <WorkflowStepList steps={review?.steps ?? []} />
          {/* Shown from the definition, so the systems this flow calls are
              readable even while the step list is still being projected. */}
          {externalOperations.lines.length > 0 ? (
            <Group
              title="会用到的外部系统"
              lines={externalOperations.lines}
              testId="authoring-workflow-operations"
            />
          ) : null}
          {operationBlocker ? (
            <p className="text-xs text-amber-700" data-testid="authoring-workflow-operations-pending" role="status">
              {operationBlocker}
            </p>
          ) : null}
          {review ? (
            <p className="text-xs text-muted-foreground" data-testid="authoring-workflow-sources">
              {review.sourcePropagation}
            </p>
          ) : null}
          {review && review.missing.length > 0 ? (
            <ul className="space-y-1 text-xs text-destructive" data-testid="authoring-workflow-missing">
              {review.missing.map((line) => <li key={line}>{line}</li>)}
            </ul>
          ) : null}
          <p className="text-xs text-muted-foreground">
            现在就可以在高级画布里调整；应用后也可以继续修改。
          </p>
        </>
      ) : evidenceDirty ? <p className="text-xs">先保存依据要求，再修改画布。</p> : catalog && local ? (
        // A definite height, and the canvas is told it is embedded: this frame
        // is a review panel, so it clips, and it is too narrow to give the step
        // library 16rem and still leave a usable graph. The canvas fills
        // exactly this box — matching the two heights by hand is what failed
        // before, because the library's own content, not the box, was deciding
        // how tall the graph panel became.
        <div
          data-testid="authoring-canvas-frame"
          className="h-[32rem] overflow-hidden rounded-md border"
        >
          <WorkflowV2Canvas
            definition={local}
            catalog={catalog}
            selectedNodeId={null}
            onSelectNode={() => undefined}
            embedded
            onChange={(next) => {
              setLocal(next);
              setDirty(true);
            }}
          />
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">正在准备高级画布…</p>
      )}
    </div>
  );
}

function WorkflowCandidateView({
  session,
  candidate,
  onSessionChange,
  onDirtyChange,
}: {
  session: GeneralAuthoringSession;
  candidate: CandidateRecord;
  onSessionChange: (next: GeneralAuthoringSession) => void;
  onDirtyChange: (dirty: boolean) => void;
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

  // Same contract as the V2 view: the panel owns Apply and must not apply an
  // old revision while an uncommitted edit is on screen.
  useEffect(() => {
    onDirtyChange(dirty);
  }, [dirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);

  const nodes = useMemo(
    () => (Array.isArray(localDefinition?.nodes) ? localDefinition!.nodes : []),
    [localDefinition],
  );

  if (!spec || !serverDefinition) {
    return <p className="text-xs text-muted-foreground">尚未生成流程图。</p>;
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
                {/* The author's own label, never the internal node type. */}
                {index + 1}. {
                  node.data && typeof node.data === "object" && "label" in node.data
                    ? String((node.data as CandidateRecord).label ?? "") || "未命名步骤"
                    : "未命名步骤"
                }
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
  onDirtyChange = () => undefined,
  onApplyBlockerChange = () => undefined,
  loadOperationCatalog,
}: {
  session: GeneralAuthoringSession;
  onSessionChange: (next: GeneralAuthoringSession) => void;
  /** Report an on-screen edit that has not been committed to the session. */
  onDirtyChange?: (dirty: boolean) => void;
  /**
   * Report a reason Apply must not run yet that the *server session* cannot
   * know — today: the operation catalog is still loading, unreadable, or has
   * lost a bound operation since the session was validated.
   */
  onApplyBlockerChange?: (reason: string | null) => void;
  /** Injected in tests; production reads the host's member-safe catalog. */
  loadOperationCatalog?: () => Promise<ExternalOperationCatalog>;
}) {
  const candidate = asRecord(session.current);
  if (!candidate) {
    return (
      <p className="text-xs text-muted-foreground" data-testid="authoring-empty-candidate">
        还没有有效草稿。先在左侧描述你想要的能力；本轮失败不会创建任何对象。
      </p>
    );
  }
  if (session.object_type !== "workflow") {
    return (
      <SkillCandidateView
        onSessionChange={onSessionChange}
        onDirtyChange={onDirtyChange}
        candidate={candidate}
        session={session}
        onApplyBlockerChange={onApplyBlockerChange}
        loadOperationCatalog={loadOperationCatalog}
      />
    );
  }
  // Dispatch on the session's own format. A V2 candidate must never be handed
  // to the V1 canvas, which cannot read it.
  if (session.workflow_format === "general_workflow_v2") {
    return (
      <WorkflowV2CandidateView
        session={session}
        candidate={candidate}
        onSessionChange={onSessionChange}
        onDirtyChange={onDirtyChange}
        onApplyBlockerChange={onApplyBlockerChange}
        loadOperationCatalog={loadOperationCatalog}
      />
    );
  }
  return (
    <WorkflowCandidateView
      session={session}
      candidate={candidate}
      onSessionChange={onSessionChange}
      onDirtyChange={onDirtyChange}
    />
  );
}
