"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { useRouter } from "next/navigation";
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
  getSkillPackage,
  listSkillVersions,
  createSkillVersion,
  publishSkillVersion,
  updateSkillMeta,
  revalidateSkillVersion,
  getPublishGateReadinessFromError,
  getExternalOperationCatalog,
  getSkillExternalWriteReadiness,
} from "@/lib/api";
import type {
  ExternalOperationCatalog,
  PublishGateReadiness,
  SkillExternalWriteReadiness,
  SkillItem,
  SkillPackage,
  SkillVersion,
} from "@/lib/api";
import {
  useSkillEditorState,
  applySkillScopeToDraft,
  versionToEditorDraft,
  editorDraftToPayload,
  createEmptyEditorDraft,
} from "./useSkillEditorState";
import {
  buildCanonicalSkillFields,
  buildCanonicalVersionFields,
} from "./canonicalFields";
import type { StructuredDraftObject } from "./types";
import {
  CAPABILITY_TYPE_SUGGESTIONS,
  createDefaultRunContract,
} from "./types";
import EditorHeader from "./EditorHeader";
import PromptEditor from "./PromptEditor";
import SchemaEditor from "./SchemaEditor";
import ModelConfigPanel from "./ModelConfigPanel";
import { AgentPolicyEditor } from "./AgentPolicyEditor";
import FormPreview from "./FormPreview";
import { EncounterTrialApprovalPanel } from "./EncounterTrialApprovalPanel";
import { EncounterSelector, type EncounterInput } from "@/components/skill-run/EncounterSelector";
import TestRunner from "./TestRunner";
import ExternalOperationSelectorPanel from "./ExternalOperationSelectorPanel";
import { normalizeBindings } from "./external-operation-selection";
import WorkflowV2ExternalWriteDialog from "./workflow-mode/v2/WorkflowV2ExternalWriteDialog";
import {
  describeExternalWriteMode,
  externalWritePublishView,
} from "./external-write-test-state";
import { useExternalWriteRunControl } from "./use-external-write-run";
import SkillResourcePanel from "./SkillResourcePanel";
import { AuthoringTableBatchNotice } from "./AuthoringTableBatchNotice";
import SkillResourcesOverviewPanel from "./SkillResourcesOverviewPanel";
import ClinicalOverlayGovernancePanel from "./ClinicalOverlayGovernancePanel";
import PublishReadinessChecklistPanel from "./PublishReadinessChecklistPanel";
import { RunContractPanel } from "./RunContractPanel";
import { LaunchContractPanel } from "./LaunchContractPanel";
import { EntryShellPolicyPanel } from "./EntryShellPolicyPanel";
import { SkillConfigPanel } from "./SkillConfigPanel";
import { SkillPackageInfoCard } from "./SkillPackageInfoCard";
import { SkillOverviewPanel } from "./SkillOverviewPanel";
import { PlatformAuthoringPanel } from "./PlatformAuthoringPanel";
import { AgentProductProfilePanel } from "./AgentProductProfilePanel";
import { AgentExposureDiagnosticsPanel } from "./AgentExposureDiagnosticsPanel";
import { SandboxGatePanel } from "./SandboxGatePanel";
import { ExternalApiPanel } from "./ExternalApiPanel";
import DecisionTreeEditorPanel from "./DecisionTreeEditorPanel";
import WeightedScoringEditorPanel from "./WeightedScoringEditorPanel";
import { skillVersionArchetype } from "./archetypeBundle";
import { skillVersionToOverview } from "./skillOverview";
import { FlaskConical, Loader2, Sparkles } from "lucide-react";
import { useAuth } from "@/lib/auth-context";

// ─── Types ───────────────────────────────────────────────────────────

type SkillEditorPageProps = {
  skillId: string;
  backHref?: string;
};

const VALID_EDITOR_TABS = new Set([
  "prompt",
  "product",
  "decision-tree",
  "weighted-scoring",
  "authoring",
  "fields",
  "model",
  "external-api",
  "resources",
  "runtime",
  "rules",
]);

function normalizeEditorTab(tab: string | null): string {
  return tab && VALID_EDITOR_TABS.has(tab) ? tab : "prompt";
}

function formatStructuredDraftSummary(
  value: Record<string, unknown> | null | undefined,
  preferredArrayKeys: string[],
): string {
  if (!value) {
    return "未配置";
  }

  for (const key of preferredArrayKeys) {
    const candidate = value[key];
    if (Array.isArray(candidate)) {
      return `${candidate.length} 项`;
    }
  }

  const topLevelKeys = Object.keys(value);
  if (topLevelKeys.length === 0) {
    return "空对象";
  }
  return `${topLevelKeys.length} 个顶层键`;
}

