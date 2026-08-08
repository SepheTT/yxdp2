"use client";

import { useMemo, useRef, useState } from "react";
import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { ExternalOperation } from "@/lib/api";

import {
  FIELD_LOCATION_LABELS,
  FIELD_TYPE_LABELS,
  allowedMethods,
  validateOperationDraft,
  type OperationDraft,
} from "./external-connections-view";

const FIELD_TYPES = ["text", "number", "boolean", "object", "list"] as const;
const FIELD_LOCATIONS = ["path", "query", "body"] as const;

function emptyDraft(): OperationDraft {
  return {
    operation_id: "",
    display_name: "",
    status: "active",
    effect: "read",
    method: "GET",
    path: "/",
    request_fields: [],
    response_fields: [],
    sample_response: null,
  };
}

export function toDraft(operation: ExternalOperation): OperationDraft {
  return {
    operation_id: operation.operation_id,
    display_name: operation.display_name,
    status: operation.status,
    effect: operation.effect,
    method: operation.method,
    path: operation.path,
    request_fields: operation.request_fields.map((field) => ({
      field_key: field.field_key,
      display_name: field.display_name,
      type: field.type,
      required: Boolean(field.required),
      location: field.location,
    })),
    response_fields: operation.response_fields.map((field) => ({
      field_key: field.field_key,
      display_name: field.display_name,
      type: field.type,
      required: Boolean(field.required),
      source_path: [...field.source_path],
    })),
    sample_response: operation.sample_response ?? null,
  };
}

type Props = {
  /** Absent when creating. */
  operation?: ExternalOperation | null;
  /** True once a published capability or flow depends on this contract. */
  contractLocked: boolean;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (draft: OperationDraft) => void;
};

/**
 * 可用操作 editor.
 *
 * The administrator describes an operation in business terms — 从哪里发送 /
 * 从结果哪里取值 — and never writes a full URL, a header or a credential. Once
 * a published version depends on the contract, the execution fields become
 * read-only here too: the frozen rule is "新建一个操作", not an in-place edit.
 */
