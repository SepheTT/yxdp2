"use client";

import { useRef, useState } from "react";
import { BookOpen, Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { listLibraryFilesForChat, uploadSupplementaryFiles, type SupplementaryFileInput } from "@/lib/api";

export type SupplementarySelection = {
  file_id: string;
  name: string;
  role: SupplementaryFileInput["role"] | "";
  association_confirmed: boolean;
};

export function supplementaryRequest(files: SupplementarySelection[]): SupplementaryFileInput[] {
  if (files.length > 3) throw new Error("最多添加3份补充资料");
  return files.map((file) => {
    if (!file.role) throw new Error(`请为“${file.name}”选择资料用途`);
    if (file.role === "patient_data" && !file.association_confirmed) {
      throw new Error(`请确认“${file.name}”属于当前这位病人`);
    }
    return file.role === "patient_data"
      ? { file_id: file.file_id, role: file.role, association_confirmed: true }
      : { file_id: file.file_id, role: file.role };
  });
}

export default function SupplementaryFilesControl({ value, onChange, disabled = false, onBusyChange }: {
  value: SupplementarySelection[];
  onChange: (value: SupplementarySelection[]) => void;
  disabled?: boolean;
  onBusyChange?: (busy: boolean) => void;
}) {
  const [busy, setBusyState] = useState(false);
  const uploadInput = useRef<HTMLInputElement>(null);
  function setBusy(next: boolean) { setBusyState(next); onBusyChange?.(next); }
  const [error, setError] = useState("");
  const [choices, setChoices] = useState<Array<{file_id: string; original_name: string}>>([]);
  const [picking, setPicking] = useState(false);
  const [query, setQuery] = useState("");
  function add(files: Array<{file_id: string; original_name: string}>) {
    const next = [...value];
    for (const file of files) {
      if (!next.some((item) => item.file_id === file.file_id)) {
        next.push({file_id: file.file_id, name: file.original_name, role: "", association_confirmed: false});
      }
    }
    if (next.length > 3) throw new Error("最多添加3份补充资料，请减少文件数量");
    onChange(next);
  }
  async function search() {
    setBusy(true); setError("");
    try {
      const result = await listLibraryFilesForChat({q: query, page_size: 50});
      setChoices(result.items.filter((file) => /\.(pdf|xlsx|csv|tsv)$/i.test(file.original_name)));
      setPicking(true);
    } catch (caught) { setError(caught instanceof Error ? caught.message : "读取资料失败，请重试"); }
    finally { setBusy(false); }
  }
  return <fieldset disabled={disabled || busy} className="space-y-3 rounded-md border border-faint bg-surface-raised p-3">
    <legend className="px-1 text-sm font-medium">补充资料（可不填，最多3份）</legend>
    <p className="text-xs text-muted-foreground">先选病历，再添加补充资料。补充资料不会替换已选病历。查看病历的用药记录是否齐全时，只算病历里的记录。</p>
    <p className="text-xs text-muted-foreground">PDF只使用已解析的页面，未解析的内容会列为缺口。</p>
    <div className="flex flex-wrap items-center gap-2">
      <Button type="button" variant="outline" size="sm" disabled={disabled || busy || value.length >= 3} onClick={() => uploadInput.current?.click()}><Upload className="mr-1 size-4 text-muted-foreground" aria-hidden="true" />上传补充资料</Button>
      <input ref={uploadInput} className="hidden" aria-label="上传补充资料" type="file" multiple accept=".pdf,.xlsx,.csv,.tsv" disabled={value.length >= 3}
        onChange={async (event) => {
          const files = Array.from(event.target.files ?? []); event.target.value = "";
          if (!files.length) return;
          if (files.length + value.length > 3) { setError("最多添加3份补充资料"); return; }
          setBusy(true); setError("");
          try { add(await uploadSupplementaryFiles(files)); }
          catch (caught) { setError(caught instanceof Error ? caught.message : "上传失败，请重试"); }
          finally { setBusy(false); }
        }} />
      <Button type="button" variant="outline" size="sm" onClick={() => void search()} disabled={disabled || busy || value.length >= 3}><BookOpen className="mr-1 size-4 text-muted-foreground" aria-hidden="true" />从资料库选择</Button>
    </div>
    <Input aria-label="资料名称" placeholder="输入资料名称" value={query} onChange={(e) => setQuery(e.target.value)} className="h-8 text-sm" />
    {picking && <div className="max-h-40 overflow-auto space-y-1">
      {choices.length ? choices.map((file) => <button type="button" key={file.file_id} className="block text-sm underline"
        disabled={value.length >= 3 || value.some((f) => f.file_id === file.file_id)}
        onClick={() => { try { add([file]); setError(""); } catch (e) { setError(String(e)); } }}>{file.original_name}</button>) : <p>没有找到可用资料</p>}
    </div>}
    {value.map((file, index) => <div key={file.file_id} className="space-y-2 border-t pt-2">
      <div className="flex justify-between text-sm"><span>{file.name}</span><button type="button" onClick={() => onChange(value.filter((_, i) => i !== index))}>移除</button></div>
      <select aria-label={`${file.name}的资料用途`} value={file.role} className="w-full rounded border p-2 text-sm"
        onChange={(e) => onChange(value.map((f,i) => i === index ? {...f,role:e.target.value as SupplementarySelection["role"],association_confirmed:false} : f))}>
        <option value="">请选择资料用途</option>
        <option value="patient_data">病人补充资料（同一个病人的化验单、外院记录等）</option>
        <option value="reference">参考资料（指南、说明书等，只作依据）</option>
      </select>
      {file.role === "patient_data" && <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={file.association_confirmed} onChange={(e) => onChange(value.map((f,i) => i === index ? {...f,association_confirmed:e.target.checked} : f))} />
        我确认这份资料属于当前这位病人
      </label>}
    </div>)}
    {busy && <p role="status">正在读取资料…</p>}
    {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
  </fieldset>;
}
