"use client";
import { ReferenceSourceContext } from "../ReferenceSourceContext";
import { useDocumentIdentity } from "../useDocumentIdentity";
import { TextSupplementForm, operationNames } from "./TextSupplementForm";
import { useContext, Fragment, useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  ApiRequestError,
  reorderTextSupplements,
  applyTextSupplements,
  confirmTextSupplement,
  fetchSupplementPageImage,
  getSupplementEditor,
  listTextSupplements,
  rejectTextSupplement,
  retryTextSupplement,
  revertTextSupplement,
  saveTextSupplement,
  type LibraryFile,
  type SupplementDraft,
  type SupplementEditorData,
  type SupplementPayload,
  type SupplementRange,
  type SupplementUnit,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
} from "@/components/ui/alert-dialog";
import {
  codepointOffset,
  fromDisplayPoint,
  normalizedBox,
  insideContextHash,
} from "./positions";
import {
  SupplementStatus,
  ConfirmationLine,
  ReplaceFileHelp,
  SupplementHistory,
  DraftSource,
  supplementSummary,
} from "./TextSupplementShared";

const baseOf = (d: SupplementEditorData) => ({
  file_id: d.file_id,
  source_file_sha256: d.source_file_sha256,
  base_parse_run_id: d.base_parse_run_id,
  base_projection_id: d.base_projection_id,
  base_document_ir_hash: d.base_document_ir_hash,
  raw_artifact_hash: d.raw_artifact_hash,
});
const errorText = (e: unknown) =>
  e instanceof ApiRequestError && e.status === 403
    ? "你不能修改这份资料的正文。只有文档所有者中的管理员可以补录。"
    : e instanceof Error
      ? e.message
      : "操作未完成，请重试。";

function useSupplementImage(
  doc: string,
  data: SupplementEditorData | null,
  open: boolean,
  setError: (value: string) => void,
) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [imageUrl, setImageUrl] = useState("");
  const [verified, setVerified] = useState(false);
  const imageGeneration = useRef(0);
  useEffect(() => {
    if (!open || !data?.page_image) return;
    const generation = ++imageGeneration.current;
    let url = "";
    setVerified(false);
    setImageUrl("");
    void fetchSupplementPageImage(doc, data.page_image.render_id, referenceSource)
      .then(async (blob) => {
        const hash = Array.from(
          new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer())),
        )
          .map((v) => v.toString(16).padStart(2, "0"))
          .join("");
        if (hash !== data.page_image!.sha256) throw new Error("原图校验失败，不能确认补录。");
        if (generation !== imageGeneration.current) return;
        url = URL.createObjectURL(blob);
        setImageUrl(url);
        setVerified(true);
      })
      .catch((e) => {
        if (generation === imageGeneration.current) setError(errorText(e));
      });
    return () => {
      imageGeneration.current++;
      if (url) URL.revokeObjectURL(url);
    };
  }, [data?.page_image?.render_id, data?.page_image?.sha256, doc, open, referenceSource]);
  return { imageUrl, verified, setVerified };
}

