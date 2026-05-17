"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, Download, Loader2, PlayCircle, RotateCcw, Save, Star, Trash2, Upload, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import type {
  DecisionTreePreviewBatchCase,
  DecisionTreePreviewBatchPayload,
  DecisionTreePreviewBatchResult,
  DecisionTreePreviewPayload,
  DecisionTreePreviewResult,
  ArchetypeVersionDiff,
  SaveDecisionTreeVersionPayload,
  SkillVersion,
  SkillRegressionSuite,
} from "@/lib/api";
import {
  createSkillRegressionSuite,
  deleteSkillRegressionSuite,
  draftDecisionTreeFromText,
  getArchetypeVersionDiff,
  listSkillRegressionSuites,
  previewDecisionTree,
  previewDecisionTreeBatch,
  saveDecisionTreeVersion,
  updateSkillRegressionSuite,
} from "@/lib/api";
import {
  buildReleaseNote,
  diffKindLabel,
  evaluateRegressionGate,
  formatSuiteUpdatedAt,
  groupDiffChanges,
  loadedSuiteStatusText,
  mergeRegressionSuiteList,
  planRegressionSuiteAutoLoad,
  shouldClearDeletedRegressionSuiteSelection,
  shouldConfirmRegressionSuiteOverwrite,
  sortRegressionSuites,
} from "./regressionGateUtils";
import { readSkillVersionAuthoringBundle } from "./archetypeBundle";

type ToastFn = (type: "success" | "error", text: string) => void;

const BATCH_CASE_STORAGE_KEY_PREFIX = "skill-builder:decision-tree:batch-cases";
const AI_DRAFT_TEXT_MAX_LENGTH = 12000;

const DEFAULT_BATCH_CASES: DecisionTreePreviewBatchCase[] = [
  {
    name: "活动性出血优先治疗性评估",
    parsed_text: "患者有活动性消化道出血，同时机械通气并存在凝血功能异常。",
    expected: {
      matched_branch: "已出现消化道出血相关信息",
      outcome: "需要治疗性评估",
      criteria: { 活动性消化道出血: true },
    },
  },
  {
    name: "单个主要危险因素触发 SUP 预防",
    parsed_text: "患者机械通气治疗，需评估 SUP 预防。",
    expected: {
      matched_branch: "达到 SUP 高危预防条件",
      outcome: "建议考虑 PPI/SUP 预防",
      matched_groups_contains: "SUP 主要危险因素",
      criteria: { 机械通气: true },
    },
  },
  {
    name: "单个次要危险因素不触发",
    parsed_text: "患者入住 ICU，需评估 SUP 预防。",
    expected: {
      matched_branch: "未达到常规预防条件",
      outcome: "暂不支持常规预防性 PPI",
    },
  },
  {
    name: "两个次要危险因素触发",
    parsed_text: "患者入住 ICU，并使用大剂量激素治疗。",
    expected: {
      matched_branch: "达到 SUP 高危预防条件",
      outcome: "建议考虑 PPI/SUP 预防",
      matched_groups_contains: "SUP 次要危险因素",
    },
  },
  {
    name: "否定句不误触发活动性出血",
    parsed_text: "患者无活动性消化道出血，无机械通气，无凝血异常，未进入ICU。",
    expected: {
      matched_branch: "未达到常规预防条件",
      outcome: "暂不支持常规预防性 PPI",
      criteria: { 活动性消化道出血: false },
    },
  },
  {
    name: "空文本降级",
    parsed_text: "",
    expected: {
      outcome: "信息不足，无法判断 PPI/SUP 适应证",
      degraded_reason: "decision_tree_no_parsed_text",
    },
  },
  {
    name: "结构化事实绕过空文本降级",
    parsed_text: "",
    patient_facts: { clinical_flags: { mechanical_ventilation: true } },
    expected: {
      matched_branch: "达到 SUP 高危预防条件",
      outcome: "建议考虑 PPI/SUP 预防",
      degraded_reason: "decision_tree_keyword_scan_demo",
    },
  },
];

type DecisionTreeCriterion = {
  id: string;
  label: string;
  data_path?: string;
  availability?: string;
  evidence_source?: string;
  resolution_note?: string;
  keywords: string[];
};

type DecisionTreeAction = {
  id: string;
  label: string;
  text: string;
  rank?: string;
};

type DecisionTreeEvidenceGroup = {
  id: string;
  label?: string;
  criterion_ids?: string[];
  aggregation?: Record<string, unknown>;
};

type DecisionTreeBranch = {
  id: string;
  label?: string;
  outcome?: string;
  risk_level?: string;
  action_ids?: string[];
  condition?: unknown;
};

type DecisionTreeConfig = {
  criteria: DecisionTreeCriterion[];
  actions: DecisionTreeAction[];
  evidence_groups: DecisionTreeEvidenceGroup[];
  branches: DecisionTreeBranch[];
  reassessment?: {
    instruction?: string;
  };
};

type CriterionDraft = DecisionTreeCriterion & {
  keywordsText: string;
};

type ActionDraft = DecisionTreeAction;

type ValidationErrors = Record<string, string>;

type DecisionTreeEditorPanelProps = {
  skillId: string;
  version: SkillVersion | null;
  onSaved?: (versionId: string) => void | Promise<void>;
  showToast?: ToastFn;
};

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.map((item) => String(item ?? "").trim()).filter(Boolean)
    : [];
}

function normalizeKeywords(text: string): string[] {
  const items: string[] = [];
  for (const raw of text.split(/[\n,，]/)) {
    const item = raw.trim();
    if (item && !items.includes(item)) {
      items.push(item);
    }
  }
  return items;
}

function readDecisionTreeConfig(version: SkillVersion | null): DecisionTreeConfig | null {
  const bundle = readSkillVersionAuthoringBundle(version);
  if (bundle.archetype !== "decision_tree") {
    return null;
  }
  const config = asRecord(bundle.archetype_config);
  const criteria = Array.isArray(config.criteria)
    ? config.criteria.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          data_path: asString(item.data_path),
          availability: asString(item.availability),
          evidence_source: asString(item.evidence_source),
          resolution_note: asString(item.resolution_note),
          keywords: asStringArray(item.keywords),
        };
      }).filter((item) => item.id)
    : [];
  const actions = Array.isArray(config.actions)
    ? config.actions.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          text: asString(item.text),
          rank: asString(item.rank),
        };
      }).filter((item) => item.id)
    : [];
  const evidenceGroups = Array.isArray(config.evidence_groups)
    ? config.evidence_groups.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          criterion_ids: asStringArray(item.criterion_ids),
          aggregation: asRecord(item.aggregation),
        };
      }).filter((item) => item.id)
    : [];
  const branches = Array.isArray(config.branches)
    ? config.branches.map((raw) => {
        const item = asRecord(raw);
        return {
          id: asString(item.id),
          label: asString(item.label),
          outcome: asString(item.outcome),
          risk_level: asString(item.risk_level),
          action_ids: asStringArray(item.action_ids),
          condition: item.condition,
        };
      }).filter((item) => item.id)
    : [];
  return {
    criteria,
    actions,
    evidence_groups: evidenceGroups,
    branches,
    reassessment: asRecord(config.reassessment) as DecisionTreeConfig["reassessment"],
  };
}

