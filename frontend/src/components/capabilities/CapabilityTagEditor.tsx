"use client";

import { type FormEvent, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getCapabilityTag, setCapabilityTag } from "@/lib/hospital-api";

/**
 * 院内：能力标签行内编辑（标签是技能级文本，与版本无关，保存不产生新版本）。
 * 打开时读取当前标签；清空保存即清除。
 */
export function CapabilityTagEditor({ skillId, name, onClose, onSaved }: {
  skillId: string; name: string; onClose: () => void; onSaved?: (tag: string) => void;
}) {
  const [value, setValue] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 只有首次读取成功后才允许保存，避免读取失败时提交空串误清标签。
  const [loaded, setLoaded] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError(null);
    getCapabilityTag(skillId, controller.signal)
      .then((result) => { if (!controller.signal.aborted) { setValue(result.tag || ""); setLoaded(true); } })
      .catch((cause) => { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "标签读取失败"); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [skillId, attempt]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!loaded) return;
    setSaving(true); setError(null);
    try {
      const result = await setCapabilityTag(skillId, value.trim());
      setValue(result.tag || "");
      onSaved?.(result.tag || "");
      onClose();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "标签保存失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={(event) => void save(event)} className="mt-2 space-y-1.5" aria-label={`编辑 ${name} 的标签`}>
      <div className="flex items-center gap-2">
        <Input aria-label="标签" value={value} disabled={loading || saving || !loaded} maxLength={40}
          onChange={(event) => setValue(event.target.value)} placeholder={loading ? "正在读取…" : "输入标签，清空即清除"} className="h-8 text-xs" />
        <Button type="submit" size="sm" className="h-8" disabled={loading || saving || !loaded}>{saving ? <Loader2 className="size-3.5 animate-spin" /> : null}保存</Button>
        <Button type="button" size="sm" variant="ghost" className="h-8" disabled={saving} onClick={onClose}>取消</Button>
      </div>
      {error ? <p role="alert" className="text-xs text-danger-fg">{error}{!loaded && !loading
        ? <Button type="button" size="sm" variant="link" className="ml-1 h-auto p-0 text-xs" onClick={() => setAttempt((value) => value + 1)}>重新读取</Button>
        : null}</p> : null}
    </form>
  );
}
