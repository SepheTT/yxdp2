"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { generalRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { WorkflowCardRunResults } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardRunResults';
import { ArrowLeft, CheckCircle2, ChevronDown, History, Loader2, Play, Sparkles, Square, XCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { AnswerSources } from "@/components/knowledge-sources/AnswerSources";
import { knowledgeSourceForRef } from "@/lib/knowledge-grounding";
import EnhancedFilePicker, { type SelectedFileWithRole } from "@/components/skill-editor/EnhancedFilePicker";
import { TableReviewPrepare } from '@/components/skill-run/TableReviewPrepare';
import { RunArchiveAction, RunArchiveFilter } from "@/components/skill-run/RunArchiveControls";
import TestRunner from "@/components/skill-editor/TestRunner";
import {
  cancelSavedVersionPreview,
  getSavedVersionPreview,
  getWorkflowV2Draft,
  getWorkflowV2ResumePlan,
  getWorkflowV2RunEvents,
  listWorkflowV2TestRuns,
  type SavedVersionPreviewDetail,
  type WorkflowV2ResumePlan,
  type WorkflowV2DraftRead,
  type WorkflowV2TestRunSummary,
} from "@/lib/api";
import { cn } from "@/lib/utils";

import WorkflowV2ExternalWriteDialog, { type ExternalWriteTarget } from "./WorkflowV2ExternalWriteDialog";
import {
  nodeLabel,
  orderedWorkflowV2Nodes,
  outputKeyLabel,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
} from "./workflow-v2-definition";
import {
  EXTERNAL_WRITE_COPY,
  RUN_STEP_STATUS_LABELS,
  TEST_SCOPE_COPY,
  workflowV2ReasonMessage,
  workflowV2RecoveryAction,
  RECOVERY_ACTION_LABELS,
  type RunStepStatus,
} from "./workflow-v2-copy";
import { RUN_STATUS_TONE, nodeVisual } from "./workflow-v2-node-visuals";
import {
  applyRunEvents,
  findRunFailure,
  projectRunStepStatuses,
  readWorkflowV2Trace,
  runPhase,
  stepDetailFields,
  stepDurationText,
  stepInputFields,
  stepOutputEntries,
  stepRetryCount,
  stepGrounding,
  stepSourceNames,
  summarizeRun,
} from "./workflow-v2-run";
import {
  mockFieldsForNode,
  parseMockValue,
  prerequisiteClosure,
  type MockField,
} from "./workflow-v2-test-scope";

/**
 * What a run claims about the draft.
 *
 * `resume` is deliberately its own scope rather than "a full run that started
 * late": a continuation reuses values from an earlier run, so it proves the
 * steps it actually executed and nothing about the ones it skipped.
 */
export type TestScope = "full" | "selected" | "resume";

type StartField = { key: string; label: string; type: string; required: boolean; options?: string[] };

type DetailTab = "input" | "output" | "source";

const DETAIL_TABS: Array<{ id: DetailTab; label: string }> = [
  { id: "input", label: TEST_SCOPE_COPY.detailTabInput },
  { id: "output", label: TEST_SCOPE_COPY.detailTabOutput },
  { id: "source", label: TEST_SCOPE_COPY.detailTabSource },
];

/** Required / basic-type check before a run is started, per field. */
export function validateStartInputs(
  fields: StartField[],
  values: Record<string, string>,
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const raw = (values[field.key] ?? "").trim();
    if (field.required && !raw) {
      errors[field.key] = TEST_SCOPE_COPY.requiredFieldMissing;
      continue;
    }
    if (raw && field.type === "number" && !Number.isFinite(Number(raw))) {
      errors[field.key] = TEST_SCOPE_COPY.numberFieldInvalid;
    }
  }
  return errors;
}

function startFields(definition: WorkflowV2Definition): StartField[] {
  const start = definition.nodes.find((node) => node.type === "start_input");
  const fields = Array.isArray(start?.config.fields) ? (start?.config.fields as Array<Record<string, unknown>>) : [];
  return fields
    .filter((field) => typeof field?.key === "string" && field.key)
    .map((field) => ({
      key: String(field.key),
      label: String(field.label || field.key),
      type: String(field.type || "text"),
      required: Boolean(field.required),
      options: Array.isArray(field.options) ? (field.options as string[]) : undefined,
    }));
}

function externalWriteTargets(
  definition: WorkflowV2Definition,
  operationNames: (connectionId: string, operationId: string) => { system: string; operation: string; fields: string[] } | null,
): ExternalWriteTarget[] {
  const targets: ExternalWriteTarget[] = [];
  const visit = (nodes: WorkflowV2Definition["nodes"]) => {
    for (const node of nodes) {
      if (node.type === "external_action" && node.config.effect === "write") {
        const resolved = operationNames(String(node.config.connection_id ?? ""), String(node.config.operation_id ?? ""));
        targets.push({
          systemName: resolved?.system ?? "外部系统",
          operationName: resolved?.operation ?? node.label ?? "写入操作",
          fieldNames: resolved?.fields ?? Object.keys((node.config.input_mapping ?? {}) as Record<string, unknown>),
        });
      }
      if (node.type === "iteration") {
        const body = node.config.body as { nodes?: WorkflowV2Definition["nodes"] } | undefined;
        if (Array.isArray(body?.nodes)) visit(body.nodes as WorkflowV2Definition["nodes"]);
      }
    }
  };
  visit(definition.nodes);
  return targets;
}

