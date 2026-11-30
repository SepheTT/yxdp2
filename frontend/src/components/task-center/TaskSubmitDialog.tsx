"use client";

/** 提交产物弹窗：产物说明（可多次提交，每次生成新版本）。 */
import { useState } from "react";
import { Loader2, Send } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { submitOrgTaskArtifact } from "@/lib/hospital-api";

type Props = {
  open: boolean; onOpenChange: (open: boolean) => void;
  taskId: string; round: number; onSubmitted: () => void;
};

export function TaskSubmitDialog({ open, onOpenChange, taskId, round, onSubmitted }: Props) {
  return open ? (
    <SubmitForm key={`${taskId}-${round}`} taskId={taskId} round={round}
      onOpenChange={onOpenChange} onSubmitted={onSubmitted} />
  ) : null;
}

function SubmitForm({ taskId, round, onOpenChange, onSubmitted }: Omit<Props, "open">) {
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);

  async function submit() {
    if (!content.trim()) { toast.error("请填写产物说明"); return; }
    setSaving(true);
    try {
      await submitOrgTaskArtifact(taskId, { content: content.trim(), attachments: [] });
      toast.success(`第 ${round} 版产物已提交，进入待确认`);
      onSubmitted();
      onOpenChange(false);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "提交失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>提交产物（第 {round} 版）</DialogTitle>
          <DialogDescription>
            每次提交生成新版本并推进到「待确认」；驳回后可继续提交新版本。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-1.5">
          <Label>产物说明</Label>
          <Textarea value={content} onChange={(event) => setContent(event.target.value)}
            placeholder="说明这版产物做了什么、交付物在哪里、还需要什么……" rows={5} />
          <p className="text-xs text-slate-400">本环境暂不支持附件上传，可在说明里写明文件所在位置或链接。</p>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>取消</Button>
          <Button onClick={submit} disabled={saving}>
            {saving ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Send className="mr-1 h-4 w-4" />}
            {saving ? "提交中…" : "提交产物"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
