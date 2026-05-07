"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CheckCircle2, Loader2, PlayCircle, RotateCcw, Save, Star, Trash2, XCircle } from "lucide-react";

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
  ArchetypeVersionDiff,
  SaveWeightedScoringVersionPayload,
  SkillVersion,
  SkillRegressionSuite,
  WeightedScoringPreviewBatchResult,
  WeightedScoringPreviewResult,
} from "@/lib/api";
import {
  createSkillRegressionSuite,
  deleteSkillRegressionSuite,
  getArchetypeVersionDiff,
  listSkillRegressionSuites,
  previewWeightedScoring,
  previewWeightedScoringBatch,
  saveWeightedScoringVersion,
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

type WeightedScoringEditorPanelProps = {
  skillId: string;
  version: SkillVersion | null;
  onSaved?: (versionId: string) => void | Promise<void>;
  showToast?: (type: "success" | "error", message: string) => void;
};

type SourceDraft = { source_id: string; label: string };
type IndicatorDraft = { id: string; label: string; weight: string; depth: number; isLeaf: boolean };
type LevelDraft = { original_label: string; label: string; points: string };
type ConditionalRuleDraft = { index: number; points: string };
type RuleDraft = {
  indicator_id: string;
  label: string;
  type: string;
  levels: LevelDraft[];
  rules: ConditionalRuleDraft[];
  default_points: string;
};
type GradeRuleDraft = { index: number; gte: string; lt: string; grade: string };
type ParsedBatchCases = {
  cases: Array<{
    name: string;
    values?: Record<string, unknown>;
    patient_facts?: Record<string, unknown>;
    parsed_text?: string;
    expected?: Record<string, unknown>;
  }>;
  error?: string;
};

const PREVIEW_JSON_MAX_BYTES = 32 * 1024;
const PREVIEW_JSON_MAX_DEPTH = 6;
const BATCH_CASE_STORAGE_KEY_PREFIX = "skill-builder:weighted-scoring:batch-cases";

const DEFAULT_BATCH_CASES = [
  {
    name: "高价值且供应稳定",
    values: {
      drug_profile: {
        consistency_evaluation_passed: true,
        safety: { serious_adverse_reaction_signal: "未见明确严重风险信号" },
        special_population: { risk_level: "老年/肝肾功能异常/妊娠等人群说明充分" },
      },
      guideline: { recommendation_level: "强推荐或一线选择" },
      procurement: { supply_stability_level: "近 12 月供应稳定" },
      price: { decrease_percent: 35 },
    },
    expected: { grade: "优先纳入", total_score_gte: 90 },
  },
  {
    name: "低推荐且经济性弱",
    values: {
      drug_profile: {
        consistency_evaluation_passed: false,
        safety: { serious_adverse_reaction_signal: "存在明显禁用或高危风险" },
        special_population: { risk_level: "说明缺失或风险不可接受" },
      },
      guideline: { recommendation_level: "不推荐或证据不足" },
      procurement: { supply_stability_level: "频繁短缺" },
      price: { decrease_percent: 5 },
    },
    expected: { grade: "暂不推荐", total_score_lte: 20 },
  },
  {
    name: "部分字段缺失",
    values: {
      drug_profile: { consistency_evaluation_passed: true },
      price: { decrease_percent: 12 },
    },
    expected: { warnings_contains: "weighted_scoring_partial_input_values" },
  },
  {
    name: "无结构化输入",
    values: {},
    expected: {
      grade: "数据不足",
      total_score: "未评估",
      degraded_reason: "weighted_scoring_no_input_values",
    },
  },
  {
    name: "文本扫描字段",
    parsed_text: "指南强推荐作为一线选择，未见明确严重风险信号，老年/肝肾功能异常/妊娠等人群说明充分。",
    expected: { warnings_contains: "weighted_scoring_text_scan_requires_review" },
  },
];

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function displayText(value: unknown, fallback = "未填写"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function payloadSnapshot(value: unknown): string {
  return JSON.stringify(value);
}

function readWeightedScoringConfig(version: SkillVersion | null): Record<string, unknown> | null {
  const bundle = readSkillVersionAuthoringBundle(version);
  if (bundle.archetype !== "weighted_scoring") {
    return null;
  }
  const config = asRecord(bundle.archetype_config);
  return Object.keys(config).length > 0 ? config : null;
}

function defaultValuesText(): string {
  return JSON.stringify(DEFAULT_BATCH_CASES[0].values, null, 2);
}

function defaultBatchCasesText(): string {
  return JSON.stringify(DEFAULT_BATCH_CASES, null, 2);
}

function jsonDepth(value: unknown): number {
  let maxDepth = 1;
  const stack: Array<{ value: unknown; depth: number }> = [{ value, depth: 1 }];
  while (stack.length) {
    const item = stack.pop();
    if (!item) break;
    maxDepth = Math.max(maxDepth, item.depth);
    if (Array.isArray(item.value)) {
      item.value.forEach((child) => stack.push({ value: child, depth: item.depth + 1 }));
    } else if (item.value && typeof item.value === "object") {
      Object.values(item.value as Record<string, unknown>).forEach((child) =>
        stack.push({ value: child, depth: item.depth + 1 }),
      );
    }
  }
  return maxDepth;
}

function validatePreviewObject(value: Record<string, unknown>, label: string): string | undefined {
  let serialized = "";
  try {
    serialized = JSON.stringify(value);
  } catch {
    return `${label} 嵌套过深，请控制在 6 层以内`;
  }
  if (new TextEncoder().encode(serialized).length > PREVIEW_JSON_MAX_BYTES) {
    return `${label} 过大，请控制在 32KB 以内`;
  }
  if (jsonDepth(value) > PREVIEW_JSON_MAX_DEPTH) {
    return `${label} 嵌套过深，请控制在 6 层以内`;
  }
  return undefined;
}

function parseValues(text: string): { values: Record<string, unknown>; error?: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { values: {}, error: "结构化输入 JSON 格式不正确" };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { values: {}, error: "结构化输入必须是对象" };
  }
  const values = parsed as Record<string, unknown>;
  return { values, error: validatePreviewObject(values, "结构化输入") };
}

function numericText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "";
  return String(value);
}

