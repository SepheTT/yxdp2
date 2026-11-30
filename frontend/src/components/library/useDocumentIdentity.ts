"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getDocumentIdentity, type DocumentIdentityCard, type DocumentIdentityView } from "@/lib/api";

/** Drug-label identity fields, in the order a pharmacist reads a label. */
export const DRUG_IDENTITY_FIELDS: Array<[string, string]> = [
  ["generic_name", "通用名"],
  ["ingredient_qualifier", "盐型 / 成分限定"],
  ["dosage_form", "剂型"],
  ["specifications", "规格"],
  ["manufacturer", "生产厂家"],
  ["marketing_authorization_holder", "上市许可持有人"],
  ["approval_number", "批准文号"],
  ["revision_date", "修订日期"],
  ["brand_name", "商品名"],
];

export const IDENTITY_STATE_LABELS: Record<string, string> = {
  pending: "待核对",
  needs_review: "待核对",
  confirmed: "已确认",
};

export const SOURCE_VERSION_LABELS: Record<string, string> = {
  current: "当前原文",
  staged: "待发布新版",
  superseded: "已被替代",
};

/** One short word for the identity card's review state, as the admin row shows it. */
export function identityStatusLabel(view: DocumentIdentityView, detail = false): string {
  if (view.card && view.draft) return detail ? "修改中草稿" : "草稿";
  return IDENTITY_STATE_LABELS[view.state] ?? "待核对";
}

export function sourceVersionLabel(state: string | null | undefined): string {
  return SOURCE_VERSION_LABELS[String(state ?? "")] ?? "当前原文";
}

export function identityIssueLabel(issue: string): string {
  const labels: Record<string, string> = {
    canonical_source_unavailable: "暂无可用原文解析",
    label_order_unreliable: "原文顺序不可确认",
    label_window_discontinuity: "原文片段不连续",
    projection_evidence_text_missing: "原文片段缺失",
  };
  const match = /^(missing|ambiguous)_(.+)$/.exec(issue);
  if (match) {
    const title = DRUG_IDENTITY_FIELDS.find(([key]) => key === match[2])?.[1] ?? "字段";
    return `${title}${match[1] === "missing" ? "缺失" : "有多个候选，需核对"}`;
  }
  return labels[issue] ?? "原文需要进一步核对";
}

/** The card the admin is looking at: the draft under review, else the confirmed card. */
export function currentIdentityCard(view: DocumentIdentityView | null): DocumentIdentityCard | null {
  return view ? view.draft ?? view.card : null;
}

/**
 * Whether the parse the card was extracted from is no longer the current one —
 * every page locator on the card is then stale and confirming would be unsafe.
 */
export function identitySourceChanged(
  card: DocumentIdentityCard | null,
  view: DocumentIdentityView | null,
): boolean {
  return Boolean(
    card
      && view?.source_snapshot
      && Object.entries(card.source_snapshot).some(([key, value]) => view.source_snapshot[key] !== value),
  );
}

/**
 * The file's identity view, loaded once per file. The panel owns it so the
 * summary, the admin rows and both drawers read the same revision; a drawer's
 * mutation hands its result back through `apply`, which ignores results that
 * arrive after the user switched to another file.
 */
export function useDocumentIdentity(fileId: string, enabled: boolean, filename?: string, referenceSource = false) {
  const [view, setView] = useState<DocumentIdentityView | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const currentFile = useRef(fileId);
  currentFile.current = fileId;

  useEffect(() => {
    setView(null);
    setError("");
    if (!enabled) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    void getDocumentIdentity(fileId, referenceSource)
      .then((next) => { if (!cancelled) setView(next); })
      .catch(() => { if (!cancelled) setError("身份信息加载失败，请稍后重新打开这份文件。"); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [fileId, enabled, filename, referenceSource]);

  const apply = useCallback((forFileId: string, next: DocumentIdentityView) => {
    if (forFileId === currentFile.current) setView(next);
  }, []);

  return { view, error, loading, apply };
}