function payloadSnapshot(payload: unknown): string {
  return JSON.stringify(payload);
}

function defaultBatchCasesText(): string {
  return JSON.stringify(DEFAULT_BATCH_CASES, null, 2);
}

function summarizeDecisionTreeChanges(
  payload: SaveDecisionTreeVersionPayload | null,
  baseline: SaveDecisionTreeVersionPayload | null,
): string[] {
  if (!payload || !baseline) return [];
  const changes: string[] = [];
  const baselineCriteria = new Map((baseline.criteria || []).map((item) => [item.id, item]));
  for (const item of payload.criteria || []) {
    const before = baselineCriteria.get(item.id);
    if (!before) continue;
    if (item.label !== before.label) changes.push(`条件 ${item.id} 名称`);
    if (JSON.stringify(item.keywords || []) !== JSON.stringify(before.keywords || [])) changes.push(`条件 ${item.id} 关键词`);
  }
  const baselineActions = new Map((baseline.actions || []).map((item) => [item.id, item]));
  for (const item of payload.actions || []) {
    const before = baselineActions.get(item.id);
    if (!before) continue;
    if (item.label !== before.label) changes.push(`动作 ${item.id} 标题`);
    if (item.text !== before.text) changes.push(`动作 ${item.id} 说明`);
  }
  if (payload.reassessment?.instruction !== baseline.reassessment?.instruction) {
    changes.push("复评说明");
  }
  return changes;
}

function decisionTreeReleaseNote(changes: string[]): string {
  if (!changes.length) return "skill-builder phase5 decision_tree light edit";
  return `skill-builder phase5 decision_tree light edit: ${changes.slice(0, 6).join("；")}`;
}

function parseBatchCases(text: string): { cases: DecisionTreePreviewBatchCase[]; error?: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { cases: [], error: "测试集 JSON 格式不正确" };
  }
  if (!Array.isArray(parsed)) {
    return { cases: [], error: "测试集必须是数组" };
  }
  if (parsed.length === 0) {
    return { cases: [], error: "至少保留 1 个测试病例" };
  }
  if (parsed.length > 20) {
    return { cases: [], error: "一次最多运行 20 个测试病例" };
  }
  for (const [index, item] of parsed.entries()) {
    if (!item || typeof item !== "object") {
      return { cases: [], error: `第 ${index + 1} 个病例必须是对象` };
    }
    const record = item as Record<string, unknown>;
    if (!String(record.name ?? "").trim()) {
      return { cases: [], error: `第 ${index + 1} 个病例缺少 name` };
    }
    if (typeof (record.parsed_text ?? "") !== "string") {
      return { cases: [], error: `第 ${index + 1} 个病例 parsed_text 必须是字符串` };
    }
    if (String(record.parsed_text ?? "").length > 20000) {
      return { cases: [], error: `第 ${index + 1} 个病例 parsed_text 超过 20000 字符` };
    }
    if (
      "patient_facts" in record &&
      (!record.patient_facts || typeof record.patient_facts !== "object" || Array.isArray(record.patient_facts))
    ) {
      return { cases: [], error: `第 ${index + 1} 个病例 patient_facts 必须是对象` };
    }
  }
  return { cases: parsed as DecisionTreePreviewBatchCase[] };
}

function conditionSummary(condition: unknown): string {
  if (!condition || typeof condition !== "object") {
    return String(condition ?? "");
  }
  try {
    return JSON.stringify(condition);
  } catch {
    return "[condition]";
  }
}