function flattenIndicators(items: unknown[], depth = 0): IndicatorDraft[] {
  const result: IndicatorDraft[] = [];
  for (const raw of items) {
    const item = asRecord(raw);
    const children = Array.isArray(item.children) ? item.children : [];
    result.push({
      id: displayText(item.id, ""),
      label: displayText(item.label ?? item.id, ""),
      weight: children.length ? "" : numericText(item.weight),
      depth,
      isLeaf: children.length === 0,
    });
    if (children.length) {
      result.push(...flattenIndicators(children, depth + 1));
    }
  }
  return result;
}

function ruleDraftsFromIndicators(items: unknown[]): RuleDraft[] {
  const result: RuleDraft[] = [];
  for (const raw of items) {
    const item = asRecord(raw);
    const children = Array.isArray(item.children) ? item.children : [];
    if (children.length) {
      result.push(...ruleDraftsFromIndicators(children));
      continue;
    }
    const rule = asRecord(item.scoring_rule);
    const type = displayText(rule.type, "");
    result.push({
      indicator_id: displayText(item.id, ""),
      label: displayText(item.label ?? item.id, ""),
      type,
      levels: Array.isArray(rule.levels)
        ? rule.levels.map((level) => {
            const record = asRecord(level);
            const label = displayText(record.label, "");
            return { original_label: label, label, points: numericText(record.points) };
          })
        : [],
      rules: Array.isArray(rule.rules)
        ? rule.rules.map((conditional, index) => {
            const record = asRecord(conditional);
            return { index, points: numericText(record.points) };
          })
        : [],
      default_points: numericText(rule.default_points),
    });
  }
  return result;
}

function sourceDraftsFromConfig(config: Record<string, unknown> | null): SourceDraft[] {
  const sources = Array.isArray(config?.value_sources) ? config.value_sources : [];
  return sources.map((raw) => {
    const item = asRecord(raw);
    return { source_id: displayText(item.source_id, ""), label: displayText(item.label ?? item.source_id, "") };
  });
}

function indicatorDraftsFromConfig(config: Record<string, unknown> | null): IndicatorDraft[] {
  const indicators = Array.isArray(config?.indicators) ? config.indicators : [];
  return flattenIndicators(indicators);
}

function ruleDraftsFromConfig(config: Record<string, unknown> | null): RuleDraft[] {
  const indicators = Array.isArray(config?.indicators) ? config.indicators : [];
  return ruleDraftsFromIndicators(indicators);
}

function gradeDraftsFromConfig(config: Record<string, unknown> | null): GradeRuleDraft[] {
  const normalization = asRecord(config?.normalization);
  const rules = Array.isArray(normalization.grade_rules) ? normalization.grade_rules : [];
  return rules.map((raw, index) => {
    const item = asRecord(raw);
    return {
      index,
      gte: numericText(item.gte),
      lt: numericText(item.lt),
      grade: displayText(item.grade, ""),
    };
  });
}

function toNumber(value: string): number {
  return Number(value.trim());
}

function buildEditPayload(
  baseVersionId: string,
  sourceDrafts: SourceDraft[],
  indicatorDrafts: IndicatorDraft[],
  ruleDrafts: RuleDraft[],
  gradeDrafts: GradeRuleDraft[],
): SaveWeightedScoringVersionPayload {
  return {
    base_version_id: baseVersionId,
    value_sources: sourceDrafts.map((item) => ({ source_id: item.source_id, label: item.label })),
    indicators: indicatorDrafts.map((item) => ({
      id: item.id,
      label: item.label,
      ...(item.isLeaf ? { weight: toNumber(item.weight) } : {}),
    })),
    rules: ruleDrafts.map((item) => ({
      indicator_id: item.indicator_id,
      ...(item.type === "rubric"
        ? {
            levels: item.levels.map((level) => ({
              label: level.original_label,
              new_label: level.label,
              points: toNumber(level.points),
            })),
          }
        : {}),
      ...(item.type === "conditional_points"
        ? {
            rules: item.rules.map((rule) => ({ index: rule.index, points: toNumber(rule.points) })),
            default_points: toNumber(item.default_points || "0"),
          }
        : {}),
    })),
    normalization: {
      grade_rules: gradeDrafts.map((item) => ({
        index: item.index,
        ...(item.gte.trim() ? { gte: toNumber(item.gte) } : {}),
        ...(item.lt.trim() ? { lt: toNumber(item.lt) } : {}),
        grade: item.grade,
      })),
    },
    publish: true,
    release_note: "skill-builder phase4c-lite weighted_scoring light edit",
  };
}

