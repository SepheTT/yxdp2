"use client";

import { useEffect, useMemo, useState } from "react";
import { Checkbox } from '@/components/ui/checkbox';
import { WorkflowCardDetail } from '@/components/skill-studio/authoring/workflow-cards/WorkflowCardDetail';
import { CheckCircle2, CircleDashed, Loader2, XCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import type { WorkflowV2PublishReadiness } from "@/lib/api";

import { buildPublishGate, externalWriteDisclosure } from "./workflow-v2-publish";

/**
 * 发布确认.
 *
 * The verdict comes from the backend readiness projection, which re-runs the
 * real compiler and the real publish gate; the dialog adds only the two facts
 * the browser owns (unsaved canvas edits, a pending suggestion). Any change
 * recomputes — nothing is remembered from an earlier open.
 */
export function WorkflowV2PublishDialog({
  open,
  versionLabel,
  readiness,
  loading,
  hasUnsavedChanges,
  hasPendingSuggestion,
  externalWriteTestMode,
  hasExternalWrites,
  busy,
  onClose,
  onPublish,
}: {
  open: boolean;
  versionLabel: string;
  readiness: WorkflowV2PublishReadiness | null;
  loading: boolean;
  hasUnsavedChanges: boolean;
  hasPendingSuggestion: boolean;
  externalWriteTestMode: "sample" | "real" | null;
  hasExternalWrites: boolean;
  busy: boolean;
  onClose: () => void;
  onPublish: (releaseNote: string) => void;
}) {
  const [releaseNote, setReleaseNote] = useState("");
  const [checked, setChecked] = useState(false);
  const cards = readiness?.workflow_cards_display_snapshot;
  const identity = JSON.stringify([readiness?.version_id, cards, readiness?.test_run_id, readiness?.warnings, readiness?.publishable]);
  useEffect(() => { setChecked(false); }, [open, identity, hasUnsavedChanges]);
  const gate = useMemo(
    () => buildPublishGate({ readiness, hasUnsavedChanges, hasPendingSuggestion, externalWriteTestMode }),
    [externalWriteTestMode, hasPendingSuggestion, hasUnsavedChanges, readiness],
  );
  const disclosure = externalWriteDisclosure(externalWriteTestMode, hasExternalWrites);

  return (
    <Dialog open={open} onOpenChange={(next) => { if (!next) onClose(); }}>
      <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>发布 {versionLabel}</DialogTitle>
        </DialogHeader>

        {loading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在确认发布条件…
          </p>
        ) : null}

        <ul className="space-y-2">
          {gate.items.map((item) => (
            <li key={item.key} className="flex items-start gap-2">
              {item.state === "ok" ? (
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success-fg" aria-hidden="true" />
              ) : item.state === "blocked" ? (
                <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
              ) : (
                <CircleDashed className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
              )}
              <span className="min-w-0">
                <span className="block text-sm text-foreground">{item.label}</span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{item.detail}</span>
                {item.state === "blocked" && item.recoveryLabel ? (
                  <span className="mt-0.5 block text-xs text-destructive">{item.recoveryLabel}</span>
                ) : null}
              </span>
            </li>
          ))}
        </ul>
        <WorkflowCardDetail snapshot={cards} />
        {readiness?.warnings?.map((warning, i) => <p role="alert" className="text-sm text-warning-fg" key={i}>{warning}</p>)}
        {cards && <label className="flex items-start gap-2 text-sm"><Checkbox aria-label="我已核对固定版本、逐项状态和最终输出" checked={checked} disabled={busy}
          onCheckedChange={value => setChecked(value === true)} />我已核对固定版本、逐项状态和最终输出</label>}

        {disclosure ? (
          <p className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">{disclosure}</p>
        ) : null}

        <div className="space-y-1.5">
          <label className="text-sm font-medium" htmlFor="release-note">发布说明</label>
          <Textarea
            id="release-note"
            rows={3}
            value={releaseNote}
            placeholder="这次发布改动了什么"
            onChange={(event) => setReleaseNote(event.target.value)}
          />
        </div>

        <p className="text-xs text-muted-foreground">
          发布会固定当前草稿为一个明确版本。已发布版本不可直接修改，继续编辑会创建新的未发布草稿。
        </p>

        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>取消</Button>
          <Button disabled={!gate.canPublish || loading || busy || (!!cards && !checked)} onClick={() => onPublish(releaseNote)}>
            {busy ? <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" /> : null}确认发布
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default WorkflowV2PublishDialog;