function displayText(value: unknown, fallback = "未提供"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function validateDrafts(
  criteria: CriterionDraft[],
  actions: ActionDraft[],
  reassessmentInstruction: string,
): ValidationErrors {
  const errors: ValidationErrors = {};
  for (const criterion of criteria) {
    if (!criterion.label.trim()) {
      errors[`criterion:${criterion.id}:label`] = "显示名不能为空";
    }
    const keywords = normalizeKeywords(criterion.keywordsText);
    if (keywords.length === 0) {
      errors[`criterion:${criterion.id}:keywords`] = "至少保留 1 个关键词";
    } else if (keywords.length > 24) {
      errors[`criterion:${criterion.id}:keywords`] = "关键词最多 24 个";
    } else {
      const tooLong = keywords.find((item) => item.length > 40);
      if (tooLong) {
        errors[`criterion:${criterion.id}:keywords`] = `单个关键词不能超过 40 字符: ${tooLong.slice(0, 20)}`;
      }
    }
  }
  for (const action of actions) {
    if (!action.label.trim()) {
      errors[`action:${action.id}:label`] = "动作标题不能为空";
    }
    if (!action.text.trim()) {
      errors[`action:${action.id}:text`] = "动作说明不能为空";
    }
  }
  if (!reassessmentInstruction.trim()) {
    errors["reassessment:instruction"] = "复评说明不能为空";
  }
  return errors;
}

export default function DecisionTreeEditorPanel({
  skillId,
  version,
  onSaved,
  showToast,
}: DecisionTreeEditorPanelProps) {
  const config = useMemo(() => readDecisionTreeConfig(version), [version]);
  const [criteriaDraft, setCriteriaDraft] = useState<CriterionDraft[]>([]);
  const [actionsDraft, setActionsDraft] = useState<ActionDraft[]>([]);
  const [reassessmentInstruction, setReassessmentInstruction] = useState("");
  const [aiDraftText, setAiDraftText] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [previewText, setPreviewText] = useState("");
  const [previewing, setPreviewing] = useState(false);
  const [previewResult, setPreviewResult] = useState<DecisionTreePreviewResult | null>(null);
  const [previewResultSnapshot, setPreviewResultSnapshot] = useState("");
  const previewPayloadSnapshotRef = useRef("");
  const aiDraftSnapshotRef = useRef("");
  const [batchCasesText, setBatchCasesText] = useState(defaultBatchCasesText);
  const batchCasesTextRef = useRef(defaultBatchCasesText());
  const [batchPreviewing, setBatchPreviewing] = useState(false);
  const [batchResult, setBatchResult] = useState<DecisionTreePreviewBatchResult | null>(null);
  const [batchResultSnapshot, setBatchResultSnapshot] = useState("");
  const batchPayloadSnapshotRef = useRef("");
  const batchImportInputRef = useRef<HTMLInputElement | null>(null);
  const [regressionSuites, setRegressionSuites] = useState<SkillRegressionSuite[]>([]);
  const [regressionSuitesStatus, setRegressionSuitesStatus] = useState<"loading" | "loaded" | "error">("loading");
  const [selectedSuiteId, setSelectedSuiteId] = useState("");
  const selectedSuiteIdRef = useRef("");
  const selectedSuiteLoadedRef = useRef(false);
  const regressionSuitesRequestRef = useRef(0);
  const [savingSuite, setSavingSuite] = useState(false);
  const [deletingSuiteId, setDeletingSuiteId] = useState("");
  const [suiteDialogOpen, setSuiteDialogOpen] = useState(false);
  const [suiteDialogMode, setSuiteDialogMode] = useState<"create" | "update">("create");
  const [suiteDialogName, setSuiteDialogName] = useState("");
  const [suiteDialogDefault, setSuiteDialogDefault] = useState(false);
  const [defaultingSuiteId, setDefaultingSuiteId] = useState("");
  const [releaseNote, setReleaseNote] = useState("");
  const [lastVersionDiff, setLastVersionDiff] = useState<ArchetypeVersionDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const batchCaseStorageKey = `${BATCH_CASE_STORAGE_KEY_PREFIX}:${skillId}:v1`;

  useEffect(() => {
    if (!config) {
      setCriteriaDraft([]);
      setActionsDraft([]);
      setReassessmentInstruction("");
      setAiDraftText("");
      setPreviewText("");
      setPreviewResult(null);
      setPreviewResultSnapshot("");
      setBatchResult(null);
      setBatchResultSnapshot("");
      setReleaseNote("");
      return;
    }
    setCriteriaDraft(
      config.criteria.map((item) => ({
        ...item,
        keywordsText: item.keywords.join("，"),
      })),
    );
    setActionsDraft(config.actions.map((item) => ({ ...item })));
    setReassessmentInstruction(config.reassessment?.instruction ?? "");
    setAiDraftText("");
    setPreviewText("");
    setPreviewResult(null);
    setPreviewResultSnapshot("");
    setBatchResult(null);
    setBatchResultSnapshot("");
    setReleaseNote("");
  }, [config, version?.skill_version_id]);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(batchCaseStorageKey);
      const nextText = stored || defaultBatchCasesText();
      setBatchCasesText(nextText);
    } catch {
      /* ignore localStorage errors */
    }
  }, [batchCaseStorageKey]);

  useEffect(() => {
    batchCasesTextRef.current = batchCasesText;
  }, [batchCasesText]);

  const refreshRegressionSuites = useCallback(async () => {
    const requestId = regressionSuitesRequestRef.current + 1;
    regressionSuitesRequestRef.current = requestId;
    setRegressionSuitesStatus("loading");
    try {
      const suites = await listSkillRegressionSuites(skillId, "decision_tree");
      if (regressionSuitesRequestRef.current !== requestId) return;
      const orderedSuites = sortRegressionSuites(suites);
      setRegressionSuites(orderedSuites);
      const current = selectedSuiteIdRef.current;
      const autoLoadPlan = planRegressionSuiteAutoLoad({
        suites: orderedSuites,
        currentSuiteId: current,
        hasLocalBatchCasesEdit: batchCasesTextRef.current !== defaultBatchCasesText(),
        selectedSuiteLoaded: selectedSuiteLoadedRef.current,
      });
      if (!autoLoadPlan.suiteToLoad && autoLoadPlan.shouldClearSelection) {
        setSelectedSuiteId("");
        if (autoLoadPlan.shouldPreserveBatchCases) {
          showToast?.("error", "服务端回归集已变化，本机用例已保留；请确认后重新加载。");
        }
        setBatchResult(null);
        setBatchResultSnapshot("");
      } else if (autoLoadPlan.suiteToLoad && autoLoadPlan.shouldChangeSelection) {
        const suiteToLoad = autoLoadPlan.suiteToLoad;
        setSelectedSuiteId(suiteToLoad.suite_id);
        if (autoLoadPlan.shouldReplaceBatchCases) {
          setBatchCasesText(JSON.stringify(suiteToLoad.cases, null, 2));
        } else if (autoLoadPlan.shouldPreserveBatchCases) {
          showToast?.("error", "服务端回归集已变化，本机用例已保留；请确认后重新加载。");
        }
        setBatchResult(null);
        setBatchResultSnapshot("");
      }
      setRegressionSuitesStatus("loaded");
    } catch (err) {
      if (regressionSuitesRequestRef.current !== requestId) return;
      setRegressionSuitesStatus("error");
      showToast?.("error", err instanceof Error ? err.message : "读取回归集失败");
    }
  }, [showToast, skillId]);

  useEffect(() => {
    selectedSuiteIdRef.current = selectedSuiteId;
  }, [selectedSuiteId]);

  useEffect(() => {
    setLastVersionDiff(null);
    setDiffLoading(false);
  }, [skillId]);

  const payload = useMemo<SaveDecisionTreeVersionPayload | null>(() => {
    if (!version || !config) {
      return null;
    }
    return {
      base_version_id: version.skill_version_id,
      criteria: criteriaDraft.map((item) => ({
        id: item.id,
        label: item.label,
        keywords: normalizeKeywords(item.keywordsText),
      })),
      actions: actionsDraft.map((item) => ({
        id: item.id,
        label: item.label,
        text: item.text,
      })),
      reassessment: {
        instruction: reassessmentInstruction,
      },
      publish: true,
      release_note: "skill-builder phase3b-lite decision_tree light edit",
    };
  }, [actionsDraft, config, criteriaDraft, reassessmentInstruction, version]);

  const previewPayload = useMemo<DecisionTreePreviewPayload | null>(() => {
    if (!payload) {
      return null;
    }
    return {
      base_version_id: payload.base_version_id,
      parsed_text: previewText,
      criteria: payload.criteria,
      actions: payload.actions,
      reassessment: payload.reassessment,
    };
  }, [payload, previewText]);

  const previewPayloadSnapshot = useMemo(() => (previewPayload ? payloadSnapshot(previewPayload) : ""), [previewPayload]);

  const parsedBatchCases = useMemo(() => parseBatchCases(batchCasesText), [batchCasesText]);
  const batchPayload = useMemo<DecisionTreePreviewBatchPayload | null>(() => {
    if (!payload || parsedBatchCases.error) {
      return null;
    }
    return {
      base_version_id: payload.base_version_id,
      cases: parsedBatchCases.cases,
      criteria: payload.criteria,
      actions: payload.actions,
      reassessment: payload.reassessment,
    };
  }, [payload, parsedBatchCases]);
  const batchPayloadSnapshot = useMemo(() => (batchPayload ? payloadSnapshot(batchPayload) : ""), [batchPayload]);
  const batchSkipped = batchResult?.skipped ?? 0;
  const aiDraftTextTooLong = aiDraftText.length > AI_DRAFT_TEXT_MAX_LENGTH;
  const aiDraftSnapshot = useMemo(
    () =>
      payloadSnapshot({
        base_version_id: version?.skill_version_id || "",
        draft_text: aiDraftText,
        payload,
      }),
    [aiDraftText, payload, version?.skill_version_id],
  );

  useEffect(() => {
    previewPayloadSnapshotRef.current = previewPayloadSnapshot;
  }, [previewPayloadSnapshot]);

  useEffect(() => {
    aiDraftSnapshotRef.current = aiDraftSnapshot;
  }, [aiDraftSnapshot]);

  useEffect(() => {
    batchPayloadSnapshotRef.current = batchPayloadSnapshot;
  }, [batchPayloadSnapshot]);

  const validationErrors = useMemo(
    () => validateDrafts(criteriaDraft, actionsDraft, reassessmentInstruction),
    [actionsDraft, criteriaDraft, reassessmentInstruction],
  );
  const hasValidationErrors = Object.keys(validationErrors).length > 0;
  const previewTextTooLong = previewText.length > 20000;

  const baselinePayload = useMemo<SaveDecisionTreeVersionPayload | null>(() => {
    if (!version || !config) {
      return null;
    }
    return {
      base_version_id: version.skill_version_id,
      criteria: config.criteria.map((item) => ({
        id: item.id,
        label: item.label,
        keywords: item.keywords,
      })),
      actions: config.actions.map((item) => ({
        id: item.id,
        label: item.label,
        text: item.text,
      })),
      reassessment: {
        instruction: config.reassessment?.instruction ?? "",
      },
      publish: true,
      release_note: "skill-builder phase3b-lite decision_tree light edit",
    };
  }, [config, version]);

  const isDirty = Boolean(payload && baselinePayload && payloadSnapshot(payload) !== payloadSnapshot(baselinePayload));
  const previewStale = Boolean(
    previewResult && previewResultSnapshot && previewPayloadSnapshot !== previewResultSnapshot,
  );
  const batchStale = Boolean(batchResult && batchResultSnapshot && batchPayloadSnapshot !== batchResultSnapshot);
  const draftChangeSummary = useMemo(() => summarizeDecisionTreeChanges(payload, baselinePayload), [baselinePayload, payload]);
  const selectedSuite = regressionSuites.find((suite) => suite.suite_id === selectedSuiteId) || null;
  const selectedSuiteCasesSnapshot = selectedSuite ? payloadSnapshot(selectedSuite.cases) : "";
  const currentBatchCasesSnapshot = parsedBatchCases.error ? "" : payloadSnapshot(parsedBatchCases.cases);
  const selectedSuiteLoaded = Boolean(selectedSuite && currentBatchCasesSnapshot === selectedSuiteCasesSnapshot);
  useEffect(() => {
    selectedSuiteLoadedRef.current = selectedSuiteLoaded;
  }, [selectedSuiteLoaded]);
  useEffect(() => {
    void refreshRegressionSuites();
  }, [refreshRegressionSuites, version?.skill_version_id]);
  const regressionGate = useMemo(
    () =>
      evaluateRegressionGate({
        suiteLoadStatus: regressionSuitesStatus,
        suiteCount: regressionSuites.length,
        selectedSuiteLoaded,
        batchResult,
        batchStale,
        batchResultSnapshot,
        batchPayloadSnapshot,
      }),
    [
      batchPayloadSnapshot,
      batchResult,
      batchResultSnapshot,
      batchStale,
      regressionSuites.length,
      regressionSuitesStatus,
      selectedSuiteLoaded,
    ],
  );
  const regressionGateRequired = regressionGate.required;
  const regressionGatePassed = regressionGate.passed;
  const regressionGateMessage = regressionGate.message;
  const groupedLastDiff = useMemo(() => groupDiffChanges(lastVersionDiff), [lastVersionDiff]);

  const handleSave = useCallback(async () => {
    if (!payload || !version) {
      return;
    }
    if (hasValidationErrors) {
      showToast?.("error", "请先修正决策树字段错误");
      return;
    }
    if (!regressionGatePassed) {
      showToast?.("error", regressionGateMessage);
      return;
    }
    setSaving(true);
    try {
      const automaticReleaseNote = decisionTreeReleaseNote(draftChangeSummary);
      const result = await saveDecisionTreeVersion(skillId, {
        ...payload,
        release_note: buildReleaseNote(releaseNote, automaticReleaseNote),
        ...(selectedSuiteId ? { regression_suite_id: selectedSuiteId } : {}),
      });
      setDiffLoading(true);
      try {
        setLastVersionDiff(await getArchetypeVersionDiff(skillId, payload.base_version_id, result.version_id));
      } catch {
        setLastVersionDiff(null);
        showToast?.("error", "版本已保存，但差异摘要读取失败");
      } finally {
        setDiffLoading(false);
      }
      showToast?.("success", `决策树已保存为新版本: ${result.version_id.slice(0, 8)}`);
      await onSaved?.(result.version_id);
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "决策树保存失败");
    } finally {
      setSaving(false);
    }
  }, [
    draftChangeSummary,
    hasValidationErrors,
    onSaved,
    payload,
    regressionGateMessage,
    regressionGatePassed,
    releaseNote,
    selectedSuiteId,
    showToast,
    skillId,
    version,
  ]);

  const handleAIDraft = useCallback(async () => {
    if (!version?.skill_version_id || !aiDraftText.trim()) {
      showToast?.("error", "请先粘贴 SOP/指南文本");
      return;
    }
    if (aiDraftTextTooLong) {
      showToast?.("error", `AI 草稿文本不能超过 ${AI_DRAFT_TEXT_MAX_LENGTH} 字符`);
      return;
    }
    const requestSnapshot = aiDraftSnapshot;
    setDrafting(true);
    try {
      const result = await draftDecisionTreeFromText(skillId, {
        base_version_id: version.skill_version_id,
        draft_text: aiDraftText,
      });
      if (aiDraftSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "草稿已变化，请重新应用 AI 草稿。");
        return;
      }
      const draft = result.draft || {};
      const criteriaEdits = draft.criteria || [];
      const actionEdits = draft.actions || [];
      setCriteriaDraft((items) =>
        items.map((item) => {
          const edit = criteriaEdits.find((candidate) => candidate.id === item.id);
          if (!edit) return item;
          return {
            ...item,
            label: edit.label ?? item.label,
            keywordsText: (edit.keywords ?? normalizeKeywords(item.keywordsText)).join("，"),
          };
        }),
      );
      setActionsDraft((items) =>
        items.map((item) => {
          const edit = actionEdits.find((candidate) => candidate.id === item.id);
          return edit ? { ...item, label: edit.label ?? item.label, text: edit.text ?? item.text } : item;
        }),
      );
      if (draft.reassessment?.instruction) {
        setReassessmentInstruction(draft.reassessment.instruction);
      }
      setPreviewResult(null);
      setPreviewResultSnapshot("");
      setBatchResult(null);
      setBatchResultSnapshot("");
      showToast?.("success", `AI 草稿已应用：${result.edited?.criteria ?? 0} 条条件更新`);
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "AI 草稿生成失败");
    } finally {
      setDrafting(false);
    }
  }, [aiDraftSnapshot, aiDraftText, aiDraftTextTooLong, showToast, skillId, version?.skill_version_id]);

  const handlePreview = useCallback(async () => {
    if (!previewPayload || hasValidationErrors || previewTextTooLong) {
      showToast?.("error", previewTextTooLong ? "预览文本不能超过 20000 字符" : "请先修正决策树字段错误");
      return;
    }
    const requestSnapshot = previewPayloadSnapshot;
    setPreviewing(true);
    try {
      const result = await previewDecisionTree(skillId, previewPayload);
      if (previewPayloadSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "草稿或预览文本已变化，请重新运行预览");
        return;
      }
      setPreviewResult(result);
      setPreviewResultSnapshot(requestSnapshot);
      showToast?.("success", "决策树预览已生成");
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "决策树预览失败");
    } finally {
      setPreviewing(false);
    }
  }, [hasValidationErrors, previewPayload, previewPayloadSnapshot, previewTextTooLong, showToast, skillId]);

  const handleBatchPreview = useCallback(async () => {
    if (!batchPayload || hasValidationErrors || parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error || "请先修正决策树字段错误");
      return;
    }
    const requestSnapshot = batchPayloadSnapshot;
    setBatchPreviewing(true);
    try {
      const result = await previewDecisionTreeBatch(skillId, batchPayload);
      if (batchPayloadSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "测试集或草稿已变化，请重新运行批量验证");
        return;
      }
      setBatchResult(result);
      setBatchResultSnapshot(requestSnapshot);
      const allSkipped = (result.skipped ?? 0) === result.total;
      showToast?.(
        result.failed > 0 || allSkipped ? "error" : "success",
        allSkipped ? `批量验证完成：${result.total} 个病例未设置 expected` : `批量验证完成：${result.passed}/${result.total} 通过`,
      );
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "批量验证失败");
    } finally {
      setBatchPreviewing(false);
    }
  }, [batchPayload, batchPayloadSnapshot, hasValidationErrors, parsedBatchCases.error, showToast, skillId]);

  const handleSaveBatchCasesLocal = useCallback(() => {
    if (parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error);
      return;
    }
    try {
      window.localStorage.setItem(batchCaseStorageKey, batchCasesText);
      showToast?.("success", "批量测试集已保存到本机浏览器");
    } catch {
      showToast?.("error", "保存测试集失败");
    }
  }, [batchCaseStorageKey, batchCasesText, parsedBatchCases.error, showToast]);

  const handleOpenRegressionSuiteDialog = useCallback(() => {
    if (parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error);
      return;
    }
    const mode = selectedSuite ? "update" : "create";
    setSuiteDialogMode(mode);
    setSuiteDialogName(selectedSuite?.suite_name || `PPI/SUP 回归集 ${new Date().toISOString().slice(0, 10)}`);
    setSuiteDialogDefault(Boolean(selectedSuite?.is_default) || regressionSuites.length === 0);
    setSuiteDialogOpen(true);
  }, [parsedBatchCases.error, regressionSuites.length, selectedSuite, showToast]);

  const handleSaveRegressionSuite = useCallback(async () => {
    if (parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error);
      return;
    }
    const suiteName = suiteDialogName.trim();
    if (!suiteName) {
      showToast?.("error", "请填写回归集名称");
      return;
    }
    if (
      shouldConfirmRegressionSuiteOverwrite({
        mode: suiteDialogMode,
        hasSelectedSuite: Boolean(selectedSuite),
        selectedSuiteLoaded,
      })
    ) {
      const confirmed = window.confirm("当前本机用例已修改，保存会覆盖服务端回归集中的 cases。确认继续？");
      if (!confirmed) return;
    }
    setSavingSuite(true);
    try {
      const cases = parsedBatchCases.cases as unknown as Array<Record<string, unknown>>;
      const suite =
        suiteDialogMode === "update" && selectedSuite
          ? await updateSkillRegressionSuite(skillId, selectedSuite.suite_id, {
              suite_name: suiteName,
              cases,
              is_default: suiteDialogDefault,
            })
          : await createSkillRegressionSuite(skillId, {
              suite_name: suiteName,
              archetype: "decision_tree",
              cases,
              is_default: suiteDialogDefault,
            });
      setRegressionSuites((items) => mergeRegressionSuiteList(items, suite));
      setSelectedSuiteId(suite.suite_id);
      setBatchCasesText(JSON.stringify(suite.cases, null, 2));
      setBatchResult(null);
      setBatchResultSnapshot("");
      setSuiteDialogOpen(false);
      showToast?.("success", suiteDialogMode === "update" ? "回归集已更新" : "回归集已保存到服务端");
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "保存回归集失败");
    } finally {
      setSavingSuite(false);
    }
  }, [
    parsedBatchCases.cases,
    parsedBatchCases.error,
    selectedSuite,
    selectedSuiteLoaded,
    showToast,
    skillId,
    suiteDialogDefault,
    suiteDialogMode,
    suiteDialogName,
  ]);

  const handleSetDefaultRegressionSuite = useCallback(async (suite: SkillRegressionSuite) => {
    setDefaultingSuiteId(suite.suite_id);
    try {
      const updated = await updateSkillRegressionSuite(skillId, suite.suite_id, { is_default: true });
      setRegressionSuites((items) => mergeRegressionSuiteList(items, updated));
      showToast?.("success", "默认回归门禁已更新");
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "设置默认回归集失败");
    } finally {
      setDefaultingSuiteId("");
    }
  }, [showToast, skillId]);

  const handleDeleteRegressionSuite = useCallback(async (suite: SkillRegressionSuite) => {
    const confirmed = window.confirm(`删除服务端回归集「${suite.suite_name}」？本机用例不会被删除。`);
    if (!confirmed) return;
    setDeletingSuiteId(suite.suite_id);
    try {
      await deleteSkillRegressionSuite(skillId, suite.suite_id);
      const shouldClearSelected = shouldClearDeletedRegressionSuiteSelection({
        currentSuiteId: selectedSuiteIdRef.current,
        deletedSuiteId: suite.suite_id,
      });
      setRegressionSuites((items) => items.filter((item) => item.suite_id !== suite.suite_id));
      if (shouldClearSelected) {
        setSelectedSuiteId("");
        setBatchResult(null);
        setBatchResultSnapshot("");
      }
      showToast?.("success", "服务端回归集已删除");
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "删除回归集失败");
    } finally {
      setDeletingSuiteId("");
    }
  }, [showToast, skillId]);

  const handleLoadRegressionSuite = useCallback((suite: SkillRegressionSuite | null) => {
    if (!suite) return;
    setSelectedSuiteId(suite.suite_id);
    setBatchCasesText(JSON.stringify(suite.cases, null, 2));
    setBatchResult(null);
    setBatchResultSnapshot("");
  }, []);

  const handleRestoreDefaultBatchCases = useCallback(() => {
    setBatchCasesText(defaultBatchCasesText());
    setBatchResult(null);
    setBatchResultSnapshot("");
  }, []);

  const handleExportBatchCases = useCallback(() => {
    const blob = new Blob([batchCasesText], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "ppi-sup-decision-tree-batch-cases.json";
    anchor.click();
    URL.revokeObjectURL(url);
  }, [batchCasesText]);

  const handleImportBatchCases = useCallback(async (file: File | null | undefined) => {
    if (!file) {
      return;
    }
    try {
      const text = await file.text();
      const parsed = parseBatchCases(text);
      if (parsed.error) {
        showToast?.("error", parsed.error);
        return;
      }
      setBatchCasesText(JSON.stringify(parsed.cases, null, 2));
      setBatchResult(null);
      setBatchResultSnapshot("");
      showToast?.("success", "批量测试集已导入");
    } catch {
      showToast?.("error", "导入测试集失败");
    } finally {
      if (batchImportInputRef.current) {
        batchImportInputRef.current.value = "";
      }
    }
  }, [showToast]);

  if (!config || !version) {
    return (
      <Card>
        <CardContent className="py-6 text-sm text-muted-foreground">
          当前版本不是 decision_tree archetype。
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="py-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle className="text-sm">PPI/SUP 决策树轻编辑</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              仅允许修改条件显示名、关键词、建议动作与复评说明；分支顺序、阈值、表达式和 data_path 由模板保护。
            </p>
          </div>
          <Button
            size="sm"
            className="h-8 shrink-0"
            disabled={!isDirty || saving || hasValidationErrors || !regressionGatePassed}
            title={hasValidationErrors ? "请先修正字段错误" : !regressionGatePassed ? regressionGateMessage : undefined}
            onClick={handleSave}
          >
            {saving ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1 h-3.5 w-3.5" />}
            保存新版本
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          Phase 3b-lite 是受限编辑器，不是拖拽画布。保存会创建新的已发布版本，旧版本不会被原地改写。
        </div>
        <div className="rounded-md border border-border px-3 py-2 text-xs text-muted-foreground">
          <span className="font-medium text-foreground">草稿差异：</span>
          {draftChangeSummary.length ? draftChangeSummary.slice(0, 6).join("；") : "暂无修改"}
        </div>
        <section className="space-y-2 rounded-md border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-medium">版本说明</h3>
            <span className="text-xs text-muted-foreground">留空则使用自动差异摘要</span>
          </div>
          <Textarea
            rows={2}
            value={releaseNote}
            placeholder="例如：修复 ICU SUP 适应证边界；保留自动差异摘要作为附注"
            onChange={(event) => setReleaseNote(event.target.value)}
          />
          <p className="text-xs text-muted-foreground">
            留空将使用自动摘要；填写后会把人工说明置于自动摘要之前。
          </p>
        </section>
        {diffLoading || lastVersionDiff ? (
          <section className="space-y-3 rounded-md border border-border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-medium">最近保存差异</h3>
              {lastVersionDiff ? <Badge variant="secondary">{lastVersionDiff.total_changes} 项</Badge> : null}
            </div>
            {diffLoading ? (
              <p className="text-xs text-muted-foreground">正在读取版本差异...</p>
            ) : lastVersionDiff && lastVersionDiff.total_changes > 0 ? (
              <div className="grid gap-2 md:grid-cols-3">
                {(["added", "removed", "changed"] as const).map((kind) => (
                  <div key={kind} className="rounded-md border border-border p-2">
                    <div className="mb-1 text-xs font-medium text-foreground">
                      {diffKindLabel(kind)} {groupedLastDiff[kind].length}
                    </div>
                    <ul className="space-y-1 text-xs text-muted-foreground">
                      {groupedLastDiff[kind].slice(0, 5).map((item) => (
                        <li key={item.path}>{item.label}</li>
                      ))}
                      {groupedLastDiff[kind].length > 5 ? <li>另有 {groupedLastDiff[kind].length - 5} 项...</li> : null}
                    </ul>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground">最近保存版本与基线没有差异。</p>
            )}
          </section>
        ) : null}
        <section className="space-y-3 rounded-md border border-border p-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-medium">AI 起草补全</h3>
              <p className="mt-1 text-xs text-muted-foreground">
                根据 SOP/指南文本补充当前模板的关键词和复评说明；只改本页草稿，不自动保存。
              </p>
            </div>
            <Button
              size="sm"
              variant="outline"
              className="h-8"
              disabled={drafting || !aiDraftText.trim() || aiDraftTextTooLong}
              onClick={handleAIDraft}
              title={aiDraftTextTooLong ? `AI 草稿文本不能超过 ${AI_DRAFT_TEXT_MAX_LENGTH} 字符` : undefined}
            >
              {drafting ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <PlayCircle className="mr-1 h-3.5 w-3.5" />
              )}
              应用到草稿
            </Button>
          </div>
          <Textarea
            rows={4}
            value={aiDraftText}
            maxLength={AI_DRAFT_TEXT_MAX_LENGTH}
            placeholder="粘贴本院 SOP 或指南摘录，例如：活动性消化道出血、柏油样便、机械通气、每日复评停药条件..."
            onChange={(event) => setAiDraftText(event.target.value)}
          />
          <p className={`text-xs ${aiDraftTextTooLong ? "text-destructive" : "text-muted-foreground"}`}>
            {aiDraftText.length}/{AI_DRAFT_TEXT_MAX_LENGTH}
          </p>
        </section>
        {hasValidationErrors ? (
          <div className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
            有 {Object.keys(validationErrors).length} 处字段未通过校验，请修正后再保存。
          </div>
        ) : null}

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">条件与关键词</h3>
            <Badge variant="outline">{criteriaDraft.length} 条</Badge>
          </div>
          <div className="space-y-3">
            {criteriaDraft.map((criterion, index) => (
              <div key={criterion.id} className="rounded-md border border-border p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{criterion.id}</Badge>
                  {criterion.availability ? <Badge variant="outline">{criterion.availability}</Badge> : null}
                  {criterion.data_path ? (
                    <code className="rounded bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                      {criterion.data_path}
                    </code>
                  ) : null}
                </div>
                <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">显示名</label>
                      <Input
                        value={criterion.label}
                        onChange={(event) =>
                          setCriteriaDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, label: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`criterion:${criterion.id}:label`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`criterion:${criterion.id}:label`]}
                        </p>
                      ) : null}
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">关键词（逗号或换行分隔）</label>
                      <Textarea
                        rows={2}
                        value={criterion.keywordsText}
                        onChange={(event) =>
                          setCriteriaDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, keywordsText: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`criterion:${criterion.id}:keywords`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`criterion:${criterion.id}:keywords`]}
                        </p>
                      ) : null}
                    </div>
                </div>
                {criterion.resolution_note ? (
                  <p className="mt-2 text-xs text-muted-foreground">{criterion.resolution_note}</p>
                ) : null}
              </div>
            ))}
          </div>
        </section>

        <Separator />

        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">建议动作</h3>
            <Badge variant="outline">{actionsDraft.length} 条</Badge>
          </div>
          <div className="space-y-3">
            {actionsDraft.map((action, index) => (
              <div key={action.id} className="rounded-md border border-border p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <Badge variant="secondary">{action.id}</Badge>
                  {action.rank ? <Badge variant="outline">{action.rank}</Badge> : null}
                </div>
                <div className="space-y-3">
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">动作标题</label>
                      <Input
                        value={action.label}
                        onChange={(event) =>
                          setActionsDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, label: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`action:${action.id}:label`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`action:${action.id}:label`]}
                        </p>
                      ) : null}
                    </div>
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-muted-foreground">动作说明</label>
                      <Textarea
                        rows={3}
                        value={action.text}
                        onChange={(event) =>
                          setActionsDraft((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, text: event.target.value } : item,
                            ),
                          )
                        }
                      />
                      {validationErrors[`action:${action.id}:text`] ? (
                        <p className="text-xs text-destructive">
                          {validationErrors[`action:${action.id}:text`]}
                        </p>
                      ) : null}
                    </div>
                </div>
              </div>
            ))}
          </div>
        </section>

        <Separator />

        <section className="space-y-3">
          <h3 className="text-sm font-medium">复评说明</h3>
          <Textarea
            rows={3}
            value={reassessmentInstruction}
            onChange={(event) => setReassessmentInstruction(event.target.value)}
          />
          {validationErrors["reassessment:instruction"] ? (
            <p className="text-xs text-destructive">{validationErrors["reassessment:instruction"]}</p>
          ) : null}
        </section>

        <Separator />

        <section className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-medium">预览验证</h3>
              <p className="mt-1 text-xs text-muted-foreground">
                使用当前草稿字段运行一次决策树预览，不会保存版本，也不会写入 review_artifact。
              </p>
            </div>
            <Button
              size="sm"
              variant="outline"
              className="h-8 shrink-0"
              disabled={previewing || hasValidationErrors || previewTextTooLong}
              onClick={handlePreview}
            >
              {previewing ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <PlayCircle className="mr-1 h-3.5 w-3.5" />
              )}
              运行预览
            </Button>
          </div>
          <Textarea
            rows={5}
            value={previewText}
            placeholder="粘贴一段病例文本，例如：患者入住 ICU，感染性休克，予机械通气治疗，凝血功能异常。"
            onChange={(event) => setPreviewText(event.target.value)}
          />
          <div className="flex justify-between text-xs text-muted-foreground">
            <span>可以留空，用于验证空文本降级路径。</span>
            <span className={previewTextTooLong ? "text-destructive" : ""}>{previewText.length}/20000</span>
          </div>
          {previewTextTooLong ? <p className="text-xs text-destructive">预览文本不能超过 20000 字符。</p> : null}

          {previewResult ? (
            <div className="space-y-3 rounded-md border border-border p-3">
              {previewStale ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  当前草稿或预览文本已变化，下方为上一次预览结果。请重新运行预览后再参考。
                </div>
              ) : null}
              {previewResult.degraded ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  {previewResult.degraded_reason === "decision_tree_no_parsed_text"
                    ? "未读取到病历文本，决策树未能评估。"
                    : "本预览由 PPI/SUP 决策树关键词扫描生成（开发演示），请按原始病历复核所有命中条件。"}
                </div>
              ) : null}

              <div className="grid gap-2 md:grid-cols-2">
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">命中分支</div>
                  <div className="mt-1 font-medium">{displayText(previewResult.summary?.matched_branch)}</div>
                </div>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">结论</div>
                  <div className="mt-1 font-medium">{displayText(previewResult.summary?.outcome)}</div>
                </div>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">风险等级</div>
                  <div className="mt-1 font-medium">{displayText(previewResult.summary?.risk_level)}</div>
                </div>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">命中证据组</div>
                  <div className="mt-1 font-medium">{displayText(previewResult.summary?.matched_groups)}</div>
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-xs font-medium text-muted-foreground">条件识别</div>
                <div className="max-h-48 overflow-auto rounded-md border border-border">
                  {(previewResult.criteria_results || []).map((row, index) => (
                    <div key={`${displayText(row.criterion)}-${index}`} className="grid gap-2 border-b border-border p-2 text-xs last:border-b-0 md:grid-cols-[minmax(0,1fr)_72px_minmax(0,1.4fr)]">
                      <span className="font-medium">{displayText(row.criterion)}</span>
                      <Badge variant={row.result === "命中" ? "secondary" : "outline"}>{displayText(row.result)}</Badge>
                      <span className="text-muted-foreground">{displayText(row.evidence, "无文本依据")}</span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid gap-3 lg:grid-cols-2">
                <div className="space-y-2">
                  <div className="text-xs font-medium text-muted-foreground">风险因素聚合</div>
                  <div className="space-y-1">
                    {(previewResult.risk_groups || []).map((row, index) => (
                      <div key={`${displayText(row.group)}-${index}`} className="flex items-center justify-between gap-2 rounded-md bg-muted/50 px-2 py-1.5 text-xs">
                        <span>{displayText(row.group)}</span>
                        <span className="text-muted-foreground">
                          {displayText(row.count_true, "0")}/{displayText(row.threshold, "0")} · {displayText(row.met)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
                <div className="space-y-2">
                  <div className="text-xs font-medium text-muted-foreground">建议动作</div>
                  <ul className="space-y-1 text-xs">
                    {(previewResult.recommended_actions || []).map((item, index) => (
                      <li key={`${item}-${index}`} className="rounded-md bg-muted/50 px-2 py-1.5">
                        {item}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          ) : null}
        </section>

        <Separator />

        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-medium">批量验证</h3>
              <p className="mt-1 text-xs text-muted-foreground">
                使用当前草稿字段运行一组回归病例，不保存版本、不写 review_artifact。服务端回归集会作为保存门禁。
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <select
                className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                value={selectedSuiteId}
                onChange={(event) => {
                  const suite = regressionSuites.find((item) => item.suite_id === event.target.value) || null;
                  if (suite) handleLoadRegressionSuite(suite);
                  else setSelectedSuiteId("");
                }}
              >
                <option value="">未选择回归集</option>
                {regressionSuites.map((suite) => (
                  <option key={suite.suite_id} value={suite.suite_id}>
                    {suite.suite_name}
                  </option>
                ))}
              </select>
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                disabled={savingSuite || Boolean(parsedBatchCases.error)}
                onClick={handleOpenRegressionSuiteDialog}
              >
                {savingSuite ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1 h-3.5 w-3.5" />}
                保存服务端
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="h-8"
                disabled={batchPreviewing || hasValidationErrors || Boolean(parsedBatchCases.error)}
                title={parsedBatchCases.error || (hasValidationErrors ? "请先修正字段错误" : undefined)}
                onClick={handleBatchPreview}
              >
                {batchPreviewing ? (
                  <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
                ) : (
                  <PlayCircle className="mr-1 h-3.5 w-3.5" />
                )}
                运行批量验证
              </Button>
              <Button size="sm" variant="outline" className="h-8" onClick={handleSaveBatchCasesLocal}>
                <Save className="mr-1 h-3.5 w-3.5" />
                保存本机
              </Button>
              <Button size="sm" variant="outline" className="h-8" onClick={handleExportBatchCases}>
                <Download className="mr-1 h-3.5 w-3.5" />
                导出
              </Button>
              <Button size="sm" variant="outline" className="h-8" onClick={() => batchImportInputRef.current?.click()}>
                <Upload className="mr-1 h-3.5 w-3.5" />
                导入
              </Button>
              <Button size="sm" variant="ghost" className="h-8" onClick={handleRestoreDefaultBatchCases}>
                <RotateCcw className="mr-1 h-3.5 w-3.5" />
                恢复内置
              </Button>
            </div>
          </div>
          <input
            ref={batchImportInputRef}
            type="file"
            accept="application/json,.json"
            className="hidden"
            onChange={(event) => handleImportBatchCases(event.target.files?.[0])}
          />
          <Textarea
            rows={9}
            value={batchCasesText}
            className="font-mono text-xs"
            onChange={(event) => setBatchCasesText(event.target.value)}
          />
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <span>
              {parsedBatchCases.error
                ? parsedBatchCases.error
                : `${parsedBatchCases.cases.length} 个病例，最多 20 个；每例 parsed_text 最多 20000 字符。`}
            </span>
            <span className={regressionGatePassed ? "text-emerald-700" : regressionGateRequired ? "text-destructive" : ""}>
              {regressionGateMessage}
            </span>
          </div>
          {parsedBatchCases.error ? <p className="text-xs text-destructive">{parsedBatchCases.error}</p> : null}
          {regressionSuites.length ? (
            <div className="space-y-2 rounded-md border border-border p-2">
              <div className="text-xs font-medium text-foreground">服务端回归集</div>
              <div className="grid gap-2 md:grid-cols-2">
                {regressionSuites.map((suite) => {
                  const statusText = loadedSuiteStatusText(suite, selectedSuiteId, selectedSuiteLoaded);
                  return (
                    <div key={suite.suite_id} className="flex items-center justify-between gap-2 rounded-md bg-muted/50 px-2 py-2 text-xs">
                      <div className="min-w-0">
                        <div className="truncate font-medium text-foreground">{suite.suite_name}</div>
                        <div className="text-muted-foreground">
                          {suite.cases.length} 个病例{suite.updated_at ? ` · ${formatSuiteUpdatedAt(suite.updated_at)}` : ""}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        {suite.is_default ? <Badge variant="success">默认</Badge> : null}
                        <Badge variant={statusText === "已加载" ? "success" : statusText === "已修改" ? "warning" : "secondary"}>
                          {statusText}
                        </Badge>
                        <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => handleLoadRegressionSuite(suite)}>
                          加载
                        </Button>
                        {!suite.is_default ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 px-2"
                            title="设为默认保存门禁"
                            disabled={defaultingSuiteId === suite.suite_id}
                            onClick={() => void handleSetDefaultRegressionSuite(suite)}
                          >
                            {defaultingSuiteId === suite.suite_id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Star className="h-3.5 w-3.5" />
                            )}
                          </Button>
                        ) : null}
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 px-2"
                          disabled={deletingSuiteId === suite.suite_id}
                          onClick={() => void handleDeleteRegressionSuite(suite)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">
              暂无服务端回归集；本机保存的用例只保存在浏览器，不参与保存门禁。
            </div>
          )}

          <Dialog open={suiteDialogOpen} onOpenChange={setSuiteDialogOpen}>
            <DialogContent className="max-w-md">
              <DialogHeader>
                <DialogTitle>{suiteDialogMode === "update" ? "更新服务端回归集" : "保存服务端回归集"}</DialogTitle>
                <DialogDescription>
                  {suiteDialogMode === "update"
                    ? "将当前批量验证用例覆盖到已选回归集，保存后需重新运行批量验证。"
                    : "创建新的服务端回归集；本机用例不会被删除。"}
                </DialogDescription>
              </DialogHeader>
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="decision-tree-suite-name">回归集名称</Label>
                  <Input
                    id="decision-tree-suite-name"
                    value={suiteDialogName}
                    maxLength={160}
                    onChange={(event) => setSuiteDialogName(event.target.value)}
                  />
                </div>
                <Label className="flex items-center gap-2 text-sm">
                  <Checkbox checked={suiteDialogDefault} onCheckedChange={(value) => setSuiteDialogDefault(value === true)} />
                  设为默认保存门禁
                </Label>
              </div>
              <DialogFooter>
                <Button variant="outline" onClick={() => setSuiteDialogOpen(false)} disabled={savingSuite}>
                  取消
                </Button>
                <Button onClick={() => void handleSaveRegressionSuite()} disabled={savingSuite || !suiteDialogName.trim()}>
                  {savingSuite ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1 h-3.5 w-3.5" />}
                  {suiteDialogMode === "update" ? "更新" : "保存"}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>

          {batchResult ? (
            <div className="space-y-3 rounded-md border border-border p-3">
              {batchStale ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  当前草稿或测试集已变化，下方为上一次批量验证结果。请重新运行后再参考。
                </div>
              ) : null}
              <div className="grid gap-2 md:grid-cols-3">
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">总病例</div>
                  <div className="mt-1 text-base font-semibold">{batchResult.total}</div>
                </div>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">通过</div>
                  <div className="mt-1 text-base font-semibold text-emerald-700">{batchResult.passed}</div>
                </div>
                <div className="rounded-md bg-muted/50 p-2 text-xs">
                  <div className="text-muted-foreground">失败</div>
                  <div className="mt-1 text-base font-semibold text-destructive">{batchResult.failed}</div>
                </div>
              </div>
              {batchSkipped > 0 ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  {batchSkipped} 个病例未设置 expected，已标记为 skipped，不计入通过。
                </div>
              ) : null}
              <div className="max-h-80 space-y-2 overflow-auto pr-1">
                {batchResult.results.map((item) => (
                  <div key={`${item.index}-${item.name}`} className="rounded-md border border-border p-2 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        {item.status === "skipped" ? (
                          <Badge variant="outline">SKIP</Badge>
                        ) : item.passed ? (
                          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" />
                        ) : (
                          <XCircle className="h-4 w-4 shrink-0 text-destructive" />
                        )}
                        <span className="font-medium">{item.name}</span>
                        {item.degraded_reason ? <Badge variant="outline">{item.degraded_reason}</Badge> : null}
                      </div>
                      <Badge variant={item.status === "skipped" ? "outline" : item.passed ? "secondary" : "destructive"}>
                        {item.status === "skipped" ? "跳过" : item.passed ? "通过" : "失败"}
                      </Badge>
                    </div>
                    <div className="mt-2 grid gap-2 md:grid-cols-3">
                      <div className="rounded bg-muted/50 px-2 py-1">
                        <span className="text-muted-foreground">分支：</span>
                        {displayText(item.summary?.matched_branch)}
                      </div>
                      <div className="rounded bg-muted/50 px-2 py-1">
                        <span className="text-muted-foreground">结论：</span>
                        {displayText(item.summary?.outcome)}
                      </div>
                      <div className="rounded bg-muted/50 px-2 py-1">
                        <span className="text-muted-foreground">证据组：</span>
                        {displayText(item.summary?.matched_groups)}
                      </div>
                    </div>
                    {item.failures && item.failures.length > 0 ? (
                      <ul className="mt-2 space-y-1 text-destructive">
                        {item.failures.map((failure, failureIndex) => (
                          <li key={failureIndex}>
                            {displayText(failure.field)} 期望 {displayText(failure.expected ?? failure.expected_contains)}，实际 {displayText(failure.actual)}
                          </li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </section>

        <Separator />

        <section className="space-y-3">
          <h3 className="text-sm font-medium">只读结构</h3>
          <div className="grid gap-3 lg:grid-cols-2">
            <div className="rounded-md border border-border p-3">
              <div className="mb-2 text-xs font-medium text-muted-foreground">证据组与阈值</div>
              <div className="space-y-2">
                {config.evidence_groups.map((group) => (
                  <div key={group.id} className="text-xs">
                    <div className="font-medium text-foreground">{group.label || group.id}</div>
                    <div className="mt-1 text-muted-foreground">
                      {group.criterion_ids?.join(" / ") || "无条件引用"}
                    </div>
                    <code className="mt-1 block max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-muted px-2 py-1 text-[11px] text-muted-foreground">
                      {conditionSummary(group.aggregation)}
                    </code>
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-md border border-border p-3">
              <div className="mb-2 text-xs font-medium text-muted-foreground">分支顺序</div>
              <div className="space-y-2">
                {config.branches.map((branch, index) => (
                  <div key={branch.id} className="text-xs">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline">#{index + 1}</Badge>
                      <span className="font-medium text-foreground">{branch.label || branch.id}</span>
                      {branch.risk_level ? <Badge variant="secondary">{branch.risk_level}</Badge> : null}
                    </div>
                    <div className="mt-1 text-muted-foreground">{branch.outcome}</div>
                    <code className="mt-1 block max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-muted px-2 py-1 text-[11px] text-muted-foreground">
                      {conditionSummary(branch.condition)}
                    </code>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>
      </CardContent>
    </Card>
  );
}
