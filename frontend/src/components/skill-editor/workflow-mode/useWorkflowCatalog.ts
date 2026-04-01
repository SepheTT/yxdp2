"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent as ReactDragEvent } from "react";
import { listAvailableSkillsForWorkflow, type WorkflowAvailableSkill } from "@/lib/api";
import type { WorkflowCatalogScope, WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import type {
  CatalogUsageFilter,
  CatalogVisibilityFilter,
  DraggedCatalogSkill,
  WorkflowInsertTarget,
} from "./workflow-editor-types";

type UseWorkflowCatalogOptions = {
  catalogScope: WorkflowCatalogScope;
  conditionDraft: WorkflowConditionDraft | null;
  allDraftSteps: WorkflowStepDraft[];
  onAddMainStep: (seed?: Partial<WorkflowStepDraft>) => void;
  onAddBranchStep: (branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => void;
  onError: (message: string) => void;
};

type UseWorkflowCatalogResult = {
  catalogLoading: boolean;
  availableSkills: WorkflowAvailableSkill[];
  catalogQuery: string;
  setCatalogQuery: (value: string) => void;
  catalogVisibilityFilter: CatalogVisibilityFilter;
  setCatalogVisibilityFilter: (value: CatalogVisibilityFilter) => void;
  catalogUsageFilter: CatalogUsageFilter;
  setCatalogUsageFilter: (value: CatalogUsageFilter) => void;
  catalogInsertTarget: WorkflowInsertTarget;
  setCatalogInsertTarget: (value: WorkflowInsertTarget) => void;
  filteredCatalog: WorkflowAvailableSkill[];
  catalogCounts: {
    all: number;
    user: number;
    system: number;
  };
  catalogUsageCounts: {
    all: number;
    used: number;
    unused: number;
  };
  usedSkillCounts: Record<string, number>;
  draggedCatalogSkill: DraggedCatalogSkill | null;
  beginCatalogDrag: (event: ReactDragEvent<HTMLElement>, item: WorkflowAvailableSkill) => void;
  endCatalogDrag: () => void;
  addCatalogSkill: (item: WorkflowAvailableSkill) => void;
  effectiveCatalogInsertTarget: WorkflowInsertTarget;
  catalogTargetLabel: string;
  resetCatalogFilters: () => void;
};

export function useWorkflowCatalog({
  catalogScope,
  conditionDraft,
  allDraftSteps,
  onAddMainStep,
  onAddBranchStep,
  onError,
}: UseWorkflowCatalogOptions): UseWorkflowCatalogResult {
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogQuery, setCatalogQuery] = useState("");
  const [catalogVisibilityFilter, setCatalogVisibilityFilter] = useState<CatalogVisibilityFilter>("all");
  const [catalogUsageFilter, setCatalogUsageFilter] = useState<CatalogUsageFilter>("all");
  const [catalogInsertTarget, setCatalogInsertTarget] = useState<WorkflowInsertTarget>("main");
  const [availableSkills, setAvailableSkills] = useState<WorkflowAvailableSkill[]>([]);
  const [draggedCatalogSkill, setDraggedCatalogSkill] = useState<DraggedCatalogSkill | null>(null);
  const onErrorRef = useRef(onError);

  useEffect(() => {
    onErrorRef.current = onError;
  }, [onError]);

  const usedSkillCounts = useMemo(
    () => allDraftSteps.reduce<Record<string, number>>((acc, step) => {
      const skillId = step.skillId.trim();
      if (!skillId) {
        return acc;
      }
      acc[skillId] = (acc[skillId] ?? 0) + 1;
      return acc;
    }, {}),
    [allDraftSteps],
  );

  const catalogCounts = useMemo(
    () => ({
      all: availableSkills.length,
      user: availableSkills.filter((item) => item.visibility_scope !== "system").length,
      system: availableSkills.filter((item) => item.visibility_scope === "system").length,
    }),
    [availableSkills],
  );

  const catalogUsageCounts = useMemo(
    () => ({
      all: availableSkills.length,
      used: availableSkills.filter((item) => Boolean(usedSkillCounts[item.skill_id])).length,
      unused: availableSkills.filter((item) => !usedSkillCounts[item.skill_id]).length,
    }),
    [availableSkills, usedSkillCounts],
  );

  const filteredCatalog = useMemo(
    () => availableSkills.filter((item) => {
      const query = catalogQuery.trim().toLowerCase();
      const matchesVisibility = catalogVisibilityFilter === "all"
        ? true
        : catalogVisibilityFilter === "system"
          ? item.visibility_scope === "system"
          : item.visibility_scope !== "system";
      if (!matchesVisibility) return false;
      const matchesUsage = catalogUsageFilter === "all"
        ? true
        : catalogUsageFilter === "used"
          ? Boolean(usedSkillCounts[item.skill_id])
          : !usedSkillCounts[item.skill_id];
      if (!matchesUsage) return false;
      if (!query) return true;
      return (
        item.skill_name.toLowerCase().includes(query)
        || item.skill_code.toLowerCase().includes(query)
        || (item.clinical_intent ?? "").toLowerCase().includes(query)
      );
    }),
    [availableSkills, catalogQuery, catalogUsageFilter, catalogVisibilityFilter, usedSkillCounts],
  );

  const effectiveCatalogInsertTarget: WorkflowInsertTarget = conditionDraft ? catalogInsertTarget : "main";
  const catalogTargetLabel = effectiveCatalogInsertTarget === "main"
    ? "主流程"
    : effectiveCatalogInsertTarget === "yes"
      ? "YES 分支"
      : "NO 分支";

  const loadCatalog = useCallback(async () => {
    setCatalogLoading(true);
    try {
      setAvailableSkills(await listAvailableSkillsForWorkflow(catalogScope));
    } catch (err) {
      setAvailableSkills([]);
      onErrorRef.current(err instanceof Error ? err.message : "加载可编排技能失败");
    } finally {
      setCatalogLoading(false);
    }
  }, [catalogScope]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  useEffect(() => {
    if (!conditionDraft && catalogInsertTarget !== "main") {
      setCatalogInsertTarget("main");
    }
  }, [catalogInsertTarget, conditionDraft]);

  const addCatalogSkill = useCallback((item: WorkflowAvailableSkill) => {
    const seed = {
      skillId: item.skill_id,
      skillName: item.skill_name,
    };

    if (effectiveCatalogInsertTarget === "yes" || effectiveCatalogInsertTarget === "no") {
      onAddBranchStep(effectiveCatalogInsertTarget, seed);
      return;
    }

    onAddMainStep(seed);
  }, [effectiveCatalogInsertTarget, onAddBranchStep, onAddMainStep]);

  const beginCatalogDrag = useCallback((event: ReactDragEvent<HTMLElement>, item: WorkflowAvailableSkill) => {
    event.dataTransfer.effectAllowed = "copy";
    event.dataTransfer.setData("text/plain", item.skill_id);
    setDraggedCatalogSkill({
      skillId: item.skill_id,
      skillName: item.skill_name,
    });
  }, []);

  const endCatalogDrag = useCallback(() => {
    setDraggedCatalogSkill(null);
  }, []);

  const resetCatalogFilters = useCallback(() => {
    setCatalogQuery("");
    setCatalogVisibilityFilter("all");
    setCatalogUsageFilter("all");
  }, []);

  return {
    catalogLoading,
    availableSkills,
    catalogQuery,
    setCatalogQuery,
    catalogVisibilityFilter,
    setCatalogVisibilityFilter,
    catalogUsageFilter,
    setCatalogUsageFilter,
    catalogInsertTarget,
    setCatalogInsertTarget,
    filteredCatalog,
    catalogCounts,
    catalogUsageCounts,
    usedSkillCounts,
    draggedCatalogSkill,
    beginCatalogDrag,
    endCatalogDrag,
    addCatalogSkill,
    effectiveCatalogInsertTarget,
    catalogTargetLabel,
    resetCatalogFilters,
  };
}
