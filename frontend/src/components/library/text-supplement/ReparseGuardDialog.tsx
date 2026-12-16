"use client";
import { useEffect, useState } from "react";
import type { ReparsePreflight } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from "@/components/ui/alert-dialog";
export function ReparseGuardDialog({
  preflight,
  onCancel,
  onConfirm,
  busy = false,
  title = "重新解析并重建索引？",
}: {
  preflight: ReparsePreflight | null;
  onCancel: () => void;
  onConfirm: () => void;
  busy?: boolean;
  title?: string;
}) {
  const [ack, setAck] = useState(false);
  useEffect(() => setAck(false), [preflight?.ack_hash]);
  return (
    <AlertDialog
      open={!!preflight}
      onOpenChange={(v) => {
        if (!v) onCancel();
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>
            会创建新的正文版本。只有解析、页覆盖和投影校验全部通过后，才会切换为当前可检索版本；现有可用版本不会被提前替换。
          </AlertDialogDescription>
        </AlertDialogHeader>
        {preflight?.requires_confirmation ? (
          <div className="space-y-3 rounded-lg bg-warning-bg p-3 text-sm">
            <p>{preflight.message}</p>
            <label>
              <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />{" "}
              我知道重新解析后需要重新核对上述内容
            </label>
          </div>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <Button
            disabled={busy || (!!preflight?.requires_confirmation && !ack)}
            onClick={onConfirm}
          >
            继续
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