// ─── Component ───────────────────────────────────────────────────────

export function SkillEditorPage({ skillId, backHref = "/skills" }: SkillEditorPageProps) {
  const { user } = useAuth();
  const searchParams = useSearchParams();
  const requestedTab = normalizeEditorTab(searchParams.get("tab"));
  const leaveIntentRef = useRef<"back" | "history" | null>(null);
  const suppressNextPopStateRef = useRef(false);
  const allowHistoryLeaveRef = useRef(false);
  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const router = useRouter();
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
  const [encounterInputs, setEncounterInputs] = useState<Record<string, EncounterInput | null>>({});
  const [trialRunId, setTrialRunId] = useState<string | null>(null);
  const [comparisonOpen, setComparisonOpen] = useState(false);
  const [selectedPackage, setSelectedPackage] = useState<SkillPackage | null>(null);
  const [packageLoading, setPackageLoading] = useState(false);
  const [packageError, setPackageError] = useState<string | null>(null);
  const [publishReadiness, setPublishReadiness] = useState<PublishGateReadiness | null>(null);
  // What a *past* run proved is a host fact, read back below; the choice for the
  // next run and the catalog it depends on live in `useExternalWriteRunControl`.
  const [writeReadiness, setWriteReadiness] = useState<SkillExternalWriteReadiness | null>(null);
  const [activeEditorTab, setActiveEditorTab] = useState(requestedTab);
  const editorSurfaceLabel = activeEditorTab === "product" ? "产品展示配置" : "提示词编辑器";
  const editorSurfaceDescription = activeEditorTab === "product"
    ? "维护面向业务人员的展示信息，并查看真实曝光门禁；不会创建另一套 Agent 实体。"
    : "聚合提示词、输入字段、运行时和测试预览，方便在同一个工作台里完成配置、预览和试跑。";
  const selectedVersionIdRef = useRef("");
  const pendingPublishVersionIdRef = useRef<string | null>(null);
  // Publish runs before the readiness reader is defined; the ref keeps the one
  // definition rather than duplicating the read.
  const loadWriteReadinessRef = useRef<(() => Promise<void>) | null>(null);

  const { draft, dispatch } = useSkillEditorState();

  useEffect(() => {
    selectedVersionIdRef.current = selectedVersionId;
  }, [selectedVersionId]);

  useEffect(() => {
    setActiveEditorTab(requestedTab);
  }, [requestedTab]);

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

        // A requested version wins, but an unknown/invisible one falls back to
        // the historical default instead of blanking the editor.
        const targetVersion =
          (nextVersionId ? versionList.find((v) => v.skill_version_id === nextVersionId) : undefined)
          ?? versionList.find((v) => v.is_published)
          ?? versionList[0];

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

  // Apply deep-links to the exact new unpublished Version; without honouring it
  // the editor would open (and Preview) the published row instead.
  const requestedVersionId = searchParams.get("version_id");
  useEffect(() => {
    void loadData(requestedVersionId ?? undefined);
  }, [loadData, requestedVersionId]);

  const selectedVersion = versions.find((v) => v.skill_version_id === selectedVersionId);
  const [testTarget, setTestTarget] = useState<"draft" | "saved_version">("draft");
  const skillOverview = useMemo(
    () => (skill ? skillVersionToOverview(skill, selectedVersion ?? null) : null),
    [skill, selectedVersion],
  );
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
    setPackageLoading(true);
    setPackageError(null);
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
      pendingPublishVersionIdRef.current = null;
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
          skill_kind?: "prompt" | "package" | "workflow";
          domain_engine?: "general" | "clinical";
          capability_family?: string | null;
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
        Object.assign(
          metaPayload,
          buildCanonicalSkillFields({
            executionProfile:
              skill.execution_profile === "general_flexible"
                ? "general_flexible"
                : "medical_strict",
            skillKind: skill.skill_kind === "workflow" ? "workflow" : "prompt",
            capabilityType,
          }),
        );
        if (Object.keys(metaPayload).length > 0) {
          await updateSkillMeta(skillId, metaPayload);
          updatedMeta = true;
        }
      }
      if (hasDraftChanges) {
        const payload = {
          ...editorDraftToPayload(draftForPersistence),
          ...buildCanonicalVersionFields({
            executionProfile:
              skill?.execution_profile === "general_flexible"
                ? "general_flexible"
                : "medical_strict",
            runtimeMode: draftForPersistence.runtime_mode,
            runContract: draftForPersistence.run_contract,
            entryShellPolicy: draftForPersistence.entry_shell_policy,
            launchContract: draftForPersistence.launch_contract,
          }),
        };
        const result = await createSkillVersion(skillId, payload);
        // Optimistically pin the freshly created version so follow-up actions
        // like publish won't race with the async reload and send an empty body.
        selectedVersionIdRef.current = result.version_id;
        pendingPublishVersionIdRef.current = result.version_id;
        setSelectedVersionId(result.version_id);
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

  const handlePublish = useCallback(async (requestedVersionId?: string) => {
    const targetVersionId = requestedVersionId
      || pendingPublishVersionIdRef.current
      || selectedVersionIdRef.current
      || selectedVersionId;
    if (!targetVersionId) return;
    setPublishing(true);
    setPublishReadiness(null);
    try {
      const result = await publishSkillVersion(skillId, targetVersionId);
      const warnings = result.warnings ?? [];
      if (warnings.length > 0) {
        showToast("error", `发布成功，但有警告: ${warnings.join("; ")}`);
      } else {
        showToast("success", "发布成功");
      }
      if (pendingPublishVersionIdRef.current === targetVersionId) {
        pendingPublishVersionIdRef.current = null;
      }
      await loadData(targetVersionId);
    } catch (err) {
      // A refusal may be the external-write gate's; re-read the host verdict so
      // the reason is stated in business language next to the button.
      void loadWriteReadinessRef.current?.();
      const readiness = getPublishGateReadinessFromError(err);
      if (readiness) {
        setPublishReadiness(readiness);
        showToast("error", readiness.message_zh);
        return;
      }
      const msg = err instanceof Error ? err.message : "发布失败";
      if (msg.includes("sandbox") && msg.includes("pass")) {
        showToast("error", "发布被拒绝：当前版本尚未通过 Sandbox 验证。请先在右侧面板运行 Sandbox 测试。");
      } else {
        showToast("error", msg);
      }
    } finally {
      setPublishing(false);
    }
  }, [selectedVersionId, skillId, showToast, loadData]);

  // ─── Revalidate Runtime ───────────────────────────────────────────

  const handleRevalidate = useCallback(async () => {
    const targetVersionId = selectedVersionIdRef.current || selectedVersionId;
    if (!targetVersionId) return;
    setRevalidating(true);
    try {
      const result = await revalidateSkillVersion(skillId, targetVersionId);
      showToast(
        result.runtime_status === "ready" ? "success" : "error",
        result.runtime_status === "ready"
          ? "运行时验证通过"
          : `运行时验证失败: ${result.runtime_error_text || "unknown"}`
      );
      await loadData(targetVersionId);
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
  const platformDraftSummary = useMemo(
    () => [
      {
        label: "文书切分方案",
        value: formatStructuredDraftSummary(draft.section_schema, ["sections", "semantic_roles"]),
      },
      {
        label: "事实契约",
        value: formatStructuredDraftSummary(draft.facts_contract, ["required_facts", "fact_groups", "outputs"]),
      },
      {
        label: "报告模板",
        value: formatStructuredDraftSummary(draft.report_template, ["sections", "blocks"]),
      },
      {
        label: "创作元信息",
        value: formatStructuredDraftSummary(draft.authoring_meta, ["warnings", "todos", "checkpoints"]),
      },
    ],
    [draft.authoring_meta, draft.facts_contract, draft.report_template, draft.section_schema],
  );
  const comparisonMetrics = useMemo(() => {
    const countArray = (obj: StructuredDraftObject, field: string): number => {
      if (!obj) return 0;
      const arr = (obj as Record<string, unknown>)[field];
      return Array.isArray(arr) ? arr.length : 0;
    };

    const metrics = [
      {
        label: "sections",
        current: countArray(draft.section_schema, "sections"),
        inherited: countArray(selectedVersion?.section_schema, "sections"),
      },
      {
        label: "outputs",
        current: countArray(draft.facts_contract, "outputs"),
        inherited: countArray(selectedVersion?.facts_contract, "outputs"),
      },
      {
        label: "report sections",
        current: countArray(draft.report_template, "sections"),
        inherited: countArray(selectedVersion?.report_template, "sections"),
      },
      {
        label: "checkpoints",
        current: countArray(draft.authoring_meta, "checkpoints"),
        inherited: countArray(selectedVersion?.authoring_meta, "checkpoints"),
      },
    ];

    return metrics.map((m) => {
      const diff = m.current - m.inherited;
      return {
        label: m.label,
        value: String(m.current),
        diff: diff !== 0 ? (diff > 0 ? `+${diff}` : String(diff)) : null,
        changed: diff !== 0,
      };
    });
  }, [draft.section_schema, draft.facts_contract, draft.report_template, draft.authoring_meta, selectedVersion]);

  const draftSemanticStatus = useMemo(() => {
    const status = (label: string, value: StructuredDraftObject) => {
      if (value === undefined) return { label, status: "继承", icon: "\u2192", colorClass: "text-muted-foreground" };
      if (value === null) return { label, status: "清空", icon: "\u2715", colorClass: "text-warning" };
      return { label, status: "覆盖", icon: "\u270E", colorClass: "text-info-fg" };
    };
    return [
      status("文书切分", draft.section_schema),
      status("事实契约", draft.facts_contract),
      status("报告模板", draft.report_template),
      status("创作元信息", draft.authoring_meta),
    ];
  }, [draft.section_schema, draft.facts_contract, draft.report_template, draft.authoring_meta]);

  const isMedicalStrict = skill?.execution_profile === "medical_strict";
  const isGeneralFlexible = skill?.execution_profile === "general_flexible";

  // Explicit test target. The default always stays "the content in the editor":
  // running the *saved* version goes through the real runtime owner and would
  // silently ignore unsaved edits, so it must be a deliberate choice and never
  // inferred from the presence of a skill/version id.
  // Gated on the *saved* version's runtime, never the unsaved draft's: the run
  // executes the persisted row, so an edited-but-unsaved runtime_mode must not
  // decide whether this target is offered.
  const savedVersionRunAvailable = Boolean(
    isGeneralFlexible
    && selectedVersion
    && ["default", "deep_agent"].includes(String(selectedVersion?.runtime_mode ?? "default")),
  );
  const encounterVersion = baselineDraft.input_schema.some((field) => field.type === "encounter");
  const useSavedVersionRun = savedVersionRunAvailable && (testTarget === "saved_version" || encounterVersion);
  // Same reason for the form: a saved-version run must be filled in with the
  // saved input contract, or unsaved field edits would build a request the
  // persisted version cannot accept.
  const previewFields = useSavedVersionRun ? baselineDraft.input_schema : draft.input_schema;
  useEffect(() => {
    // A version switch must not carry a saved-version selection to another row.
    setTestTarget("draft");
    setTrialRunId(null);
    setPreviewValues({});
    setEncounterInputs({});
    // Nor may it carry another Version's test proof. The write-mode choice is
    // reset by `useExternalWriteRunControl`, which owns it.
    setWriteReadiness(null);
  }, [selectedVersionId]);

  // The run executes the *persisted* row, so the write targets come from the
  // saved version's binding — an unsaved tick in the选择器 must not add a target
  // this run would never touch.
  const savedExternalBindings = useMemo(
    () => normalizeBindings(baselineDraft._rawSkillConfig?.external_operations),
    [baselineDraft],
  );
  // One owner for "may this run start, and with what". The catalog's loading /
  // ready / failed state is part of it, because an unloaded catalog and a
  // version with no writes both produce zero write targets.
  const writeControl = useExternalWriteRunControl({
    savedVersionRun: useSavedVersionRun,
    bindings: savedExternalBindings,
    versionKey: selectedVersionId,
  });

  /**
   * The host's own answer to 「这个版本的外部写入测试过了吗」.
   *
   * Read on load and after every settled run, never inferred from a run this
   * page witnessed: that is what lets it survive a refresh and what makes a
   * connection or contract edit invalidate it without the page noticing.
   */
  const loadWriteReadiness = useCallback(async () => {
    if (!skillId || !selectedVersionId || savedExternalBindings.length === 0) {
      setWriteReadiness(null);
      return;
    }
    try {
      setWriteReadiness(await getSkillExternalWriteReadiness(skillId, selectedVersionId));
    } catch {
      // A readiness read that fails must not claim the version is ready.
      setWriteReadiness(null);
    }
  }, [savedExternalBindings.length, selectedVersionId, skillId]);

  useEffect(() => {
    loadWriteReadinessRef.current = loadWriteReadiness;
    void loadWriteReadiness();
  }, [loadWriteReadiness]);

  const externalWriteView = useMemo(
    () => externalWritePublishView(writeReadiness),
    [writeReadiness],
  );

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
    pendingPublishVersionIdRef.current = null;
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
            { label: editorSurfaceLabel },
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
            { label: editorSurfaceLabel },
          ]}
        />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <div className="space-y-2 text-center">
            <p className="text-lg text-foreground">{error || "技能不存在"}</p>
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
          { label: editorSurfaceLabel },
        ]}
      />
      <Main fixed className="gap-6">
        <AuthoringTableBatchNotice metadata={selectedVersion?.authoring_meta} />
        <section className="shrink-0 rounded-[12px] border border-faint bg-white px-6 py-6 shadow-sm">
          <div className="grid gap-5 xl:grid-cols-[1.15fr_0.85fr] xl:items-end">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="bg-background">
                  {editorSurfaceLabel}
                </Badge>
                <Badge
                  variant={skill.execution_profile === "medical_strict" ? "destructive" : "secondary"}
                  className="bg-background"
                >
                  {skill.execution_profile === "medical_strict" ? "医学" : "通用"}
                </Badge>
                <Badge variant="secondary" className="bg-background">
                  版本 {versions.length} 个
                </Badge>
                {selectedVersion ? (
                  <Badge variant="secondary" className="bg-background">
                    当前 {selectedVersion.version_label}
                  </Badge>
                ) : null}
                <Badge variant={hasUnsavedDraftChanges ? "warning" : "secondary"} className="bg-background">
                  {hasUnsavedDraftChanges ? "有未保存修改 — 请先保存再发布" : "已同步"}
                </Badge>
              </div>

              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">
                  {skill.skill_name}
                </h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  {editorSurfaceDescription}
                </p>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-faint bg-background px-4 py-4 shadow-sm">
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
              <div className="rounded-lg border border-faint bg-background px-4 py-4 shadow-sm">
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
                {skill.execution_profile === "general_flexible" &&
                ["default", "deep_agent"].includes(String(draft.runtime_mode ?? "default")) &&
                selectedVersion ? (
                  <Button
                    className="mt-3 w-full"
                    size="sm"
                    variant="outline"
                    disabled={hasUnsavedDraftChanges}
                    title={
                      hasUnsavedDraftChanges
                        ? "请先保存或放弃当前未保存修改，再用对话修改"
                        : "以当前选中版本为基线开始对话；应用更改只会创建新的未发布版本"
                    }
                    onClick={() =>
                      router.push(
                        `/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=${encodeURIComponent(
                          skill.skill_id,
                        )}&version_id=${encodeURIComponent(selectedVersion.skill_version_id)}`,
                      )
                    }
                  >
                    用对话修改
                  </Button>
                ) : null}
              </div>
              <div className="rounded-lg border border-success-border bg-success-bg px-4 py-4 shadow-sm">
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

        <section className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-[12px] border border-faint bg-card shadow-sm">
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
            hasUnsavedChanges={hasUnsavedDraftChanges}
            isMedicalStrict={isMedicalStrict}
            saveDisabled={usesDedicatedArchetypeEditor}
            saveDisabledReason={
              isDecisionTree
                ? "决策树版本请在“决策树”页签保存，避免误走通用 Prompt 版本路径"
                : isWeightedScoring
                  ? "加权评分版本请在“加权评分”页签预览，避免误走通用 Prompt 版本路径"
                : undefined
            }
            saveLabel={usesDedicatedArchetypeEditor ? "专用保存" : undefined}
          />
          {publishReadiness ? (
            <div className="border-b border-faint bg-background px-4 py-3">
              <PublishReadinessChecklistPanel
                readiness={publishReadiness}
                onDismiss={() => setPublishReadiness(null)}
              />
            </div>
          ) : null}
          {/* The host's verdict on this exact version's external writes, read
              before 发布 rather than discovered in its refusal. */}
          {externalWriteView.visible ? (
            <div
              className={`border-b border-faint px-4 py-3 text-xs ${
                externalWriteView.ready ? "bg-success-bg text-success-fg" : "bg-warning-bg text-warning-fg"
              }`}
              data-testid="skill-external-write-readiness"
              data-ready={externalWriteView.ready ? "true" : "false"}
            >
              <p>{externalWriteView.message}</p>
              {externalWriteView.operationLines.length > 0 ? (
                <ul className="mt-1 list-inside list-disc">
                  {externalWriteView.operationLines.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          <div className="flex min-h-0 flex-1 overflow-hidden">
            <div className="w-[55%] overflow-y-auto border-r border-border">
              <div className="p-4">
                {skillOverview ? (
                  <SkillOverviewPanel overview={skillOverview} className="mb-4" />
                ) : null}
                <Tabs value={activeEditorTab} onValueChange={setActiveEditorTab} className="w-full">
                  <TabsList className="w-full justify-start">
                    <TabsTrigger value="prompt">提示词</TabsTrigger>
                    <TabsTrigger value="product">产品展示</TabsTrigger>
                    {isDecisionTree && (
                      <TabsTrigger value="decision-tree">决策树</TabsTrigger>
                    )}
                    {isWeightedScoring && (
                      <TabsTrigger value="weighted-scoring">加权评分</TabsTrigger>
                    )}
                    <TabsTrigger value="authoring">平台草稿</TabsTrigger>
                    <TabsTrigger value="fields">输入字段</TabsTrigger>
                    <TabsTrigger value="model">模型配置</TabsTrigger>
                    <TabsTrigger value="external-api">External API</TabsTrigger>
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
                          placeholder="描述此技能的临床用途..."
                          value={draft.clinical_intent ?? ""}
                          onChange={(e) =>
                            dispatch({
                              type: "SET_CLINICAL_INTENT",
                              payload: e.target.value,
                            })
                          }
                        />
                      </div>
                      <Card className="border-dashed">
                        <CardHeader className="py-3">
                          <CardTitle className="text-sm">病历平台草稿摘要</CardTitle>
                        </CardHeader>
                        <CardContent className="grid gap-3 md:grid-cols-2">
                          {platformDraftSummary.map((item) => (
                            <div
                              key={item.label}
                              className="rounded-xl border border-faint bg-secondary px-3 py-3"
                            >
                              <div className="text-xs font-medium text-muted-foreground">
                                {item.label}
                              </div>
                              <div className="mt-1 text-sm font-medium text-foreground">
                                {item.value}
                              </div>
                            </div>
                          ))}
                        </CardContent>
                      </Card>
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

                  <TabsContent value="product" className="mt-4">
                    <div className="space-y-4">
                      <AgentProductProfilePanel skillId={skillId} />
                      <AgentExposureDiagnosticsPanel skillId={skillId} isAdmin={user?.role === "admin"} />
                    </div>
                  </TabsContent>

                  {isDecisionTree && (
                    <TabsContent value="decision-tree" className="mt-4">
                      <DecisionTreeEditorPanel
                        skillId={skillId}
                        version={selectedVersion ?? null}
                        showToast={showToast}
                        onSaved={async (versionId) => {
                          selectedVersionIdRef.current = versionId;
                          await loadData(versionId);
                        }}
                      />
                    </TabsContent>
                  )}

                  {isWeightedScoring && (
                    <TabsContent value="weighted-scoring" className="mt-4">
                      <WeightedScoringEditorPanel
                        skillId={skillId}
                        version={selectedVersion ?? null}
                        showToast={showToast}
                        onSaved={async (versionId) => {
                          selectedVersionIdRef.current = versionId;
                          await loadData(versionId);
                        }}
                      />
                    </TabsContent>
                  )}

                  <TabsContent value="fields" className="mt-4">
                    <SchemaEditor
                      fields={draft.input_schema}
                      onChange={(fields) =>
                        dispatch({ type: "SET_SCHEMA", payload: fields })
                      }
                    />
                  </TabsContent>

                  <TabsContent value="authoring" className="mt-4">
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

                  <TabsContent value="model" className="mt-4">
                    <ModelConfigPanel
                      config={draft.model_config}
                      onChange={(config) =>
                        dispatch({ type: "SET_MODEL_CONFIG", payload: config })
                      }
                    />
                  </TabsContent>

                  <TabsContent value="external-api" className="mt-4">
                    <ExternalApiPanel skill={skill} selectedVersion={selectedVersion ?? null} />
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
                            <AgentPolicyEditor
                              value={draft.agent_policy_text ?? ""}
                              executionProtocol={draft.execution_protocol ?? "code_block_v1"}
                              onTextChange={(text) =>
                                dispatch({ type: "SET_AGENT_POLICY_TEXT", payload: text })
                              }
                              onPolicyChange={(policy) =>
                                dispatch({ type: "SET_AGENT_POLICY", payload: policy })
                              }
                            />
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
                    <div className="space-y-4">
                      <SkillResourcesOverviewPanel skillId={skillId} />
                      <ExternalOperationSelectorPanel
                        executionProfile={skill?.execution_profile}
                        runtimeMode={draft.runtime_mode}
                        executionProtocol={draft.execution_protocol}
                        skillId={skillId}
                        runtimeAdapter={draft.runtime_adapter}
                        editingPublished={Boolean(selectedVersion?.is_published)}
                        bindings={normalizeBindings(draft._rawSkillConfig.external_operations)}
                        onChange={(bindings) => dispatch({ type: "SET_EXTERNAL_OPERATIONS", payload: bindings })}
                      />
                      {isMedicalStrict ? <ClinicalOverlayGovernancePanel /> : null}
                      <Separator />
                      <SkillResourcePanel
                        skillId={skillId}
                        selectedVersion={selectedVersion}
                        executionProfile={skill?.execution_profile}
                        dataSourceActive={
                          draft.required_assets.includes("data_source")
                          || draft.run_contract.needs_data_source
                        }
                        showToast={showToast}
                      />
                    </div>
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
                    {previewFields.filter((field) => field.type === "encounter").map((field) => (
                      <EncounterSelector key={`${selectedVersionId}:${field.key}`} id={`studio-${field.key}`}
                        value={encounterInputs[field.key] ?? null}
                        onChange={(value) => setEncounterInputs((previous) => ({ ...previous, [field.key]: value }))} />
                    ))}
                    <FormPreview
                      fields={previewFields.filter((field) => field.type !== "encounter")}
                      values={previewValues}
                      onChange={setPreviewValues}
                    />
                  </CardContent>
                </Card>

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">技能基础信息</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="space-y-1.5">
                      <Label htmlFor="editor-skill-scope" className="text-xs font-medium text-muted-foreground">
                        技能范围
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
                          <SelectItem value="case">病例</SelectItem>
                          <SelectItem value="general">通用</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1.5">
                      <Label htmlFor="editor-capability-type" className="text-xs font-medium text-muted-foreground">
                        能力类型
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
                    <CardTitle className="text-sm">启动入口</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <LaunchContractPanel
                      value={draft.launch_contract}
                      skillScope={skillScope}
                      runtimeMode={draft.runtime_mode}
                      runtimeAdapter={draft.runtime_adapter ?? selectedVersion?.runtime_adapter ?? null}
                      onChange={(updated) => dispatch({ type: "SET_LAUNCH_CONTRACT", payload: updated })}
                      saving={saving}
                    />
                  </CardContent>
                </Card>

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">入口壳策略</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <EntryShellPolicyPanel
                      value={draft.entry_shell_policy}
                      skillScope={skillScope}
                      runtimeMode={draft.runtime_mode}
                      launchContract={draft.launch_contract}
                      onChange={(updated) =>
                        dispatch({ type: "SET_ENTRY_SHELL_POLICY", payload: updated })
                      }
                      saving={saving}
                    />
                  </CardContent>
                </Card>

                <Separator />

                <Card>
                  <CardHeader className="py-3">
                    <CardTitle className="text-sm">技能配置</CardTitle>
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

                <SkillPackageInfoCard
                  packageId={selectedVersion?.package_id}
                  packageData={selectedPackage}
                  loading={packageLoading}
                  error={packageError}
                />

                <Card>
                  <CardHeader className="py-3">
                    <div className="flex items-center justify-between">
                      <CardTitle className="text-sm">版本对比</CardTitle>
                      <Button variant="ghost" size="sm" className="h-6 text-xs" onClick={() => setComparisonOpen(!comparisonOpen)}>
                        {comparisonOpen ? "收起" : "展开"}
                      </Button>
                    </div>
                  </CardHeader>
                  {comparisonOpen && (
                    <CardContent className="space-y-2 text-xs">
                      <div className="text-muted-foreground">
                        对比基线: {selectedVersion?.version_label ?? "无"}
                        {selectedVersion?.is_published && <Badge variant="default" className="ml-1 text-[9px]">published</Badge>}
                      </div>

                      <div className="grid grid-cols-2 gap-2">
                        {comparisonMetrics.map((m) => (
                          <div key={m.label} className="rounded border px-2 py-1.5">
                            <div className="text-muted-foreground">{m.label}</div>
                            <div className={`font-medium ${m.changed ? "text-info-fg" : ""}`}>
                              {m.value}
                              {m.diff && <span className="ml-1 text-[10px]">({m.diff})</span>}
                            </div>
                          </div>
                        ))}
                      </div>

                      <div className="space-y-1">
                        {draftSemanticStatus.map((s) => (
                          <div key={s.label} className="flex items-center gap-2 text-[11px]">
                            <span className={s.colorClass}>{s.icon}</span>
                            <span>{s.label}: {s.status}</span>
                          </div>
                        ))}
                      </div>
                    </CardContent>
                  )}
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
                    {savedVersionRunAvailable ? (
                      <div className="mb-3 space-y-2" data-testid="skill-test-target">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs text-muted-foreground">测试目标</span>
                          <Button
                            size="sm"
                            variant={useSavedVersionRun ? "outline" : "default"}
                            disabled={encounterVersion}
                            onClick={() => setTestTarget("draft")}
                          >
                            当前编辑内容
                          </Button>
                          <Button
                            size="sm"
                            variant={useSavedVersionRun ? "default" : "outline"}
                            onClick={() => setTestTarget("saved_version")}
                          >
                            已保存版本（真实 Runtime）
                          </Button>
                        </div>
                        <p className="text-xs text-muted-foreground">
                          {useSavedVersionRun
                            ? `按真实运行时运行已保存版本 ${selectedVersion?.version_label ?? selectedVersionId}${
                                hasUnsavedDraftChanges ? "；编辑区里未保存的修改不包含在这次运行中" : ""
                              }。答案确实用到知识库时才会展示来源。`
                            : "试跑编辑区当前内容，不加载运行时工具与知识库，也不写入运行记录。"}
                        </p>
                      </div>
                    ) : null}
                    {useSavedVersionRun && writeControl.gate.kind === "blocked" ? (
                      <div
                        className="mb-3 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg"
                        data-testid="skill-external-write-blocked"
                        role="status"
                      >
                        {writeControl.gate.reason}
                      </div>
                    ) : null}
                    {useSavedVersionRun && writeControl.targets.length > 0 && writeControl.gate.kind !== "blocked" ? (
                      <div
                        className="mb-3 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg"
                        data-testid="skill-external-write-mode"
                      >
                        这个能力有 {writeControl.targets.length} 个会写入外部系统的操作。
                        {describeExternalWriteMode(writeControl.mode)}
                        <Button
                          size="sm"
                          variant="ghost"
                          className="ml-1 h-auto px-1 py-0"
                          onClick={writeControl.openConfirm}
                        >
                          选择测试方式
                        </Button>
                      </div>
                    ) : null}
                    {baselineDraft.input_schema.some((f) => f.type === "encounter") ? (
                      <EncounterTrialApprovalPanel skillId={skillId} versionId={selectedVersionId}
                        runId={trialRunId} isAdmin={user?.role === "admin"} />
                    ) : null}
                    <TestRunner
                      key={useSavedVersionRun ? `saved:${selectedVersionId}` : "draft"}
                      promptTemplate={draft.prompt_template}
                      inputs={useSavedVersionRun ? { ...previewValues, ...encounterInputs } : previewValues}
                      modelConfig={draft.model_config}
                      skillId={skillId}
                      skillVersionId={selectedVersionId}
                      savedVersionPreview={useSavedVersionRun}
                      runtimeMode={draft.runtime_mode ?? "default"}
                      executionProtocol={
                        (draft.execution_protocol === "tool_runtime_v1"
                          ? "tool_runtime_v1"
                          : "code_block_v1")
                      }
                      agentPolicyText={draft.agent_policy_text}
                      capabilityType={capabilityType}
                      sectionSchema={draft.section_schema}
                      factsContract={draft.facts_contract}
                      reportTemplate={draft.report_template}
                      authoringMeta={draft.authoring_meta}
                      runtimeStatus={selectedVersion?.runtime_status}
                      runtimeErrorText={selectedVersion?.runtime_error_text}
                      autoRunToken={writeControl.runToken}
                      runtimeOptions={writeControl.runtimeOptions}
                      beforeRun={writeControl.beforeRun}
                      onSavedVersionRunChange={(snapshot) => {
                        // A settled run may have produced the publish proof, so
                        // ask the host again rather than assume it did.
                        if (!snapshot.running) {
                          void loadWriteReadiness();
                          setTrialRunId(snapshot.runId);
                        }
                      }}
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
            <AlertDialogTitle>切换版本会丢失当前未保存的提示词修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前编辑区里还有未保存的提示词、字段或运行时修改。继续切换版本后，这些改动会被放弃。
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
            <AlertDialogTitle>离开编辑器会丢失当前未保存的提示词修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前编辑区里还有未保存的提示词、字段或运行时修改。如果现在离开，这些内容不会自动保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在这里</AlertDialogCancel>
            <AlertDialogAction onClick={confirmLeaveEditor}>放弃修改并离开</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {/* The same confirmation a Workflow write step uses: sample preselected,
          真实写入 behind a second explicit tick, and the systems, operations and
          fields named before anything is sent. */}
      <WorkflowV2ExternalWriteDialog
        open={writeControl.confirmOpen}
        targets={writeControl.targets}
        onCancel={writeControl.cancelConfirm}
        onConfirm={writeControl.confirm}
      />
    </>
  );
}
