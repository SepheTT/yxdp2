"use client";

import React from "react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { patientRecordError } from "@/lib/patient-records";

export function RecordActionDialog({
  open,
  onOpenChange,
  title,
  description,
  action,
  canConfirm = true,
  onConfirm,
  onConflict,
  returnFocus,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  action: string;
  canConfirm?: boolean;
  onConfirm: () => Promise<void>;
  onConflict?: () => Promise<void>;
  returnFocus?: HTMLElement | null;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reloadFailed, setReloadFailed] = useState(false);
  async function confirm() {
    setBusy(true);
    setError("");
    try {
      await onConfirm();
      onOpenChange(false);
    } catch (reason) {
      const status = typeof reason === "object" && reason !== null && "status" in reason
        ? Number(reason.status) : 0;
      if (status === 409 && onConflict) {
        try {
          await onConflict();
          setReloadFailed(false);
          setError("内容已被更新。请核对最新版本和数量，再重新确认。");
        } catch (refreshFailure) {
          setReloadFailed(true);
          setError(`内容已被更新，但刷新失败：${patientRecordError(refreshFailure)}。请关闭后重新打开。`);
        }
      } else setError(patientRecordError(reason));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!busy) {
          setError("");
          setReloadFailed(false);
          onOpenChange(value);
        }
      }}
    >
      <DialogContent
        onCloseAutoFocus={(event) => {
          if (returnFocus) {
            event.preventDefault();
            if (returnFocus.isConnected) returnFocus.focus();
            else document.querySelector<HTMLElement>("main button, main input")?.focus();
          }
        }}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {error ? (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            取消
          </Button>
          <Button
            variant={action.includes("作废") ? "destructive" : "default"}
            onClick={confirm}
            disabled={busy || reloadFailed || !canConfirm}
          >
            {busy ? "正在保存…" : action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
