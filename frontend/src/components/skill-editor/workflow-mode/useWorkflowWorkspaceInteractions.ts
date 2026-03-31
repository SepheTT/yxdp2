"use client";

import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import type { WorkflowConditionDraft } from "./workflow-definition";
import type { WorkflowInsertTarget } from "./workflow-editor-types";

type UseWorkflowWorkspaceInteractionsOptions = {
  conditionDraft: WorkflowConditionDraft | null;
  catalogPanelCollapsed: boolean;
  propertyPanelCollapsed: boolean;
  selectedCanvasNodeId: string | null;
  setCatalogPanelCollapsed: Dispatch<SetStateAction<boolean>>;
  setCatalogInsertTarget: (value: WorkflowInsertTarget) => void;
  setPropertyPanelCollapsed: Dispatch<SetStateAction<boolean>>;
  setSelectedCanvasNodeId: Dispatch<SetStateAction<string | null>>;
};

type UseWorkflowWorkspaceInteractionsResult = {
  viewportWidth: number;
  focusCatalogForTarget: (target: WorkflowInsertTarget) => void;
  scrollToWorkflowNode: (nodeId: string | null) => void;
  selectCanvasNode: (nodeId: string | null) => void;
  cycleInspectableNodes: (nodeIds: string[], direction: -1 | 1) => void;
};

export function useWorkflowWorkspaceInteractions({
  conditionDraft,
  catalogPanelCollapsed,
  propertyPanelCollapsed,
  selectedCanvasNodeId,
  setCatalogPanelCollapsed,
  setCatalogInsertTarget,
  setPropertyPanelCollapsed,
  setSelectedCanvasNodeId,
}: UseWorkflowWorkspaceInteractionsOptions): UseWorkflowWorkspaceInteractionsResult {
  const [viewportWidth, setViewportWidth] = useState(() => (typeof window === "undefined" ? 1440 : window.innerWidth));
  const catalogAutoCollapsedRef = useRef(false);
  const propertyAutoCollapsedRef = useRef(false);

  useEffect(() => {
    const syncViewport = () => {
      const nextWidth = window.innerWidth;
      setViewportWidth(nextWidth);

      const shouldCollapseCatalog = nextWidth <= 1280;
      const shouldCollapseProperty = nextWidth <= 1023;

      if (shouldCollapseCatalog) {
        setCatalogPanelCollapsed(true);
      } else if (catalogAutoCollapsedRef.current) {
        setCatalogPanelCollapsed(false);
      }

      if (shouldCollapseProperty) {
        setPropertyPanelCollapsed(true);
      } else if (propertyAutoCollapsedRef.current) {
        setPropertyPanelCollapsed(false);
      }

      catalogAutoCollapsedRef.current = shouldCollapseCatalog;
      propertyAutoCollapsedRef.current = shouldCollapseProperty;
    };

    syncViewport();
    window.addEventListener("resize", syncViewport);
    return () => window.removeEventListener("resize", syncViewport);
  }, [setCatalogPanelCollapsed, setPropertyPanelCollapsed]);

  const focusCatalogForTarget = useCallback((target: WorkflowInsertTarget) => {
    if (target !== "main" && !conditionDraft) {
      return;
    }
    if (catalogPanelCollapsed) {
      setCatalogPanelCollapsed(false);
    }
    setCatalogInsertTarget(target);
    const section = document.querySelector<HTMLElement>("[data-workflow-section-id='catalog']");
    window.requestAnimationFrame(() => {
      section?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }, [catalogPanelCollapsed, conditionDraft, setCatalogInsertTarget, setCatalogPanelCollapsed]);

  const scrollToWorkflowNode = useCallback((nodeId: string | null) => {
    if (!nodeId) {
      return;
    }
    const target = document.querySelector<HTMLElement>(`[data-workflow-node-id="${nodeId}"]`);
    target?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  const selectCanvasNode = useCallback((nodeId: string | null) => {
    if (!nodeId) {
      return;
    }
    if (propertyPanelCollapsed) {
      setPropertyPanelCollapsed(false);
    }
    setSelectedCanvasNodeId(nodeId);
  }, [propertyPanelCollapsed, setPropertyPanelCollapsed, setSelectedCanvasNodeId]);

  const cycleInspectableNodes = useCallback((nodeIds: string[], direction: -1 | 1) => {
    if (nodeIds.length === 0) {
      return;
    }
    if (!selectedCanvasNodeId) {
      setSelectedCanvasNodeId(direction === 1 ? nodeIds[0]! : nodeIds[nodeIds.length - 1]!);
      return;
    }

    const currentIndex = nodeIds.indexOf(selectedCanvasNodeId);
    if (currentIndex === -1) {
      setSelectedCanvasNodeId(direction === 1 ? nodeIds[0]! : nodeIds[nodeIds.length - 1]!);
      return;
    }

    const nextIndex = (currentIndex + direction + nodeIds.length) % nodeIds.length;
    setSelectedCanvasNodeId(nodeIds[nextIndex]!);
  }, [selectedCanvasNodeId, setSelectedCanvasNodeId]);

  return {
    viewportWidth,
    focusCatalogForTarget,
    scrollToWorkflowNode,
    selectCanvasNode,
    cycleInspectableNodes,
  };
}
