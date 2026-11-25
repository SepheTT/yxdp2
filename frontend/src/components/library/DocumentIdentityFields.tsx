import { Button } from "@/components/ui/button";
import {
  currentIdentityCard,
  identityIssueLabel,
  identityStatusLabel,
  identitySourceChanged,
} from "@/components/library/useDocumentIdentity";
import type { DocumentIdentityView } from "@/lib/api";

const fields = [
  ["generic_name", "通用名"],
  ["dosage_form", "剂型"],
  ["manufacturer", "生产厂家"],
  ["specifications", "规格"],
  ["approval_number", "批准文号"],
] as const;

export function DocumentIdentityFields({
  view,
  conflict,
  review,
  showMaintenance = true,
  identityNoticeShown = false,
}: {
  view: DocumentIdentityView;
  conflict?: string;
  review?: { href: string };
  showMaintenance?: boolean;
  identityNoticeShown?: boolean;
}) {
  if (!showMaintenance) {
    const isFormalLabel = (view.formal?.doc_type ?? view.card?.proposed_changes?.doc_type) === "drug_label";
    const isDraftLabel = view.draft?.proposed_changes?.doc_type === "drug_label";
    if (!isFormalLabel && !isDraftLabel) return null;

    // Confirmation follows the file, even if a reparse replaced the source locators.
    const confirmedCard = isFormalLabel && view.state === "confirmed" ? view.card : null;
    const staleFields = new Set(view.confirmed_stale_filename_fields ?? view.stale_filename_fields);
    const confirmedFields = fields.flatMap(([key, label]) => {
      if (staleFields.has(`product.${key}`)) return [];
      const raw = confirmedCard?.product[key];
      const value = typeof raw === "string" ? raw.trim()
        : key === "specifications" && Array.isArray(raw) ? raw.map((item) => item.trim()).filter(Boolean).join("、")
        : "";
      return value ? [{ key, label, value }] : [];
    });

    return (
      <>
        {confirmedFields.length > 0 ? (
          <section className="space-y-2 px-3 pt-2 text-xs" aria-label="资料身份">
            <h4 className="font-medium text-foreground">资料身份</h4>
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
              {confirmedFields.map(({ key, label, value }) => (
                <div className="contents" key={key}>
                  <dt className="text-muted-foreground">{label}</dt>
                  <dd className="break-words">{value}</dd>
                </div>
              ))}
            </dl>
          </section>
        ) : null}
        {!confirmedFields.some(({ key }) => key === "approval_number") ? (
          <p className="px-3 pt-2 text-xs leading-5 text-warning-fg">批准文号尚未确认，请核对原件。</p>
        ) : null}
      </>
    );
  }

  const card = currentIdentityCard(view);
  const isLabel = (card?.proposed_changes?.doc_type ?? view.formal?.doc_type) === "drug_label";
  if (!isLabel && !conflict) return null;

  const sourceChanged = identitySourceChanged(card, view);
  const staleFields = new Set(view.stale_filename_fields);
  const showApprovalReasonInField = isLabel && card?.issues.includes("ambiguous_approval_number")
    && (!card.product.approval_number || sourceChanged || staleFields.has("product.approval_number"));
  const issues = new Set(
    (card?.issues ?? []).filter(issue => !issue.startsWith("missing_")
      && !(showApprovalReasonInField && issue === "ambiguous_approval_number")).map(identityIssueLabel)
      .filter(label => !identityNoticeShown || label !== "原文需要进一步核对"),
  );
  if (sourceChanged) issues.add("资料已更新，识别结果待重新核对");
  if (staleFields.size) issues.add("文件名已更改，原文件名提供的依据待重新核对");
  if (!card && !identityNoticeShown) issues.add("这份资料的身份待确认");
  if (conflict) issues.add(conflict);

  return (
    <section className="space-y-2 rounded-md border border-faint p-3 text-xs" aria-label="资料身份">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <h4 className="font-medium text-foreground">资料身份</h4>
        {(!identityNoticeShown || identityStatusLabel(view, true) !== "待核对") &&
          <span className="text-muted-foreground">{identityStatusLabel(view, true)}</span>}
      </div>
      {isLabel ? <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        {fields.map(([key, label]) => {
          const raw = card?.product[key];
          const field = `product.${key}`;
          const value = Array.isArray(raw) ? raw.join("、") : raw;
          const basis = card?.provenance?.[field];
          const source = Array.isArray(basis) && basis.length ? null
            : basis && !Array.isArray(basis) && (basis.source === "title" || basis.source === "filename") ? "文件名"
            : basis && !Array.isArray(basis) && basis.manual_basis ? "人工核对" : "依据待核对";
          return (
            <div className="contents" key={key}>
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="break-words">
                {value && !sourceChanged && !staleFields.has(field) ? (
                  <>{value}{source && <> <span className="text-muted-foreground">{source}</span></>}</>
                ) : key === "approval_number" && showApprovalReasonInField
                  ? <span className="text-warning-fg">有多个候选，需核对</span>
                  : <span className="text-muted-foreground">待确认</span>}
              </dd>
            </div>
          );
        })}
      </dl> : null}
      {issues.size > 0 ? (
        <ul className="space-y-1 text-warning-fg">
          {Array.from(issues, (issue) => <li key={issue}>{issue}</li>)}
        </ul>
      ) : null}
      {review ? (
        <Button variant="outline" size="sm" asChild><a href={review.href}>到详情校对身份</a></Button>
      ) : null}
    </section>
  );
}