export function ConnectionOperationEditor({
  operation,
  contractLocked,
  busy,
  onCancel,
  onSubmit,
}: Props) {
  const [draft, setDraft] = useState<OperationDraft>(() => (operation ? toDraft(operation) : emptyDraft()));
  const [sampleText, setSampleText] = useState(() =>
    operation?.sample_response ? JSON.stringify(operation.sample_response, null, 2) : "",
  );
  const [sampleError, setSampleError] = useState<string | null>(null);
  const issues = useMemo(() => validateOperationDraft(draft), [draft]);
  const isNew = !operation;

  /**
   * Which object this form is editing: `create`, or one exact operation.
   *
   * The initialisers above run once per mount. Without this, opening 操作 A and
   * then clicking 操作 B kept A's fields on screen while `submitOperation`
   * already targeted B — so saving wrote A's contract onto B. Binding the local
   * draft to the object's identity means switching always re-reads that
   * object's current server facts, and unsaved text can never cross over.
   */
  const identity = operation?.operation_id ?? "create";
  const editing = useRef(identity);
  if (editing.current !== identity) {
    editing.current = identity;
    setDraft(operation ? toDraft(operation) : emptyDraft());
    setSampleText(operation?.sample_response ? JSON.stringify(operation.sample_response, null, 2) : "");
    setSampleError(null);
  }

  function patch(next: Partial<OperationDraft>) {
    setDraft((current) => {
      const merged = { ...current, ...next };
      if (next.effect && !allowedMethods(next.effect).includes(merged.method)) {
        merged.method = allowedMethods(next.effect)[0];
      }
      return merged;
    });
  }

  function submit() {
    let sample: Record<string, unknown> | null = null;
    if (sampleText.trim()) {
      try {
        const parsed = JSON.parse(sampleText);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          setSampleError("测试结果样例必须是一个对象。");
          return;
        }
        sample = parsed as Record<string, unknown>;
      } catch {
        setSampleError("测试结果样例格式不正确。");
        return;
      }
    }
    setSampleError(null);
    onSubmit({ ...draft, sample_response: sample });
  }

  return (
    <div className="space-y-5 rounded-lg border border-border bg-secondary/30 p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="operation-name">操作名称</Label>
          <Input
            id="operation-name"
            value={draft.display_name}
            onChange={(event) => patch({ display_name: event.target.value })}
            placeholder="创建工单"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="operation-id">操作编号</Label>
          <Input
            id="operation-id"
            value={draft.operation_id}
            disabled={!isNew}
            onChange={(event) => patch({ operation_id: event.target.value })}
            placeholder="create_ticket"
          />
          {!isNew ? <p className="text-xs text-muted-foreground">操作编号创建后不可更改。</p> : null}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="operation-status">操作状态</Label>
          <select
            id="operation-status"
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={draft.status}
            onChange={(event) => patch({ status: event.target.value === "inactive" ? "inactive" : "active" })}
          >
            <option value="active">已启用</option>
            <option value="inactive">已停用</option>
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="operation-effect">操作类型</Label>
          <select
            id="operation-effect"
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={draft.effect}
            disabled={contractLocked}
            onChange={(event) => patch({ effect: event.target.value === "write" ? "write" : "read" })}
          >
            <option value="read">读取数据</option>
            <option value="write">写入数据</option>
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="operation-method">请求方式</Label>
          <select
            id="operation-method"
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
            value={draft.method}
            disabled={contractLocked}
            onChange={(event) => patch({ method: event.target.value })}
          >
            {allowedMethods(draft.effect).map((method) => (
              <option key={method} value={method}>{method}</option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="operation-path">接口路径</Label>
          <Input
            id="operation-path"
            value={draft.path}
            disabled={contractLocked}
            onChange={(event) => patch({ path: event.target.value })}
            placeholder="/api/v1/tickets"
          />
        </div>
      </div>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-medium">允许发送的业务字段</h4>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={contractLocked}
            onClick={() => patch({
              request_fields: [
                ...draft.request_fields,
                { field_key: "", display_name: "", type: "text", required: false, location: "body" },
              ],
            })}
          >
            <Plus className="mr-1 size-4" aria-hidden="true" />添加发送字段
          </Button>
        </div>
        {draft.request_fields.length === 0 ? (
          <p className="text-xs text-muted-foreground">还没有配置发送字段。</p>
        ) : null}
        {draft.request_fields.map((field, index) => (
          <div key={index} className="grid gap-2 sm:grid-cols-[1fr_1fr_7rem_9rem_5rem_2.5rem]">
            <Input
              aria-label={`发送字段 ${index + 1} 编号`}
              value={field.field_key}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.request_fields];
                next[index] = { ...field, field_key: event.target.value };
                patch({ request_fields: next });
              }}
              placeholder="summary"
            />
            <Input
              aria-label={`发送字段 ${index + 1} 名称`}
              value={field.display_name}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.request_fields];
                next[index] = { ...field, display_name: event.target.value };
                patch({ request_fields: next });
              }}
              placeholder="问题摘要"
            />
            <select
              aria-label={`发送字段 ${index + 1} 类型`}
              className="h-9 rounded-md border border-input bg-background px-2 text-sm"
              value={field.type}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.request_fields];
                next[index] = { ...field, type: event.target.value };
                patch({ request_fields: next });
              }}
            >
              {FIELD_TYPES.map((type) => <option key={type} value={type}>{FIELD_TYPE_LABELS[type]}</option>)}
            </select>
            <select
              aria-label={`发送字段 ${index + 1} 从哪里发送`}
              className="h-9 rounded-md border border-input bg-background px-2 text-sm"
              value={field.location}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.request_fields];
                next[index] = { ...field, location: event.target.value };
                patch({ request_fields: next });
              }}
            >
              {FIELD_LOCATIONS.map((location) => (
                <option key={location} value={location}>{FIELD_LOCATION_LABELS[location]}</option>
              ))}
            </select>
            <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={field.required}
                disabled={contractLocked}
                onChange={(event) => {
                  const next = [...draft.request_fields];
                  next[index] = { ...field, required: event.target.checked };
                  patch({ request_fields: next });
                }}
              />
              必填
            </label>
            <Button
              type="button"
              size="icon"
              variant="ghost"
              aria-label={`删除发送字段 ${index + 1}`}
              disabled={contractLocked}
              onClick={() => patch({ request_fields: draft.request_fields.filter((_, i) => i !== index) })}
            >
              <Trash2 className="size-4" aria-hidden="true" />
            </Button>
          </div>
        ))}
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h4 className="text-sm font-medium">允许返回的业务字段</h4>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={contractLocked}
            onClick={() => patch({
              response_fields: [
                ...draft.response_fields,
                { field_key: "", display_name: "", type: "text", required: false, source_path: ["data"] },
              ],
            })}
          >
            <Plus className="mr-1 size-4" aria-hidden="true" />添加返回字段
          </Button>
        </div>
        {draft.response_fields.length === 0 ? (
          <p className="text-xs text-muted-foreground">还没有配置返回字段。</p>
        ) : null}
        {draft.response_fields.map((field, index) => (
          <div key={index} className="grid gap-2 sm:grid-cols-[1fr_1fr_7rem_1fr_2.5rem]">
            <Input
              aria-label={`返回字段 ${index + 1} 编号`}
              value={field.field_key}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.response_fields];
                next[index] = { ...field, field_key: event.target.value };
                patch({ response_fields: next });
              }}
              placeholder="ticket_no"
            />
            <Input
              aria-label={`返回字段 ${index + 1} 名称`}
              value={field.display_name}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.response_fields];
                next[index] = { ...field, display_name: event.target.value };
                patch({ response_fields: next });
              }}
              placeholder="工单编号"
            />
            <select
              aria-label={`返回字段 ${index + 1} 类型`}
              className="h-9 rounded-md border border-input bg-background px-2 text-sm"
              value={field.type}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.response_fields];
                next[index] = { ...field, type: event.target.value };
                patch({ response_fields: next });
              }}
            >
              {FIELD_TYPES.map((type) => <option key={type} value={type}>{FIELD_TYPE_LABELS[type]}</option>)}
            </select>
            <Input
              aria-label={`返回字段 ${index + 1} 从结果哪里取值`}
              value={field.source_path.join(".")}
              disabled={contractLocked}
              onChange={(event) => {
                const next = [...draft.response_fields];
                next[index] = {
                  ...field,
                  source_path: event.target.value.split(".").map((part) => part.trim()).filter(Boolean),
                };
                patch({ response_fields: next });
              }}
              placeholder="data.ticket_no"
            />
            <Button
              type="button"
              size="icon"
              variant="ghost"
              aria-label={`删除返回字段 ${index + 1}`}
              disabled={contractLocked}
              onClick={() => patch({ response_fields: draft.response_fields.filter((_, i) => i !== index) })}
            >
              <Trash2 className="size-4" aria-hidden="true" />
            </Button>
          </div>
        ))}
      </section>

      <div className="space-y-1.5">
        <Label htmlFor="operation-sample">测试结果样例（可选）</Label>
        <Textarea
          id="operation-sample"
          rows={4}
          value={sampleText}
          onChange={(event) => setSampleText(event.target.value)}
          placeholder={'{"data": {"ticket_no": "WO-20260807-001"}}'}
        />
        <p className="text-xs text-muted-foreground">
          样例只用于字段映射预览，请使用合成或脱敏内容，它不会伪装成真实外部请求结果。
        </p>
        {sampleError ? <p className="text-xs text-destructive">{sampleError}</p> : null}
      </div>

      {contractLocked ? (
        <p className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          这个操作已被发布版本使用，请求方式、路径和字段不能再改动。需要变化时请新建一个操作，并让新草稿重新绑定并测试。
        </p>
      ) : null}

      {issues.length ? (
        <ul className="space-y-1 text-xs text-destructive">
          {issues.map((issue) => <li key={issue}>{issue}</li>)}
        </ul>
      ) : null}

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>取消</Button>
        <Button type="button" onClick={submit} disabled={busy || issues.length > 0}>
          {isNew ? "添加操作" : "保存操作"}
        </Button>
      </div>
    </div>
  );
}

export default ConnectionOperationEditor;
