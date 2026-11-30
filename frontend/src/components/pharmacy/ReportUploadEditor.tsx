"use client";

import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { PharmacyRoom } from "@/lib/hospital-api";

export type PharmacyUploadKind = "stock" | "consumption" | "trace";

export type PharmacyUploadDraft = {
  key: string;
  room_id: string;
  kind: PharmacyUploadKind;
  files: File[];
};

export const PHARMACY_KIND_LABELS: Record<PharmacyUploadKind, string> = {
  stock: "库存信息",
  consumption: "消耗信息",
  trace: "追溯码信息",
};

export function createUploadDraft(): PharmacyUploadDraft {
  return { key: crypto.randomUUID(), room_id: "", kind: "stock", files: [] };
}

/** 追溯码信息描述药品本身，不需要所属药房。 */
export function isUploadDraftReady(draft: PharmacyUploadDraft): boolean {
  if (draft.files.length === 0) return false;
  return draft.kind === "trace" || draft.room_id !== "";
}

type Props = {
  drafts: PharmacyUploadDraft[];
  rooms: PharmacyRoom[];
  onChange: (drafts: PharmacyUploadDraft[]) => void;
  disabled?: boolean;
};

export function ReportUploadEditor({ drafts, rooms, onChange, disabled }: Props) {
  function update(index: number, patch: Partial<PharmacyUploadDraft>): void {
    onChange(drafts.map((draft, position) => (position === index ? { ...draft, ...patch } : draft)));
  }

  return (
    <div className="space-y-3">
      {drafts.map((draft, index) => (
        <div key={draft.key} className="space-y-2 rounded-md border border-faint p-3">
          <div className="grid gap-2 md:grid-cols-2">
            <label className="space-y-1 text-xs">
              <span className="text-muted-foreground">
                所属药房 {draft.kind === "trace" ? "" : "*"}
              </span>
              {draft.kind === "trace" ? (
                <div className="flex h-9 items-center rounded-md border border-dashed border-faint px-3 text-xs text-muted-foreground">
                  追溯码信息与药房无关，无需选择
                </div>
              ) : (
                <select
                  className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                  value={draft.room_id}
                  disabled={disabled}
                  onChange={(event) => update(index, { room_id: event.target.value })}
                >
                  <option value="">请选择药房</option>
                  {rooms.map((room) => (
                    <option key={room.room_id} value={room.room_id}>{room.name}</option>
                  ))}
                </select>
              )}
            </label>
            <label className="space-y-1 text-xs">
              <span className="text-muted-foreground">类型 *</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                value={draft.kind}
                disabled={disabled}
                onChange={(event) => update(index, { kind: event.target.value as PharmacyUploadKind })}
              >
                {(Object.keys(PHARMACY_KIND_LABELS) as PharmacyUploadKind[]).map((kind) => (
                  <option key={kind} value={kind}>{PHARMACY_KIND_LABELS[kind]}</option>
                ))}
              </select>
            </label>
          </div>
          <div className="flex items-center gap-2">
            <input
              type="file"
              multiple
              accept=".xlsx,.xls,.csv"
              disabled={disabled}
              className="block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-secondary file:px-3 file:py-1.5 file:text-sm"
              onChange={(event) => update(index, { files: Array.from(event.target.files ?? []) })}
            />
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={disabled || drafts.length <= 1}
              onClick={() => onChange(drafts.filter((_, position) => position !== index))}
              title="删除这一行"
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          </div>
          {draft.files.length > 0 ? (
            <p className="text-xs text-muted-foreground">
              已选 {draft.files.length} 个文件：{draft.files.map((file) => file.name).join("、")}
            </p>
          ) : null}
        </div>
      ))}
      <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => onChange([...drafts, createUploadDraft()])}>
        <Plus className="mr-1 h-4 w-4" />
        添加一行
      </Button>
    </div>
  );
}