function summarizeWeightedChanges(
  payload: SaveWeightedScoringVersionPayload | null,
  baseline: SaveWeightedScoringVersionPayload | null,
): string[] {
  if (!payload || !baseline) return [];
  const changes: string[] = [];
  const baseSources = new Map((baseline.value_sources || []).map((item) => [item.source_id, item]));
  for (const item of payload.value_sources || []) {
    if (item.label !== baseSources.get(item.source_id)?.label) changes.push(`字段 ${item.source_id} 名称`);
  }
  const baseIndicators = new Map((baseline.indicators || []).map((item) => [item.id, item]));
  for (const item of payload.indicators || []) {
    const before = baseIndicators.get(item.id);
    if (!before) continue;
    if (item.label !== before.label) changes.push(`指标 ${item.id} 名称`);
    if (item.weight !== before.weight) changes.push(`指标 ${item.id} 权重`);
  }
  const baseRules = new Map((baseline.rules || []).map((item) => [item.indicator_id, item]));
  for (const item of payload.rules || []) {
    const before = baseRules.get(item.indicator_id);
    if (!before) continue;
    if (JSON.stringify(item.levels || []) !== JSON.stringify(before.levels || [])) changes.push(`规则 ${item.indicator_id} rubric`);
    if (JSON.stringify(item.rules || []) !== JSON.stringify(before.rules || [])) changes.push(`规则 ${item.indicator_id} 条件分`);
    if (item.default_points !== before.default_points) changes.push(`规则 ${item.indicator_id} 默认分`);
  }
  if (JSON.stringify(payload.normalization || {}) !== JSON.stringify(baseline.normalization || {})) {
    changes.push("等级阈值");
  }
  return changes;
}

function weightedReleaseNote(changes: string[]): string {
  if (!changes.length) return "skill-builder phase5 weighted_scoring light edit";
  return `skill-builder phase5 weighted_scoring light edit: ${changes.slice(0, 6).join("；")}`;
}

function validateDrafts(
  sourceDrafts: SourceDraft[],
  indicatorDrafts: IndicatorDraft[],
  ruleDrafts: RuleDraft[],
  gradeDrafts: GradeRuleDraft[],
  maxScore: number,
): string[] {
  const errors: string[] = [];
  sourceDrafts.forEach((item) => {
    if (!item.label.trim()) errors.push(`${item.source_id} 字段名称不能为空`);
    if (item.label.length > 120) errors.push(`${item.source_id} 字段名称过长`);
  });
  let weightSum = 0;
  indicatorDrafts.forEach((item) => {
    if (!item.label.trim()) errors.push(`${item.id} 指标名称不能为空`);
    if (item.label.length > 120) errors.push(`${item.id} 指标名称过长`);
    if (item.isLeaf) {
      const value = toNumber(item.weight);
      if (!Number.isFinite(value) || value <= 0) errors.push(`${item.id} 权重必须大于 0`);
      if (Number.isFinite(value)) weightSum += value;
    }
  });
  if (Math.abs(weightSum - maxScore) > 0.001) {
    errors.push(`叶子指标权重总和必须等于 ${maxScore}`);
  }
  ruleDrafts.forEach((rule) => {
    const levelLabels = new Set<string>();
    rule.levels.forEach((level) => {
      if (!level.label.trim()) errors.push(`${rule.indicator_id} rubric 名称不能为空`);
      if (level.label.trim() && levelLabels.has(level.label.trim())) errors.push(`${rule.indicator_id} rubric 名称不能重复`);
      levelLabels.add(level.label.trim());
      const points = toNumber(level.points);
      if (!Number.isFinite(points) || points < 0 || points > 10) errors.push(`${rule.indicator_id} rubric 分值必须在 0-10`);
    });
    rule.rules.forEach((item) => {
      const points = toNumber(item.points);
      if (!Number.isFinite(points) || points < 0 || points > 10) errors.push(`${rule.indicator_id} 条件分值必须在 0-10`);
    });
    if (rule.default_points.trim()) {
      const points = toNumber(rule.default_points);
      if (!Number.isFinite(points) || points < 0 || points > 10) errors.push(`${rule.indicator_id} 默认分值必须在 0-10`);
    }
  });
  gradeDrafts.forEach((item) => {
    if (!item.grade.trim()) errors.push(`等级规则 ${item.index + 1} 名称不能为空`);
    if (item.gte.trim() && !Number.isFinite(toNumber(item.gte))) errors.push(`等级规则 ${item.index + 1} gte 必须是数字`);
    if (item.lt.trim() && !Number.isFinite(toNumber(item.lt))) errors.push(`等级规则 ${item.index + 1} lt 必须是数字`);
    if (!item.gte.trim() && !item.lt.trim()) errors.push(`等级规则 ${item.index + 1} 必须保留 gte 或 lt`);
  });
  return errors;
}

function parseBatchCases(text: string): ParsedBatchCases {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { cases: [], error: "批量病例 JSON 格式不正确" };
  }
  if (!Array.isArray(parsed)) {
    return { cases: [], error: "批量病例必须是数组" };
  }
  if (parsed.length < 1 || parsed.length > 20) {
    return { cases: [], error: "批量病例数量需为 1-20 个" };
  }
  const cases: ParsedBatchCases["cases"] = [];
  for (const [index, raw] of parsed.entries()) {
    const item = asRecord(raw);
    const name = displayText(item.name, "").trim();
    if (!name || name.length > 120) {
      return { cases: [], error: `第 ${index + 1} 个病例 name 必须为 1-120 字符` };
    }
    const parsedText = String(item.parsed_text ?? "");
    if (parsedText.length > 20000) {
      return { cases: [], error: `第 ${index + 1} 个病例 parsed_text 超过 20000 字符` };
    }
    const values = item.values === undefined ? undefined : asRecord(item.values);
    const patientFacts = item.patient_facts === undefined ? undefined : asRecord(item.patient_facts);
    if (item.values !== undefined && Object.keys(values ?? {}).length === 0 && (item.values === null || typeof item.values !== "object" || Array.isArray(item.values))) {
      return { cases: [], error: `第 ${index + 1} 个病例 values 必须是对象` };
    }
    if (
      item.patient_facts !== undefined &&
      Object.keys(patientFacts ?? {}).length === 0 &&
      (item.patient_facts === null || typeof item.patient_facts !== "object" || Array.isArray(item.patient_facts))
    ) {
      return { cases: [], error: `第 ${index + 1} 个病例 patient_facts 必须是对象` };
    }
    const valuesError = values ? validatePreviewObject(values, `第 ${index + 1} 个病例 values`) : undefined;
    if (valuesError) return { cases: [], error: valuesError };
    const patientFactsError = patientFacts ? validatePreviewObject(patientFacts, `第 ${index + 1} 个病例 patient_facts`) : undefined;
    if (patientFactsError) return { cases: [], error: patientFactsError };
    cases.push({
      name,
      ...(values ? { values } : {}),
      ...(patientFacts ? { patient_facts: patientFacts } : {}),
      parsed_text: parsedText,
      ...(item.expected && typeof item.expected === "object" && !Array.isArray(item.expected)
        ? { expected: item.expected as Record<string, unknown> }
        : {}),
    });
  }
  return { cases };
}