export type WorkflowV2TestWorkbenchProps = {
  referenceSamples?: ReactNode;
  skillId: string;
  versionId: string;
  versionLabel: string;
  isAdmin?: boolean;
  definition: WorkflowV2Definition;
  catalog: WorkflowV2Catalog;
  /** Resolves a bound operation to business names for the confirmation. */
  resolveOperation: (connectionId: string, operationId: string) => { system: string; operation: string; fields: string[] } | null;
  onBackToEditor: (nodeId?: string) => void;
  onOpenPublish: () => void;
  /** Hands the failure to the existing conversation candidate-patch flow. */
  onRequestFixSuggestion: (failure: { nodeId: string; label: string; message: string }) => void;
  onRunSettled: (info: {
    runId: string | null;
    passed: boolean;
    mode: "sample" | "real" | null;
    scope: TestScope;
    statuses: Record<string, RunStepStatus>;
  }) => void;
  /** Step to pre-select, e.g. the one the editor was on. */
  initialNodeId?: string | null;
  publishEnabled: boolean;
  /**
   * Whether the *host* currently holds a complete, valid test proof for this
   * exact Version.
   *
   * This — never a run this component happens to remember — is what 「当前草稿已
   * 完整测试通过」 means. A component that decided it itself could not survive a
   * refresh, could not tell a stale run from a current one, and would count a
   * selected-step or continued run as full evidence.
   */
  draftFullyTested: boolean;
  /** Ask the host to re-read that proof (page load, autosave, settled run). */
  onRefreshProof: () => void;
};

/**
 * 测试工作台.
 *
 * The workbench owns no run state. Which run is current, what each step did and
 * whether the run may be continued are read back from owner-scoped host
 * projections, so leaving the page, refreshing it or reopening the editor lands
 * on the same run. Progress is read incrementally with `after_seq`; only the
 * terminal read pulls the full detail, because that is where the final output
 * and its verified sources live.
 */
