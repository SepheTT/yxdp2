"use client";

import { useContext, useEffect, useState, type ReactNode } from "react";
import { Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { LibraryFilePreviewBody } from "@/components/library/LibraryFilePreviewDialog";
import { ReferenceSourceContext } from "@/components/library/ReferenceSourceContext";
import {
  DRUG_IDENTITY_FIELDS,
  identityIssueLabel,
  identitySourceChanged,
  identityStatusLabel,
} from "@/components/library/useDocumentIdentity";
import { DOCUMENT_TYPES, documentTypeLabel } from "@/lib/document-types";
import { localTime } from "@/lib/local-time";
import { cn } from "@/lib/utils";
import {
  mutateDocumentIdentity,
  type DocumentIdentityCard,
  type DocumentIdentityMutation,
  type DocumentIdentityView,
  type LibraryFile,
} from "@/lib/api";

const EVENT_LABELS: Record<string, string> = {
  extract: "系统自动抽取",
  extract_reuse: "复用上次抽取结果",
  edit: "保存草稿",
  precheck: "预核对",
  confirm: "确认身份",
  preference: "本院在用设置",
  batch_doc_type: "批量修改资料类型",
  stage: "设为新版",
  publish: "发布新版",
  undo: "撤销替代",
  family: "设为重复副本",
  exclude: "默认检索设置",
};

/** Keys the old card shows as free text in "更多字段"; diseases/drugs anchors go there too. */
const MORE_PROVENANCE_PREFIXES: Array<[string, string]> = [["drugs.", "药物标签"], ["diseases.", "疾病标签"]];

function lines(value: string) {
  return value.split("\n").map((s) => s.trim()).filter(Boolean);
}

function uniquePages(anchors: Array<{ page_no: number | null }>): number[] {
  return Array.from(new Set(anchors.map((a) => a.page_no).filter((p): p is number => typeof p === "number" && p > 0)))
    .sort((a, b) => a - b);
}

function fieldProvenance(card: DocumentIdentityCard, key: string): { pages: number[]; note: string | null } {
  const entry = card.provenance?.[key] ?? card.provenance?.[`product.${key}`];
  if (!entry) return { pages: [], note: null };
  if (Array.isArray(entry)) return { pages: uniquePages(entry), note: null };
  if (entry.source) return { pages: [], note: "取自标题或文件名" };
  if (entry.manual_basis) return { pages: [], note: "人工填写" };
  return { pages: [], note: null };
}

/** "注意事项 p1–2": the section's anchored pages collapsed to one range. */
export function sectionPageRange(section: DocumentIdentityCard["sections"][number]): { first: number; label: string } | null {
  const pages = uniquePages(section.fragments);
  if (pages.length === 0) return null;
  const first = pages[0];
  const last = pages[pages.length - 1];
  return { first, label: first === last ? `p${first}` : `p${first}–${last}` };
}

function PageLinks({ pages, disabled, onJump }: { pages: number[]; disabled: boolean; onJump: (page: number) => void }) {
  if (pages.length === 0) return null;
  return (
    <span className="flex flex-wrap items-center gap-1">
      {pages.map((page) => (
        <button
          key={page}
          type="button"
          className="text-xs text-primary underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:text-muted-foreground disabled:no-underline"
          disabled={disabled}
          onClick={() => onJump(page)}
        >
          第 {page} 页
        </button>
      ))}
    </span>
  );
}

function FieldRow({
  title,
  doubtful,
  extra,
  children,
}: {
  title: string;
  doubtful?: boolean;
  extra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="space-y-1" data-doubtful={doubtful ? "true" : undefined}>
      <span className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className={doubtful ? "text-warning-fg" : undefined}>{title}{doubtful ? " · 存疑" : ""}</span>
        {extra}
      </span>
      {children}
    </div>
  );
}

export function DocumentIdentityDrawer({
  open,
  onOpenChange,
  file,
  view,
  loadError,
  onApply,
  onChanged,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: LibraryFile;
  view: DocumentIdentityView | null;
  loadError?: string;
  onApply: (fileId: string, view: DocumentIdentityView) => void;
  /** Page-level refresh that keeps this file selected. */
  onChanged?: () => void;
}) {
  const fileId = file.file_id;
  const [edit, setEdit] = useState<DocumentIdentityCard | null>(view?.draft ?? view?.card ?? null);
  const [reason, setReason] = useState("");
  const [uncertainties, setUncertainties] = useState("");
  const [hospital, setHospital] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [eventsOpen, setEventsOpen] = useState(false);
  const referenceSource = useContext(ReferenceSourceContext);
  const [previewPage, setPreviewPage] = useState(1);
  const [jumpKey, setJumpKey] = useState(0);

  // A new revision (ours or the version drawer's) replaces the form, as before.
  useEffect(() => { setEdit(view?.draft ?? view?.card ?? null); }, [view]);

  function jump(page: number) {
    setPreviewPage(page);
    setJumpKey((key) => key + 1);
  }

  function patch() {
    if (!edit || !view?.draft) return undefined;
    const p: Record<string, unknown> = {};
    // authority_level has no input any more; it is still compared so an
    // unchanged value is never sent and never cleared.
    for (const key of ["proposed_changes", "publication_year", "publisher", "authority_level", "applicable_departments", "diseases", "drugs", "product"] as const) {
      if (JSON.stringify(edit[key]) !== JSON.stringify(view.draft[key])) p[key] = edit[key];
    }
    return Object.keys(p).length ? p : undefined;
  }

  async function act(action: DocumentIdentityMutation["action"], enabled = true) {
    if (!view || busy) return;
    setBusy(true);
    setError("");
    try {
      const next = await mutateDocumentIdentity(fileId, view.revision, {
        action,
        operation_id: crypto.randomUUID(),
        reason,
        patch: action === "edit" || action === "precheck" || action === "confirm" ? patch() : undefined,
        reviewer_kind: "human",
        uncertainties: lines(uncertainties),
        ...(action === "preference" ? { hospital_id: hospital, preferences_revision: view.preferences.revision, enabled } : {}),
      }, referenceSource);
      onApply(fileId, next);
      onChanged?.();
    } catch (e) {
      const message = e instanceof Error ? e.message : "保存失败";
      setError(message.includes("IDENTITY_FILENAME_CHANGED") ? "文件名已更改，请重新识别后核对。" : message);
    } finally {
      setBusy(false);
    }
  }

  const sourceChanged = identitySourceChanged(edit, view);
  const filenameChanged = !!view?.stale_filename_fields?.length;
  const isLabel = edit?.proposed_changes.doc_type === "drug_label";
  const editable = !!view?.draft && !busy;
  const setField = <K extends keyof DocumentIdentityCard>(key: K, value: DocumentIdentityCard[K]) =>
    setEdit((current) => (current ? { ...current, [key]: value } : current));
  const doubts = [
    ...(edit?.precheck?.uncertainties ?? []),
    ...(edit?.issues ?? []).filter((issue) => /^(missing|ambiguous)_/.test(issue)).map(identityIssueLabel),
  ];
  const isDoubtful = (title: string) => doubts.some((d) => d.includes(title.split(" ")[0]));
  const doubtClass = (title: string) => (isDoubtful(title) ? "border-warning-border ring-1 ring-warning-border" : undefined);
  const otherAnchors = edit
    ? Object.entries(edit.provenance ?? {}).flatMap(([key, value]) => {
        const prefix = MORE_PROVENANCE_PREFIXES.find(([p]) => key.startsWith(p));
        if (!prefix || !Array.isArray(value)) return [];
        return [{ key, title: `${prefix[1]}：${key.slice(prefix[0].length)}`, pages: uniquePages(value) }];
      })
    : [];
  const hospitalsInUse = view
    ? Object.values(view.preferences?.products ?? {}).filter((p) => p.doc_id === view.doc_id).map((p) => p.hospital_id)
    : [];
  const events = view?.events ?? [];

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="right"
        className="w-full max-w-[90vw] gap-0 p-0 sm:max-w-[min(1100px,90vw)]"
        data-testid="document-identity-drawer"
      >
        <SheetHeader className="border-b border-faint px-5 py-4 pr-12">
          <div className="flex items-center justify-between gap-3">
            <SheetTitle>校对身份{view ? ` · ${identityStatusLabel(view)}` : ""}</SheetTitle>
            {view ? (
              <button
                type="button"
                className="text-xs text-primary underline-offset-2 hover:underline"
                aria-expanded={eventsOpen}
                onClick={() => setEventsOpen((v) => !v)}
              >
                核对记录（{events.length}）
              </button>
            ) : null}
          </div>
          <SheetDescription className="truncate">{file.original_name}</SheetDescription>
        </SheetHeader>

        <div className="grid min-h-0 flex-1 grid-cols-1 grid-rows-[45vh_minmax(0,1fr)] lg:grid-cols-[minmax(0,1fr)_440px] lg:grid-rows-1">
          <div className="flex min-h-0 flex-col border-b border-faint lg:border-b-0 lg:border-r" data-testid="identity-source-preview">
            <LibraryFilePreviewBody active={open} file={file} initialPage={previewPage} jumpKey={jumpKey} referenceSource={referenceSource} fillHeight />
          </div>

          <div className="min-h-0 space-y-4 overflow-y-auto px-5 py-4 text-sm">
            {error || loadError ? <p role="alert" className="text-danger-fg">{error || loadError}</p> : null}
            {!view && !loadError ? <p className="text-muted-foreground">正在加载身份信息…</p> : null}

            {view ? (
              <>
                {eventsOpen ? (
                  <ul className="space-y-1 rounded-md border border-faint bg-surface-subtle p-3 text-xs" aria-label="核对记录">
                    {events.length === 0 ? <li className="text-muted-foreground">还没有核对记录。</li> : null}
                    {events.map((e, i) => (
                      <li key={i}>
                        {EVENT_LABELS[e.action] ?? "其他操作"} · {e.actor} · {localTime(e.created_at)}{e.reason ? ` · ${e.reason}` : ""}
                        {e.action === "batch_doc_type" && e.payload_json?.change
                          ? ` · ${documentTypeLabel(e.payload_json.change.old_doc_type)} → ${documentTypeLabel(e.payload_json.change.new_doc_type)}`
                          : ""}
                        {e.action === "precheck" && e.payload_json?.metadata?.precheck
                          ? ` · 存疑：${e.payload_json.metadata.precheck.uncertainties.join("；") || "无"}`
                          : ""}
                      </li>
                    ))}
                  </ul>
                ) : null}

                <p className="text-xs text-muted-foreground" data-testid="identity-confirmation">
                  {view.confirmed_by ? `已由 ${view.confirmed_by} 于 ${localTime(view.confirmed_at)} 确认` : "尚未确认"}
                  {view.card && view.draft ? "；当前显示的是修改中的草稿，已确认的身份仍然有效。" : ""}
                </p>
                {sourceChanged ? (
                  <p role="status" className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                    原文已重新识别，下面的页码已失效，请点“重新识别”后再核对。
                  </p>
                ) : null}
                {filenameChanged ? (
                  <p role="status" className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                    文件名已更改，请重新识别后核对原文件名提供的信息。
                  </p>
                ) : null}

                {edit ? (
                  <>
                    <section className="space-y-3">
                      <div className="file-detail-section-title">基本</div>
                      <FieldRow title="类别">
                        <Select
                          disabled={!editable}
                          value={edit.proposed_changes.doc_type}
                          onValueChange={(value) => setField("proposed_changes", { ...edit.proposed_changes, doc_type: value })}
                        >
                          <SelectTrigger aria-label="身份类别">
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {DOCUMENT_TYPES.map((t) => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
                          </SelectContent>
                        </Select>
                      </FieldRow>
                      <FieldRow title="版本标签" doubtful={isDoubtful("版本标签")}>
                        <Input
                          aria-label="版本标签"
                          className={doubtClass("版本标签")}
                          disabled={!editable}
                          value={edit.proposed_changes.version_label ?? ""}
                          onChange={(e) => setField("proposed_changes", { ...edit.proposed_changes, version_label: e.target.value || null })}
                        />
                      </FieldRow>
                      <FieldRow title="生效日期" doubtful={isDoubtful("生效日期")}>
                        <Input
                          aria-label="生效日期"
                          type="date"
                          className={doubtClass("生效日期")}
                          disabled={!editable}
                          value={edit.proposed_changes.effective_date ?? ""}
                          onChange={(e) => setField("proposed_changes", { ...edit.proposed_changes, effective_date: e.target.value || null })}
                        />
                      </FieldRow>
                      <FieldRow
                        title="发行者"
                        doubtful={isDoubtful("发行者")}
                        extra={<PageLinks pages={fieldProvenance(edit, "publisher").pages} disabled={sourceChanged} onJump={jump} />}
                      >
                        <Input
                          aria-label="发行者"
                          className={doubtClass("发行者")}
                          disabled={!editable}
                          value={edit.publisher ?? ""}
                          onChange={(e) => setField("publisher", e.target.value || null)}
                        />
                      </FieldRow>
                    </section>

                    {isLabel ? (
                      <section className="space-y-3">
                        <div className="file-detail-section-title">药品身份</div>
                        {DRUG_IDENTITY_FIELDS.map(([key, title]) => {
                          const value = edit.product[key];
                          const provenance = fieldProvenance(edit, key);
                          const doubtful = isDoubtful(title);
                          return (
                            <FieldRow
                              key={key}
                              title={title}
                              doubtful={doubtful}
                              extra={provenance.pages.length
                                ? <PageLinks pages={provenance.pages} disabled={sourceChanged} onJump={jump} />
                                : provenance.note ? <span>{provenance.note}</span> : null}
                            >
                              {key === "specifications" ? (
                                <Textarea
                                  aria-label={title}
                                  rows={2}
                                  placeholder="一行一个规格"
                                  className={doubtClass(title)}
                                  disabled={!editable}
                                  value={Array.isArray(value) ? value.join("\n") : value ?? ""}
                                  onChange={(e) => setField("product", { ...edit.product, [key]: lines(e.target.value) })}
                                />
                              ) : (
                                <Input
                                  aria-label={title}
                                  className={doubtClass(title)}
                                  disabled={!editable}
                                  value={Array.isArray(value) ? value.join("、") : value ?? ""}
                                  onChange={(e) => setField("product", { ...edit.product, [key]: e.target.value || null })}
                                />
                              )}
                            </FieldRow>
                          );
                        })}
                      </section>
                    ) : null}

                    <details className="file-detail-metadata" data-testid="identity-more-fields">
                      <summary className="file-detail-metadata-summary">更多字段</summary>
                      <div className="file-detail-metadata-body space-y-3">
                        {(["applicable_departments", "diseases", "drugs"] as const).map((key, i) => {
                          const title = ["适用科室", "疾病标签", "药物标签"][i];
                          return (
                            <FieldRow key={key} title={title}>
                              <Textarea
                                aria-label={title}
                                rows={2}
                                placeholder="一行一个"
                                disabled={!editable}
                                value={edit[key].join("\n")}
                                onChange={(e) => setField(key, lines(e.target.value))}
                              />
                            </FieldRow>
                          );
                        })}
                        <FieldRow
                          title="出版年份"
                          extra={<PageLinks pages={fieldProvenance(edit, "publication_year").pages} disabled={sourceChanged} onJump={jump} />}
                        >
                          <Input
                            aria-label="出版年份"
                            type="number"
                            disabled={!editable}
                            value={edit.publication_year ?? ""}
                            onChange={(e) => setField("publication_year", e.target.value ? Number(e.target.value) : null)}
                          />
                        </FieldRow>
                        {otherAnchors.length > 0 ? (
                          <ul className="space-y-1 text-xs text-muted-foreground">
                            {otherAnchors.map((a) => (
                              <li key={a.key} className="flex flex-wrap items-center gap-2">
                                <span>{a.title}</span>
                                <PageLinks pages={a.pages} disabled={sourceChanged} onJump={jump} />
                              </li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    </details>

                    {edit.issues.length > 0 ? (
                      <p className="text-xs text-warning-fg">抽取提示（请逐项核对）：{Array.from(new Set(edit.issues.map(identityIssueLabel))).join("；")}</p>
                    ) : null}

                    {isLabel ? (
                      <section className="space-y-2">
                        <div className="file-detail-section-title">说明书章节</div>
                        <ul aria-label="说明书章节" className="flex flex-wrap gap-1.5">
                          {edit.sections.map((section, i) => {
                            const range = sectionPageRange(section);
                            const missing = section.state === "missing";
                            const chipClass = cn(
                              "inline-flex items-center gap-1 rounded-sm border px-2 py-0.5 text-xs",
                              missing ? "border-warning-border bg-warning-bg text-warning-fg" : "border-faint bg-surface-subtle text-foreground",
                            );
                            return (
                              <li key={`${section.section_name}-${i}`}>
                                {range ? (
                                  <button
                                    type="button"
                                    className={cn(chipClass, "hover:border-primary disabled:cursor-not-allowed disabled:opacity-60")}
                                    disabled={sourceChanged}
                                    onClick={() => jump(range.first)}
                                  >
                                    {section.section_name} {range.label}
                                  </button>
                                ) : (
                                  <span className={chipClass}>
                                    {section.section_name}
                                    {missing ? " · 缺" : section.state === "unlocatable" ? " · 未定位" : ""}
                                  </span>
                                )}
                              </li>
                            );
                          })}
                        </ul>
                        {sourceChanged ? <p className="text-xs text-muted-foreground">位置已失效，重新抽取后才能跳转。</p> : null}
                      </section>
                    ) : null}
                  </>
                ) : null}

                {view.draft ? (
                  <details className="file-detail-metadata" data-testid="identity-precheck-section">
                    <summary className="file-detail-metadata-summary">预核对（可选）</summary>
                    <div className="file-detail-metadata-body space-y-2">
                      <p className="text-xs text-muted-foreground">把没把握的字段逐行写下，预核对后会在上方标成存疑。</p>
                      {edit?.precheck ? (
                        <div data-testid="identity-precheck" className="text-xs">
                          <span className="font-medium">{edit.precheck.label}</span> · {edit.precheck.actor} · {localTime(edit.precheck.at)}
                          <p>存疑项：{edit.precheck.uncertainties.join("；") || "无"}</p>
                        </div>
                      ) : null}
                      <Textarea
                        aria-label="存疑项"
                        rows={3}
                        placeholder="例如：批准文号待核实"
                        value={uncertainties}
                        onChange={(e) => setUncertainties(e.target.value)}
                      />
                      <Button size="sm" variant="outline" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act("precheck")}>
                        预核对
                      </Button>
                    </div>
                  </details>
                ) : null}

                {view.card?.proposed_changes.doc_type === "drug_label" && view.state === "confirmed" ? (
                  <details className="file-detail-metadata" data-testid="identity-hospital-section">
                    <summary className="file-detail-metadata-summary">本院在用设置</summary>
                    <div className="file-detail-metadata-body space-y-2">
                      <p className="text-xs">本院在用：{hospitalsInUse.join("、") || "未设置"}</p>
                      <Input aria-label="本院标识" placeholder="本院标识" value={hospital} onChange={(e) => setHospital(e.target.value)} />
                      <div className="flex flex-wrap gap-2">
                        <Button size="sm" variant="outline" disabled={busy || !hospital.trim() || !reason.trim()} onClick={() => void act("preference")}>
                          设为本院在用厂家
                        </Button>
                        <Button size="sm" variant="outline" disabled={busy || !hospital.trim() || !reason.trim()} onClick={() => void act("preference", false)}>
                          取消本院在用
                        </Button>
                      </div>
                    </div>
                  </details>
                ) : null}

                <section className="space-y-2 border-t border-faint pt-3">
                  <FieldRow title="核对说明（必填）">
                    <Textarea
                      aria-label="核对说明"
                      rows={2}
                      placeholder="例如：已逐项对照原文第 1–2 页"
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                  </FieldRow>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <button
                      type="button"
                      className="text-xs text-primary underline-offset-2 hover:underline disabled:cursor-not-allowed disabled:text-muted-foreground"
                      disabled={busy}
                      onClick={() => void act("extract")}
                    >
                      重新识别
                    </button>
                    <div className="flex flex-wrap gap-2">
                      {view.draft ? (
                        <>
                          <Button size="sm" variant="outline" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act("edit")}>
                            保存草稿
                          </Button>
                          <Button size="sm" disabled={busy || sourceChanged || filenameChanged || !reason.trim()} onClick={() => void act("confirm")}>
                            {busy ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : null}
                            确认身份
                          </Button>
                        </>
                      ) : view.card ? (
                        <Button size="sm" variant="outline" disabled={busy || sourceChanged || !reason.trim()} onClick={() => void act("edit")}>
                          修改身份
                        </Button>
                      ) : null}
                    </div>
                  </div>
                  <p className="text-xs text-muted-foreground">保存后停在这份文件，可以继续核对。</p>
                </section>
              </>
            ) : null}
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
