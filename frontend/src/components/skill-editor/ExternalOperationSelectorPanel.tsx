"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, Plug } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { getExternalOperationCatalog, type ExternalOperationCatalog } from "@/lib/api";

import {
  EMPTY_CATALOG_MESSAGE,
  bindingKey,
  catalogIsEmpty,
  describeBindingsForApply,
  externalOperationsRuntimeEligible,
  normalizeBindings,
  resolveBindings,
  toggleBinding,
  type ExternalOperationEligibilityInput,
  type OperationBinding,
} from "./external-operation-selection";

type Props = ExternalOperationEligibilityInput & {
  bindings: OperationBinding[];
  onChange: (bindings: OperationBinding[]) => void;
  disabled?: boolean;
  /** Set on an already-published version so the copy names the consequence. */
  editingPublished?: boolean;
};

/**
 * "可使用的外部操作" — the Skill half of the shared external operation wiring.
 *
 * The author picks business operations grouped by system. Address, auth method
 * and secret are structurally absent from the member-safe catalog this reads,
 * so they cannot leak here. Saving a change goes through the ordinary
 * create-version flow, which means an edit to a published Skill produces a new
 * unpublished version and never rewrites the published one.
 */
export function ExternalOperationSelectorPanel({
  bindings,
  onChange,
  disabled = false,
  editingPublished = false,
  ...eligibility
}: Props) {
  const eligible = externalOperationsRuntimeEligible(eligibility);
  const [catalog, setCatalog] = useState<ExternalOperationCatalog | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!eligible) return;
    let alive = true;
    setLoading(true);
    void getExternalOperationCatalog()
      .then((next) => { if (alive) { setCatalog(next); setFailed(false); } })
      .catch(() => { if (alive) { setCatalog(null); setFailed(true); } })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [eligible]);

  const selected = useMemo(() => new Set(normalizeBindings(bindings).map(bindingKey)), [bindings]);
  const preview = useMemo(
    () => describeBindingsForApply(resolveBindings(normalizeBindings(bindings), catalog)),
    [bindings, catalog],
  );

  // Not an eligible runtime: the section does not exist at all. Rendering a
  // disabled version would advertise a capability this runtime cannot hold.
  if (!eligible) return null;

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="flex items-center gap-2 text-sm">
          <Plug className="size-4 text-primary" aria-hidden="true" />可使用的外部操作
        </CardTitle>
        <CardDescription>
          默认不选择任何操作。只有在这里明确勾选后，这个能力才能读取或写入对应的院内系统。
          {editingPublished ? "保存后会创建一个新的未发布版本，已发布版本不会被改动。" : null}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {loading ? (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />正在读取可用操作…
          </p>
        ) : null}
        {failed ? (
          <p className="text-sm text-muted-foreground">暂时读不到可用操作，请稍后再试。</p>
        ) : null}
        {!loading && !failed && catalogIsEmpty(catalog) ? (
          <p className="text-sm text-muted-foreground">{EMPTY_CATALOG_MESSAGE}</p>
        ) : null}

        {(catalog?.connections ?? []).map((connection) => (
          <section key={connection.connection_id} className="space-y-2">
            <h4 className="text-body-medium text-foreground">{connection.display_name}</h4>
            <ul className="space-y-1.5">
              {connection.operations.map((operation) => {
                const binding = { connection_id: connection.connection_id, operation_id: operation.operation_id };
                const key = bindingKey(binding);
                const checked = selected.has(key);
                return (
                  <li key={key}>
                    <label className="flex cursor-pointer items-start gap-2 rounded-md px-2 py-1.5 hover:bg-secondary">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={checked}
                        disabled={disabled}
                        onChange={() => onChange(toggleBinding(normalizeBindings(bindings), binding))}
                      />
                      <span className="min-w-0">
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="text-sm text-foreground">{operation.display_name}</span>
                          <Badge variant="secondary">
                            {operation.effect === "write" ? "写入数据" : "读取数据"}
                          </Badge>
                        </span>
                        <span className="mt-0.5 block text-caption-light text-muted-foreground">
                          发送：{operation.request_fields.map((field) => field.display_name).join("、") || "无"}
                          {" · "}
                          返回：{operation.response_fields.map((field) => field.display_name).join("、") || "无"}
                        </span>
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}

        {preview.lines.length || preview.unresolved.length ? (
          <div className="space-y-1 rounded-md border border-border-faint bg-secondary/40 px-3 py-2">
            {preview.lines.map((line) => (
              <p key={line} className="text-caption text-foreground">{line}</p>
            ))}
            {preview.unresolved.map((line, index) => (
              <p key={`${line}-${index}`} className="text-caption text-destructive">{line}</p>
            ))}
          </div>
        ) : null}

        <p className="text-caption-light text-muted-foreground">
          写入类操作在测试时默认只检查字段映射，不会真实发送；真实写入需要单独确认，且永不自动重试。
        </p>
      </CardContent>
    </Card>
  );
}

export default ExternalOperationSelectorPanel;
