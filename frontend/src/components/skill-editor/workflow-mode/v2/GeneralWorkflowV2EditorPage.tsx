"use client";

import Link from "next/link";
import { normalizeStudioReturnHref, workflowSavedVersionHref } from "@/lib/skill-studio-navigation";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, CircleDashed, Loader2, MessageSquare, Play, XCircle } from "lucide-react";
import { useToast } from "@/components/Toast";
import { useAuth } from "@/lib/auth-context";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  ApiRequestError,
  autosaveWorkflowV2Draft,
  createSkillVersion,
  getExternalOperationCatalog,
  getSkillDetail,
  getWorkflowV2Draft,
  getWorkflowV2NodeCatalog,
  getWorkflowV2PublishReadiness,
  getWorkflowV2PublishResult,
  getWorkflowV2ResourceCatalog,
  listSkillVersions,
  publishSkillVersion,
  type ExternalOperationCatalog,
  type SkillItem,
  type SkillVersion,
  type WorkflowV2PublishReadiness,
  type WorkflowV2ResourceCatalog,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { cn } from "@/lib/utils";

import WorkflowV2BusinessView from "./WorkflowV2BusinessView";
import WorkflowV2Canvas from "./WorkflowV2Canvas";
import { WorkflowV2FixedView } from "./WorkflowV2FixedView";
import WorkflowV2ConversationDrawer from "./WorkflowV2ConversationDrawer";
import WorkflowV2Inspector from "./WorkflowV2Inspector";
import WorkflowV2IterationDialog from "./WorkflowV2IterationDialog";
import WorkflowV2PublishDialog from "./WorkflowV2PublishDialog";
import WorkflowV2PublishSuccess from "./WorkflowV2PublishSuccess";
import WorkflowV2TestWorkbench, { type TestScope } from "./WorkflowV2TestWorkbench";
import { WorkflowReferenceSamples } from '@/components/skill-studio/authoring/workflow-cards/WorkflowReferenceSamples';
import { LIFECYCLE_COPY, stablePublishCode, workflowV2ReasonMessage } from "./workflow-v2-copy";
import { RecordBatchTrialPanel } from "./RecordBatchTrialPanel";
import { buildPublishGate, fixedBatchRunHref } from "./workflow-v2-publish";
import {
  autosaveReducer,
  hasUnsavedWork,
  initialAutosaveState,
  readyToSend,
  SAVE_STATE_COPY,
  serverConfigAccepted,
  serverValidationIssues,
  type AutosaveState,
} from "./workflow-v2-autosave";
import { moveBusinessStepTo, reorderBusinessStep } from "./workflow-v2-reorder";
import { paletteGroups } from "./workflow-v2-renderers";
import {
  buildCatalogIndex,
  canAddNode,
  canConnectWorkflowV2,
  createWorkflowV2Node,
  CONTROL_PORT,
  isWorkflowV2Definition,
  nodeLabel,
  normalizeWorkflowV2Definition,
  serializeWorkflowV2Definition,
  validateWorkflowV2ForCanvas,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2Node,
} from "./workflow-v2-definition";
import { workflowRequiresReadOnlyView } from "./workflow-v2-renderers";
import type { WorkflowV2NodeType } from "./workflow-v2-definition";
import type { RunStepStatus } from "./workflow-v2-copy";

type Screen = "edit" | "test" | "published";
type ViewMode = "business" | "canvas";

const AUTOSAVE_DELAY_MS = 900;

/**
 * One Workflow product, V2 format.
 *
 * The whole lifecycle lives on one page: 业务视图 / 高级画布 are two views of a
 * single draft, 用对话修改 is an operation on that draft, and 草稿 / 配置检查 /
 * 测试 / 发布 are states of it. Nothing here is a second editor product.
 */