export function TextSupplementEditor({
  file,
  open,
  onOpenChange,
  initialPage = 1,
  initialUnit,
  initialMode,
  onChanged,
}: {
  file: LibraryFile;
  open: boolean;
  onOpenChange: (v: boolean) => void;
  initialPage?: number;
  initialUnit?: string;
  initialMode?: "correct" | "gap";
  onChanged?: () => void;
}) {
  const doc = file.doc_id || "";
  const referenceSource = useContext(ReferenceSourceContext);
  const listRef = useRef<HTMLDivElement>(null);
  const identity = useDocumentIdentity(file.file_id, open && !!doc, undefined, referenceSource);
  const initializedEntry = useRef(false);
  const [page, setPage] = useState(initialPage),
    [data, setData] = useState<SupplementEditorData | null>(null),
    [all, setAll] = useState<SupplementDraft[]>([]);
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [checked, setChecked] = useState(false);
  const rotations = useRef<Record<number, number>>({});
  const [zoom, setZoom] = useState(1),
    [rotation, setRotation] = useState(0),
    [boxes, setBoxes] = useState(true),
    [margins, setMargins] = useState(false),
    [drawing, setDrawing] = useState(false),
    [selected, setSelected] = useState<string | null>(null);
  const [form, setForm] = useState<SupplementPayload | null>(null),
    [editing, setEditing] = useState<SupplementDraft | undefined>(),
    [selection, setSelection] = useState<SupplementRange | null>(null),
    [headingFirst, setHeadingFirst] = useState<SupplementRange | null>(null),
    [regionIndex, setRegionIndex] = useState(0);
  const [rejecting, setRejecting] = useState<SupplementDraft | null>(null),
    [rejectReason, setRejectReason] = useState(""),
    [otherReason, setOtherReason] = useState(""),
    [applyOpen, setApplyOpen] = useState(false);
  const [rubberBox, setRubberBox] = useState<number[] | null>(null);
  const pan = useRef<{ x: number; y: number; left: number; top: number } | null>(null),
    imageViewport = useRef<HTMLDivElement | null>(null);
  const start = useRef<[number, number] | null>(null),
    svgRef = useRef<SVGSVGElement | null>(null);
  useEffect(() => {
    setVerified(false);
  }, [page, doc, open]);
  useEffect(() => {
    const node = imageViewport.current;
    if (!node) return;
    const wheel = (e: WheelEvent) => {
      if (e.ctrlKey) {
        e.preventDefault();
        setZoom((v) => Math.max(0.3, Math.min(4, v - e.deltaY * 0.002)));
      }
    };
    node.addEventListener("wheel", wheel, { passive: false });
    return () => node.removeEventListener("wheel", wheel);
  }, [open, data]);
  const { imageUrl, verified, setVerified } = useSupplementImage(doc, data, open, setError);
  const load = useCallback(async () => {
    setError("");
    setChecked(false);
    try {
      const [editor, listing] = await Promise.all([
        getSupplementEditor(doc, page, referenceSource),
        listTextSupplements(doc, undefined, referenceSource),
      ]);
      let items = listing.items,
        cursor = listing.next_cursor;
      while (cursor) {
        const next = await listTextSupplements(doc, cursor, referenceSource);
        items = [...items, ...next.items];
        cursor = next.next_cursor;
      }
      setData(editor);
      setAll(items);
    } catch (e) {
      setError(errorText(e));
    }
  }, [doc, page, referenceSource]);
  useEffect(() => {
    if (open) {
      setPage(initialPage);
      setForm(null);
      setEditing(undefined);
      setSelected(initialUnit || null);
      initializedEntry.current = false;
    }
  }, [open, initialPage, initialUnit]);
  useEffect(() => {
    if (open && doc) void load();
  }, [open, doc, load]);
  useEffect(() => {
    if (!open || !all.some((d) => d.ui_state === "applying")) return;
    const timer = setInterval(() => {
      void (async () => {
        try {
          const listing = await listTextSupplements(doc, undefined, referenceSource);
          let items = listing.items,
            cursor = listing.next_cursor;
          while (cursor) {
            const next = await listTextSupplements(doc, cursor, referenceSource);
            items = [...items, ...next.items];
            cursor = next.next_cursor;
          }
          if (
            listing.expected_active_pair.parse_run_id !== data?.expected_active_pair.parse_run_id ||
            listing.expected_active_pair.projection_id !== data?.expected_active_pair.projection_id
          ) {
            await load();
            onChanged?.();
          } else {
            setAll(items);
            setData((old) => (old ? { ...old, summary: listing.summary } : old));
          }
        } catch (e) {
          setError(errorText(e));
        }
      })();
    }, 5000);
    return () => clearInterval(timer);
  }, [
    all,
    load,
    open,
    doc,
    referenceSource,
    data?.expected_active_pair.parse_run_id,
    data?.expected_active_pair.projection_id,
  ]);
  useEffect(() => {
    setSelection(null);
    setHeadingFirst(null);
    setRotation(rotations.current[page] || 0);
  }, [page, open]);
  const act = async (fn: () => Promise<unknown>, message?: string) => {
    const scrollTop = listRef.current?.scrollTop;
    setBusy(true);
    setError("");
    try {
      await fn();
      setChecked(false);
      if (message) toast.success(message);
      await load();
      (typeof requestAnimationFrame === "function" ? requestAnimationFrame : setTimeout)(() => { if (listRef.current && scrollTop != null) listRef.current.scrollTop = scrollTop; });
      onChanged?.();
    } catch (e) {
      if (e instanceof ApiRequestError && e.error_code === "supplement_inverse_conflict") {
        const detail = e.raw_detail as { dependencies?: string[] } | undefined;
        setError(
          `这处内容已有后续改动，不能单独撤销。请先撤销相关后续操作，或在正文版本记录中预览整版退回。${detail?.dependencies?.length ? `相关操作：${detail.dependencies.join("、")}` : ""}`,
        );
      } else if (
        e instanceof ApiRequestError &&
        e.error_code === "supplement_inverse_old_source_unavailable"
      )
        setError("缺少可核验的旧来源，不能生成撤销版本。请在正文版本记录中查看可用的历史版本。");
      else if (e instanceof ApiRequestError && e.status === 409) {
        const detail = e.raw_detail as { saved_draft_id?: string; message?: string } | undefined;
        setError(
          detail?.saved_draft_id
            ? "正文版本已变化，输入已保存，请刷新后重新选位置。"
            : "正文版本已变化或位置冲突，尚未保存，请保留输入并重新选位置。",
        );
      } else if (
        e instanceof ApiRequestError &&
        ["text_supplement_limit_exceeded", "text_supplement_small_scope_ack_required"].includes(
          e.error_code || "",
        )
      ) {
        const detail = e.raw_detail as
          { dimension?: string; actual?: number; limit?: number } | undefined;
        const dimension =
          (
            {
              max_operation_codepoints: "单条字数",
              max_effective_operations_per_document: "有效补录处数",
              max_operation_bbox_ratio: "本处框面积",
              max_page_bbox_union_ratio: "本页累计框面积",
            } as Record<string, string>
          )[detail?.dimension || ""] || "补录范围";
        setError(
          e.error_code === "text_supplement_limit_exceeded"
            ? `${dimension}超过上限。补录只用来补几行或改几个字，请换一份完整清晰的 PDF。`
            : `${dimension}超过小段提示线。请修改草稿，确认“这只是几行”后保存并重新核对。`,
        );
      } else setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const body =
    data?.units.map((u, i) => ({ ...u, displayNumber: i + 1 })).filter((u) => u.anchor_allowed) ||
    [];
  const writable = !!data?.summary.can_write;
  const confirmed = all.filter((d) => d.can_apply);
  const selectedDrafts = all.filter((d) => d.payload.page_no === page);
  const choose = (id: string) => {
    setSelected(id);
    document
      .getElementById(`ts-unit-${id}`)
      ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  const newForm = (unit: SupplementUnit, before = false) => {
    if (!data) return;
    if (form?.operation_kind === "correct_text" && !form.ranges.length) {
      setError("改错字请先选中需要修改的字，再点“改这几个字”。");
      return;
    }
    const index = body.findIndex((u) => u.unit_id === unit.unit_id),
      next = body[index + 1],
      prev = body[index - 1];
    const anchor = {
      relation: before ? "before" : "after",
      anchor_unit_id: unit.unit_id,
      anchor_hash: unit.block_hash,
      next_unit_id: !before && next ? next.unit_id : null,
      next_unit_hash: !before && next ? next.block_hash : null,
      prev_unit_id: before && prev ? prev.unit_id : null,
      prev_unit_hash: before && prev ? prev.block_hash : null,
      sequence: 0,
    };
    anchor.sequence = all.filter(
      (d) =>
        d.can_edit &&
        d.payload.base.base_parse_run_id === data.base_parse_run_id &&
        d.payload.anchor?.relation === anchor.relation &&
        d.payload.anchor?.anchor_unit_id === unit.unit_id &&
        d.payload.anchor?.offset == null,
    ).length;
    setForm({
      base: baseOf(data),
      page_no: page,
      operation_kind: form && !form.ranges.length ? form.operation_kind : "insert_missing_lines",
      text: form && !form.ranges.length ? form.text : "",
      anchor,
      ranges: [],
      comparison_regions: [],
      bbox_space: "page_image_normalized_1000/v1",
      small_scope_ack: false,
      draft_source_note: form?.draft_source_note || "",
      ...(form?.supersedes_draft_id ? { supersedes_draft_id: form.supersedes_draft_id } : {}),
    });
    if (!form) setEditing(undefined);
    setChecked(false);
    setRegionIndex(0);
    choose(unit.unit_id);
  };
  const selectText = (u: SupplementUnit, e: React.SyntheticEvent<HTMLTextAreaElement>) => {
    const t = e.currentTarget;
    const begin = codepointOffset(u.text, t.selectionStart),
      end = codepointOffset(u.text, t.selectionEnd);
    setSelection({
      unit_id: u.unit_id,
      start: begin,
      end,
      expected_text: Array.from(u.text).slice(begin, end).join(""),
      text_hash: u.text_hash,
      block_hash: u.block_hash,
    });
    choose(u.unit_id);
  };
  const fromSelection = async (mode: "correct" | "inside" | "heading") => {
    if (!data || !selection) return;
    const u = body.find((u) => u.unit_id === selection.unit_id)!;
    let ranges = mode === "inside" ? [] : [selection],
      kind = mode === "correct" ? "correct_text" : "insert_missing_lines",
      text =
        form && !form.anchor && !form.ranges.length && form.text
          ? form.text
          : mode === "inside"
            ? ""
            : selection.expected_text;
    if (mode === "heading") {
      if (!headingFirst) {
        setHeadingFirst(selection);
        setError("");
        return;
      }
      if (
        Math.abs(
          body.findIndex((b) => b.unit_id === u.unit_id) -
            body.findIndex((b) => b.unit_id === headingFirst.unit_id),
        ) !== 1
      ) {
        setError("只能合并紧挨着的两段。");
        return;
      }
      ranges = [headingFirst, selection];
      kind = "restore_heading";
      text = headingFirst.expected_text + selection.expected_text;
      setHeadingFirst(null);
      setError("");
    } else if (mode === "correct" && /[【】]/.test(text)) kind = "restore_heading";
    setForm({
      base: baseOf(data),
      page_no: page,
      operation_kind: kind,
      text,
      anchor:
        mode === "inside"
          ? {
              relation: "inside",
              anchor_unit_id: u.unit_id,
              anchor_hash: u.block_hash,
              offset: selection.start,
              context_hash: await insideContextHash(u.text, selection.start),
              sequence: all.filter(
                (d) =>
                  d.can_edit &&
                  d.payload.anchor?.relation === "inside" &&
                  d.payload.anchor.anchor_unit_id === u.unit_id &&
                  d.payload.anchor.offset === selection.start,
              ).length,
            }
          : null,
      ranges,
      comparison_regions: [],
      bbox_space: "page_image_normalized_1000/v1",
      small_scope_ack: false,
      draft_source_note: form?.draft_source_note || "",
      ...(form?.supersedes_draft_id ? { supersedes_draft_id: form.supersedes_draft_id } : {}),
    });
    if (!form) setEditing(undefined);
    setRegionIndex(0);
    setChecked(false);
  };
  useEffect(() => {
    if (!open || !data || data.page_no !== initialPage || !initialUnit || initializedEntry.current)
      return;
    const unit = data.units.find((u) => u.unit_id === initialUnit);
    if (!unit) return;
    initializedEntry.current = true;
    choose(unit.unit_id);
    if (initialMode === "correct" && unit.editable) {
      const range = {
        unit_id: unit.unit_id,
        start: 0,
        end: Array.from(unit.text).length,
        expected_text: unit.text,
        text_hash: unit.text_hash,
        block_hash: unit.block_hash,
      };
      setSelection(range);
      setForm({
        base: baseOf(data),
        page_no: initialPage,
        operation_kind: "correct_text",
        text: unit.text,
        anchor: null,
        ranges: [range],
        comparison_regions: [],
        bbox_space: "page_image_normalized_1000/v1",
        small_scope_ack: false,
        draft_source_note: "",
      });
    }
  }, [open, data, initialPage, initialUnit, initialMode]);
  const edit = (d: SupplementDraft) => {
    setEditing(d);
    setForm({
      ...d.payload,
      base: data ? baseOf(data) : d.payload.base,
      ...(d.ui_state === "needs_reanchor"
        ? { anchor: null, ranges: [], comparison_regions: [] }
        : {}),
    });
    setChecked(false);
    setRegionIndex(0);
  };
  const pointer = (e: React.PointerEvent<SVGSVGElement>): [number, number] => {
    const rect = e.currentTarget.getBoundingClientRect();
    return fromDisplayPoint(
      ((e.clientX - rect.left) / rect.width) * 1000,
      ((e.clientY - rect.top) / rect.height) * 1000,
      rotation,
    );
  };
  const finishBox = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!start.current || !form) return;
    const box = normalizedBox(start.current, pointer(e));
    start.current = null;
    setRubberBox(null);
    if (box[2] - box[0] < 1 || box[3] - box[1] < 1) return;
    const regions = [...form.comparison_regions];
    regions[regionIndex] = {
      bbox: box,
      range_index: form.ranges.length === 2 ? regionIndex : null,
    };
    setForm({ ...form, comparison_regions: regions });
    setChecked(false);
    setDrawing(false);
  };
  const save = () => {
    if (!form) return;
    void act(async () => {
      await saveTextSupplement(doc, form, editing, referenceSource);
      setForm(null);
      setEditing(undefined);
    }, "草稿已保存，尚未确认。");
  };
  const renderForm = () =>
    form && data ? (
      <TextSupplementForm
        form={form}
        data={data}
        body={body}
        editing={editing}
        busy={busy}
        setForm={setForm}
        setChecked={setChecked}
        setRegionIndex={setRegionIndex}
        setDrawing={setDrawing}
        save={save}
      />
    ) : null;
  const formAt = (id: string, before: boolean, payload = form) => {
    const a = payload?.anchor;
    if (!a || a.offset != null) return false;
    if (before) return a.relation === "before" && a.anchor_unit_id === id;
    if (a.relation === "after") return a.anchor_unit_id === id;
    return (
      a.relation === "before" &&
      body[body.findIndex((u) => u.unit_id === a.anchor_unit_id) - 1]?.unit_id === id
    );
  };
  const gap = (u: SupplementUnit, before = false) => (
    <div
      data-testid={`gap-${before ? "before" : "after"}-${u.unit_id}`}
      className={`py-1 ${initialMode === "gap" && (u.unit_id === selected || body[body.findIndex((b) => b.unit_id === selected) - 1]?.unit_id === u.unit_id) ? "rounded ring-2 ring-primary" : ""}`}
    >
      {selectedDrafts.filter(d => !d.location_unit_ids?.length && formAt(u.unit_id, before, d.payload)).map(renderDraft)}
      {formAt(u.unit_id, before) ? (
        renderForm()
      ) : writable ? (
        <details>
          <summary
            aria-label={`补录空隙 ${before ? "之前" : "之后"} ${u.unit_id}`}
            className="cursor-pointer list-none text-center text-muted-foreground"
          >
            ＋
          </summary>
          <Button variant="ghost" size="sm" onClick={() => newForm(u, before)}>
            在这里补一段
          </Button>
        </details>
      ) : null}
    </div>
  );
  const resubmit = (d: SupplementDraft) => {
    if (!data) return;
    const current = new Map(data.units.map((u) => [u.unit_id, u]));
    const a = d.payload.anchor;
    const valid =
      (!a ||
        (current.get(a.anchor_unit_id)?.block_hash === a.anchor_hash &&
          (!a.next_unit_id || current.get(a.next_unit_id)?.block_hash === a.next_unit_hash) &&
          (!a.prev_unit_id || current.get(a.prev_unit_id)?.block_hash === a.prev_unit_hash))) &&
      d.payload.ranges.every((r) => current.get(r.unit_id)?.block_hash === r.block_hash);
    setEditing(undefined);
    setForm({
      ...d.payload,
      base: baseOf(data),
      supersedes_draft_id: d.draft_id,
      ...(valid ? {} : { anchor: null, ranges: [], comparison_regions: [] }),
    });
    setChecked(false);
    if (!valid) setError("原位置已变化，已保留类型和内容，请重新选位置并框选。");
  };
  const image = data?.page_image,
    w = image?.width_px || 1000,
    h = image?.height_px || 1000,
    rotated = rotation % 180 !== 0;
  const draftUnit = (d: SupplementDraft) =>
    d.location_unit_ids?.find(id => body.some(u => u.unit_id === id)) ||
    d.effective_ranges?.find(r => body.some(u => u.unit_id === r.block_id))?.block_id ||
    d.payload.anchor?.anchor_unit_id || d.payload.ranges[0]?.unit_id;
  const draftAt = (d: SupplementDraft, id: string) => draftUnit(d) === id;
  const reorderDraft = (d: SupplementDraft, direction: number) => {
    const a = d.payload.anchor!;
    const group = all.filter(x => x.can_edit && x.payload.anchor?.anchor_unit_id === a.anchor_unit_id &&
      x.payload.anchor.relation === a.relation && x.payload.anchor.offset === a.offset)
      .sort((x,y) => x.payload.anchor!.sequence - y.payload.anchor!.sequence);
    const i = group.findIndex(x => x.draft_id === d.draft_id), j = i + direction;
    if (i < 0 || j < 0 || j >= group.length) return;
    [group[i],group[j]] = [group[j],group[i]];
    void act(() => reorderTextSupplements(doc,group), "顺序已调整，请重新逐条确认。");
  };
  const renderDraft = (d: SupplementDraft) => (
    <div key={d.draft_id} data-testid={`draft-${d.draft_id}`} className="my-3 space-y-2 rounded-xl border border-border p-4">
      <div className="flex justify-between">
        <strong className="text-sm">
          {operationNames[d.payload.operation_kind]} · 第 {page} 页
          {d.payload.anchor ? ` · 在 ${body.find(u => u.unit_id === d.payload.anchor?.anchor_unit_id)?.displayNumber ?? "原段落"} ${d.payload.anchor.offset != null ? "段内" : d.payload.anchor.relation === "before" ? "之前" : "之后"}` : " · 选中字词处"}
        </strong>
        <SupplementStatus draft={d} />
      </div>
      <p className="whitespace-pre-wrap text-sm" data-testid="draft-change">{supplementSummary(d.payload,body,d.display_change)}</p>
      {d.payload.operation_kind === "revert" ? <p className="text-xs text-warning-fg">将恢复旧识别内容，可能包含原错字。确认表示你要撤销这处。</p> : null}
      <DraftSource draft={d} />
      <ConfirmationLine value={d.confirmation} />
      {d.message ? <p className="text-xs">{d.message}</p> : null}
      {d.reason_code ? <details className="text-xs"><summary>查看技术原因</summary>{d.failure_stage} · {d.reason_code}</details> : null}
      <div className="flex flex-wrap gap-2">
        {d.can_confirm ? <Button size="sm" disabled={busy || !verified || !checked}
          onClick={() => void act(() => confirmTextSupplement(doc,d,data!.page_image!), "已确认，尚未应用。")}>确认无误</Button> : null}
        {d.can_edit ? <Button size="sm" variant="outline" onClick={() => edit(d)}>修改</Button> : null}
        {writable && ["pending","confirmed","needs_reanchor","failed"].includes(d.ui_state) ?
          <Button size="sm" variant="outline" onClick={() => {setRejecting(d);setRejectReason("");}}>拒绝</Button> : null}
        {d.can_edit && d.payload.anchor ? <>
          <Button variant="ghost" size="sm" disabled={busy || d.payload.anchor.sequence === 0} onClick={() => reorderDraft(d,-1)}>上移</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => reorderDraft(d,1)}>下移</Button>
        </> : null}
        {d.can_retry ? <Button size="sm" variant="outline" onClick={() => void act(() => retryTextSupplement(doc,d.draft_id))}>重试</Button> : null}
        {d.can_revert ? <>
          <Button size="sm" variant="outline" onClick={() => void act(() => revertTextSupplement(doc,d.draft_id,`${d.draft_id}:${d.revision}`,data!.expected_active_pair, referenceSource), "撤销草稿已生成，请对照原图确认。")}>撤销这处</Button>
          <Button size="sm" variant="outline" onClick={() => {setForm({...d.payload,base:baseOf(data!),supersedes_draft_id:d.draft_id,anchor:null,ranges:[],comparison_regions:[]});setEditing(undefined);}}>再改一次</Button>
        </> : null}
        {writable && ["superseded","rejected"].includes(d.ui_state) ? <Button size="sm" variant="outline" onClick={() => resubmit(d)}>重新提交</Button> : null}
      </div>
      <SupplementHistory doc={doc} draft={d.draft_id} />
    </div>
  );
  const transform =
    rotation === 90
      ? `translate(${h} 0) rotate(90)`
      : rotation === 180
        ? `translate(${w} ${h}) rotate(180)`
        : rotation === 270
          ? `translate(0 ${w}) rotate(270)`
          : "";
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex !w-[96vw] !max-w-[1600px] flex-col p-0">
        <SheetHeader className="border-b px-6 py-4">
          <div className="flex items-center gap-3 pr-7">
            <SheetTitle className="flex-1">
              对照原图补录正文 · {file.original_name} · 第 {page} 页 / 共 {data?.page_count || "?"}{" "}
              页
            </SheetTitle>
            <Button
              variant="outline"
              size="sm"
              disabled={page <= 1 || !!form}
              onClick={() => setPage((v) => v - 1)}
            >
              ‹ 上一页
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!data || page >= data.page_count || !!form}
              onClick={() => setPage((v) => v + 1)}
            >
              下一页 ›
            </Button>
          </div>
          <SheetDescription>
            左边看原图，右边是系统识别出的文字。只补原件上确实有、但没识别出来或识别错的字。
          </SheetDescription>
        </SheetHeader>
        {identity.view?.source_version_state === "superseded" ? (
          <div role="status" className="mx-4 rounded-lg bg-warning-bg p-3 text-sm">
            这份资料已被新版替代，默认检索用新版。在这里补录只影响旧版。
            {identity.view.replacement_file_id ? (
              <a
                className="ml-2 text-primary underline"
                href={`/library?file_id=${encodeURIComponent(identity.view.replacement_file_id)}`}
              >
                去新版查看
              </a>
            ) : null}
          </div>
        ) : null}
        {all.some((d) => d.ui_state === "applying") ? (
          <div role="status" className="mx-4 rounded-lg bg-info-bg p-3 text-sm">
            正在生效 {all.filter((d) => d.ui_state === "applying").length}{" "}
            处，期间可以继续写草稿，但要等这次完成后才能再应用。
          </div>
        ) : null}
        {error ? (
          <div role="alert" className="mx-4 rounded-lg bg-danger-bg p-3 text-sm text-danger-fg">
            {error}{" "}
            <Button variant="outline" size="sm" onClick={() => void load()}>
              刷新
            </Button>
          </div>
        ) : null}
        <div className="grid min-h-0 flex-1 grid-cols-1 overflow-auto lg:grid-cols-2">
          <div
            ref={imageViewport}
            className="min-h-0 overflow-auto border-r bg-surface-subtle p-4"
            onPointerDown={(e) => {
              if (!drawing && (e.target as Element).closest("svg"))
                pan.current = {
                  x: e.clientX,
                  y: e.clientY,
                  left: e.currentTarget.scrollLeft,
                  top: e.currentTarget.scrollTop,
                };
            }}
            onPointerMove={(e) => {
              const p = pan.current;
              if (!p) return;
              if (Math.abs(e.clientX - p.x) + Math.abs(e.clientY - p.y) > 4) {
                e.currentTarget.setPointerCapture(e.pointerId);
                e.currentTarget.scrollLeft = p.left - (e.clientX - p.x);
                e.currentTarget.scrollTop = p.top - (e.clientY - p.y);
                e.preventDefault();
              }
            }}
            onPointerUp={() => {
              pan.current = null;
            }}
            onPointerCancel={() => {
              pan.current = null;
            }}
          >
            <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
              <strong>原图</strong>
              <Button size="sm" variant="outline" onClick={() => setZoom(1)}>
                适合宽度
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setZoom((v) => Math.max(0.3, v - 0.2))}
              >
                －
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setZoom((v) => Math.min(4, v + 0.2))}
              >
                ＋
              </Button>
              <span>{Math.round(zoom * 100)}%</span>
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  setRotation((v) => {
                    const next = (v + 90) % 360;
                    rotations.current[page] = next;
                    return next;
                  })
                }
              >
                ↻ 转 90°
              </Button>
              <Button
                size="sm"
                variant={drawing ? "default" : "outline"}
                disabled={!form || !verified}
                onClick={() => setDrawing((v) => !v)}
              >
                □ 框选位置
              </Button>
              <label>
                <input
                  type="checkbox"
                  checked={boxes}
                  onChange={(e) => setBoxes(e.target.checked)}
                />{" "}
                显示已识别段落框
              </label>
            </div>
            {verified && imageUrl ? (
              <svg
                ref={svgRef}
                className={drawing ? "cursor-crosshair" : "cursor-default"}
                style={{ width: `${zoom * 100}%`, minWidth: "200px" }}
                viewBox={`0 0 ${rotated ? h : w} ${rotated ? w : h}`}
                onPointerDown={(e) => {
                  if (drawing && form) {
                    start.current = pointer(e);
                    e.currentTarget.setPointerCapture(e.pointerId);
                  }
                }}
                onPointerMove={(e) => {
                  if (drawing && start.current)
                    setRubberBox(normalizedBox(start.current, pointer(e)));
                }}
                onPointerCancel={() => {
                  start.current = null;
                  setRubberBox(null);
                }}
                onPointerUp={finishBox}
              >
                <g transform={transform}>
                  <image href={imageUrl} width={w} height={h} />
                  {rubberBox ? (
                    <rect
                      x={(rubberBox[0] * w) / 1000}
                      y={(rubberBox[1] * h) / 1000}
                      width={((rubberBox[2] - rubberBox[0]) * w) / 1000}
                      height={((rubberBox[3] - rubberBox[1]) * h) / 1000}
                      fill="rgba(245,158,11,.12)"
                      stroke="#B45309"
                      strokeDasharray="8 4"
                      strokeWidth={3}
                    />
                  ) : null}
                  {boxes &&
                    data?.units
                      .map((u, i) => ({ ...u, displayNumber: i + 1 }))
                      .filter((u) => u.bbox && (margins || u.anchor_allowed))
                      .map((u) => {
                        const b = u.bbox!;
                        return (
                          <g
                            key={u.unit_id}
                            onClick={(e) => {
                              if (!drawing) {
                                e.stopPropagation();
                                choose(u.unit_id);
                              }
                            }}
                          >
                            <rect
                              x={(b[0] * w) / 1000}
                              y={(b[1] * h) / 1000}
                              width={((b[2] - b[0]) * w) / 1000}
                              height={((b[3] - b[1]) * h) / 1000}
                              fill={selected === u.unit_id ? "rgba(27,95,224,.12)" : "transparent"}
                              stroke={selected === u.unit_id ? "#1B5FE0" : "#9DB0CC"}
                              strokeWidth={2}
                            />
                            <text
                              x={(b[0] * w) / 1000}
                              y={(b[1] * h) / 1000 + 18}
                              fontSize="18"
                              fill="#1B5FE0"
                            >
                              {u.displayNumber}
                            </text>
                          </g>
                        );
                      })}
                  {[
                    ...selectedDrafts.map((d) => ({
                      regions: d.payload.comparison_regions,
                      active: d.ui_state === "active",
                    })),
                    ...(form ? [{ regions: form.comparison_regions, active: false }] : []),
                  ].map((d, i) =>
                    d.regions.map((r, j) => (
                      <rect
                        key={`${i}:${j}`}
                        x={(r.bbox[0] * w) / 1000}
                        y={(r.bbox[1] * h) / 1000}
                        width={((r.bbox[2] - r.bbox[0]) * w) / 1000}
                        height={((r.bbox[3] - r.bbox[1]) * h) / 1000}
                        fill="transparent"
                        stroke={d.active ? "#0F766E" : "#B45309"}
                        strokeWidth={3}
                        strokeDasharray={d.active ? undefined : "8 4"}
                      />
                    )),
                  )}
                </g>
              </svg>
            ) : (
              <div className="rounded-lg border border-danger-border p-6 text-sm">
                {file.storage_status === "missing" ||
                file.stored_file_exists === false ||
                /not_found|missing|不存在|No such file/.test(data?.page_image_error || "")
                  ? "原 PDF 不在了，无法对照。请先在资料详情里恢复原文件。"
                  : "原图暂时打不开，不能确认补录（需要对照原图）。"}
                <Button variant="outline" onClick={() => void load()}>
                  重试
                </Button>
                <p>可以继续写草稿。</p>
              </div>
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              编号框表示已定位的识别单元；框外是否漏字需对照原图判断。
            </p>
            {imageUrl ? (
              <a
                href={imageUrl}
                target="_blank"
                rel="noreferrer"
                className="text-xs text-primary underline"
              >
                在新窗口放大原页
              </a>
            ) : null}
          </div>
          <div data-testid="supplement-list" ref={listRef} style={{ overflowAnchor: "none" }} className="space-y-3 overflow-auto p-5">
            <div className="flex justify-between text-sm">
              <strong>系统识别的文字（按阅读顺序）</strong>
              <label>
                <input
                  type="checkbox"
                  checked={margins}
                  onChange={(e) => setMargins(e.target.checked)}
                />{" "}
                显示页眉页脚
              </label>
            </div>
            {!body.length ? (
              <div className="rounded-lg border border-dashed p-6 text-sm">
                这一页几乎没有识别出文字，补录解决不了，建议换一份完整清晰的 PDF。
                <ReplaceFileHelp />
              </div>
            ) : null}
            {headingFirst ? (
              <p role="status" className="rounded-lg bg-info-bg p-3 text-sm text-info-fg">
                第 1 步已完成。第 2 步：接着选相邻另一段的标题片段，再点“预览合成”；两片按标题的先后顺序选择。
              </p>
            ) : null}
            {data?.units
              .map((u, i) => ({ ...u, displayNumber: i + 1 }))
              .filter((u) => margins || u.anchor_allowed)
              .map((u) => (
                <Fragment key={u.unit_id}>
                  {u.unit_id === body[0]?.unit_id ? gap(u, true) : null}
                  <div
                    id={`ts-unit-${u.unit_id}`}
                    key={u.unit_id}
                    className={`space-y-2 rounded-lg p-2 ${selected === u.unit_id ? "bg-info-bg" : ""}`}
                  >
                    <div className="flex gap-2">
                      <span className="text-xs text-muted-foreground">{u.displayNumber}</span>
                      {u.editable ? (
                        <textarea
                          aria-label={`识别文字 ${u.displayNumber}`}
                          className="min-h-[65px] w-full resize-y border-0 bg-transparent text-sm leading-6"
                          readOnly
                          value={u.text}
                          onSelect={(e) => selectText(u, e)}
                        />
                      ) : (
                        <p className="text-sm text-muted-foreground">
                          {u.kind === "figure" ? "图形" : u.kind === "table" ? "表格" : u.text}
                          {u.origin === "raw_only" ? "（原始识别，只读）" : ""}
                        </p>
                      )}
                    </div>
                    {writable && u.editable && selection?.unit_id === u.unit_id ? (
                      <div className="flex flex-wrap gap-2">
                        {selection.start === selection.end ? (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => fromSelection("inside")}
                          >
                            在这里插入
                          </Button>
                        ) : (
                          <>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => fromSelection("correct")}
                            >
                              改这几个字
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={
                                selection.start !== 0 && selection.end !== Array.from(u.text).length
                              }
                              onClick={() => fromSelection("heading")}
                            >
                              {headingFirst ? "预览合成" : "选标题第一片"}
                            </Button>
                          </>
                        )}
                      </div>
                    ) : null}
                    {u.edit_rejection_reason ? (
                      <p className="text-xs text-warning-fg">{u.edit_rejection_reason}</p>
                    ) : null}
                    {(form?.anchor?.offset != null && form.anchor.anchor_unit_id === u.unit_id) ||
                    form?.ranges[0]?.unit_id === u.unit_id
                      ? renderForm()
                      : null}
                  </div>
                  {selectedDrafts.filter((d) => draftAt(d, u.unit_id) && (!!d.location_unit_ids?.length || !d.payload.anchor || d.payload.anchor.offset != null)).map(renderDraft)}
                  {u.anchor_allowed ? gap(u) : null}
                </Fragment>
              ))}
            {form && !form.anchor && !form.ranges.length ? renderForm() : null}
            {selectedDrafts.filter((d) => !body.some((u) => draftAt(d, u.unit_id))).map(renderDraft)}
            {all.some((d) => d.payload.page_no !== page) ? (
              <details>
                <summary className="cursor-pointer text-sm">查看本文档其他页补录</summary>
                {all
                  .filter((d) => d.payload.page_no !== page)
                  .map((d) => (
                    <button
                      className="my-2 block text-left text-sm text-primary"
                      key={d.draft_id}
                      disabled={!!form}
                      onClick={() => setPage(d.payload.page_no)}
                    >
                      第 {d.payload.page_no} 页 · {d.payload.text} · {d.ui_state_label}
                    </button>
                  ))}
              </details>
            ) : null}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4 border-t bg-card px-6 py-4">
          <span className="text-xs text-muted-foreground">
            本页草稿 {selectedDrafts.length} 处 · 待确认{" "}
            {selectedDrafts.filter((d) => d.ui_state === "pending").length} · 已确认{" "}
            {selectedDrafts.filter((d) => d.ui_state === "confirmed").length}
          </span>
          <label className="ml-auto text-sm">
            <input
              type="checkbox"
              disabled={!verified || !writable}
              checked={checked}
              onChange={(e) => setChecked(e.target.checked)}
            />{" "}
            我已对照原图逐字核对，包括数字、单位、“不/禁/慎”等字。
          </label>
          {writable ? (
            <Button
              disabled={busy || !confirmed.length || all.some((d) => d.ui_state === "applying")}
              onClick={() => setApplyOpen(true)}
            >
              应用已确认的 {confirmed.length} 处
            </Button>
          ) : null}
        </div>
        <AlertDialog open={applyOpen} onOpenChange={setApplyOpen}>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>把 {confirmed.length} 处补录用到这份资料？</AlertDialogTitle>
              <AlertDialogDescription>
                会生成新的正文版本，问答和技能以后读到的是补录后的内容。原 PDF
                不变；原来的正文版本保留，可以退回。以前的回答和报告不受影响，仍指向当时的内容。
              </AlertDialogDescription>
            </AlertDialogHeader>
            <ul className="max-h-60 overflow-auto text-sm">
              {confirmed.map((d) => (
                <li key={d.draft_id}>
                  第 {d.payload.page_no} 页 · {operationNames[d.payload.operation_kind]}：
                  {supplementSummary(d.payload, body,d.display_change)}
                </li>
              ))}
            </ul>
            <p className="text-xs">
              还有 {all.filter((d) => d.ui_state === "pending").length} 处“待确认”的不会带上。
            </p>
            <AlertDialogFooter>
              <AlertDialogCancel>取消</AlertDialogCancel>
              <Button
                disabled={busy}
                onClick={() => {
                  setApplyOpen(false);
                  void act(
                    () =>
                      applyTextSupplements(
                        doc,
                        confirmed,
                        data!.expected_active_pair,
                        crypto.randomUUID(),
                      ),
                    "已提交，正在生效，大约需要几分钟。期间仍用原来的内容。",
                  );
                }}
              >
                应用
              </Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
        <AlertDialog
          open={!!rejecting}
          onOpenChange={(v) => {
            if (!v) setRejecting(null);
          }}
        >
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>拒绝原因（必选）</AlertDialogTitle>
              <AlertDialogDescription>保留草稿和拒绝原因。</AlertDialogDescription>
            </AlertDialogHeader>
            {[
              ["not_on_source", "原图上没有这段"],
              ["transcription_error", "抄错了，重来"],
              ["replace_file", "应该换文件"],
              ["other", "其他（填写）"],
            ].map(([v, t]) => (
              <label className="block text-sm" key={v}>
                <input
                  type="radio"
                  name="reject-reason"
                  value={v}
                  checked={rejectReason === v}
                  onChange={() => setRejectReason(v)}
                />{" "}
                {t}
              </label>
            ))}
            {rejectReason === "other" ? (
              <textarea
                aria-label="其他拒绝原因"
                className="rounded border p-2"
                value={otherReason}
                onChange={(e) => setOtherReason(e.target.value)}
              />
            ) : null}
            <AlertDialogFooter>
              <AlertDialogCancel>取消</AlertDialogCancel>
              <Button
                disabled={
                  !rejectReason || (rejectReason === "other" && !otherReason.trim()) || busy
                }
                onClick={() =>
                  void act(async () => {
                    await rejectTextSupplement(
                      doc,
                      rejecting!,
                      rejectReason === "other" ? otherReason : rejectReason,
                    );
                    setRejecting(null);
                  })
                }
              >
                拒绝
              </Button>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </SheetContent>
    </Sheet>
  );
}
