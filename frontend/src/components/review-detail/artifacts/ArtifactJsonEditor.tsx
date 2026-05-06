"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

export default function ArtifactJsonEditor({
  value,
  saving,
  onCancel,
  onSave,
}: {
  value: unknown;
  saving?: boolean;
  onCancel: () => void;
  onSave: (value: Record<string, unknown>) => void;
}) {
  const [text, setText] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setText(JSON.stringify(value ?? {}, null, 2));
    setError("");
  }, [value]);

  const handleSave = () => {
    try {
      const parsed = JSON.parse(text);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        setError("content_json 必须是 JSON object");
        return;
      }
      onSave(parsed as Record<string, unknown>);
    } catch (err) {
      setError(err instanceof Error ? err.message : "JSON 解析失败");
    }
  };

  return (
    <div className="space-y-3 rounded-md border border-border-faint bg-secondary/40 p-3">
      <Textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        className="min-h-[280px] font-mono text-xs"
      />
      {error ? <div className="text-xs text-destructive">{error}</div> : null}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel} disabled={saving}>
          取消
        </Button>
        <Button type="button" size="sm" onClick={handleSave} disabled={saving}>
          {saving ? "保存中..." : "保存"}
        </Button>
      </div>
    </div>
  );
}