export function WorkflowV2TestWorkbench({
  skillId,
  versionId,
  versionLabel,
  isAdmin = false,
  definition,
  catalog,
  resolveOperation,
  onBackToEditor,
  onOpenPublish,
  onRequestFixSuggestion,
  onRunSettled,
  initialNodeId,
  publishEnabled,
  draftFullyTested,
  onRefreshProof,
  referenceSamples,
}: WorkflowV2TestWorkbenchProps) {
  const fields = useMemo(() => startFields(definition), [definition]);
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const genericTable=definition.nodes.some(n=>n.type==='table_prepare' && n.config.mode==='user_table_review/v1');
  const [tableDraft, setTableDraft] = useState<WorkflowV2DraftRead>();
  const [tableDraftError, setTableDraftError] = useState(false);
  const tablePreparation = tableDraft?.skill_id === skillId && tableDraft.version_id === versionId
    ? tableDraft.table_preparation : undefined;
  useEffect(() => {
    if (!genericTable) return;
    let live = true;
    setTableDraftError(false);
    void getWorkflowV2Draft(skillId, versionId).then(value => {
      if (!live) return;
      if (value.skill_id !== skillId || value.version_id !== versionId || !value.table_preparation) {
        setTableDraftError(true);
      } else setTableDraft(value);
    }).catch(() => { if (live) setTableDraftError(true); });
    return () => { live = false; };
  }, [genericTable, skillId, versionId]);
  const [tableInput,setTableInput]=useState<{fileId:string;materialHash:string} | null>(null);
  const [inputErrors, setInputErrors] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<SelectedFileWithRole[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [writeMode, setWriteMode] = useState<"sample" | "real" | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [runToken, setRunToken] = useState(0);
  const [detail, setDetail] = useState<SavedVersionPreviewDetail | null>(null);
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<string | null>(null);
  const [liveTrace, setLiveTrace] = useState<ReturnType<typeof applyRunEvents> | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(initialNodeId ?? null);
  const [technicalOpen, setTechnicalOpen] = useState(false);
  const [detailTab, setDetailTab] = useState<DetailTab>("input");
  const [cancelState, setCancelState] = useState<"idle" | "requested" | "failed">("idle");

  // 全流程 / 只测试所选步骤 are what a user can *choose*; `resume` is entered by
  // continuing a failed run, never by picking it here.
  const [scope, setScope] = useState<Exclude<TestScope, "resume">>("full");
  const [mockValues, setMockValues] = useState<Record<string, Record<string, string>>>({});
  const [mockError, setMockError] = useState<string | null>(null);

  const [history, setHistory] = useState<WorkflowV2TestRunSummary[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyArchived, setHistoryArchived] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const historyArchivedRef = useRef(false);
  const historyRequest = useRef(0);
  const [resumePlan, setResumePlan] = useState<WorkflowV2ResumePlan | null>(null);
  const seedRef = useRef<Record<string, unknown> | null>(null);
  const scopeRef = useRef<TestScope>("full");
  /**
   * The failed run a continuation continues *from*.
   *
   * This — and the step to continue at — is the entire continuation request.
   * The reused values themselves are never sent: the host re-derives them from
   * this run under the same owner scope, so nothing that travelled through the
   * browser can decide what gets replayed.
   */
  const resumeRunIdRef = useRef<string | null>(null);

  const writeTargets = useMemo(
    () => externalWriteTargets(definition, resolveOperation),
    [definition, resolveOperation],
  );

  useEffect(() => {
    setInputs((current) => Object.fromEntries(fields.map((field) => [
      field.key,
      current[field.key] ?? (field.type === "boolean" ? "false" : ""),
    ])));
  }, [fields]);

  // -- owner-scoped recovery --------------------------------------------------
  // The run id is a host fact. On mount (and after every settled run) the
  // workbench asks which runs exist for this exact version and adopts the one
  // still going, or the newest finished one.
  const loadHistory = useCallback(async (adopt: boolean, archived = false) => {
    const request = ++historyRequest.current;
    setHistoryLoading(true);
    setHistoryError(false);
    try {
      const result = await listWorkflowV2TestRuns(skillId, versionId, archived);
      const latest = request === historyRequest.current;
      if (latest) setHistory(result.items);
      if (!adopt || archived || (!latest && !result.current_run_id)) return;
      const recovered = result.current_run_id ?? result.latest_run_id;
      if (recovered) {
        setRunId(recovered);
        setRunning(Boolean(result.current_run_id));
        // The recovered run is shown, but what it *proves* is not inferred from
        // it. A latest run can be a selected-step probe, a continuation, or a
        // run of an older draft; only the host's proof answers 「这份草稿测过了
        // 吗」, and it is read separately.
        const summary = result.items.find((item) => item.run_id === recovered);
        scopeRef.current = summary?.test_scope === "selected_step"
          ? "selected"
          : summary?.test_scope === "resume_from"
            ? "resume"
            : "full";
      }
    } catch {
      // A history read failing must not stop the user from testing again.
      if (request === historyRequest.current) setHistoryError(true);
    } finally {
      if (request === historyRequest.current) setHistoryLoading(false);
    }
  }, [skillId, versionId]);

  useEffect(() => {
    void loadHistory(true);
    // The publish proof is a host fact; re-read it whenever this page opens.
    onRefreshProof();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadHistory]);

  // -- incremental progress ---------------------------------------------------
  // Only events newer than the last seq are fetched; the whole trace is never
  // re-downloaded while a run is in flight.
  useEffect(() => {
    if (!runId) return;
    let alive = true;
    let seq = 0;
    let timer: number | null = null;
    // Read the launch snapshot once; the current draft is never a historical map.
    void getSavedVersionPreview(runId).then(value => {
      if (alive && value.skill_id === skillId && value.skill_version_id === versionId) setDetail(value);
    }).catch(() => undefined);

    const tick = async () => {
      try {
        const page = await getWorkflowV2RunEvents(runId, seq);
        if (!alive) return;
        seq = page.last_seq;
        if (page.events.length) {
          setLiveTrace((current) => applyRunEvents(current, page.events));
        }
        setRunStatus(page.status);
        const terminal = page.status && page.status !== "running" && page.status !== "queued";
        if (terminal) {
          setRunning(false);
          // One full read at the end: the final answer and its verified sources
          // are not events.
          try {
            const settled = await getSavedVersionPreview(runId);
            if (alive && settled.skill_id === skillId && settled.skill_version_id === versionId) setDetail(settled);
          } catch {
            // The detail projection may lag the terminal event by a moment.
          }
          return;
        }
      } catch {
        // Transient read failure: keep polling rather than guessing a status.
      }
      if (alive) timer = window.setTimeout(() => void tick(), 700);
    };
    void tick();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [runId, skillId, versionId]);

  const trace = useMemo(() => {
    // While a run is in flight the folded events are the fresher fact; once it
    // settles the checkpointed trace on the run row is authoritative.
    const settled = readWorkflowV2Trace((detail as unknown as { workflow_trace?: unknown })?.workflow_trace);
    if (settled && !running) return settled;
    return liveTrace ?? settled;
  }, [detail, liveTrace, running]);

  const phase = runPhase(detail?.status ?? runStatus, running);
  const statuses = useMemo(() => projectRunStepStatuses(definition, trace, phase), [definition, phase, trace]);
  const failure = useMemo(() => findRunFailure(trace), [trace]);
  const summary = useMemo(
    () => summarizeRun(phase, trace, detail?.duration_ms ?? null, failure?.label),
    [detail?.duration_ms, failure?.label, phase, trace],
  );
  const ordered = useMemo(() => orderedWorkflowV2Nodes(definition), [definition]);
  const selectedEntry = trace?.nodes.find((node) => node.node_id === selectedNodeId) ?? null;
  const selectedNode = definition.nodes.find((node) => node.id === selectedNodeId) ?? null;

  // -- step detail, from the persisted trace only -----------------------------
  const stepInputs = useMemo(() => stepInputFields(selectedEntry), [selectedEntry]);
  const stepOutputs = useMemo(
    () => stepOutputEntries(selectedEntry, (key) => outputKeyLabel(catalog, key)),
    [catalog, selectedEntry],
  );
  const stepSources = useMemo(
    // `knowledgeSourceForRef` is the existing fail-closed resolver: a reference
    // the host did not validate, or one that names more than one document,
    // resolves to nothing and is simply not listed — never shown as a raw id.
    () => stepSourceNames(
      selectedEntry,
      (ref) => knowledgeSourceForRef(detail?.knowledge_grounding ?? null, ref)?.document_name ?? null,
    ),
    [detail?.knowledge_grounding, selectedEntry],
  );
  // The same intersection, as a grounding object, so the source card under a
  // step shows that step's sources and the final output keeps the whole run's.
  const stepAdoptedGrounding = useMemo(
    () => stepGrounding(selectedEntry, detail?.knowledge_grounding ?? null),
    [detail?.knowledge_grounding, selectedEntry],
  );

  useEffect(() => {
    setDetailTab("input");
  }, [selectedNodeId]);

  // -- selected-step scope ----------------------------------------------------
  const closure = useMemo(
    () => (scope === "selected" && selectedNodeId
      ? prerequisiteClosure(definition, selectedNodeId, new Set(Object.keys(mockValues)))
      : null),
    [definition, mockValues, scope, selectedNodeId],
  );
  const mockableNodes = useMemo(
    () => (closure ? [...closure].filter((id) => id !== selectedNodeId) : []),
    [closure, selectedNodeId],
  );

  const settle = useCallback((snapshot: { runId: string | null; running: boolean; detail: SavedVersionPreviewDetail | null }) => {
    if (snapshot.runId && snapshot.runId !== runId) {
      // A newly started run: adopt its id so the incremental reader follows it.
      setRunId(snapshot.runId);
      setLiveTrace(null);
      setDetail(null);
    }
    setRunning(snapshot.running);
    if (snapshot.detail) setDetail(snapshot.detail);
    if (!snapshot.running) {
      const settledTrace = readWorkflowV2Trace(
        (snapshot.detail as unknown as { workflow_trace?: unknown } | null)?.workflow_trace,
      );
      setCancelState("idle");
      onRunSettled({
        runId: snapshot.runId,
        passed: snapshot.detail?.status === "success",
        mode: writeTargets.length ? writeMode : null,
        scope: scopeRef.current,
        statuses: projectRunStepStatuses(
          definition,
          settledTrace,
          runPhase(snapshot.detail?.status, false),
        ),
      });
      void loadHistory(false, historyArchivedRef.current);
      // Whether this run changed what may be published is the host's call.
      onRefreshProof();
    }
  }, [definition, loadHistory, onRefreshProof, onRunSettled, runId, writeMode, writeTargets.length]);

  function beginRun(nextScope: TestScope, seed: Record<string, unknown> | null, resumeRunId: string | null = null) {
    scopeRef.current = nextScope;
    seedRef.current = seed;
    resumeRunIdRef.current = resumeRunId;
    setDetail(null);
    setLiveTrace(null);
    setRunStatus(null);
    setResumePlan(null);
    setCancelState("idle");
    setRunToken((value) => value + 1);
  }

  function startTest() {
    setMockError(null);
    if (genericTable && (!tablePreparation || !tableInput)) return;
    // Required and basic-type problems are named on the field itself, before a
    // run is created — a run that fails on an empty required box teaches the
    // user nothing the form already knew.
    const errors = validateStartInputs(fields, inputs);
    setInputErrors(errors);
    if (Object.keys(errors).length) {
      const first = fields.find((field) => errors[field.key]);
      if (first) document.getElementById(`test-input-${first.key}`)?.focus();
      return;
    }
    if (scope === "selected") {
      if (!selectedNodeId) {
        setMockError(TEST_SCOPE_COPY.selectedNeedsTarget);
        return;
      }
      const seeded: Record<string, unknown> = {};
      for (const [nodeId, values] of Object.entries(mockValues)) {
        const specs = mockFieldsForNode(definition, catalog, nodeId);
        const outputs: Record<string, unknown> = {};
        for (const spec of specs) {
          const raw = values?.[spec.key];
          if (raw === undefined || raw === "") return void setMockError(TEST_SCOPE_COPY.mockTypeMismatch);
          const parsed = parseMockValue(raw, spec.type);
          if (!parsed.ok) return void setMockError(TEST_SCOPE_COPY.mockTypeMismatch);
          outputs[spec.key] = parsed.value;
        }
        if (Object.keys(outputs).length) seeded[nodeId] = { outputs, source: "mock" };
      }
      beginRun("selected", Object.keys(seeded).length ? seeded : null);
      return;
    }
    if (writeTargets.length && writeMode === null) {
      setConfirmOpen(true);
      return;
    }
    beginRun("full", null);
  }

  // -- resume -----------------------------------------------------------------
  useEffect(() => {
    if (!failure || !runId || phase !== "failed") {
      setResumePlan(null);
      return;
    }
    let alive = true;
    void getWorkflowV2ResumePlan(skillId, versionId, runId, failure.nodeId)
      .then((plan) => { if (alive) setResumePlan(plan); })
      .catch(() => { if (alive) setResumePlan(null); });
    return () => { alive = false; };
  }, [failure, phase, runId, skillId, versionId]);

  function resumeFromFailure() {
    if (!resumePlan?.can_resume || !failure || !runId) return;
    // Always a new run: the failed one is read-only history. A continuation is
    // its own scope — it reuses earlier results, so it says nothing about the
    // steps it skipped and can never stand in for a full test.
    beginRun("resume", null, runId);
  }

  const cancelRun = useCallback(async () => {
    if (!runId) return;
    setCancelState("requested");
    try {
      const result = await cancelSavedVersionPreview(runId);
      // A run already executing stays 运行中 until the worker actually stops it
      // and writes the real stop time; "requested" and "stopped" are different
      // facts and the page keeps them apart.
      if (result.cancelled) {
        setRunning(false);
        setRunStatus("cancelled");
      }
    } catch {
      setCancelState("failed");
    }
  }, [runId]);

  const runtimeOptions = useMemo(() => {
    const base: Record<string, unknown> = { external_write_test_mode: writeMode ?? "sample", ...(genericTable && tableInput ? {table_material_hash:tableInput.materialHash} : {}) };
    if (scopeRef.current === "selected" && selectedNodeId) {
      base.workflow_v2_test_scope = "selected_step";
      base.workflow_v2_target_node_id = selectedNodeId;
      // Simulated upstream values are a deliberate part of 只测试所选步骤; the
      // host re-checks each one against the output type the graph derived.
      if (seedRef.current) base.workflow_v2_seeded_outputs = seedRef.current;
    } else if (scopeRef.current === "resume" && resumeRunIdRef.current) {
      base.workflow_v2_test_scope = "resume_from";
      base.workflow_v2_target_node_id = failure?.nodeId ?? "";
      // Only the failed run's identity. No executable values cross this line.
      base.workflow_v2_resume_run_id = resumeRunIdRef.current;
    }
    return base;
    // `runToken` is the trigger: the options are read when a run starts.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [failure?.nodeId, runToken, selectedNodeId, writeMode, genericTable, tableInput]);

  return (
    <div className="space-y-3">
      <header className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-4 py-3">
        <Button variant="ghost" size="sm" onClick={() => onBackToEditor()}>
          <ArrowLeft className="mr-1 size-4" aria-hidden="true" />返回编辑
        </Button>
        <h2 className="text-base font-semibold">测试工作台</h2>
        {/* Two different claims, deliberately shown separately.
            「本次运行成功」 is about the run that just finished — including a
            selected-step probe or a continuation. 「当前草稿已完整测试通过」 is
            about the draft, and only the host's proof can say it. Collapsing
            them is how a partial run came to read as a passing draft. */}
        <span className="flex items-center gap-1.5 text-sm" data-run-outcome={phase}>
          {phase === "success" ? (
            <>
              <CheckCircle2 className="size-4 text-success-fg" aria-hidden="true" />
              <span className="text-success-fg">{TEST_SCOPE_COPY.runSucceeded}</span>
            </>
          ) : phase === "failed" ? (
            <>
              <XCircle className="size-4 text-destructive" aria-hidden="true" />
              <span className="text-destructive">{TEST_SCOPE_COPY.runFailed}</span>
            </>
          ) : null}
          {phase === "success" && scopeRef.current === "selected" ? (
            <span className="text-caption-light text-muted-foreground">{TEST_SCOPE_COPY.partialRunNote}</span>
          ) : null}
          {phase === "success" && scopeRef.current === "resume" ? (
            <span className="text-caption-light text-muted-foreground">{TEST_SCOPE_COPY.resumeRunNote}</span>
          ) : null}
        </span>
        <span className="flex items-center gap-1.5 text-sm" data-draft-proof={draftFullyTested ? "passed" : "none"}>
          {draftFullyTested ? (
            <>
              <CheckCircle2 className="size-4 text-success-fg" aria-hidden="true" />
              <span className="text-success-fg">{TEST_SCOPE_COPY.draftFullyTested}</span>
            </>
          ) : (
            <span className="text-muted-foreground">
              {phase === "idle" ? TEST_SCOPE_COPY.notTestedYet : TEST_SCOPE_COPY.draftNotFullyTested}
            </span>
          )}
        </span>
        {runId ? <span className="text-caption-light text-muted-foreground">测试记录 {runId.slice(0, 8)}</span> : null}
        <Button variant="ghost" size="sm" onClick={() => setHistoryOpen((value) => !value)}>
          <History className="mr-1 size-4" aria-hidden="true" />{TEST_SCOPE_COPY.historyLabel}
        </Button>
        <span className="ml-auto">
          <Button disabled={!publishEnabled} onClick={onOpenPublish}>发布</Button>
        </span>
      </header>

      {historyOpen ? (
        <section className="space-y-1 rounded-lg border border-border bg-card p-3" aria-label="测试历史">
          {isAdmin && (
            <RunArchiveFilter archived={historyArchived} onChange={value => {
              historyArchivedRef.current = value;
              setHistoryArchived(value);
              setHistory([]);
              void loadHistory(false, value);
            }} />
          )}
          {historyLoading ? (
            <p role="status" className="text-sm text-muted-foreground">正在读取测试记录…</p>
          ) : historyError ? (
            <p role="alert" className="text-sm text-muted-foreground">暂时无法读取测试记录。</p>
          ) : history.length === 0 ? (
            <p className="text-sm text-muted-foreground">{historyArchived ? "暂无已归档记录" : "这个版本还没有测试记录。"}</p>
          ) : history.map((item) => (
            <div key={item.run_id} className="flex items-center gap-2">
              <button
                type="button"
                data-history-run={item.run_id}
                onClick={() => { setRunId(item.run_id); setLiveTrace(null); setDetail(null); setHistoryOpen(false); }}
                className={cn(
                  "flex min-w-0 flex-1 items-center gap-3 rounded-md border px-3 py-2 text-left text-sm",
                  item.run_id === runId ? "border-primary bg-primary/5" : "border-border-faint hover:border-border",
                )}
              >
                <span className="font-mono text-xs text-muted-foreground">测试记录 {item.run_id.slice(0, 8)}</span>
                <span className="text-muted-foreground">
                  {item.test_scope === "selected_step" ? TEST_SCOPE_COPY.selected : TEST_SCOPE_COPY.full}
                </span>
                <Badge variant="outline">
                  {item.status === "success" ? "通过" : item.status === "running" ? "进行中" : item.status === "cancelled" ? "已取消" : "未通过"}
                </Badge>
                <span className="ml-auto text-xs text-muted-foreground">{item.started_at ?? ""}</span>
              </button>
              {isAdmin && item.can_archive && (
                <RunArchiveAction runId={item.run_id} archivedAt={item.archived_at}
                  onChanged={() => loadHistory(false, historyArchivedRef.current)} />
              )}
            </div>
          ))}
        </section>
      ) : null}

      <div role="tablist" aria-label="测试范围" className="flex flex-wrap items-center gap-2">
        <button
          role="tab"
          data-test-scope="full"
          aria-selected={scope === "full"}
          onClick={() => setScope("full")}
          className={cn(
            "rounded-md border px-3 py-1.5 text-sm",
            scope === "full" ? "border-primary bg-primary/5 text-primary" : "border-border text-muted-foreground",
          )}
        >
          {TEST_SCOPE_COPY.full}
        </button>
        <button
          role="tab"
          data-test-scope="selected"
          aria-selected={scope === "selected"}
          disabled={genericTable}
          onClick={() => setScope("selected")}
          className={cn(
            "rounded-md border px-3 py-1.5 text-sm",
            scope === "selected" ? "border-primary bg-primary/5 text-primary" : "border-border text-muted-foreground",
          )}
        >
          {TEST_SCOPE_COPY.selected}
        </button>
        {scope === "selected" ? (
          <span className="text-caption-light text-muted-foreground">{TEST_SCOPE_COPY.selectedHint}</span>
        ) : null}
      </div>

      <div className="grid gap-3 lg:grid-cols-[20rem_minmax(0,1fr)_22rem]">
        <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-label="测试输入">
          <h3 className="text-sm font-semibold">测试输入</h3>
          {fields.length === 0 ? <p className="text-sm text-muted-foreground">这个流程不需要填写内容。</p> : null}
          {genericTable && (tablePreparation ? <TableReviewPrepare skillId={skillId} versionId={versionId} canRun={!running}
            declaredColumns={tablePreparation.table_columns} requiredGrouping={tablePreparation.batch_grouping} inputPolicy={tablePreparation.table_input_policy}
            onPrepared={value => { setTableInput(value); setInputs(value ? {file:value.fileId,mapping:JSON.stringify(value.mapping)} : {}); }} />
            : <p role={tableDraftError ? 'alert' : 'status'}>{tableDraftError ? '无法读取当前版本的表格要求，请刷新重试。' : '正在读取当前版本的表格要求…'}</p>)}
          {(genericTable ? [] : fields).map((field) => (
            <div key={field.key} className="space-y-1.5">
              <Label htmlFor={`test-input-${field.key}`}>
                {field.label}{field.required ? " *" : ""}
              </Label>
              {field.type === "boolean" ? (
                <select
                  id={`test-input-${field.key}`}
                  className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                  value={inputs[field.key] ?? "false"}
                  onChange={(event) => setInputs((current) => ({ ...current, [field.key]: event.target.value }))}
                >
                  <option value="true">是</option>
                  <option value="false">否</option>
                </select>
              ) : field.type === "enum" ? (
                <select
                  id={`test-input-${field.key}`}
                  className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
                  value={inputs[field.key] ?? ""}
                  onChange={(event) => setInputs((current) => ({ ...current, [field.key]: event.target.value }))}
                >
                  <option value="">请选择</option>
                  {(field.options ?? []).map((option) => <option key={option} value={option}>{option}</option>)}
                </select>
              ) : field.type === "file" || field.type === "list<file>" ? (
                <div className="flex gap-2">
                  <select
                    id={`test-input-${field.key}`}
                    className="h-9 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-sm"
                    value={inputs[field.key] ?? ""}
                    onChange={(event) => setInputs((current) => ({ ...current, [field.key]: event.target.value }))}
                  >
                    <option value="">选择文件</option>
                    {files.map((item) => (
                      <option key={item.file.file_id} value={item.file.file_id}>{item.file.original_name}</option>
                    ))}
                  </select>
                  <Button type="button" variant="outline" onClick={() => setPickerOpen(true)}>添加</Button>
                </div>
              ) : field.type === "number" ? (
                <Input
                  id={`test-input-${field.key}`}
                  type="number"
                  value={inputs[field.key] ?? ""}
                  onChange={(event) => setInputs((current) => ({ ...current, [field.key]: event.target.value }))}
                />
              ) : (
                <Textarea
                  id={`test-input-${field.key}`}
                  rows={3}
                  aria-invalid={inputErrors[field.key] ? true : undefined}
                  value={inputs[field.key] ?? ""}
                  onChange={(event) => setInputs((current) => ({ ...current, [field.key]: event.target.value }))}
                />
              )}
              {/* The problem is named where the problem is. */}
              {inputErrors[field.key] ? (
                <p role="alert" data-field-error={field.key} className="text-xs text-destructive">
                  {inputErrors[field.key]}
                </p>
              ) : null}
            </div>
          ))}

          {scope === "selected" ? (
            <section className="space-y-2 rounded-md border border-border-faint p-3" aria-label="必要前置步骤">
              <h4 className="text-sm font-medium">
                {selectedNode ? `只测试「${nodeLabel(selectedNode, catalog)}」` : TEST_SCOPE_COPY.selectedNeedsTarget}
              </h4>
              {mockableNodes.length ? (
                <p className="text-xs text-muted-foreground">{TEST_SCOPE_COPY.mockHint}</p>
              ) : null}
              {mockableNodes.map((nodeId) => {
                const node = definition.nodes.find((item) => item.id === nodeId);
                const specs: MockField[] = mockFieldsForNode(definition, catalog, nodeId);
                if (!node || specs.length === 0) return null;
                return (
                  <div key={nodeId} className="space-y-1.5">
                    <p className="text-xs font-medium text-foreground">{nodeLabel(node, catalog)}</p>
                    {specs.map((spec) => (
                      <div key={spec.key} className="space-y-1">
                        <Label htmlFor={`mock-${nodeId}-${spec.key}`} className="text-xs text-muted-foreground">
                          {spec.label}
                        </Label>
                        <Input
                          id={`mock-${nodeId}-${spec.key}`}
                          data-mock-input={`${nodeId}.${spec.key}`}
                          placeholder="留空则真的执行这一步"
                          value={mockValues[nodeId]?.[spec.key] ?? ""}
                          onChange={(event) => setMockValues((current) => {
                            const next = { ...current, [nodeId]: { ...(current[nodeId] ?? {}), [spec.key]: event.target.value } };
                            if (!Object.values(next[nodeId]).some((value) => value !== "")) delete next[nodeId];
                            return next;
                          })}
                        />
                      </div>
                    ))}
                  </div>
                );
              })}
              {mockError ? <p role="alert" className="text-xs text-destructive">{mockError}</p> : null}
            </section>
          ) : null}

          {writeTargets.length && scope === "full" ? (
            <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
              这个流程有 {writeTargets.length} 个会写入外部系统的步骤。
              {writeMode === "real"
                ? EXTERNAL_WRITE_COPY.realLabel
                : writeMode === "sample"
                  ? EXTERNAL_WRITE_COPY.sampleLabel
                  : "开始测试前需要先选择测试方式。"}
              <Button size="sm" variant="ghost" className="ml-1 h-auto px-1 py-0" onClick={() => setConfirmOpen(true)}>
                选择测试方式
              </Button>
            </div>
          ) : null}

          {running ? (
            <>
              {/* The workbench uses TestRunner with `hideControls`, which hides
                  its stop button too; without this the only way to end a long
                  run was to leave the page. The existing cancel owner is called
                  directly instead of un-hiding a second run entry. */}
              <Button
                className="w-full"
                variant="outline"
                data-action="cancel-test"
                disabled={cancelState === "requested"}
                onClick={() => void cancelRun()}
              >
                <Square className="mr-2 size-4" aria-hidden="true" />
                {TEST_SCOPE_COPY.cancelLabel}
              </Button>
              {cancelState === "requested" ? (
                <p role="status" className="text-center text-xs text-muted-foreground">
                  {TEST_SCOPE_COPY.cancelRequested}
                </p>
              ) : null}
              {cancelState === "failed" ? (
                <p role="alert" className="text-center text-xs text-destructive">{TEST_SCOPE_COPY.cancelFailed}</p>
              ) : null}
            </>
          ) : (
            <Button className="w-full" onClick={startTest}>
              <Play className="mr-2 size-4" aria-hidden="true" />
              {phase === "failed" ? "使用相同内容重新测试" : scope === "selected" ? TEST_SCOPE_COPY.selected : "开始测试"}
            </Button>
          )}
          <p className="text-center text-xs text-muted-foreground">测试使用当前草稿，不影响已发布版本。</p>

          {/* TestRunner owns the streaming request; `hideControls` keeps this
              page's single run entry above from being duplicated, and
              `suppressDetailPolling` leaves progress to the incremental read. */}
          <TestRunner
            promptTemplate=""
            inputs={inputs}
            inputFiles={genericTable && tableInput ? [tableInput.fileId] : files.map((item) => item.file.file_id)}
            modelConfig={{ model: "", temperature: 0, max_tokens: 512 }}
            skillId={skillId}
            skillVersionId={versionId}
            runtimeMode="workflow"
            runtimeOptions={runtimeOptions}
            autoRunToken={runToken}
            hideControls
            suppressDetailPolling
            savedVersionPreview
            onSavedVersionRunChange={settle}
          />
        </section>

        <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-label="执行过程">
          <div className="flex flex-wrap items-center gap-2">
            {phase === "success" ? <CheckCircle2 className="size-4 text-success-fg" aria-hidden="true" /> : null}
            {phase === "failed" ? <XCircle className="size-4 text-destructive" aria-hidden="true" /> : null}
            <span className="text-sm font-medium">{summary.headline}</span>
            {summary.durationText ? <span className="text-sm text-muted-foreground">· {summary.durationText}</span> : null}
            {summary.stepCount ? <span className="text-sm text-muted-foreground">· {summary.stepCount} 个步骤</span> : null}
          </div>

          {/* Flow-shaped step progress: every step shows its own state, and the
              connector between two steps makes the order readable at a glance. */}
          {runId && trace ? <WorkflowCardRunResults snapshot={detail?.skill_version_snapshot?.workflow_cards_display_snapshot}
            trace={{ format: 'general_workflow_v2', nodes: trace.nodes }} status={running ? 'running' : String(detail?.status || runStatus || '')}
            purpose="studio_eval" grounding={detail?.knowledge_grounding} runId={runId} /> : <ol className="space-y-0">
            {ordered.map((node, index) => {
              const status = statuses[node.id] ?? "waiting";
              const visual = nodeVisual(node.type);
              const Icon = visual.icon;
              const inClosure = closure ? closure.has(node.id) : true;
              return (
                <li key={node.id}>
                  {index > 0 ? (
                    <span aria-hidden="true" className="ml-[1.4rem] block h-3 w-px bg-border" />
                  ) : null}
                  <button
                    type="button"
                    data-run-step={node.id}
                    aria-current={node.id === selectedNodeId ? "true" : undefined}
                    onClick={() => setSelectedNodeId(node.id)}
                    className={cn(
                      "flex w-full items-center gap-3 rounded-lg border px-3 py-2 text-left",
                      node.id === selectedNodeId ? "border-primary bg-primary/5" : "border-border-faint hover:border-border",
                      scope === "selected" && !inClosure ? "opacity-45" : "",
                    )}
                  >
                    <span className={cn("flex size-7 items-center justify-center rounded-md border", visual.tone)}>
                      <Icon className="size-4" aria-hidden="true" />
                    </span>
                    <span className="min-w-0 flex-1 truncate text-sm text-foreground">{nodeLabel(node, catalog)}</span>
                    <Badge variant="outline" className={RUN_STATUS_TONE[status]}>
                      {RUN_STEP_STATUS_LABELS[status]}
                    </Badge>
                  </button>
                </li>
              );
            })}
          </ol>}

          <div className={referenceSamples ? 'grid grid-cols-2 gap-4' : ''}>
          <section className="space-y-2 rounded-lg border border-border-faint p-3" aria-label="最终输出">
            <h4 className="text-sm font-medium">{phase === "failed" ? "测试结果" : "最终输出"}</h4>
            {detail ? <RunResultRenderer detail={{...previewRunResultDetail(detail), workflow_trace: null}} runPurpose="studio_eval" sourceOwner={generalRunKnowledgeSourceOwner(detail.run_id)} />
              : <p className="text-sm text-muted-foreground">还没有生成最终结果。</p>}

          </section>
          {referenceSamples}
          </div>
        </section>

        {!trace && <section className="space-y-3 rounded-lg border border-border bg-card p-4" aria-label="步骤详情">
          <h3 className="text-sm font-semibold">
            {failure && selectedNodeId === failure.nodeId ? "问题详情" : "步骤详情"}
            {selectedNode ? ` · ${nodeLabel(selectedNode, catalog)}` : ""}
          </h3>

          {!selectedNode ? <p className="text-sm text-muted-foreground">选择左侧的一个步骤查看详情。</p> : null}

          {selectedNode && !selectedEntry ? (
            <p className="text-sm text-muted-foreground">这一步尚未执行。</p>
          ) : null}

          {selectedEntry ? (
            <>
              {/* 输入 / 输出 / 来源: real tabs over three different persisted
                  facts, not three decorative labels. Each panel shows only what
                  the host's trace can prove, and says 「无」 rather than filling
                  the space with something invented. */}
              <div role="tablist" aria-label="步骤详情分区" className="flex gap-2 text-xs">
                {DETAIL_TABS.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    id={`detail-tab-${tab.id}`}
                    data-detail-tab={tab.id}
                    aria-selected={detailTab === tab.id}
                    aria-controls={`detail-panel-${tab.id}`}
                    onClick={() => setDetailTab(tab.id)}
                    onKeyDown={(event) => {
                      const index = DETAIL_TABS.findIndex((item) => item.id === detailTab);
                      if (event.key === "ArrowRight") {
                        setDetailTab(DETAIL_TABS[(index + 1) % DETAIL_TABS.length].id);
                      } else if (event.key === "ArrowLeft") {
                        setDetailTab(DETAIL_TABS[(index - 1 + DETAIL_TABS.length) % DETAIL_TABS.length].id);
                      }
                    }}
                    className={cn(
                      "rounded-md border px-2 py-1",
                      detailTab === tab.id
                        ? "border-primary bg-primary/5 text-primary"
                        : "border-border-faint text-muted-foreground",
                    )}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {detailTab === "input" ? (
                <div role="tabpanel" id="detail-panel-input" aria-labelledby="detail-tab-input">
                  {stepInputs.length ? (
                    <dl className="space-y-1.5">
                      {stepInputs.map((field) => (
                        <div key={field.label} className="flex gap-3 text-sm">
                          <dt className="w-28 shrink-0 text-muted-foreground">{field.label}</dt>
                          <dd className="min-w-0 flex-1 text-foreground">{field.value}</dd>
                        </div>
                      ))}
                    </dl>
                  ) : (
                    <p className="text-sm text-muted-foreground">{TEST_SCOPE_COPY.detailEmptyInput}</p>
                  )}
                </div>
              ) : null}

              {detailTab === "output" ? (
                <div role="tabpanel" id="detail-panel-output" aria-labelledby="detail-tab-output" className="space-y-2">
                  {stepOutputs.length ? stepOutputs.map((item) => (
                    <div key={item.label} className="space-y-0.5">
                      <p className="text-xs text-muted-foreground">
                        {item.label}{item.count !== null ? ` · ${item.count} 条` : ""}
                      </p>
                      <p className="whitespace-pre-wrap break-words text-sm text-foreground">{item.preview || "—"}</p>
                    </div>
                  )) : (
                    <p className="text-sm text-muted-foreground">{TEST_SCOPE_COPY.detailEmptyOutput}</p>
                  )}
                </div>
              ) : null}

              {detailTab === "source" ? (
                <div role="tabpanel" id="detail-panel-source" aria-labelledby="detail-tab-source" className="space-y-2">
                  {stepSources.length ? (
                    <ul className="list-inside list-disc text-sm text-foreground">
                      {stepSources.map((name) => <li key={name}>{name}</li>)}
                    </ul>
                  ) : (
                    <p className="text-sm text-muted-foreground">{TEST_SCOPE_COPY.detailEmptySource}</p>
                  )}
                  {/* This step's own slice of the run's adopted grounding —
                      never the whole run's, which would show a second retrieval
                      step's sources under this one. */}
                  {stepAdoptedGrounding ? (
                    <AnswerSources grounding={stepAdoptedGrounding} />
                  ) : null}
                </div>
              ) : null}

              <dl className="space-y-1.5 border-t border-border-faint pt-2">
                {stepDetailFields(selectedEntry)
                  .filter((field) => !stepInputs.some((input) => input.label === field.label))
                  .map((field) => (
                    <div key={field.label} className="flex gap-3 text-sm">
                      <dt className="w-28 shrink-0 text-muted-foreground">{field.label}</dt>
                      <dd className="min-w-0 flex-1 text-foreground">{field.value}</dd>
                    </div>
                  ))}
                <div className="flex gap-3 text-sm">
                  <dt className="w-28 shrink-0 text-muted-foreground">耗时</dt>
                  <dd className="text-foreground">{stepDurationText(selectedEntry) ?? "—"}</dd>
                </div>
                <div className="flex gap-3 text-sm">
                  <dt className="w-28 shrink-0 text-muted-foreground">重试</dt>
                  <dd className="text-foreground">{stepRetryCount(selectedEntry)}</dd>
                </div>
                {selectedEntry.reused ? (
                  <div className="flex gap-3 text-sm">
                    <dt className="w-28 shrink-0 text-muted-foreground">本次执行</dt>
                    <dd className="text-foreground">复用了上一次的结果，没有重新执行</dd>
                  </div>
                ) : null}
              </dl>

              {selectedEntry.status === "failed" ? (
                <>
                  <div className="space-y-1 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2">
                    <p className="text-sm font-medium text-destructive">
                      {workflowV2ReasonMessage(selectedEntry.error_code, "这一步执行时出现问题")}
                    </p>
                    <p className="text-xs text-muted-foreground">后续步骤尚未执行，请先补充或修正这一项。</p>
                  </div>

                  <details
                    className="rounded-md border border-border-faint px-3 py-2"
                    open={technicalOpen}
                    onToggle={(event) => setTechnicalOpen((event.target as HTMLDetailsElement).open)}
                  >
                    <summary className="flex cursor-pointer items-center gap-1 text-xs text-muted-foreground">
                      <ChevronDown className="size-3.5" aria-hidden="true" />技术详情（错误码）
                    </summary>
                    <p className="mt-1 font-mono text-xs text-muted-foreground">{selectedEntry.error_code}</p>
                  </details>

                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" onClick={() => onBackToEditor(selectedEntry.node_id)}>返回编辑并找到问题</Button>
                    <Button
                      size="sm"
                      variant="outline"
                      data-action="fix-suggestion"
                      onClick={() => onRequestFixSuggestion({
                        nodeId: selectedEntry.node_id,
                        label: String(selectedEntry.label || ""),
                        message: workflowV2ReasonMessage(selectedEntry.error_code, "这一步执行时出现问题"),
                      })}
                    >
                      <Sparkles className="mr-1 size-4" aria-hidden="true" />{TEST_SCOPE_COPY.suggestionLabel}
                    </Button>
                    <Button size="sm" variant="outline" onClick={startTest}>使用相同内容重新测试</Button>
                    <Button
                      size="sm"
                      variant="outline"
                      data-action="resume"
                      disabled={!resumePlan?.can_resume}
                      onClick={resumeFromFailure}
                    >
                      {TEST_SCOPE_COPY.resumeLabel}
                    </Button>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {resumePlan
                      ? resumePlan.can_resume
                        ? TEST_SCOPE_COPY.resumeHint
                        : workflowV2ReasonMessage(resumePlan.blocking_code)
                      : "正在确认能否从这一步继续…"}
                  </p>
                  <p className="text-xs text-muted-foreground">{TEST_SCOPE_COPY.suggestionHint}</p>
                  <p className="text-xs text-muted-foreground">
                    {RECOVERY_ACTION_LABELS[workflowV2RecoveryAction(selectedEntry.error_code)] || "本次失败未修改草稿，也未影响已发布版本。"}
                  </p>
                </>
              ) : null}
            </>
          ) : null}
        </section>}
      </div>

      <WorkflowV2ExternalWriteDialog
        open={confirmOpen}
        targets={writeTargets}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={(mode) => {
          setWriteMode(mode);
          setConfirmOpen(false);
          beginRun("full", null);
        }}
      />

      <EnhancedFilePicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        onConfirm={(selected) => {
          setFiles((current) => {
            const byId = new Map(current.map((item) => [item.file.file_id, item]));
            for (const item of selected) byId.set(item.file.file_id, item);
            return [...byId.values()];
          });
          setPickerOpen(false);
        }}
        excludeFileIds={new Set(files.map((item) => item.file.file_id))}
      />
    </div>
  );
}

export default WorkflowV2TestWorkbench;
