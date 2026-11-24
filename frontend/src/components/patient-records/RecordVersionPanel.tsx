"use client";

import React from "react";
import { formatVersionDisplay } from "@/lib/version-label";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import type { PatientRecordVersion } from "@/lib/api";
import { versionStatusLabel, patientRecordReadTime } from "@/lib/patient-records";

function uploadTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

export function RecordVersionPanel({ open, onOpenChange, versions, currentId, defaultId, canWrite,
  recordId, switchingId, onView, onAction, returnFocus }: {
  open: boolean; onOpenChange: (open: boolean) => void; versions: PatientRecordVersion[];
  currentId: string; defaultId: string | null; canWrite: boolean; switchingId: string | null;
  recordId: string;
  onView: (id: string) => void;
  onAction: (kind: "void-version" | "restore-version", id: string) => void;
  returnFocus?: HTMLElement | null;
}) {
  const origins = [...new Set(versions.map((item) => item.encounter_id))];
  const priorOrigins = origins.filter((id) => id !== recordId);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      {/* Opening lands on the title, never on a destructive per-version action; closing returns to the trigger. */}
      <SheetContent className="overflow-y-auto sm:max-w-lg"
        onOpenAutoFocus={(event) => {
          const heading = (event.currentTarget as HTMLElement | null)?.querySelector<HTMLElement>("[data-slot='sheet-title']");
          if (heading) { event.preventDefault(); heading.focus(); }
        }}
        onCloseAutoFocus={(event) => { if (returnFocus?.isConnected) { event.preventDefault(); returnFocus.focus(); } }}>
        <SheetHeader>
          <SheetTitle tabIndex={-1} className="outline-none">上传版本</SheetTitle>
          <SheetDescription>每次上传的原件和处理结果分别保留。选择版本后，页面内容会一起切换。</SheetDescription>
        </SheetHeader>
        <ol className="space-y-0 divide-y divide-border px-4 pb-6">
          {[...versions].reverse().map((item) => {
            const origin = origins.length > 1
              ? item.encounter_id === recordId ? "这条记录原有的上传"
                : `合并前记录 ${priorOrigins.indexOf(item.encounter_id) + 1} 的上传`
              : "";
            return <li key={item.version_id} className="space-y-2 py-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <strong>{formatVersionDisplay({ versionNumber: item.upload_sequence, createdAt: item.created_at }) ?? "上传版本"}</strong>
                <time dateTime={item.created_at} className="text-xs text-muted-foreground">
                  {item.source_kind === "mda_medcase" ? `读取时间：${patientRecordReadTime(item.read_at ?? item.created_at)}` : `${uploadTime(item.created_at)} 上传`}
                </time>
              </div>
              {origin ? <p className="text-xs text-muted-foreground">{origin}</p> : null}
              <p className="text-sm">{versionStatusLabel(item)}</p>
              <p className="text-xs text-muted-foreground">
                {item.version_id === currentId ? "当前查看" : ""}
                {item.version_id === currentId && item.version_id === defaultId ? " · " : ""}
                {item.version_id === defaultId ? "默认查看" : ""}
              </p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline"
                  aria-label={`查看第 ${item.upload_sequence} 版${origin ? `（${origin}）` : ""}`}
                  disabled={item.version_id === currentId || item.version_id === switchingId}
                  onClick={() => onView(item.version_id)}>
                  {switchingId === item.version_id ? "正在切换…" : "查看"}
                </Button>
                {canWrite ? (
                  <Button size="sm" variant="ghost"
                    aria-label={`${item.status === "voided" ? "恢复" : "作废"}第 ${item.upload_sequence} 版${origin ? `（${origin}）` : ""}`}
                    onClick={() => {
                    onOpenChange(false);
                    onAction(item.status === "voided" ? "restore-version" : "void-version", item.version_id);
                  }}>
                    {item.status === "voided" ? "恢复" : "作废此版本"}
                  </Button>
                ) : null}
              </div>
            </li>;
          })}
        </ol>
      </SheetContent>
    </Sheet>
  );
}
