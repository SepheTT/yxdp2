"use client";

/**
 * Step-2 资料库 picker for a new 流程.
 *
 * It reads the host's member-safe catalog — the same one the flow editor's
 * knowledge step selects from — so a folder appears here only if this user may
 * read it, and its readiness is the host's own probe rather than a guess. No
 * knowledge interface is defined here and no retrieval setting is exposed.
 */

import { useEffect, useState } from "react";
import { BookOpen, Loader2 } from "lucide-react";

import { getWorkflowV2ResourceCatalog } from "@/lib/api";
import { cn } from "@/lib/utils";

import {
  MAX_AUTHORING_COLLECTIONS,
  authoringCollectionLimitReached,
  describeAuthoringCollection,
  toggleAuthoringCollection,
  type AuthoringCollectionOption,
} from "./authoring-collection-selection";

export type AuthoringCollectionPickerProps = {
  selected: string[];
  onChange: (next: string[]) => void;
  disabled?: boolean;
  /** Injected in tests; production always reads the host catalog. */
  loadCatalog?: () => Promise<{ collections: AuthoringCollectionOption[] }>;
};

export function AuthoringCollectionPicker({
  selected,
  onChange,
  disabled = false,
  loadCatalog,
}: AuthoringCollectionPickerProps) {
  const [options, setOptions] = useState<AuthoringCollectionOption[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    const load = loadCatalog ?? (() => getWorkflowV2ResourceCatalog());
    void load()
      .then((catalog) => {
        if (!live) return;
        setOptions(
          (catalog.collections ?? []).map((item) => ({
            id: String(item.id ?? ""),
            display_name: String(item.display_name ?? ""),
            ready: item.ready !== false,
            reason_code: item.reason_code ?? null,
            document_count: Number(item.document_count ?? 0),
          })),
        );
      })
      .catch(() => {
        if (live) setFailed(true);
      });
    return () => {
      live = false;
    };
  }, [loadCatalog]);

  const atLimit = authoringCollectionLimitReached(selected);

  return (
    <div className="rounded-lg border border-border p-3" data-testid="authoring-collection-picker">
      <div className="flex items-center gap-2">
        <BookOpen className="h-4 w-4 text-muted-foreground" />
        <h3 className="text-sm font-medium">按资料库检索</h3>
      </div>
      {/* This deliberately does not promise live membership. Applying or
          publishing freezes the folder into the documents that are readable and
          indexed at that moment, so telling the user that anything dropped into
          the folder later joins this version would misstate both the knowledge
          scope and the audit boundary. */}
      <p className="mt-1 text-xs text-muted-foreground">
        选中的资料库，会把应用/发布这一版时可用的文档整批纳入检索；之后新加进资料库的文档，要再存一版并重新测试发布才会用上。
        上面的绑定资料只针对你挑的那几份文件。
      </p>

      {failed ? (
        <p className="mt-2 text-xs text-destructive" data-testid="authoring-collection-error">
          暂时读不到资料库列表，可以先不选，之后在流程编辑器里再补。
        </p>
      ) : options === null ? (
        <p className="mt-2 flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          正在读取可用资料库…
        </p>
      ) : options.length === 0 ? (
        <p className="mt-2 text-xs text-muted-foreground" data-testid="authoring-collection-empty">
          还没有你可以使用的资料库。
        </p>
      ) : (
        <ul className="mt-2 space-y-1" data-testid="authoring-collection-options">
          {options.map((option) => {
            const picked = selected.includes(option.id);
            return (
              <li key={option.id}>
                <button
                  type="button"
                  data-collection-id={option.id}
                  data-picked={picked ? "true" : "false"}
                  disabled={disabled || (!picked && atLimit)}
                  onClick={() => onChange(toggleAuthoringCollection(selected, option.id))}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md border px-2 py-1.5 text-left text-xs transition",
                    picked ? "border-primary bg-primary/5" : "border-transparent hover:border-border",
                    (disabled || (!picked && atLimit)) && "cursor-not-allowed opacity-60",
                  )}
                >
                  <span
                    className={cn(
                      "flex h-4 w-4 shrink-0 items-center justify-center rounded border",
                      picked ? "border-primary bg-primary text-primary-foreground" : "border-slate-300",
                    )}
                  >
                    {picked ? "✓" : ""}
                  </span>
                  <span className={cn("min-w-0 flex-1", option.ready === false && "text-muted-foreground")}>
                    {describeAuthoringCollection(option)}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {atLimit ? (
        <p className="mt-2 text-xs text-muted-foreground" data-testid="authoring-collection-limit">
          最多同时使用 {MAX_AUTHORING_COLLECTIONS} 个资料库。
        </p>
      ) : null}
    </div>
  );
}

export default AuthoringCollectionPicker;
