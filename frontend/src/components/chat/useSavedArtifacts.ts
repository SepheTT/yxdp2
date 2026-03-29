"use client";

import { useCallback, useEffect, useState } from "react";
import { getSavedArtifacts, saveArtifactToLibrary } from "@/lib/api";

function updateSet(previous: Set<string>, value: string, present: boolean): Set<string> {
  const next = new Set(previous);
  if (present) {
    next.add(value);
  } else {
    next.delete(value);
  }
  return next;
}

export function useSavedArtifacts(runId: string | null) {
  const [savedPaths, setSavedPaths] = useState<Set<string>>(new Set());
  const [savingPaths, setSavingPaths] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    if (!runId) {
      setSavedPaths(new Set());
      setSavingPaths(new Set());
      setLoading(false);
      return undefined;
    }

    setLoading(true);
    getSavedArtifacts(runId)
      .then((result) => {
        if (cancelled) return;
        setSavedPaths(new Set(result.items.map((item) => item.artifact_path)));
      })
      .catch(() => {
        if (cancelled) return;
        setSavedPaths(new Set());
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [runId]);

  const isSaved = useCallback((artifactPath: string) => savedPaths.has(artifactPath), [savedPaths]);
  const isSaving = useCallback((artifactPath: string) => savingPaths.has(artifactPath), [savingPaths]);

  const saveArtifact = useCallback(async (artifactPath: string, artifactName?: string) => {
    if (!runId) {
      throw new Error("RUN_ID_REQUIRED");
    }
    if (savedPaths.has(artifactPath)) {
      return {
        file_id: "",
        original_name: artifactName || artifactPath.split("/").pop() || artifactPath,
        saved_to_library: true,
        already_saved: true,
      };
    }
    if (savingPaths.has(artifactPath)) {
      return {
        file_id: "",
        original_name: artifactName || artifactPath.split("/").pop() || artifactPath,
        saved_to_library: false,
        already_saved: false,
      };
    }

    setSavingPaths((prev) => updateSet(prev, artifactPath, true));
    try {
      const result = await saveArtifactToLibrary({
        run_id: runId,
        artifact_path: artifactPath,
        artifact_name: artifactName,
      });
      setSavedPaths((prev) => updateSet(prev, artifactPath, true));
      return result;
    } finally {
      setSavingPaths((prev) => updateSet(prev, artifactPath, false));
    }
  }, [runId, savedPaths, savingPaths]);

  return {
    loading,
    isSaved,
    isSaving,
    saveArtifact,
  };
}
