"use client";

import { useState } from "react";
import { toast } from "sonner";
import { setSkillRunArchived } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export function RunArchiveFilter({ archived, onChange }: {
  archived: boolean;
  onChange: (archived: boolean) => void;
}) {
  return (
    <Select value={archived ? "archived" : "current"} onValueChange={value => onChange(value === "archived")}>
      <SelectTrigger aria-label="归档状态" className="w-32"><SelectValue /></SelectTrigger>
      <SelectContent>
        <SelectItem value="current">当前记录</SelectItem>
        <SelectItem value="archived">已归档</SelectItem>
      </SelectContent>
    </Select>
  );
}

export function RunArchiveAction({ runId, archivedAt, onChanged }: {
  runId: string;
  archivedAt?: string | null;
  onChanged: () => void | Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const restore = Boolean(archivedAt);

  async function update() {
    setBusy(true);
    try {
      await setSkillRunArchived(runId, !restore);
      toast.success(restore ? "已恢复到当前记录" : "运行已归档");
      await onChanged();
    } catch {
      toast.error("暂时无法更新这条记录，请稍后重试。");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button variant="outline" size="sm" disabled={busy} onClick={() => void update()}>
      {restore ? "恢复" : "归档"}
    </Button>
  );
}
