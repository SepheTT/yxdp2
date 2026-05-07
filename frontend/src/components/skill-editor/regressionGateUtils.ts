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
