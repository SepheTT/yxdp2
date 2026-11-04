"use client";

import { locationLabel } from "@/lib/patient-record-location";
import { useState } from "react";
import type { PatientRecordDirectory, PatientRecordDocument } from "@/lib/api";

export function RecordDirectory({ directory, loading, error, onLocate }: {
  directory: PatientRecordDirectory | null; loading: boolean; error: string;
  onLocate: (document: PatientRecordDocument) => void;
}) {
  const [type, setType] = useState("");
  const types = [...new Set(directory?.items.map((item) => item.document_type) ?? [])];
  const items = directory?.items.filter((item) => !type || item.document_type === type) ?? [];
  return (
    <nav aria-label="文书目录" className="max-h-[75vh] overflow-auto rounded-lg border border-border bg-card p-3">
      <h2 className="mb-2 font-semibold">文书目录</h2>
      {loading ? <p role="status" className="text-sm">正在读取文书目录…</p> : null}
      {error ? <p role="alert" className="text-sm text-destructive">文书目录暂时无法读取：{error}</p> : null}
      {!loading && !error && (directory?.document_structure.rebuilding || directory?.document_structure.status !== "complete") ? (
        <p role="status" className="text-sm">
          {directory?.document_structure.rebuilding ? "正在按新规则重新整理，暂显示上一版" : directory?.document_structure.status === "failed" ? "文书目录整理失败，请先按页面阅读。" : "正在整理文书目录"}
        </p>
      ) : null}
      {types.length > 1 ? <label className="mb-2 block text-sm">按类型筛选
        <select value={type} onChange={(event) => setType(event.target.value)}
          className="mt-1 h-9 w-full rounded border border-input bg-background px-2">
          <option value="">全部文书</option>
          {types.map((value) => <option key={value} value={value}>{value}</option>)}
        </select>
      </label> : null}
      {directory?.document_structure.status === "complete" && !items.length ? (
        <p className="text-sm text-muted-foreground">{type ? "没有这一类文书。" : "没有可显示的文书，请按页面查看。"}</p>
      ) : null}
      <ol className="space-y-1">
        {items.map((item) => <li key={item.document_id}>
          <button type="button" onClick={() => onLocate(item)}
            className="w-full rounded px-2 py-2 text-left text-sm hover:bg-muted focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
            <span className="block font-medium">{item.document_type}</span>
            <span className="text-muted-foreground">{locationLabel(item)}</span>
            {item.boundary_status !== "确定" ? <span className="block text-amber-700 dark:text-amber-300">边界待核对</span> : null}
            {item.type_status === "待核对" ? <span className="block text-amber-700 dark:text-amber-300">类型待核对</span> : null}
          </button>
        </li>)}
      </ol>
    </nav>
  );
}
