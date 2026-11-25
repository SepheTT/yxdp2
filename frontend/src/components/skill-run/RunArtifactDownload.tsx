"use client";

import { useState } from "react";
import { downloadChatArtifact } from "@/lib/api";
import { formatVersionDate } from "@/lib/version-label";
import { Button } from "@/components/ui/button";

export function runArtifactDisplayName(artifact: Record<string, unknown>, capability?: string | null, started?: string | null) {
  const name = String(artifact.name || artifact.filename || artifact.title || "结果文件");
  if (name !== "整理结果.xlsx") return name;
  const safe = capability?.replace(/[\/:*?"<>|\\\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 80);
  const date = formatVersionDate(started)?.replace(/\//g, "-");
  return safe ? `${safe}结果${date ? ` · ${date}` : ""}.xlsx` : "结果明细.xlsx";
}

export function RunArtifactDownload({ runId, artifact, name }: { runId: string; artifact: Record<string, unknown>; name: string }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const path = typeof artifact.path === "string" ? artifact.path : "";
  if (!path) return null;
  return <div>
    <Button className="mt-2" variant="outline" size="sm" disabled={busy} onClick={async () => {
      setError(null);
      setBusy(true);
      try { await downloadChatArtifact(runId, path, name); }
      catch (err) { setError(err instanceof Error ? err.message : "下载失败，请重试"); }
      finally { setBusy(false); }
    }}>{busy ? "下载中…" : "下载文件"}</Button>
    {error ? <p role="alert" className="mt-2 text-sm text-destructive">{error}</p> : null}
  </div>;
}
