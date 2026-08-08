"use client";

/**
 * Revise entry: an existing Skill/Workflow version goes straight to step 3.
 *
 * Nothing is written until the user explicitly applies, and Apply always creates
 * a new unpublished version — the baseline (and the currently published version)
 * is never modified in place.
 */

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  ApiRequestError,
  createGeneralAuthoringSession,
  getGeneralAuthoringReadiness,
  getGeneralAuthoringSession,
  type GeneralAuthoringSession,
} from "@/lib/api";

import { AuthoringSessionPanel } from "./AuthoringSessionPanel";
import { AuthoringCandidateView } from "./AuthoringCandidateView";
import { generalAuthoringSessionReasonMessage } from "./general-authoring-ui-state";

export type ReviseAuthoringEntryProps = {
  objectType: "skill" | "workflow";
  skillId: string;
  versionId: string;
};

/** Scoped per exact object/skill/version so one baseline never adopts another's session. */
function storageKey(objectType: string, skillId: string, versionId: string): string {
  return `general_authoring_revise_v2:${objectType}:${skillId}:${versionId}`;
}

function newRequestId(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : Math.random().toString(36).slice(2).padEnd(16, "0");
  return `rev_${random.slice(0, 24)}`;
}

export function ReviseAuthoringEntry({ objectType, skillId, versionId }: ReviseAuthoringEntryProps) {
  const router = useRouter();
  const [session, setSession] = useState<GeneralAuthoringSession | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const key = storageKey(objectType, skillId, versionId);

  const adopt = useCallback(
    (next: GeneralAuthoringSession) => {
      setSession(next);
      try {
        if (next.state === "applied_unpublished" || next.state === "discarded") {
          sessionStorage.removeItem(key);
        } else {
          sessionStorage.setItem(key, next.session_id);
        }
      } catch {
        // Recovery is a convenience, never required for correctness.
      }
    },
    [key],
  );

  const start = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const readiness = await getGeneralAuthoringReadiness();
      if (!readiness.authoring_ready) {
        setError(generalAuthoringSessionReasonMessage(readiness.reason_code));
        return;
      }
      let stored: string | null = null;
      try {
        stored = sessionStorage.getItem(key);
      } catch {
        stored = null;
      }
      if (stored) {
        try {
          const existing = await getGeneralAuthoringSession(stored);
          const base = existing.base;
          const sameBaseline =
            existing.operation === "revise" &&
            existing.object_type === objectType &&
            base?.skill_id === skillId &&
            base?.version_id === versionId;
          const live = existing.state !== "applied_unpublished" && existing.state !== "discarded";
          if (sameBaseline && live) {
            adopt(existing);
            return;
          }
          sessionStorage.removeItem(key);
        } catch (exc) {
          if (exc instanceof ApiRequestError && exc.status === 404) {
            try {
              sessionStorage.removeItem(key);
            } catch {
              // ignore
            }
          }
        }
      }
      const next = await createGeneralAuthoringSession({
        request_id: newRequestId(),
        object_type: objectType,
        operation: "revise",
        base: { skill_id: skillId, version_id: versionId },
      });
      adopt(next);
    } catch (exc) {
      setError(generalAuthoringSessionReasonMessage(exc instanceof Error ? exc.message : String(exc)));
    } finally {
      setLoading(false);
    }
  }, [adopt, key, objectType, skillId, versionId]);

  useEffect(() => {
    void start();
  }, [start]);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex items-center justify-between">
        <Button type="button" variant="ghost" size="sm" onClick={() => router.back()}>
          <ArrowLeft className="mr-2 h-4 w-4" />返回编辑器
        </Button>
        <span className="text-xs text-muted-foreground">
          用对话修改 · 基线版本 {versionId}
        </span>
      </div>

      {loading ? (
        <div className="flex min-h-[24rem] items-center justify-center text-sm text-muted-foreground">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" />正在载入基线版本…
        </div>
      ) : error ? (
        <div className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
          <p>{error}</p>
          <p className="mt-1 text-xs">未创建任何会话或版本。</p>
          <Button className="mt-3" size="sm" variant="outline" onClick={() => void start()}>
            重试
          </Button>
        </div>
      ) : session ? (
        <AuthoringSessionPanel
          session={session}
          onSessionChange={adopt}
          renderCandidate={(active, api) => (
            <AuthoringCandidateView
              session={active}
              onSessionChange={adopt}
              onDirtyChange={api.onDirtyChange}
              onApplyBlockerChange={api.onApplyBlockerChange}
            />
          )}
          onApplied={(applied) => {
            const url = applied.apply_result?.editor_url;
            if (url) router.push(url);
          }}
          onDiscarded={() => router.back()}
        />
      ) : null}
    </div>
  );
}