function draftStamp(date: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}`;
}

export function GeneralWorkflowV2EditorPage({ skillId }: { skillId?: string }) {
  const toast = useToast();
  const router = useRouter();
  const { user } = useAuth();
  const searchParams = useSearchParams();
  const requestedVersionId = searchParams.get("version_id");

  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [versionId, setVersionId] = useState("");
  const [definition, setDefinition] = useState<WorkflowV2Definition | null>(null);
  const [savedEtag, setSavedEtag] = useState<string>("");
  const [catalog, setCatalog] = useState<WorkflowV2Catalog | null>(null);
  const [resources, setResources] = useState<WorkflowV2ResourceCatalog | null>(null);
  const [resourcesLoading, setResourcesLoading] = useState(true);
  const [operations, setOperations] = useState<ExternalOperationCatalog | null>(null);
  const [loading, setLoading] = useState(Boolean(skillId));
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [creatingDraft, setCreatingDraft] = useState(false);
  const [existingDraft, setExistingDraft] = useState<SkillVersion | null>(null);
  const [draftError, setDraftError] = useState<string | null>(null);
  const creatingDraftRef = useRef(false);

  const [screen, setScreen] = useState<Screen>(searchParams.get('screen') === 'test' ? 'test' : 'edit');
  const [view, setView] = useState<ViewMode>("business");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [pendingSuggestion, setPendingSuggestion] = useState(false);
  const [diffChanges, setDiffChanges] = useState<Record<string, "added" | "modified" | "removed">>({});
  const [iterationNodeId, setIterationNodeId] = useState<string | null>(null);

  const [save, setSave] = useState<AutosaveState<WorkflowV2Definition>>(() => initialAutosaveState());
  // Deliberately no `passed` here any more. Whether the current draft holds a
  // complete test proof is a host fact read into `readiness`; a component-owned
  // flag could not survive a refresh, could not tell a stale run from a current
  // one, and counted partial runs as evidence.
  const [testRun, setTestRun] = useState<{ runId: string | null; mode: "sample" | "real" | null }>(
    { runId: null, mode: null },
  );
  const [testScope, setTestScope] = useState<TestScope>("full");
  const [addAfterNodeId, setAddAfterNodeId] = useState<string | null>(null);
  const [fixRequest, setFixRequest] = useState<string | null>(null);
  const [runStatuses, setRunStatuses] = useState<Record<string, RunStepStatus>>({});
  const [publishOpen, setPublishOpen] = useState(false);
  const [readiness, setReadiness] = useState<WorkflowV2PublishReadiness | null>(null);
  const [readinessLoading, setReadinessLoading] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [releaseNote, setReleaseNote] = useState<string | null>(null);

  const drawerTriggerRef = useRef<HTMLButtonElement | null>(null);
  const autosaveTimer = useRef<number | null>(null);
  const saveRef = useRef<AutosaveState<WorkflowV2Definition>>(save);
  saveRef.current = save;
  const activeVersionRef = useRef('');
  activeVersionRef.current = `${skillId}:${versionId}`;
  const readinessRequestRef = useRef(0);

  const version = versions.find((item) => item.skill_version_id === versionId) ?? null;
  const fixedView = Boolean(catalog && version && workflowRequiresReadOnlyView(version.compiled_dsl, catalog));
  const canManage = Boolean(user && skill && user.role !== "viewer" && (user.role === "admin" || (skill.owner_user_id || skill.updated_by) === user.user_id));
  const viewOnly = searchParams.get("view") === "readonly" || !canManage;
  const readOnly = viewOnly || !catalog || !version || fixedView || Boolean(version.is_published) || pendingSuggestion;

  useEffect(() => {
    setExistingDraft(null);
    setDraftError(null);
  }, [versionId]);

  async function createDraftFromPublished() {
    if (!skillId || !version?.is_published || viewOnly || creatingDraftRef.current) return;
    creatingDraftRef.current = true;
    setCreatingDraft(true);
    setDraftError(null);
    setExistingDraft(null);
    const identity = activeVersionRef.current;
    try {
      // Recheck at click time: another editor may have created a draft since load.
      const latestVersions = await listSkillVersions(skillId);
      if (activeVersionRef.current !== identity) return;
      const draft = latestVersions
        .filter((item) => !item.is_published && Date.parse(item.created_at) > Date.parse(version.created_at))
        .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0];
      if (draft) {
        setExistingDraft(draft);
        return;
      }
      // Copy the stored content, not the canvas's normalized/serialized projection.
      // The existing create-version endpoint owns validation and lifecycle state.
      const result = await createSkillVersion(skillId, {
        // Readable in the version picker in local time, e.g. 草稿-20261016-1135.
        version_label: `草稿-${draftStamp(new Date())}`,
        clinical_intent: version.clinical_intent ?? undefined,
        logic_notes: version.logic_notes ?? undefined,
        contraindication_notes: version.contraindication_notes ?? undefined,
        input_schema: version.input_schema,
        output_schema: version.output_schema,
        section_schema: version.section_schema,
        facts_contract: version.facts_contract,
        report_template: version.report_template,
        authoring_meta: version.authoring_meta,
        rule_templates: version.rule_templates,
        risk_mapping_rules: version.risk_mapping_rules,
        runtime_mode: version.runtime_mode ?? "workflow",
        runtime_adapter: version.runtime_adapter ?? "workflow",
        execution_protocol: version.execution_protocol ?? undefined,
        workflow_definition: version.compiled_dsl,
        skill_config: version.skill_config ?? undefined,
        package_id: version.package_id,
        runtime_bundle: version.runtime_bundle,
        authoring_bundle: version.authoring_bundle,
        entry_shell_policy: version.entry_shell_policy,
        launch_contract: version.launch_contract,
        output_object_types: version.output_object_types,
      });
      if (activeVersionRef.current === identity) router.push(workflowSavedVersionHref(skillId, result.version_id));
    } catch (caught) {
      if (activeVersionRef.current !== identity) return;
      setDraftError(caught instanceof ApiRequestError && (caught.status === 401 || caught.status === 403)
        ? "你现在没有新建草稿的权限，请联系能力的创建者或管理员。"
        : caught instanceof ApiRequestError && caught.status >= 500
          ? "服务暂时没有处理成功，请稍后重试。"
          : caught instanceof ApiRequestError
            ? "新建草稿没有成功，请刷新页面后重试；仍不成功请联系管理员。"
            : "网络连接出了问题，请检查连接后重试。");
    } finally {
      creatingDraftRef.current = false;
      setCreatingDraft(false);
    }
  }

  // -- load ------------------------------------------------------------------
  useEffect(() => {
    let alive = true;
    void getWorkflowV2NodeCatalog()
      .then((raw) => { if (alive) setCatalog(buildCatalogIndex(raw)); })
      .catch(() => { if (alive) setError(workflowV2ReasonMessage("workflow_v2_disabled")); });
    void getWorkflowV2ResourceCatalog()
      .then((next) => { if (alive) setResources(next); })
      .catch(() => undefined)
      .finally(() => { if (alive) setResourcesLoading(false); });
    void getExternalOperationCatalog()
      .then((next) => { if (alive) setOperations(next); })
      .catch(() => undefined);
    return () => { alive = false; };
  }, []);

  const adopt = useCallback((next: SkillVersion) => {
    const normalized = normalizeWorkflowV2Definition(next.compiled_dsl);
    if (!normalized) {
      setError(workflowV2ReasonMessage("workflow_format_unsupported"));
      return;
    }
    setVersionId(next.skill_version_id);
    setDefinition(normalized);
    setSavedEtag("");
    setSave(initialAutosaveState());
    setTestRun({ runId: null, mode: null });
    setRunStatuses({});
    setReadiness(null);
    setError(null);
  }, []);

  const reload = useCallback(async (preferred?: string) => {
    if (!skillId) return;
    setLoading(true);
    try {
      const [nextSkill, nextVersions] = await Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]);
      const v2Versions = nextVersions.filter((item) => isWorkflowV2Definition(item.compiled_dsl));
      setSkill(nextSkill);
      setVersions(v2Versions);
      const next = preferred ? v2Versions.find((item) => item.skill_version_id === preferred) : v2Versions[0];
      if (next) adopt(next);
      else setError(preferred ? '找不到指定流程版本，请重新选择。' : "没有可以编辑的流程版本。");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "流程加载失败");
    } finally {
      setLoading(false);
    }
  }, [adopt, skillId]);

  useEffect(() => {
    if (!skillId) {
      router.replace("/skill-studio/create?mode=workflow");
      return;
    }
    void reload(requestedVersionId ?? undefined);
  }, [reload, requestedVersionId, router, skillId]);

  // -- autosave (serial, generation-tracked compare-and-swap) -----------------
  // The ETag is a host digest, so it is read rather than derived. Until it
  // arrives every edit stays local-dirty; sending an empty ETag would be a
  // compare-and-swap with nothing to compare against.
  useEffect(() => {
    if (!skillId || !versionId || savedEtag) return;
    let alive = true;
    void getWorkflowV2Draft(skillId, versionId)
      .then((draft) => {
        if (!alive) return;
        setSavedEtag(draft.draft_etag_hash);
        setSave((current) => autosaveReducer(current, {
          type: "etag_loaded",
          etag: draft.draft_etag_hash,
          // The stored draft's own server verdict, so a page that has not been
          // edited yet still shows the host's opinion rather than none.
          validation: {
            result: String(version?.validation_result ?? ""),
            messages: (version?.validation_messages ?? []).map((item) =>
              (typeof item === "string" ? { code: "", message: item, node_id: null } : item)),
          },
        }));
      })
      .catch(() => undefined);
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedEtag, skillId, versionId]);

  /**
   * Re-read the host's publish readiness for this exact Version.
   *
   * Called on load, on entering 测试, after every accepted autosave and after
   * every settled run — the four moments the answer can change. Nothing on this
   * page infers it locally.
   */
  const loadReadiness = useCallback(() => {
    if (!skillId || !versionId) return;
    const identity = `${skillId}:${versionId}`;
    const request = ++readinessRequestRef.current;
    const current = () => activeVersionRef.current === identity && readinessRequestRef.current === request;
    setReadiness(null);
    setReadinessLoading(true);
    void getWorkflowV2PublishReadiness(skillId, versionId)
      .then(value => { if (current() && value.skill_id === skillId && value.version_id === versionId) setReadiness(value); })
      // A readiness read that fails leaves `null`, which reads as "not proven"
      // everywhere. Never as "publishable".
      .catch(() => { if (current()) setReadiness(null); })
      .finally(() => { if (current()) setReadinessLoading(false); });
  }, [skillId, versionId]);

  useEffect(() => {
    if (skillId && versionId) loadReadiness();
  }, [loadReadiness, skillId, versionId]);

  const flush = useCallback(() => {
    const state = saveRef.current;
    if (!skillId || !versionId || readOnly) return;
    if (!readyToSend(state) || !state.pending) return;
    const generation = state.generation;
    const draft = state.pending;
    setSave((current) => autosaveReducer(current, { type: "send_started", generation }));
    void autosaveWorkflowV2Draft(skillId, versionId, {
      expected_draft_etag_hash: state.etag ?? "",
      workflow_definition: serializeWorkflowV2Definition(draft),
    })
      .then((result) => {
        setSavedEtag(result.draft_etag_hash);
        setSave((current) => autosaveReducer(current, {
          type: "saved",
          generation,
          etag: result.draft_etag_hash,
          // The host's verdict on the draft it just stored becomes the page's
          // server-side fact. The reducer drops it if a newer generation has
          // already reported one, so a late reply cannot resurrect an old 通过.
          validation: {
            result: result.validation_result,
            messages: result.validation_messages ?? [],
          },
        }));
        setTestRun({ runId: null, mode: null });
        // Whether this save invalidated the test proof is the host's call: a
        // pure layout change leaves every hash alone and keeps the proof, while
        // a semantic change invalidates it. Re-reading is the only way to know
        // which happened, so the page asks instead of assuming the worst.
        loadReadiness();
      })
      .catch((caught) => {
        if (caught instanceof ApiRequestError && caught.status === 409) {
          const detail = caught.detail as {
            current_definition?: unknown;
            current_draft_etag_hash?: string;
          } | undefined;
          // The local draft is NOT overwritten: the user chooses.
          setSave((current) => autosaveReducer(current, {
            type: "conflict",
            generation,
            currentDefinition: detail?.current_definition ?? null,
            currentEtag: String(detail?.current_draft_etag_hash ?? ""),
          }));
          setSavedEtag(String(detail?.current_draft_etag_hash ?? ""));
          return;
        }
        const code = caught instanceof ApiRequestError
          ? ((caught.detail as { error?: string } | undefined)?.error ?? "")
          : "";
        setSave((current) => autosaveReducer(current, { type: "failed", generation, code: code || null }));
      });
  }, [loadReadiness, readOnly, skillId, versionId]);

  // One request at a time: a queued edit is sent as soon as the previous
  // response has been accounted for.
  useEffect(() => {
    if (!readyToSend(save)) return;
    if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    autosaveTimer.current = window.setTimeout(() => flush(), AUTOSAVE_DELAY_MS);
    return () => {
      if (autosaveTimer.current) window.clearTimeout(autosaveTimer.current);
    };
  }, [flush, save]);

  const update = useCallback((next: WorkflowV2Definition) => {
    if (readOnly) return;
    setDefinition(next);
    // An edited draft has no run: showing the previous run's step states here
    // would read as "this draft passed".
    setRunStatuses({});
    setSave((current) => autosaveReducer(current, { type: "edited", definition: next }));
  }, [readOnly]);

  const takeServerDraft = useCallback(() => {
    if (readOnly) return;
    const current = normalizeWorkflowV2Definition(save.conflictDefinition);
    if (current) setDefinition(current);
    setSave((state) => autosaveReducer(state, { type: "conflict_reloaded", etag: state.etag ?? "" }));
    setRunStatuses({});
  }, [readOnly, save.conflictDefinition]);

  const keepLocalDraft = useCallback(() => {
    if (readOnly || !definition) return;
    // Re-queue the local draft against the server's current ETag.
    setSave((state) => autosaveReducer(state, { type: "edited", definition }));
  }, [definition, readOnly]);

  // -- derived ---------------------------------------------------------------
  const issues = useMemo(
    () => (definition && catalog ? validateWorkflowV2ForCanvas(definition, catalog) : []),
    [catalog, definition],
  );
  // The host's verdict on the draft it currently stores, refreshed by every
  // accepted autosave. Reading it from the version row that was loaded once
  // meant a draft the server had just rejected still showed 配置检查通过.
  const serverIssues = useMemo(() => serverValidationIssues(save), [save]);
  // The browser's own structural check is necessary but not sufficient: it
  // cannot see an ACL change, a withdrawn document or a disabled operation, so
  // the header only claims 配置检查通过 when the host currently agrees.
  const serverDefinitionInvalid = readiness ? readiness.definition_valid === false : false;
  const configOk = issues.length === 0
    && serverConfigAccepted(save)
    && !serverDefinitionInvalid;

  /**
   * Whether the *host* holds a complete test proof for this exact Version.
   *
   * The single source for 「已测试」 and for the publish button. It survives a
   * refresh, it does not treat a selected-step or continued run as evidence,
   * and a pure layout save keeps it because the host's hashes did not move.
   */
  const draftFullyTested = readiness?.tested === true;
  const publishAllowed = Boolean(readiness?.publishable)
    && !pendingSuggestion
    && !hasUnsavedWork(save);

  const selectedNode = definition?.nodes.find((node) => node.id === selectedNodeId) ?? null;
  const iterationNode = definition?.nodes.find((node) => node.id === iterationNodeId) ?? null;

  const resolveOperation = useCallback((connectionId: string, operationId: string) => {
    const connection = operations?.connections.find((item) => item.connection_id === connectionId);
    const operation = connection?.operations.find((item) => item.operation_id === operationId);
    if (!connection || !operation) return null;
    return {
      system: connection.display_name,
      operation: operation.display_name,
      fields: operation.request_fields.map((field) => field.display_name),
    };
  }, [operations]);

  const hasExternalWrites = useMemo(() => {
    if (!definition) return false;
    const visit = (nodes: WorkflowV2Node[]): boolean => nodes.some((node) => {
      if (node.type === "external_action" && node.config.effect === "write") return true;
      if (node.type === "iteration") {
        const body = node.config.body as { nodes?: WorkflowV2Node[] } | undefined;
        return Array.isArray(body?.nodes) ? visit(body.nodes as WorkflowV2Node[]) : false;
      }
      return false;
    });
    return visit(definition.nodes);
  }, [definition]);

  // -- node actions ----------------------------------------------------------
  function insertAfter(nodeId: string, type: WorkflowV2NodeType) {
    if (!definition || !catalog) return;
    const check = canAddNode(definition, catalog, type);
    if (!check.ok) { setNotice(check.reason ?? ""); return; }
    const source = definition.nodes.find((node) => node.id === nodeId);
    if (!source) return;
    const created = createWorkflowV2Node(type, catalog, {
      x: source.position.x,
      y: source.position.y + 140,
    });
    const outgoing = definition.edges.filter((edge) => edge.source === nodeId);
    const withNode: WorkflowV2Definition = { ...definition, nodes: [...definition.nodes, created] };
    // Insert on the existing connection so the user's flow is not broken.
    const rerouted = outgoing.length === 1
      ? withNode.edges.map((edge) => (edge.id === outgoing[0].id ? { ...edge, source: created.id } : edge))
      : withNode.edges;
    const connect = canConnectWorkflowV2({ ...withNode, edges: rerouted }, catalog, {
      source: nodeId,
      source_port: outgoing[0]?.source_port ?? "default",
      target: created.id,
    });
    if (!connect.ok) { setNotice(connect.reason ?? ""); return; }
    update({
      ...withNode,
      edges: [...rerouted, {
        id: `${nodeId}__${outgoing[0]?.source_port ?? "default"}__${created.id}`,
        source: nodeId,
        source_port: outgoing[0]?.source_port ?? "default",
        target: created.id,
        target_port: CONTROL_PORT,
      }],
    });
    setSelectedNodeId(created.id);
  }

  function addBranch(nodeId: string) {
    if (!definition) return;
    const node = definition.nodes.find((item) => item.id === nodeId);
    if (!node || node.type !== "condition") return;
    const cases = Array.isArray(node.config.cases) ? [...(node.config.cases as unknown[])] : [];
    const maxCases = 8;
    if (cases.length >= maxCases) {
      setNotice(`一个条件步骤最多 ${maxCases} 个分支。`);
      return;
    }
    const port = `case_${cases.length + 1}`;
    update({
      ...definition,
      nodes: definition.nodes.map((item) => (item.id === nodeId
        ? {
          ...item,
          config: {
            ...item.config,
            cases: [...cases, { port, label: `分支 ${cases.length + 1}`, left_ref: null, operator: "equals", right_value: "" }],
          },
        }
        : item)),
    });
    setSelectedNodeId(nodeId);
    setNotice("已添加一个分支，请在右侧填写它的判断条件。");
  }

  function reorderStep(nodeId: string, direction: "up" | "down") {
    if (!definition || !catalog) return;
    const result = reorderBusinessStep(definition, catalog, nodeId, direction);
    if (!result.ok) { setNotice(result.reason); return; }
    update(result.definition);
  }

  /** Direct drag. Same safety owner as the arrows; a refusal is explained. */
  function moveStepTo(nodeId: string, targetNodeId: string) {
    if (!definition || !catalog) return;
    const result = moveBusinessStepTo(definition, catalog, nodeId, targetNodeId);
    if (!result.ok) { setNotice(result.reason); return; }
    update(result.definition);
  }

  function duplicateNode(nodeId: string) {
    if (!definition || !catalog) return;
    const source = definition.nodes.find((node) => node.id === nodeId);
    if (!source) return;
    const check = canAddNode(definition, catalog, source.type);
    if (!check.ok) { setNotice(check.reason ?? ""); return; }
    const created = createWorkflowV2Node(source.type, catalog, {
      x: source.position.x + 60,
      y: source.position.y + 60,
    });
    update({
      ...definition,
      nodes: [...definition.nodes, { ...created, label: `${source.label} 副本`, config: { ...source.config } }],
    });
    setNotice("已复制这一步，请把它连接到流程里。");
  }

  function deleteNode(nodeId: string) {
    if (!definition) return;
    const target = definition.nodes.find((node) => node.id === nodeId);
    if (!target) return;
    if (target.type === "start_input" || target.type === "output") {
      setNotice("开始步骤和输出步骤不能删除");
      return;
    }
    update({
      ...definition,
      nodes: definition.nodes.filter((node) => node.id !== nodeId),
      edges: definition.edges.filter((edge) => edge.source !== nodeId && edge.target !== nodeId),
    });
    if (selectedNodeId === nodeId) setSelectedNodeId(null);
  }

  async function publish(note: string) {
    if (!skillId || !versionId || (fixedView && (user?.role !== "admin" || !fixedBatchRunHref(version?.compiled_dsl)))) return;
    const identity = `${skillId}:${versionId}`;
    setPublishing(true);
    try {
      if (readiness?.workflow_cards_display_snapshot) {
        const [draft, latest] = await Promise.all([getWorkflowV2Draft(skillId, versionId), getWorkflowV2PublishReadiness(skillId, versionId)]);
        if (activeVersionRef.current !== identity) return;
        if (latest.skill_id !== skillId || latest.version_id !== versionId || !latest.publishable || draft.draft_etag_hash !== saveRef.current.etag
          || JSON.stringify([latest.workflow_cards_display_snapshot, latest.test_run_id, latest.warnings]) !== JSON.stringify([readiness.workflow_cards_display_snapshot, readiness.test_run_id, readiness.warnings])) {
          setReadiness(latest); setNotice('版本、固定依赖或试跑记录已变化，请重新核对后发布。'); setPublishOpen(false); return;
        }
      }
      await publishSkillVersion(skillId, versionId, note || "流程发布");
      const receipt = await getWorkflowV2PublishResult(skillId, versionId);
      if (activeVersionRef.current !== identity) return;
      if (receipt.skill_id !== skillId || receipt.version_id !== versionId || !receipt.is_published) {
        setNotice('发布请求已处理，但未能确认这个精确版本的发布结果。请重新读取版本状态。'); await reload(versionId); return;
      }
      setReleaseNote(note || null);
      setPublishOpen(false);
      setScreen("published");
      await reload(versionId);
      toast.success("流程已发布");
    } catch (caught) {
      // The publish transaction raises `cannot publish: <code> — <detail>`;
      // only the stable code crosses this boundary.
      const code = caught instanceof ApiRequestError ? stablePublishCode(caught.detail) : "";
      setNotice(workflowV2ReasonMessage(code, "发布没有完成，请重新确认发布条件。"));
      loadReadiness();
    } finally {
      setPublishing(false);
    }
  }

  // -- render ----------------------------------------------------------------
  if (!skillId || loading || !catalog || !definition || !version) {
    return (
      <Main>
        <div className="flex min-h-[60vh] items-center justify-center text-sm text-muted-foreground">
          <Loader2 className="mr-2 size-5 animate-spin" aria-hidden="true" />
          {error ?? (skillId ? "正在加载流程…" : "正在进入流程创建向导…")}
        </div>
      </Main>
    );
  }

  if (fixedView || viewOnly) {
    const batchHref = fixedView ? fixedBatchRunHref(version.compiled_dsl) : null;
    const gate = buildPublishGate({ readiness, hasUnsavedChanges: false, hasPendingSuggestion: false, externalWriteTestMode: null });
    return (
      <Main className="px-4 py-4">
        <WorkflowV2FixedView
          readOnlyReason={fixedView ? "这是固定流程，当前编辑器无法完整修改其步骤，只能查看。" : "仅创建者或管理员可以编辑；当前为只读查看。"}
          definition={version.compiled_dsl}
          catalog={catalog}
          name={skill?.skill_name ?? "流程"}
          versionLabel={version.version_label}
          runHref={batchHref ?? `/skills/${encodeURIComponent(skillId)}/run?skill_version_id=${encodeURIComponent(versionId)}`}
          runLabel={batchHref ? "前往批量检查" : undefined}
        >
          {batchHref && user?.role === "admin" && !version.is_published ? <RecordBatchTrialPanel childHref={batchHref} wrapperVersionId={versionId} /> : null}
          <section className="space-y-3 rounded-lg border p-4" aria-label="流程发布状态">
            <p>发布状态：{version.is_published ? "已发布" : "未发布"}</p>
            {batchHref && user?.role === "admin" && !version.is_published ? <>
              {readinessLoading ? <p role="status">正在确认发布条件…</p> : null}
              {!readinessLoading && !readiness ? <p role="status">无法读取发布条件，请刷新后重试。</p> : null}
              {readiness ? <ul className="space-y-1 text-sm">{gate.items.map((item) =>
                <li key={item.key}>{item.label}：{item.detail}</li>)}</ul> : null}
              <Button variant="outline" disabled={readinessLoading || publishing} onClick={loadReadiness}>刷新发布条件</Button>
              <Button disabled={!gate.canPublish || readinessLoading || publishing}
                onClick={() => { loadReadiness(); setPublishOpen(true); }}>发布</Button>
            </> : null}
            {batchHref && user?.role !== "admin" ? <p className="text-sm">固定批量流程发布仅限管理员。</p> : null}
            {notice ? <p role="alert">{notice}</p> : null}
          </section>
        </WorkflowV2FixedView>
        {batchHref && user?.role === "admin" ? <WorkflowV2PublishDialog open={publishOpen}
          versionLabel={version.version_label} readiness={readiness} loading={readinessLoading}
          hasUnsavedChanges={false} hasPendingSuggestion={false} externalWriteTestMode={null}
          hasExternalWrites={false} busy={publishing} onClose={() => setPublishOpen(false)}
          onPublish={(note) => void publish(note)} /> : null}
      </Main>
    );
  }

  const workflowName = skill?.skill_name ?? "流程";

  if (screen === "published") {
    return (
      <Main className="space-y-4 px-4 py-4">
        {/* Every fact on this page is read back from the host after the
            publish committed, so a refresh shows the same receipt. */}
        <WorkflowV2PublishSuccess
          skillId={skillId}
          versionId={versionId}
          versionLabel={version.version_label}
          workflowName={workflowName}
          onBackToEditor={() => setScreen("edit")}
        />
      </Main>
    );
  }

  if (screen === "test") {
    return (
      <Main className="space-y-3 px-4 py-3">
        <WorkflowV2TestWorkbench
          key={versionId}
          skillId={skillId}
          versionId={versionId}
          versionLabel={version.version_label}
          isAdmin={user?.role === "admin"}
          definition={definition}
          catalog={catalog}
          referenceSamples={version.workflow_cards_display_snapshot ? <WorkflowReferenceSamples skillId={skillId} versionId={versionId}
            formDraftId={(version.authoring_meta?.form_source as { form_draft_id?: string } | undefined)?.form_draft_id} /> : undefined}
          resolveOperation={resolveOperation}
          initialNodeId={selectedNodeId}
          // Both come from the host's readiness for this exact Version, so the
          // workbench never has to decide what a run proved.
          publishEnabled={publishAllowed}
          draftFullyTested={draftFullyTested}
          onRefreshProof={loadReadiness}
          onBackToEditor={(nodeId) => {
            setScreen("edit");
            if (nodeId) { setSelectedNodeId(nodeId); setView("canvas"); }
          }}
          onOpenPublish={() => { setPublishOpen(true); loadReadiness(); }}
          onRequestFixSuggestion={(failure) => {
            // Goes into the existing conversation candidate flow: a suggestion
            // is reviewed and applied by the user, never written straight onto
            // the draft.
            setScreen("edit");
            setSelectedNodeId(failure.nodeId);
            setFixRequest(`「${failure.label}」这一步测试没有通过：${failure.message}请给出修改建议。`);
            setDrawerOpen(true);
          }}
          onRunSettled={(info) => {
            // What the run proves is not decided here: the workbench asks the
            // host to re-read the proof, and `readiness.tested` is the answer.
            // This only records which run it was and how external writes were
            // handled, for the publish disclosure.
            setTestRun({ runId: info.runId, mode: info.mode });
            setTestScope(info.scope);
            // Mirror the settled run onto the editor. Any later edit clears it
            // again, so a step can never show a previous version's success.
            setRunStatuses(info.statuses);
          }}
        />
        <WorkflowV2PublishDialog
          open={publishOpen}
          versionLabel={version.version_label}
          readiness={readiness}
          loading={readinessLoading}
          hasUnsavedChanges={hasUnsavedWork(save)}
          hasPendingSuggestion={pendingSuggestion}
          externalWriteTestMode={testRun.mode}
          hasExternalWrites={hasExternalWrites}
          busy={publishing}
          onClose={() => setPublishOpen(false)}
          onPublish={(note) => void publish(note)}
        />
      </Main>
    );
  }

  return (
    <>
      <Header />

      <Main className="space-y-3 px-4 pb-4 pt-3">
        {/* The workflow's own title, state and actions are a page toolbar, not
            the global header's right-hand children: that slot is a single
            non-wrapping row inside a fixed 60px bar, so a wrapping toolbar put
            there simply overflowed and cut the title off at 1280 and 1440.
            Here it may take the two rows it needs. */}
        <div
          data-testid="workflow-v2-toolbar"
          className="flex w-full flex-wrap items-center gap-3 rounded-lg border border-border bg-card px-3 py-2"
        >
          <Button size="icon" variant="ghost" asChild aria-label={searchParams.get("returnTo") ? "返回步骤填写" : "返回能力"}>
            <Link href={searchParams.get("returnTo") ? normalizeStudioReturnHref(searchParams.get("returnTo")) : "/my-skills"}><ArrowLeft className="size-4" aria-hidden="true" /></Link>
          </Button>
          <h1 className="min-w-0 truncate text-base font-semibold">{workflowName}</h1>

          <span className="flex items-center gap-2">
            <Badge variant="secondary">{version.is_published ? LIFECYCLE_COPY.published : LIFECYCLE_COPY.draft}</Badge>
            <span className={cn("flex items-center gap-1 text-caption", configOk ? "text-success-fg" : "text-destructive")}>
              {configOk
                ? <CheckCircle2 className="size-4" aria-hidden="true" />
                : <XCircle className="size-4" aria-hidden="true" />}
              {configOk ? LIFECYCLE_COPY.configCheckPassed : LIFECYCLE_COPY.configCheckFailed}
            </span>
            <span className="flex items-center gap-1 text-caption text-muted-foreground" data-draft-proof={draftFullyTested ? "passed" : "none"}>
              {draftFullyTested
                ? <CheckCircle2 className="size-4 text-success-fg" aria-hidden="true" />
                : <CircleDashed className="size-4" aria-hidden="true" />}
              {draftFullyTested ? LIFECYCLE_COPY.testPassed : LIFECYCLE_COPY.notTested}
            </span>
            <span
              data-save-state={pendingSuggestion ? "suggestion" : save.status}
              className={cn(
                "text-caption",
                save.status === "error" || save.status === "conflict" ? "text-destructive" : "text-muted-foreground",
              )}
            >
              {pendingSuggestion ? LIFECYCLE_COPY.draftUnchangedShort : SAVE_STATE_COPY[save.status]}
            </span>
          </span>

          <div className="ml-auto flex flex-wrap items-center gap-2">
            <div role="tablist" aria-label="编辑视图" className="flex rounded-md border border-border p-0.5">
              <button
                role="tab"
                aria-selected={view === "business"}
                className={cn("rounded px-3 py-1.5 text-sm", view === "business" ? "bg-primary text-primary-foreground" : "text-muted-foreground")}
                onClick={() => setView("business")}
              >
                业务视图
              </button>
              <button
                role="tab"
                aria-selected={view === "canvas"}
                className={cn("rounded px-3 py-1.5 text-sm", view === "canvas" ? "bg-primary text-primary-foreground" : "text-muted-foreground")}
                onClick={() => setView("canvas")}
              >
                高级画布
              </button>
            </div>
            <Button
              ref={drawerTriggerRef}
              variant="outline"
              onClick={() => setDrawerOpen((value) => !value)}
            >
              <MessageSquare className="mr-2 size-4" aria-hidden="true" />用对话修改
            </Button>
            <Button
              disabled={!configOk || pendingSuggestion || hasUnsavedWork(save)}
              onClick={() => setScreen("test")}
            >
              <Play className="mr-2 size-4" aria-hidden="true" />测试流程
            </Button>
            {/* The dialog is always reachable: it is where the host's own
                readiness and its reasons are shown, so gating the *button* on a
                locally-inferred proof was a dead end — after a refresh nothing
                could ever re-open it. Publishing itself stays gated, inside. */}
            <Button
              variant="outline"
              onClick={() => { setPublishOpen(true); loadReadiness(); }}
            >
              发布
            </Button>
          </div>
        </div>

        {error ? (
          <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">{error}</div>
        ) : null}
        {save.status === "conflict" ? (
          <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-2.5 text-sm text-destructive">
            <span className="flex-1">{workflowV2ReasonMessage("draft_etag_conflict")}你在这一页的修改还保留着，请选择保留哪一份。</span>
            <Button size="sm" variant="outline" onClick={keepLocalDraft}>保留我的修改并重试</Button>
            <Button size="sm" variant="ghost" onClick={takeServerDraft}>载入另一处的版本</Button>
          </div>
        ) : null}
        {save.status === "error" ? (
          <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-2.5 text-sm text-destructive">
            <span className="flex-1">
              {workflowV2ReasonMessage(save.errorCode, "自动保存暂时没有完成，你的修改仍保留在本页。")}
            </span>
            <Button size="sm" variant="outline" onClick={keepLocalDraft}>重试保存</Button>
          </div>
        ) : null}
        {notice ? (
          <div role="status" className="flex items-center gap-3 rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm text-warning-fg">
            <span className="flex-1">{notice}</span>
            <Button size="sm" variant="ghost" onClick={() => setNotice(null)}>知道了</Button>
          </div>
        ) : null}
        {version.is_published ? (
          <div className="space-y-2 rounded-lg border border-border-faint bg-secondary/40 px-4 py-2.5 text-sm text-muted-foreground">
            <div className="flex flex-wrap items-center gap-3">
              <span className="flex-1">这是已发布版本，不能直接修改。{viewOnly ? "" : "新建草稿后可直接改设置，测试通过再发布。"}</span>
              {/* Only offered once permissions are known; a viewer has nothing to click. */}
              {!viewOnly ? <Button size="sm" variant="outline" disabled={creatingDraft} onClick={() => void createDraftFromPublished()}>
                {creatingDraft ? "正在新建草稿…" : "新建草稿修改"}
              </Button> : null}
            </div>
            {existingDraft ? <div role="status" className="flex flex-wrap items-center gap-3">
              <span>已有未发布的草稿</span>
              <Button size="sm" variant="outline" onClick={() => router.push(workflowSavedVersionHref(skillId, existingDraft.skill_version_id))}>打开草稿</Button>
            </div> : null}
            {draftError ? <p role="alert" className="text-destructive">{draftError}</p> : null}
          </div>
        ) : null}
        {issues.length ? (
          <ul className="space-y-1 rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm text-warning-fg">
            {issues.slice(0, 6).map((issue, index) => (
              <li key={`${issue.message}-${index}`}>
                {issue.nodeId ? (
                  <button
                    type="button"
                    className="underline underline-offset-2"
                    onClick={() => { setSelectedNodeId(issue.nodeId ?? null); setView("canvas"); }}
                  >
                    {issue.message}
                  </button>
                ) : issue.message}
              </li>
            ))}
          </ul>
        ) : null}
        {serverIssues.length ? (
          <ul className="space-y-1 rounded-lg border border-warning-border bg-warning-bg px-4 py-2.5 text-sm text-warning-fg">
            {serverIssues.slice(0, 6).map((issue, index) => (
              <li key={`${issue.code}-${index}`}>{workflowV2ReasonMessage(issue.code, issue.message ?? undefined)}</li>
            ))}
          </ul>
        ) : null}

        <div className={cn("grid gap-3", drawerOpen ? "lg:grid-cols-[22rem_minmax(0,1fr)_22rem]" : "lg:grid-cols-[minmax(0,1fr)_22rem]")}>
          {drawerOpen ? (
            <div className="min-h-[32rem]">
              <WorkflowV2ConversationDrawer
                open={drawerOpen}
                onClose={() => {
                  setDrawerOpen(false);
                  drawerTriggerRef.current?.focus();
                }}
                skillId={skillId}
                versionId={versionId}
                catalog={catalog}
                baseline={definition}
                onApplied={(result) => { void reload(result.skill_version_id); }}
                initialMessage={fixRequest}
                onInitialMessageConsumed={() => setFixRequest(null)}
                onCandidateChange={setPendingSuggestion}
                onDiffPreview={setDiffChanges}
                onLocateNode={(nodeId) => { setSelectedNodeId(nodeId); setView("canvas"); }}
              />
            </div>
          ) : null}

          <div className="min-h-[32rem]">
            {view === "business" ? (
              <WorkflowV2BusinessView
                definition={definition}
                catalog={catalog}
                selectedNodeId={selectedNodeId}
                onSelectNode={setSelectedNodeId}
                onAddAfter={(nodeId) => setAddAfterNodeId(nodeId)}
                onAddBranch={addBranch}
                onDuplicate={duplicateNode}
                onDelete={deleteNode}
                onReorder={reorderStep}
                onMoveTo={moveStepTo}
                onSwitchToCanvas={() => setView("canvas")}
                runStatuses={runStatuses}
                readOnly={readOnly}
              />
            ) : (
              <WorkflowV2Canvas
                definition={definition}
                catalog={catalog}
                selectedNodeId={selectedNodeId}
                onSelectNode={setSelectedNodeId}
                onChange={update}
                onBlocked={setNotice}
                readOnly={readOnly}
                runStatuses={runStatuses}
                diffChanges={diffChanges}
              />
            )}
          </div>

          <div className="min-h-[32rem]">
            {selectedNode ? (
              <WorkflowV2Inspector
                node={selectedNode}
                definition={definition}
                catalog={catalog}
                resources={resources}
                resourcesLoading={resourcesLoading}
                operations={operations}
                readOnly={readOnly}
                issues={issues.filter((issue) => issue.nodeId === selectedNode.id).map((issue) => issue.message)}
                onChange={(next) => update({
                  ...definition,
                  nodes: definition.nodes.map((node) => (node.id === next.id ? next : node)),
                })}
                onClose={() => setSelectedNodeId(null)}
                onOpenIteration={setIterationNodeId}
                onTestStep={() => { setTestScope("selected"); setScreen("test"); }}
              />
            ) : (
              <aside className="flex h-full items-center justify-center rounded-lg border border-border bg-card p-6 text-center text-sm text-muted-foreground">
                选择一个步骤查看和修改它的设置。
              </aside>
            )}
          </div>
        </div>
      </Main>

      {/* 添加下一步 picks a business step type from the host catalog. The old
          build hard-coded 生成或判断 here, which made 知识检索 / 条件判断 /
          调用能力 / 外部操作 unreachable from the business view. */}
      {addAfterNodeId ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="选择要添加的步骤"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
          onClick={() => setAddAfterNodeId(null)}
        >
          <div
            className="max-h-[70vh] w-full max-w-md space-y-3 overflow-y-auto rounded-xl border border-border bg-card p-4"
            onClick={(event) => event.stopPropagation()}
          >
            <h2 className="text-base font-semibold">添加下一步</h2>
            {paletteGroups(catalog).map((group) => (
              <section key={group.id} className="space-y-1.5">
                <h3 className="text-caption text-muted-foreground">{group.title}</h3>
                {group.types
                  .filter((type) => type !== "start_input" && type !== "output")
                  .map((type) => {
                    const entry = catalog.byType.get(type);
                    return (
                      <button
                        key={type}
                        type="button"
                        data-add-step-type={type}
                        className="w-full rounded-lg border border-border-faint px-3 py-2 text-left hover:border-primary"
                        onClick={() => {
                          insertAfter(addAfterNodeId, type);
                          setAddAfterNodeId(null);
                        }}
                      >
                        <span className="block text-body-medium text-foreground">{entry?.user_label ?? type}</span>
                        <span className="block text-caption-light text-muted-foreground">{entry?.user_description ?? ""}</span>
                      </button>
                    );
                  })}
              </section>
            ))}
            <div className="flex justify-end">
              <Button variant="ghost" onClick={() => setAddAfterNodeId(null)}>取消</Button>
            </div>
          </div>
        </div>
      ) : null}

      <WorkflowV2IterationDialog
        open={Boolean(iterationNode)}
        node={iterationNode}
        catalog={catalog}
        resources={resources}
        resourcesLoading={resourcesLoading}
        operations={operations}
        onClose={() => setIterationNodeId(null)}
        onSave={(next) => update({
          ...definition,
          nodes: definition.nodes.map((node) => (node.id === next.id ? next : node)),
        })}
      />

      <WorkflowV2PublishDialog
        open={publishOpen}
        versionLabel={version.version_label}
        readiness={readiness}
        loading={readinessLoading}
        hasUnsavedChanges={hasUnsavedWork(save)}
        hasPendingSuggestion={pendingSuggestion}
        externalWriteTestMode={testRun.mode}
        hasExternalWrites={hasExternalWrites}
        busy={publishing}
        onClose={() => setPublishOpen(false)}
        onPublish={(note) => void publish(note)}
      />
    </>
  );
}

export default GeneralWorkflowV2EditorPage;
