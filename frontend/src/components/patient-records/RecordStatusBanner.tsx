import React from "react";
import type { PatientRecordIdentityState, PatientRecordVersion } from "@/lib/api";
import { formatVersionDisplay } from "@/lib/version-label";

export function RecordStatusBanner({
  version,
  identity,
}: {
  version: PatientRecordVersion;
  identity?: PatientRecordIdentityState | null;
}) {
  if (version.status === "voided")
    return (
      <div
        role="status"
        className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm"
      >
        当前查看的{formatVersionDisplay({ versionNumber: version.upload_sequence, createdAt: version.created_at }) ?? "版本"}已作废，可在已作废列表中恢复。原件仍可查看。
      </div>
    );
  if (version.encounter_id)
    return (
      <div role="status" className="rounded-md border border-border bg-card p-3 text-sm">
        原件已接收 · 身份已确认{version.page_count ? ` · 共 ${version.page_count} 页` : ""}
      </div>
    );
  const state = identity?.status ?? version.identity_candidates?.status;
  const message =
    state === "found"
      ? "已找到身份信息，请核对号码"
      : state === "not_found"
        ? "未识别到号码，可以手工添加"
        : state === "failed"
          ? "号码识别未完成，可以查看原件并手工添加"
          : "正在查找病案号等信息，可以先查看原件";
  return (
    <div role="status" className="rounded-md border border-border bg-card p-3 text-sm">
      原件已接收{version.page_count ? ` · 共 ${version.page_count} 页` : ""} · {message}
    </div>
  );
}
