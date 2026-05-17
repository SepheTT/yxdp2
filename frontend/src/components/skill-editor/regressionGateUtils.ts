import type { ArchetypeVersionDiff, SkillRegressionSuite } from "@/lib/api";

export type RegressionGateBatchResult = {
  total: number;
  passed: number;
  failed: number;
};

export type RegressionGateEvaluation = {
  required: boolean;
  passed: boolean;
  message: string;
};

export type RegressionSuiteLoadStatus = "loading" | "loaded" | "error";

export function buildReleaseNote(manualReleaseNote: string, automaticReleaseNote: string): string {
  const manual = manualReleaseNote.trim();
  return manual ? `${manual}\n${automaticReleaseNote}` : automaticReleaseNote;
}

export function evaluateRegressionGate({
  suiteLoadStatus = "loaded",
  suiteCount,
  selectedSuiteLoaded,
  batchResult,
  batchStale,
  batchResultSnapshot,
  batchPayloadSnapshot,
}: {
  suiteLoadStatus?: RegressionSuiteLoadStatus;
  suiteCount: number;
  selectedSuiteLoaded: boolean;
  batchResult: RegressionGateBatchResult | null;
  batchStale: boolean;
  batchResultSnapshot: string;
  batchPayloadSnapshot: string;
}): RegressionGateEvaluation {
  if (suiteLoadStatus === "error") {
    return { required: true, passed: false, message: "无法读取服务端回归集，请刷新后重试。" };
  }
  if (suiteLoadStatus === "loading") {
    return { required: true, passed: false, message: "正在读取服务端回归集..." };
  }
  const required = suiteCount > 0;
  if (!required) {
    return { required, passed: true, message: "暂无服务端回归集，保存不强制门禁。" };
  }
  const passed = Boolean(
    selectedSuiteLoaded &&
      batchResult &&
      !batchStale &&
      batchResultSnapshot === batchPayloadSnapshot &&
      batchResult.failed === 0 &&
      batchResult.passed > 0,
  );
  return {
    required,
    passed,
    message: passed
      ? `回归门禁已通过：${batchResult?.passed}/${batchResult?.total} 通过。`
      : "保存前需加载一个已保存回归集，并用当前草稿运行到 0 失败。",
  };
}

export function loadedSuiteStatusText(
  suite: SkillRegressionSuite,
  selectedSuiteId: string,
  selectedSuiteLoaded: boolean,
): string {
  if (suite.suite_id !== selectedSuiteId) {
    return "未加载";
  }
  return selectedSuiteLoaded ? "已加载" : "已修改";
}

export function sortRegressionSuites(suites: SkillRegressionSuite[]): SkillRegressionSuite[] {
  return [...suites].sort((left, right) => {
    if (Boolean(left.is_default) !== Boolean(right.is_default)) {
      return left.is_default ? -1 : 1;
    }
    const leftTime = Date.parse(left.updated_at || "");
    const rightTime = Date.parse(right.updated_at || "");
    if (!Number.isNaN(leftTime) || !Number.isNaN(rightTime)) {
      return (Number.isNaN(rightTime) ? 0 : rightTime) - (Number.isNaN(leftTime) ? 0 : leftTime);
    }
    return String(left.suite_name || "").localeCompare(String(right.suite_name || ""), "zh-CN");
  });
}

export function chooseRegressionSuiteToLoad(
  suites: SkillRegressionSuite[],
  currentSuiteId: string,
): SkillRegressionSuite | null {
  if (currentSuiteId) {
    return suites.find((suite) => suite.suite_id === currentSuiteId) || null;
  }
  return suites.find((suite) => suite.is_default) || null;
}

export function shouldReplaceBatchCasesOnSuiteSwitch({
  currentSuiteId,
  hasLocalBatchCasesEdit = false,
  selectedSuiteLoaded,
}: {
  currentSuiteId: string;
  hasLocalBatchCasesEdit?: boolean;
  selectedSuiteLoaded: boolean;
}): boolean {
  if (!currentSuiteId) {
    return !hasLocalBatchCasesEdit;
  }
  return selectedSuiteLoaded;
}

export function shouldConfirmRegressionSuiteOverwrite({
  mode,
  hasSelectedSuite,
  selectedSuiteLoaded,
}: {
  mode: "create" | "update";
  hasSelectedSuite: boolean;
  selectedSuiteLoaded: boolean;
}): boolean {
  return mode === "update" && hasSelectedSuite && !selectedSuiteLoaded;
}

export function shouldClearDeletedRegressionSuiteSelection({
  currentSuiteId,
  deletedSuiteId,
}: {
  currentSuiteId: string;
  deletedSuiteId: string;
}): boolean {
  return currentSuiteId === deletedSuiteId;
}

export type RegressionSuiteAutoLoadPlan = {
  suiteToLoad: SkillRegressionSuite | null;
  shouldClearSelection: boolean;
  shouldChangeSelection: boolean;
  shouldReplaceBatchCases: boolean;
  shouldPreserveBatchCases: boolean;
};

export function planRegressionSuiteAutoLoad({
  suites,
  currentSuiteId,
  hasLocalBatchCasesEdit = false,
  selectedSuiteLoaded,
}: {
  suites: SkillRegressionSuite[];
  currentSuiteId: string;
  hasLocalBatchCasesEdit?: boolean;
  selectedSuiteLoaded: boolean;
}): RegressionSuiteAutoLoadPlan {
  const suiteToLoad = chooseRegressionSuiteToLoad(suites, currentSuiteId) || chooseRegressionSuiteToLoad(suites, "");
  if (!suiteToLoad) {
    return {
      suiteToLoad: null,
      shouldClearSelection: Boolean(currentSuiteId),
      shouldChangeSelection: false,
      shouldReplaceBatchCases: false,
      shouldPreserveBatchCases: Boolean(currentSuiteId) && hasLocalBatchCasesEdit,
    };
  }
  const shouldChangeSelection = suiteToLoad.suite_id !== currentSuiteId;
  const shouldReplaceBatchCases =
    shouldChangeSelection &&
    shouldReplaceBatchCasesOnSuiteSwitch({
      currentSuiteId,
      hasLocalBatchCasesEdit,
      selectedSuiteLoaded,
    });
  return {
    suiteToLoad,
    shouldClearSelection: false,
    shouldChangeSelection,
    shouldReplaceBatchCases,
    shouldPreserveBatchCases: shouldChangeSelection && !shouldReplaceBatchCases,
  };
}

export function mergeRegressionSuiteList(
  suites: SkillRegressionSuite[],
  suite: SkillRegressionSuite,
): SkillRegressionSuite[] {
  const remaining = suites
    .filter((item) => item.suite_id !== suite.suite_id)
    .map((item) => (suite.is_default ? { ...item, is_default: false } : item));
  return sortRegressionSuites([suite, ...remaining]);
}

export function formatSuiteUpdatedAt(value?: string): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function groupDiffChanges(diff: ArchetypeVersionDiff | null): Record<"added" | "removed" | "changed", ArchetypeVersionDiff["changes"]> {
  const grouped: Record<"added" | "removed" | "changed", ArchetypeVersionDiff["changes"]> = {
    added: [],
    removed: [],
    changed: [],
  };
  for (const change of diff?.changes || []) {
    if (change.kind === "added" || change.kind === "removed") {
      grouped[change.kind].push(change);
    } else {
      grouped.changed.push(change);
    }
  }
  return grouped;
}

export function diffKindLabel(kind: "added" | "removed" | "changed"): string {
  if (kind === "added") return "新增";
  if (kind === "removed") return "删除";
  return "修改";
}
