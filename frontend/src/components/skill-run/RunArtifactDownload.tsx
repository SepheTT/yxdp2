"use client";

import { useState } from "react";
import { downloadChatArtifact } from "@/lib/api";
import { Button } from "@/components/ui/button";

export function RunArtifactDownload({ runId, artifact }: { runId: string; artifact: Record<string, unknown> }) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const path = typeof artifact.path === "string" ? artifact.path : "";
  const name = String(artifact.name || artifact.filename || "结果文件");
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
