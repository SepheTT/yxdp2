"use client";

import { useState, useCallback, useEffect } from "react";
import type { ArtifactPanelData } from "./ArtifactPanel";

/** Breakpoint for lg (matches Tailwind lg: 1024px) */
const LG_BREAKPOINT = 1024;

/**
 * Shared hook for artifact panel state management.
 * Used by Chat, Skill Studio AI Create, and TestRunner pages.
 *
 * On lg+ screens: artifact opens as a side panel (55/45 split)
 * On smaller screens: artifact opens in a dialog overlay
 */
export function useArtifactPanel() {
  const [artifactData, setArtifactData] = useState<ArtifactPanelData | null>(null);
  const [isLargeScreen, setIsLargeScreen] = useState(true);

  useEffect(() => {
    const check = () => setIsLargeScreen(window.innerWidth >= LG_BREAKPOINT);
    check();
    window.addEventListener("resize", check);
    return () => window.removeEventListener("resize", check);
  }, []);

  const openArtifact = useCallback((data: ArtifactPanelData) => {
    setArtifactData(data);
  }, []);

  const closeArtifact = useCallback(() => {
    setArtifactData(null);
  }, []);

  return {
    artifactData,
    isLargeScreen,
    isOpen: artifactData !== null,
    openArtifact,
    closeArtifact,
  };
}