function warningCodeText(code: unknown): string {
  const value = String(code ?? "");
  if (value === "weighted_scoring_text_scan_requires_review") return "文本扫描需人工复核";
  if (value === "weighted_scoring_partial_input_values") return "部分字段缺失";
  if (value === "weighted_scoring_local_extensions_ignored") return "本院扩展未生效";
  if (value === "weighted_scoring_no_input_values") return "无可评分字段";
  return value || "未知提示";
}

export default function WeightedScoringEditorPanel({
  skillId,
  version,
  onSaved,
  showToast,
}: WeightedScoringEditorPanelProps) {
  const config = useMemo(() => readWeightedScoringConfig(version), [version]);
  const maxScore = Number(asRecord(config?.normalization).max_score ?? 100);
  const [sourceDrafts, setSourceDrafts] = useState<SourceDraft[]>(() => sourceDraftsFromConfig(config));
  const [indicatorDrafts, setIndicatorDrafts] = useState<IndicatorDraft[]>(() => indicatorDraftsFromConfig(config));
  const [ruleDrafts, setRuleDrafts] = useState<RuleDraft[]>(() => ruleDraftsFromConfig(config));
  const [gradeDrafts, setGradeDrafts] = useState<GradeRuleDraft[]>(() => gradeDraftsFromConfig(config));
  const [valuesText, setValuesText] = useState(defaultValuesText);
  const [batchCasesText, setBatchCasesText] = useState(defaultBatchCasesText);
  const batchCasesTextRef = useRef(defaultBatchCasesText());
  const [previewing, setPreviewing] = useState(false);
  const [batching, setBatching] = useState(false);
  const [saving, setSaving] = useState(false);
  const [previewResult, setPreviewResult] = useState<WeightedScoringPreviewResult | null>(null);
  const [previewResultSnapshot, setPreviewResultSnapshot] = useState("");
  const [batchResult, setBatchResult] = useState<WeightedScoringPreviewBatchResult | null>(null);
  const [batchResultSnapshot, setBatchResultSnapshot] = useState("");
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
  const previewPayloadSnapshotRef = useRef("");
  const batchPayloadSnapshotRef = useRef("");
  const batchCaseStorageKey = `${BATCH_CASE_STORAGE_KEY_PREFIX}:${skillId}:v1`;

  useEffect(() => {
    setSourceDrafts(sourceDraftsFromConfig(config));
    setIndicatorDrafts(indicatorDraftsFromConfig(config));
    setRuleDrafts(ruleDraftsFromConfig(config));
    setGradeDrafts(gradeDraftsFromConfig(config));
    setPreviewResult(null);
    setPreviewResultSnapshot("");
    setBatchResult(null);
    setBatchResultSnapshot("");
    setReleaseNote("");
  }, [config, version?.skill_version_id]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const stored = window.localStorage.getItem(batchCaseStorageKey);
    const nextText = stored || defaultBatchCasesText();
    setBatchCasesText(nextText);
  }, [batchCaseStorageKey]);

  useEffect(() => {
    batchCasesTextRef.current = batchCasesText;
  }, [batchCasesText]);

  const refreshRegressionSuites = useCallback(async () => {
    const requestId = regressionSuitesRequestRef.current + 1;
    regressionSuitesRequestRef.current = requestId;
    setRegressionSuitesStatus("loading");
    try {
      const suites = await listSkillRegressionSuites(skillId, "weighted_scoring");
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

  const parsedValues = useMemo(() => parseValues(valuesText), [valuesText]);
  const parsedBatchCases = useMemo(() => parseBatchCases(batchCasesText), [batchCasesText]);
  const editPayload = useMemo<SaveWeightedScoringVersionPayload | null>(() => {
    if (!version?.skill_version_id || !config) return null;
    return buildEditPayload(version.skill_version_id, sourceDrafts, indicatorDrafts, ruleDrafts, gradeDrafts);
  }, [config, gradeDrafts, indicatorDrafts, ruleDrafts, sourceDrafts, version?.skill_version_id]);
  const baselinePayload = useMemo<SaveWeightedScoringVersionPayload | null>(() => {
    if (!version?.skill_version_id || !config) return null;
    return buildEditPayload(
      version.skill_version_id,
      sourceDraftsFromConfig(config),
      indicatorDraftsFromConfig(config),
      ruleDraftsFromConfig(config),
      gradeDraftsFromConfig(config),
    );
  }, [config, version?.skill_version_id]);
  const validationErrors = useMemo(
    () => validateDrafts(sourceDrafts, indicatorDrafts, ruleDrafts, gradeDrafts, Number.isFinite(maxScore) ? maxScore : 100),
    [gradeDrafts, indicatorDrafts, maxScore, ruleDrafts, sourceDrafts],
  );
  const hasValidationErrors = validationErrors.length > 0;
  const isDirty = Boolean(editPayload && baselinePayload && payloadSnapshot(editPayload) !== payloadSnapshot(baselinePayload));
  const previewPayload = useMemo(() => {
    if (!editPayload || parsedValues.error) return null;
    const { release_note, publish, ...editable } = editPayload;
    void release_note;
    void publish;
    return { ...editable, values: parsedValues.values };
  }, [editPayload, parsedValues.error, parsedValues.values]);
  const batchPayload = useMemo(() => {
    if (!editPayload || parsedBatchCases.error) return null;
    const { release_note, publish, ...editable } = editPayload;
    void release_note;
    void publish;
    return { ...editable, cases: parsedBatchCases.cases };
  }, [editPayload, parsedBatchCases]);
  const previewPayloadSnapshot = useMemo(
    () => (previewPayload ? payloadSnapshot(previewPayload) : `invalid:${version?.skill_version_id || ""}:${valuesText}`),
    [previewPayload, valuesText, version?.skill_version_id],
  );
  const batchPayloadSnapshot = useMemo(
    () => (batchPayload ? payloadSnapshot(batchPayload) : `invalid:${version?.skill_version_id || ""}:${batchCasesText}`),
    [batchCasesText, batchPayload, version?.skill_version_id],
  );
  const previewStale = Boolean(previewResult && previewResultSnapshot && previewPayloadSnapshot !== previewResultSnapshot);
  const batchStale = Boolean(batchResult && batchResultSnapshot && batchPayloadSnapshot !== batchResultSnapshot);
  const draftChangeSummary = useMemo(() => summarizeWeightedChanges(editPayload, baselinePayload), [baselinePayload, editPayload]);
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

  useEffect(() => {
    previewPayloadSnapshotRef.current = previewPayloadSnapshot;
  }, [previewPayloadSnapshot]);

  useEffect(() => {
    batchPayloadSnapshotRef.current = batchPayloadSnapshot;
  }, [batchPayloadSnapshot]);

  const resetDrafts = useCallback(() => {
    setSourceDrafts(sourceDraftsFromConfig(config));
    setIndicatorDrafts(indicatorDraftsFromConfig(config));
    setRuleDrafts(ruleDraftsFromConfig(config));
    setGradeDrafts(gradeDraftsFromConfig(config));
    showToast?.("success", "已恢复当前版本评分配置");
  }, [config, showToast]);

  const handlePreview = useCallback(async () => {
    if (!previewPayload || parsedValues.error) {
      showToast?.("error", parsedValues.error || "缺少版本信息");
      return;
    }
    if (hasValidationErrors) {
      showToast?.("error", "请先修正评分配置错误");
      return;
    }
    const requestSnapshot = previewPayloadSnapshot;
    setPreviewing(true);
    try {
      const result = await previewWeightedScoring(skillId, previewPayload);
      if (previewPayloadSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "评分配置或结构化输入已变化，请重新运行评分预览。");
        return;
      }
      setPreviewResult(result);
      setPreviewResultSnapshot(requestSnapshot);
      const score = displayText(result.summary?.total_score, "0");
      const grade = displayText(result.summary?.grade, "未分级");
      showToast?.(result.degraded_reason ? "error" : "success", `评分预览完成：${score}，${grade}`);
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "评分预览失败");
    } finally {
      setPreviewing(false);
    }
  }, [hasValidationErrors, parsedValues.error, previewPayload, previewPayloadSnapshot, showToast, skillId]);

  const handleBatchPreview = useCallback(async () => {
    if (!batchPayload || parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error || "批量病例无效");
      return;
    }
    if (hasValidationErrors) {
      showToast?.("error", "请先修正评分配置错误");
      return;
    }
    const requestSnapshot = batchPayloadSnapshot;
    setBatching(true);
    try {
      const result = await previewWeightedScoringBatch(skillId, batchPayload);
      if (batchPayloadSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "评分配置或批量病例已变化，请重新运行批量验证。");
        return;
      }
      setBatchResult(result);
      setBatchResultSnapshot(requestSnapshot);
      if (result.failed > 0) {
        showToast?.("error", `批量验证完成：${result.failed}/${result.total} 未通过`);
      } else if ((result.skipped ?? 0) === result.total) {
        showToast?.("error", `批量验证完成：${result.total} 个病例均未设置 expected`);
      } else {
        showToast?.("success", `批量验证完成：${result.passed}/${result.total} 通过`);
      }
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "批量验证失败");
    } finally {
      setBatching(false);
    }
  }, [batchPayload, batchPayloadSnapshot, hasValidationErrors, parsedBatchCases.error, showToast, skillId]);

  const handleSave = useCallback(async () => {
    if (!editPayload || !version) return;
    if (hasValidationErrors) {
      showToast?.("error", "请先修正评分配置错误");
      return;
    }
    if (!isDirty) {
      showToast?.("error", "评分配置没有变化");
      return;
    }
    if (!regressionGatePassed) {
      showToast?.("error", regressionGateMessage);
      return;
    }
    setSaving(true);
    try {
      const automaticReleaseNote = weightedReleaseNote(draftChangeSummary);
      const result = await saveWeightedScoringVersion(skillId, {
        ...editPayload,
        release_note: buildReleaseNote(releaseNote, automaticReleaseNote),
        ...(selectedSuiteId ? { regression_suite_id: selectedSuiteId } : {}),
      });
      setDiffLoading(true);
      try {
        setLastVersionDiff(await getArchetypeVersionDiff(skillId, editPayload.base_version_id, result.version_id));
      } catch {
        setLastVersionDiff(null);
        showToast?.("error", "版本已保存，但差异摘要读取失败");
      } finally {
        setDiffLoading(false);
      }
      showToast?.("success", `加权评分已保存为新版本: ${result.version_id.slice(0, 8)}`);
      await onSaved?.(result.version_id);
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "加权评分保存失败");
    } finally {
      setSaving(false);
    }
  }, [
    draftChangeSummary,
    editPayload,
    hasValidationErrors,
    isDirty,
    onSaved,
    regressionGateMessage,
    regressionGatePassed,
    releaseNote,
    selectedSuiteId,
    showToast,
    skillId,
    version,
  ]);

  const saveBatchCasesLocal = useCallback(() => {
    if (parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error);
      return;
    }
    window.localStorage.setItem(batchCaseStorageKey, batchCasesText);
    showToast?.("success", "批量验证用例已保存到本机");
  }, [batchCaseStorageKey, batchCasesText, parsedBatchCases.error, showToast]);

  const handleOpenRegressionSuiteDialog = useCallback(() => {
    if (parsedBatchCases.error) {
      showToast?.("error", parsedBatchCases.error);
      return;
    }
    const mode = selectedSuite ? "update" : "create";
    setSuiteDialogMode(mode);
    setSuiteDialogName(selectedSuite?.suite_name || `加权评分回归集 ${new Date().toISOString().slice(0, 10)}`);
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
      const cases = parsedBatchCases.cases as Array<Record<string, unknown>>;
      const suite =
        suiteDialogMode === "update" && selectedSuite
          ? await updateSkillRegressionSuite(skillId, selectedSuite.suite_id, {
              suite_name: suiteName,
              cases,
              is_default: suiteDialogDefault,
            })
          : await createSkillRegressionSuite(skillId, {
              suite_name: suiteName,
              archetype: "weighted_scoring",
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

  const resetBatchCases = useCallback(() => {
    setBatchCasesText(defaultBatchCasesText());
    window.localStorage.removeItem(batchCaseStorageKey);
    showToast?.("success", "已恢复内置 smoke cases");
  }, [batchCaseStorageKey, showToast]);

  if (!config || !version) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">加权评分</CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">当前版本不是 weighted_scoring archetype。</CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-3">
          <CardTitle className="text-sm">加权评分</CardTitle>
          <div className="flex items-center gap-2">
            <Badge variant={isDirty ? "warning" : "secondary"}>{isDirty ? "有草稿修改" : "已同步"}</Badge>
            <Badge variant="secondary">Phase 4b/4c-lite</Badge>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
          受限编辑器只允许修改字段名称、指标名称、权重、分值和等级阈值；批量验证与预览不保存、不写 review_artifact。
        </div>

        <section className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            className="h-8"
            disabled={saving || hasValidationErrors || !isDirty || !regressionGatePassed}
            title={hasValidationErrors ? validationErrors[0] : !regressionGatePassed ? regressionGateMessage : undefined}
            onClick={handleSave}
          >
            {saving ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Save className="mr-1 h-3.5 w-3.5" />}
            保存评分版本
          </Button>
          <Button size="sm" variant="outline" className="h-8" disabled={saving} onClick={resetDrafts}>
            <RotateCcw className="mr-1 h-3.5 w-3.5" />
            恢复当前版本
          </Button>
          {validationErrors.length ? <span className="text-xs text-destructive">{validationErrors[0]}</span> : null}
        </section>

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
            placeholder="例如：调整指南推荐分值边界；保留自动差异摘要作为附注"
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

        <section className="grid gap-4 xl:grid-cols-2">
          <div className="space-y-3">
            <h3 className="text-sm font-medium">数据字段</h3>
            <div className="max-h-64 overflow-auto rounded-md border border-border">
              {sourceDrafts.map((source, index) => (
                <div key={source.source_id} className="grid gap-2 border-b border-border px-3 py-2 text-xs last:border-b-0">
                  <div className="text-muted-foreground">{source.source_id}</div>
                  <Input
                    value={source.label}
                    className="h-8 text-xs"
                    onChange={(event) =>
                      setSourceDrafts((items) =>
                        items.map((item, itemIndex) =>
                          itemIndex === index ? { ...item, label: event.target.value } : item,
                        ),
                      )
                    }
                  />
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-3">
            <h3 className="text-sm font-medium">指标与权重</h3>
            <div className="max-h-64 overflow-auto rounded-md border border-border">
              {indicatorDrafts.map((indicator, index) => (
                <div
                  key={indicator.id}
                  className="grid gap-2 border-b border-border px-3 py-2 text-xs last:border-b-0"
                  style={{ paddingLeft: `${12 + indicator.depth * 16}px` }}
                >
                  <div className="text-muted-foreground">{indicator.id}</div>
                  <div className="grid gap-2 sm:grid-cols-[1fr_96px]">
                    <Input
                      value={indicator.label}
                      className="h-8 text-xs"
                      onChange={(event) =>
                        setIndicatorDrafts((items) =>
                          items.map((item, itemIndex) =>
                            itemIndex === index ? { ...item, label: event.target.value } : item,
                          ),
                        )
                      }
                    />
                    <Input
                      value={indicator.weight}
                      disabled={!indicator.isLeaf}
                      className="h-8 text-xs"
                      onChange={(event) =>
                        setIndicatorDrafts((items) =>
                          items.map((item, itemIndex) =>
                            itemIndex === index ? { ...item, weight: event.target.value } : item,
                          ),
                        )
                      }
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="space-y-3">
          <h3 className="text-sm font-medium">评分规则</h3>
          <div className="max-h-80 overflow-auto rounded-md border border-border">
            {ruleDrafts.map((rule, ruleIndex) => (
              <div key={rule.indicator_id} className="space-y-2 border-b border-border px-3 py-2 text-xs last:border-b-0">
                <div className="font-medium">{rule.label}</div>
                {rule.type === "rubric" ? (
                  <div className="space-y-2">
                    {rule.levels.map((level, levelIndex) => (
                      <div key={`${rule.indicator_id}-${levelIndex}`} className="grid gap-2 sm:grid-cols-[1fr_96px]">
                        <Input
                          value={level.label}
                          className="h-8 text-xs"
                          onChange={(event) =>
                            setRuleDrafts((items) =>
                              items.map((item, itemIndex) =>
                                itemIndex === ruleIndex
                                  ? {
                                      ...item,
                                      levels: item.levels.map((inner, innerIndex) =>
                                        innerIndex === levelIndex ? { ...inner, label: event.target.value } : inner,
                                      ),
                                    }
                                  : item,
                              ),
                            )
                          }
                        />
                        <Input
                          value={level.points}
                          className="h-8 text-xs"
                          onChange={(event) =>
                            setRuleDrafts((items) =>
                              items.map((item, itemIndex) =>
                                itemIndex === ruleIndex
                                  ? {
                                      ...item,
                                      levels: item.levels.map((inner, innerIndex) =>
                                        innerIndex === levelIndex ? { ...inner, points: event.target.value } : inner,
                                      ),
                                    }
                                  : item,
                              ),
                            )
                          }
                        />
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="space-y-2">
                    {rule.rules.map((item, conditionIndex) => (
                      <div key={`${rule.indicator_id}-${item.index}`} className="grid grid-cols-[1fr_96px] items-center gap-2">
                        <span className="text-muted-foreground">条件 {conditionIndex + 1}</span>
                        <Input
                          value={item.points}
                          className="h-8 text-xs"
                          onChange={(event) =>
                            setRuleDrafts((items) =>
                              items.map((draft, draftIndex) =>
                                draftIndex === ruleIndex
                                  ? {
                                      ...draft,
                                      rules: draft.rules.map((inner, innerIndex) =>
                                        innerIndex === conditionIndex ? { ...inner, points: event.target.value } : inner,
                                      ),
                                    }
                                  : draft,
                              ),
                            )
                          }
                        />
                      </div>
                    ))}
                    <div className="grid grid-cols-[1fr_96px] items-center gap-2">
                      <span className="text-muted-foreground">默认分</span>
                      <Input
                        value={rule.default_points}
                        className="h-8 text-xs"
                        onChange={(event) =>
                          setRuleDrafts((items) =>
                            items.map((item, itemIndex) =>
                              itemIndex === ruleIndex ? { ...item, default_points: event.target.value } : item,
                            ),
                          )
                        }
                      />
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        </section>

        <section className="space-y-3">
          <h3 className="text-sm font-medium">等级阈值</h3>
          <div className="grid gap-2 md:grid-cols-3">
            {gradeDrafts.map((item, index) => (
              <div key={item.index} className="space-y-2 rounded-md border border-border px-3 py-2 text-xs">
                <Input
                  value={item.grade}
                  className="h-8 text-xs"
                  onChange={(event) =>
                    setGradeDrafts((items) =>
                      items.map((draft, draftIndex) =>
                        draftIndex === index ? { ...draft, grade: event.target.value } : draft,
                      ),
                    )
                  }
                />
                <div className="grid grid-cols-2 gap-2">
                  <Input
                    placeholder="gte"
                    value={item.gte}
                    className="h-8 text-xs"
                    onChange={(event) =>
                      setGradeDrafts((items) =>
                        items.map((draft, draftIndex) =>
                          draftIndex === index ? { ...draft, gte: event.target.value, lt: "" } : draft,
                        ),
                      )
                    }
                  />
                  <Input
                    placeholder="lt"
                    value={item.lt}
                    className="h-8 text-xs"
                    onChange={(event) =>
                      setGradeDrafts((items) =>
                        items.map((draft, draftIndex) =>
                          draftIndex === index ? { ...draft, lt: event.target.value, gte: "" } : draft,
                        ),
                      )
                    }
                  />
                </div>
              </div>
            ))}
          </div>
        </section>

        <Separator />

        <section className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-sm font-medium">单例预览</h3>
            <Button
              size="sm"
              className="h-8"
              disabled={previewing || hasValidationErrors || Boolean(parsedValues.error)}
              onClick={handlePreview}
              title={parsedValues.error || validationErrors[0] || undefined}
            >
              {previewing ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <PlayCircle className="mr-1 h-3.5 w-3.5" />}
              运行评分预览
            </Button>
          </div>
          <Textarea rows={8} value={valuesText} className="font-mono text-xs" onChange={(event) => setValuesText(event.target.value)} />
          {parsedValues.error ? <p className="text-xs text-destructive">{parsedValues.error}</p> : null}
        </section>

        {previewResult ? (
          <section className="space-y-3 rounded-md border border-border p-3">
            {previewStale ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                评分配置或输入已变化，当前显示的是上一次预览结果。
              </div>
            ) : null}
            <div className="grid gap-2 md:grid-cols-3">
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">总分</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.total_score)}</div>
              </div>
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">等级</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.grade)}</div>
              </div>
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">完整性</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.completeness)}</div>
              </div>
            </div>
            {(previewResult.warnings ?? []).length ? (
              <div className="flex flex-wrap gap-2">
                {(previewResult.warnings ?? []).map((warning, index) => (
                  <Badge key={index} variant="warning">
                    {warningCodeText(warning.code)}
                  </Badge>
                ))}
              </div>
            ) : null}
            <div className="max-h-48 overflow-auto rounded-md border border-border">
              <table className="w-full text-xs">
                <thead className="bg-muted/60 text-muted-foreground">
                  <tr>
                    <th className="px-2 py-1 text-left">指标</th>
                    <th className="px-2 py-1 text-left">权重</th>
                    <th className="px-2 py-1 text-left">规则得分</th>
                    <th className="px-2 py-1 text-left">折算</th>
                    <th className="px-2 py-1 text-left">依据</th>
                  </tr>
                </thead>
                <tbody>
                  {(previewResult.indicator_scores ?? []).map((row, index) => (
                    <tr key={index} className="border-t border-border">
                      <td className="px-2 py-1">
                        <div>{displayText(row.indicator)}</div>
                        {row.indicator_id ? <div className="mt-0.5 text-[11px] text-muted-foreground">{displayText(row.indicator_id)}</div> : null}
                      </td>
                      <td className="px-2 py-1">{displayText(row.weight)}</td>
                      <td className="px-2 py-1">{displayText(row.points)}</td>
                      <td className="px-2 py-1">{displayText(row.weighted_score)}</td>
                      <td className="px-2 py-1">{displayText(row.basis)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}

        <Separator />

        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-medium">批量验证</h3>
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
              <Button size="sm" variant="outline" className="h-8" onClick={saveBatchCasesLocal}>
                <Save className="mr-1 h-3.5 w-3.5" />
                保存用例集
              </Button>
              <Button size="sm" variant="outline" className="h-8" onClick={resetBatchCases}>
                <RotateCcw className="mr-1 h-3.5 w-3.5" />
                恢复内置
              </Button>
              <Button
                size="sm"
                className="h-8"
                disabled={batching || hasValidationErrors || Boolean(parsedBatchCases.error)}
                onClick={handleBatchPreview}
                title={parsedBatchCases.error || validationErrors[0] || undefined}
              >
                {batching ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <PlayCircle className="mr-1 h-3.5 w-3.5" />}
                运行批量验证
              </Button>
            </div>
          </div>
          <Textarea rows={12} value={batchCasesText} className="font-mono text-xs" onChange={(event) => setBatchCasesText(event.target.value)} />
          {parsedBatchCases.error ? <p className="text-xs text-destructive">{parsedBatchCases.error}</p> : null}
          <p className={`text-xs ${regressionGatePassed ? "text-emerald-700" : regressionGateRequired ? "text-destructive" : "text-muted-foreground"}`}>
            {regressionGateMessage}
          </p>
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
                  <Label htmlFor="weighted-scoring-suite-name">回归集名称</Label>
                  <Input
                    id="weighted-scoring-suite-name"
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
        </section>

        {batchResult ? (
          <section className="space-y-3 rounded-md border border-border p-3">
            {batchStale ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                评分配置或用例集已变化，当前显示的是上一次批量验证结果。
              </div>
            ) : null}
            <div className="grid gap-2 md:grid-cols-4">
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">总数</div>
                <div className="mt-1 text-base font-semibold">{batchResult.total}</div>
              </div>
              <div className="rounded-md bg-success-bg/60 p-2 text-xs">
                <div className="text-muted-foreground">通过</div>
                <div className="mt-1 text-base font-semibold">{batchResult.passed}</div>
              </div>
              <div className="rounded-md bg-danger-bg/60 p-2 text-xs">
                <div className="text-muted-foreground">失败</div>
                <div className="mt-1 text-base font-semibold">{batchResult.failed}</div>
              </div>
              <div className="rounded-md bg-warning-bg/60 p-2 text-xs">
                <div className="text-muted-foreground">跳过</div>
                <div className="mt-1 text-base font-semibold">{batchResult.skipped ?? 0}</div>
              </div>
            </div>
            <div className="space-y-2">
              {batchResult.results.map((item) => (
                <details key={`${item.index}-${item.name}`} className="rounded-md border border-border px-3 py-2 text-xs">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-2">
                    <span className="font-medium">{item.name}</span>
                    <span className="flex items-center gap-2">
                      {item.status === "passed" ? <CheckCircle2 className="h-3.5 w-3.5 text-success-fg" /> : null}
                      {item.status === "failed" ? <XCircle className="h-3.5 w-3.5 text-danger-fg" /> : null}
                      <Badge variant={item.status === "passed" ? "success" : item.status === "failed" ? "danger" : "warning"}>
                        {item.status === "passed" ? "PASS" : item.status === "failed" ? "FAIL" : "SKIP"}
                      </Badge>
                    </span>
                  </summary>
                  <div className="mt-3 space-y-2">
                    <div className="grid gap-2 md:grid-cols-3">
                      <div>总分：{displayText(item.summary?.total_score)}</div>
                      <div>等级：{displayText(item.summary?.grade)}</div>
                      <div>完整性：{displayText(item.summary?.completeness)}</div>
                    </div>
                    {(item.warnings ?? []).length ? (
                      <div className="flex flex-wrap gap-2">
                        {(item.warnings ?? []).map((warning, index) => (
                          <Badge key={index} variant="warning">
                            {warningCodeText(warning.code)}
                          </Badge>
                        ))}
                      </div>
                    ) : null}
                    {(item.failures ?? []).length ? (
                      <pre className="max-h-32 overflow-auto rounded-md bg-muted p-2 text-[11px]">
                        {JSON.stringify(item.failures, null, 2)}
                      </pre>
                    ) : null}
                  </div>
                </details>
              ))}
            </div>
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}
