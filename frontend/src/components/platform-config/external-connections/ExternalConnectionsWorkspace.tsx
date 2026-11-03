"use client";

import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Loader2, Plug, Plus, RefreshCw, Search } from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  checkManagedExternalConnection,
  createManagedExternalConnection,
  createManagedExternalOperation,
  deleteManagedExternalOperation,
  getManagedExternalConnection,
  listManagedExternalConnections,
  updateManagedExternalConnection,
  updateManagedExternalOperation,
  type ExternalConnection,
  type ExternalConnectionAuthType,
  type ExternalOperation,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";

import ConnectionOperationEditor from "./ConnectionOperationEditor";
import {
  AUTH_TYPE_LABELS,
  FIELD_LOCATION_LABELS,
  connectionErrorMessage,
  connectionReadiness,
  connectionReadinessLabel,
  connectionUsageLabel,
  lastCheckedLabel,
  operationContractLocked,
  operationDeletable,
  operationEffectLabel,
  operationStatusLabel,
  searchConnections,
  type OperationDraft,
} from "./external-connections-view";

const READINESS_BADGE: Record<string, string> = {
  connected: "border-success-border bg-success-bg text-success-fg",
  needs_recheck: "border-warning-border bg-warning-bg text-warning-fg",
  needs_attention: "border-warning-border bg-warning-bg text-warning-fg",
  disabled: "border-faint bg-secondary text-muted-foreground",
};

function errorMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    const detail = error.detail as { error?: string } | string | undefined;
    const code = typeof detail === "string" ? detail : detail?.error;
    return connectionErrorMessage(code);
  }
  return connectionErrorMessage(null);
}

type BasicDraft = {
  display_name: string;
  base_url: string;
  auth_type: ExternalConnectionAuthType;
  auth_header_name: string;
  secret: string;
};

function basicDraftOf(connection: ExternalConnection): BasicDraft {
  return {
    display_name: connection.display_name,
    base_url: connection.base_url,
    auth_type: connection.auth_type,
    auth_header_name: String((connection.auth_config as Record<string, unknown>)?.header_name ?? ""),
    secret: "",
  };
}

/**
 * 信息中心 › 外部系统连接.
 *
 * One administrator page: create, edit, check, replace the secret, enable /
 * disable and configure the fixed operations a capability or flow may pick.
 * The secret is write-only in both directions — it is submitted and cleared,
 * and no read ever returns it or a reversible mask.
 */
