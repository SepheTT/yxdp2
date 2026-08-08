"use client";

/**
 * One owner for "which external operations exist right now", shared by the
 * Skill review and the Workflow review in step 3.
 *
 * It used to be a bare `Map` that started empty and went back to empty on
 * failure, so three different situations were indistinguishable: still loading,
 * failed to load, and "the catalog is fine and this binding really is gone".
 * The screen therefore said 「请联系信息中心配置该操作」 while the request was
 * still in flight, and Apply stayed enabled through all three.
 *
 * Status is explicit here, and the Apply blocker is derived from it by one pure
 * function so both candidate types answer identically.
 */

import { useEffect, useRef, useState } from "react";

import { getExternalOperationCatalog, type ExternalOperationCatalog } from "@/lib/api";

export type OperationCatalogStatus = "loading" | "ready" | "failed";

export type OperationCatalog = {
  status: OperationCatalogStatus;
  /** `连接:操作` → 「系统 > 业务操作」. Empty unless `status === "ready"`. */
  names: Map<string, string>;
};

/** Business copy for each way the catalog can stop Apply. */
export const OPERATION_CATALOG_COPY = {
  loading: "正在确认这个草稿会用到哪些外部系统，稍等一下再应用。",
  failed: "暂时读不到可用操作清单，无法确认这个草稿会调用哪些外部系统。请稍后重试，或联系信息中心。",
  unresolved: "草稿里有外部操作当前不可用，请联系信息中心配置后再应用。",
} as const;

export function operationCatalogNames(catalog: ExternalOperationCatalog): Map<string, string> {
  const names = new Map<string, string>();
  for (const connection of catalog.connections ?? []) {
    for (const operation of connection.operations ?? []) {
      names.set(
        `${connection.connection_id}:${operation.operation_id}`,
        `${connection.display_name} > ${operation.display_name}`,
      );
    }
  }
  return names;
}

/**
 * Why this candidate must not be applied yet, or `null` when the catalog has
 * nothing to say about it.
 *
 * Deliberately separate from the "unsaved canvas edit" blocker: telling a user
 * to save a draft they never edited would send them looking in the wrong place.
 *
 * A candidate that binds nothing is never blocked — an unbound draft does not
 * wait on a catalog it does not use.
 */
export function operationCatalogApplyBlocker(input: {
  bindingCount: number;
  unresolvedCount: number;
  status: OperationCatalogStatus;
}): string | null {
  if (input.bindingCount <= 0) return null;
  if (input.status === "loading") return OPERATION_CATALOG_COPY.loading;
  if (input.status === "failed") return OPERATION_CATALOG_COPY.failed;
  return input.unresolvedCount > 0 ? OPERATION_CATALOG_COPY.unresolved : null;
}

/**
 * Read the host's member-safe operation catalog once per candidate view.
 *
 * `loadCatalog` is injected in tests; production always reads the same endpoint
 * the manual selector uses, so neither surface can invent a name.
 */
export function useOperationCatalog(
  loadCatalog?: () => Promise<ExternalOperationCatalog>,
): OperationCatalog {
  const [state, setState] = useState<OperationCatalog>({ status: "loading", names: new Map() });
  // The loader is read through a ref and the fetch runs once per mount. Keying
  // the effect on the loader's identity would re-fetch on every render for any
  // caller that passes an inline function — and since each result is a fresh
  // object, that is an unbounded loop rather than a wasted request.
  const loadRef = useRef(loadCatalog);
  loadRef.current = loadCatalog;
  useEffect(() => {
    let alive = true;
    const load = loadRef.current ?? (() => getExternalOperationCatalog());
    void load()
      .then((raw) => {
        if (alive) setState({ status: "ready", names: operationCatalogNames(raw) });
      })
      .catch(() => {
        // Failure must never look like "ready with nothing bound": that is what
        // let a run start against an unknown catalog.
        if (alive) setState({ status: "failed", names: new Map() });
      });
    return () => { alive = false; };
  }, []);
  return state;
}