export function ExternalConnectionsWorkspace() {
  const [connections, setConnections] = useState<ExternalConnection[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<ExternalConnection | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [basic, setBasic] = useState<BasicDraft | null>(null);
  const [replacingSecret, setReplacingSecret] = useState(false);
  const [operationEditor, setOperationEditor] = useState<{ mode: "create" } | { mode: "edit"; operationId: string } | null>(null);
  const [creating, setCreating] = useState(false);
  const [newConnection, setNewConnection] = useState({ connection_id: "", display_name: "", base_url: "" });
  const detailHeadingRef = useRef<HTMLHeadingElement | null>(null);

  const reload = useCallback(async (preferredId?: string) => {
    setLoading(true);
    try {
      const list = await listManagedExternalConnections();
      setConnections(list);
      const next = list.find((item) => item.connection_id === preferredId) ?? list[0] ?? null;
      setSelectedId(next?.connection_id ?? "");
      setError(null);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      setBasic(null);
      return;
    }
    let alive = true;
    void getManagedExternalConnection(selectedId)
      .then((connection) => {
        if (!alive) return;
        setDetail(connection);
        setBasic(basicDraftOf(connection));
        setReplacingSecret(false);
        setOperationEditor(null);
      })
      .catch((caught) => { if (alive) setError(errorMessage(caught)); });
    return () => { alive = false; };
  }, [selectedId]);

  const visible = useMemo(() => searchConnections(connections, query), [connections, query]);

  async function run(action: () => Promise<ExternalConnection>, successText: string) {
    setBusy(true);
    setError(null);
    try {
      const updated = await action();
      setDetail(updated);
      setBasic(basicDraftOf(updated));
      setReplacingSecret(false);
      setConnections((current) =>
        current.some((item) => item.connection_id === updated.connection_id)
          ? current.map((item) => (item.connection_id === updated.connection_id ? updated : item))
          : [...current, updated],
      );
      toast.success(successText);
      return updated;
    } catch (caught) {
      const message = errorMessage(caught);
      setError(message);
      toast.error(message);
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function saveBasic() {
    if (!detail || !basic) return;
    const payload: Parameters<typeof updateManagedExternalConnection>[1] = {};
    if (basic.display_name !== detail.display_name) payload.display_name = basic.display_name;
    if (basic.base_url !== detail.base_url) payload.base_url = basic.base_url;
    if (basic.auth_type !== detail.auth_type) payload.auth_type = basic.auth_type;
    if (basic.auth_type === "api_key_header") payload.auth_config = { header_name: basic.auth_header_name };
    if (replacingSecret && basic.secret) payload.secret = basic.secret;
    if (Object.keys(payload).length === 0) {
      toast.message("没有需要保存的修改");
      return;
    }
    await run(() => updateManagedExternalConnection(detail.connection_id, payload), "已保存修改");
  }

  async function submitOperation(draft: OperationDraft) {
    if (!detail) return;
    const payload = {
      operation_id: draft.operation_id,
      display_name: draft.display_name,
      status: draft.status,
      effect: draft.effect,
      method: draft.method,
      path: draft.path,
      request_fields: draft.request_fields.map((field) => ({
        field_key: field.field_key,
        display_name: field.display_name,
        type: field.type as ExternalOperation["request_fields"][number]["type"],
        required: field.required,
        location: field.location as ExternalOperation["request_fields"][number]["location"],
      })),
      response_format: "json" as const,
      response_fields: draft.response_fields.map((field) => ({
        field_key: field.field_key,
        display_name: field.display_name,
        type: field.type as ExternalOperation["response_fields"][number]["type"],
        required: field.required,
        source_path: field.source_path,
      })),
      sample_response: draft.sample_response ?? null,
    };
    const result = operationEditor?.mode === "edit"
      ? await run(
        () => updateManagedExternalOperation(detail.connection_id, operationEditor.operationId, payload),
        "已保存操作",
      )
      : await run(() => createManagedExternalOperation(detail.connection_id, payload), "已添加操作");
    if (result) setOperationEditor(null);
  }

  if (loading) {
    return (
      <div className="flex min-h-[40vh] items-center justify-center text-sm text-muted-foreground">
        <Loader2 className="mr-2 size-5 animate-spin" aria-hidden="true" />正在加载外部系统连接…
      </div>
    );
  }

  const readiness = detail ? connectionReadiness(detail) : "disabled";

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-page-title">外部系统连接</h1>
          <p className="mt-1 text-caption text-muted-foreground">由信息中心统一配置，能力和流程只选择可用操作。</p>
        </div>
        <Button onClick={() => setCreating(true)}>
          <Plus className="mr-2 size-4" aria-hidden="true" />新建连接
        </Button>
      </div>

      {error ? (
        <div role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      <Dialog open={creating} onOpenChange={setCreating}><DialogContent><DialogHeader><DialogTitle>新建连接</DialogTitle><DialogDescription>填写院内系统的名称、标识与服务地址。</DialogDescription></DialogHeader>          <div className="grid gap-4">
            <div className="space-y-1.5">
              <Label htmlFor="new-connection-name">连接名称</Label>
              <Input
                id="new-connection-name"
                value={newConnection.display_name}
                onChange={(event) => setNewConnection((current) => ({ ...current, display_name: event.target.value }))}
                placeholder="院内工单系统"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="new-connection-id">连接编号</Label>
              <Input
                id="new-connection-id"
                value={newConnection.connection_id}
                onChange={(event) => setNewConnection((current) => ({ ...current, connection_id: event.target.value }))}
                placeholder="ticket_system"
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="new-connection-url">服务地址</Label>
              <Input
                id="new-connection-url"
                value={newConnection.base_url}
                onChange={(event) => setNewConnection((current) => ({ ...current, base_url: event.target.value }))}
                placeholder="https://workorder.hospital.local"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreating(false)} disabled={busy}>取消</Button>
            <Button
              disabled={busy || !newConnection.connection_id || !newConnection.display_name || !newConnection.base_url}
              onClick={async () => {
                const created = await run(() => createManagedExternalConnection(newConnection), "已创建连接");
                if (created) {
                  setCreating(false);
                  setNewConnection({ connection_id: "", display_name: "", base_url: "" });
                  setSelectedId(created.connection_id);
                }
              }}
            >
              创建
            </Button>
          </DialogFooter>
</DialogContent></Dialog>

      <div className={selectedId ? "grid gap-4 lg:grid-cols-[minmax(18rem,22rem)_minmax(0,1fr)]" : "grid gap-4"}>
        <section className="flex flex-col rounded-lg border border-border bg-card" aria-label="连接列表">
          <div className="border-b border-border p-3">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                aria-label="搜索连接"
                className="pl-9"
                placeholder="搜索连接"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
          </div>
          <ul className="flex-1 divide-y divide-border-faint">
            {visible.length === 0 ? (
              <li className="px-4 py-6 text-sm text-muted-foreground">还没有配置外部系统连接。</li>
            ) : null}
            {visible.map((connection) => {
              const state = connectionReadiness(connection);
              const selected = connection.connection_id === selectedId;
              return (
                <li key={connection.connection_id}>
                  <button
                    type="button"
                    aria-current={selected ? "true" : undefined}
                    data-connection-row={connection.connection_id}
                    onClick={() => {
                      setSelectedId(connection.connection_id);
                      window.requestAnimationFrame(() => detailHeadingRef.current?.focus());
                    }}
                    className={cn(
                      "flex w-full items-center gap-3 px-4 py-3 text-left transition-colors",
                      selected ? "bg-primary/5 ring-1 ring-inset ring-primary/40" : "hover:bg-secondary",
                    )}
                  >
                    <Plug className="size-5 shrink-0 text-primary" aria-hidden="true" />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="truncate text-body-medium text-foreground">{connection.display_name}</span>
                        <Badge variant="outline" className={READINESS_BADGE[state]}>
                          {connectionReadinessLabel(connection)}
                        </Badge>
                      </span>
                      <span className="mt-0.5 block text-caption-light text-muted-foreground">
                        {connectionUsageLabel(connection.in_use_count)} · {lastCheckedLabel(connection.last_checked_at)}
                      </span>
                    </span>
                    <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
          <div className="border-t border-border px-4 py-2 text-caption-light text-muted-foreground">
            共 {connections.length} 个连接
          </div>
        </section>

        {selectedId ? <>
        <section className="rounded-lg border border-border bg-card" aria-label="连接详情">
          {!detail || !basic ? (
            <div className="flex min-h-[20rem] items-center justify-center text-sm text-muted-foreground">
              选择左侧的一个连接查看详情。
            </div>
          ) : (
            <div className="flex h-full flex-col">
              <header className="flex items-center gap-3 border-b border-border px-5 py-4">
                <Plug className="size-6 text-primary" aria-hidden="true" />
                <h2 ref={detailHeadingRef} tabIndex={-1} className="text-base font-semibold outline-none">
                  {detail.display_name}
                </h2>
                <Badge variant="outline" className={READINESS_BADGE[readiness]}>
                  {detail.status === "active" ? "已启用" : "已停用"}
                </Badge>
              </header>

              <div className="flex-1 space-y-6 overflow-y-auto px-5 py-4">
                <section className="space-y-3" aria-label="A. 基本信息">
                  <h3 className="text-sm font-semibold">A. 基本信息</h3>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div className="space-y-1.5">
                      <Label htmlFor="connection-name">连接名称</Label>
                      <Input
                        id="connection-name"
                        value={basic.display_name}
                        onChange={(event) => setBasic({ ...basic, display_name: event.target.value })}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="connection-url">服务地址</Label>
                      <Input
                        id="connection-url"
                        value={basic.base_url}
                        onChange={(event) => setBasic({ ...basic, base_url: event.target.value })}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="connection-auth">认证方式</Label>
                      <select
                        id="connection-auth"
                        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                        value={basic.auth_type}
                        onChange={(event) => setBasic({ ...basic, auth_type: event.target.value as ExternalConnectionAuthType })}
                      >
                        {Object.entries(AUTH_TYPE_LABELS).map(([value, label]) => (
                          <option key={value} value={value}>{label}</option>
                        ))}
                      </select>
                    </div>
                    {basic.auth_type === "api_key_header" ? (
                      <div className="space-y-1.5">
                        <Label htmlFor="connection-header">请求头名称</Label>
                        <Input
                          id="connection-header"
                          value={basic.auth_header_name}
                          onChange={(event) => setBasic({ ...basic, auth_header_name: event.target.value })}
                          placeholder="X-Api-Key"
                        />
                      </div>
                    ) : null}
                    <div className="space-y-1.5">
                      <Label htmlFor="connection-secret">密钥</Label>
                      {replacingSecret ? (
                        <div className="flex gap-2">
                          <Input
                            id="connection-secret"
                            type="password"
                            autoComplete="new-password"
                            value={basic.secret}
                            onChange={(event) => setBasic({ ...basic, secret: event.target.value })}
                            placeholder="输入新的密钥"
                          />
                          <Button
                            variant="outline"
                            onClick={() => { setReplacingSecret(false); setBasic({ ...basic, secret: "" }); }}
                          >
                            取消
                          </Button>
                        </div>
                      ) : (
                        <div className="flex items-center justify-between gap-3">
                          <span className="text-sm text-muted-foreground" data-testid="secret-state">
                            {detail.secret_configured ? "密钥已保存" : "尚未配置密钥"}
                          </span>
                          <Button variant="outline" onClick={() => setReplacingSecret(true)}>更换密钥</Button>
                        </div>
                      )}
                      <p className="text-xs text-muted-foreground">
                        密钥保存后不再显示，也不会出现在能力、流程、运行记录或日志中。
                      </p>
                    </div>
                  </div>
                </section>

                <Separator />

                <section className="space-y-3" aria-label="B. 可用操作">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold">B. 可用操作</h3>
                    <Button size="sm" variant="outline" onClick={() => setOperationEditor({ mode: "create" })}>
                      <Plus className="mr-1 size-4" aria-hidden="true" />新建操作
                    </Button>
                  </div>
                  {detail.operations.length === 0 ? (
                    <p className="text-sm text-muted-foreground">还没有配置可用操作。能力和流程只能使用这里配置的操作。</p>
                  ) : null}
                  <ul className="space-y-3">
                    {detail.operations.map((operation) => (
                      <li key={operation.operation_id} className="rounded-lg border border-border-faint p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-body-medium text-foreground">{operation.display_name}</span>
                          <Badge
                            variant="outline"
                            className={operation.status === "active"
                              ? "border-success-border bg-success-bg text-success-fg"
                              : "border-faint bg-secondary text-muted-foreground"}
                          >
                            {operationStatusLabel(operation.status)}
                          </Badge>
                          <span className="text-caption-light text-muted-foreground">
                            {operationEffectLabel(operation.effect)} · {connectionUsageLabel(operation.in_use_count)}
                          </span>
                          <span className="ml-auto flex gap-2">
                            <Button size="sm" variant="ghost" onClick={() => setOperationEditor({ mode: "edit", operationId: operation.operation_id })}>
                              编辑
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              disabled={busy || !operationDeletable(operation)}
                              title={operationDeletable(operation) ? undefined : connectionErrorMessage("operation_referenced_by_published")}
                              onClick={() => {
                                if (!window.confirm(`确认删除操作「${operation.display_name}」？`)) return;
                                void run(
                                  () => deleteManagedExternalOperation(detail.connection_id, operation.operation_id),
                                  "已删除操作",
                                );
                              }}
                            >
                              删除
                            </Button>
                          </span>
                        </div>
                        <dl className="mt-2 grid gap-x-6 gap-y-1 text-caption-light sm:grid-cols-2">
                          <div className="flex gap-2">
                            <dt className="text-muted-foreground">请求方式</dt>
                            <dd className="text-foreground">{operation.method}</dd>
                          </div>
                          <div className="flex gap-2">
                            <dt className="text-muted-foreground">接口路径</dt>
                            <dd className="truncate text-foreground">{operation.path}</dd>
                          </div>
                        </dl>
                        <div className="mt-2 space-y-1.5">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-caption-light text-muted-foreground">发送字段</span>
                            {operation.request_fields.length === 0 ? (
                              <span className="text-caption-light text-muted-foreground">无</span>
                            ) : null}
                            {operation.request_fields.map((field) => (
                              <Badge key={field.field_key} variant="secondary">
                                {field.display_name}
                                <span className="ml-1 text-muted-foreground">{FIELD_LOCATION_LABELS[field.location]}</span>
                              </Badge>
                            ))}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-caption-light text-muted-foreground">返回字段</span>
                            {operation.response_fields.length === 0 ? (
                              <span className="text-caption-light text-muted-foreground">无</span>
                            ) : null}
                            {operation.response_fields.map((field) => (
                              <Badge key={field.field_key} variant="secondary">{field.display_name}</Badge>
                            ))}
                          </div>
                        </div>
                        {operationContractLocked(operation) ? (
                          <p className="mt-2 text-caption-light text-warning-fg">
                            已被发布版本使用，请求方式、路径和字段不可修改。
                          </p>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                  {operationEditor ? (
                    <ConnectionOperationEditor
                      // Defence in depth for the same rule the editor enforces
                      // internally: one form instance per edited object, so a
                      // half-typed contract can never follow the user to a
                      // different operation.
                      key={operationEditor.mode === "edit" ? operationEditor.operationId : "create"}
                      operation={
                        operationEditor.mode === "edit"
                          ? detail.operations.find((item) => item.operation_id === operationEditor.operationId) ?? null
                          : null
                      }
                      contractLocked={
                        operationEditor.mode === "edit"
                        && operationContractLocked(
                          detail.operations.find((item) => item.operation_id === operationEditor.operationId)
                          ?? { in_use_count: 0 },
                        )
                      }
                      busy={busy}
                      onCancel={() => setOperationEditor(null)}
                      onSubmit={(draft) => void submitOperation(draft)}
                    />
                  ) : null}
                  <p className="text-caption-light text-muted-foreground">能力和流程只能使用这里配置的操作。</p>
                </section>

                <Separator />

                <section className="space-y-3" aria-label="C. 检查与测试">
                  <h3 className="text-sm font-semibold">C. 检查与测试</h3>
                  <div className="flex flex-wrap items-center gap-3">
                    <span className="text-sm text-muted-foreground">上次检查</span>
                    <span className="text-sm text-foreground" data-testid="last-check">
                      {lastCheckedLabel(detail.last_checked_at)} · {connectionReadinessLabel(detail)}
                    </span>
                    <Button
                      variant="outline"
                      className="ml-auto"
                      disabled={checking || busy}
                      onClick={async () => {
                        setChecking(true);
                        try {
                          const updated = await checkManagedExternalConnection(detail.connection_id);
                          setDetail(updated);
                          setConnections((current) =>
                            current.map((item) => (item.connection_id === updated.connection_id ? updated : item)),
                          );
                          if (updated.check_result?.ok) toast.success("连接正常");
                          else toast.error(connectionErrorMessage(updated.check_result?.detail));
                        } catch (caught) {
                          const message = errorMessage(caught);
                          setError(message);
                          toast.error(message);
                        } finally {
                          setChecking(false);
                        }
                      }}
                    >
                      {checking ? <Loader2 className="mr-2 size-4 animate-spin" aria-hidden="true" /> : <RefreshCw className="mr-2 size-4" aria-hidden="true" />}
                      检查连接
                    </Button>
                  </div>
                  <p className="text-caption-light text-muted-foreground">
                    检查连接只验证连接和认证可用，不会执行会创建或修改业务数据的操作。保存成功不等于连接检查成功。
                  </p>
                </section>
              </div>

              <footer className="flex flex-wrap items-center gap-2 border-t border-border px-5 py-3">
                <Button
                  variant="ghost"
                  className="text-destructive"
                  disabled={busy}
                  onClick={() => {
                    const next = detail.status === "active" ? "inactive" : "active";
                    if (next === "inactive" && detail.in_use_count > 0
                      && !window.confirm(`当前有 ${detail.in_use_count} 项在用。停用后它们将无法测试、发布或运行，确认停用？`)) {
                      return;
                    }
                    void run(
                      () => updateManagedExternalConnection(detail.connection_id, { status: next }),
                      next === "inactive" ? "已停用连接" : "已启用连接",
                    );
                  }}
                >
                  {detail.status === "active" ? "停用连接" : "启用连接"}
                </Button>
                <span className="ml-auto flex gap-2">
                  <Button variant="outline" disabled={busy} onClick={() => setBasic(basicDraftOf(detail))}>取消</Button>
                  <Button disabled={busy} onClick={() => void saveBasic()}>保存修改</Button>
                </span>
              </footer>
            </div>
          )}
        </section>
        </> : null}
      </div>
    </div>
  );
}

export default ExternalConnectionsWorkspace;
