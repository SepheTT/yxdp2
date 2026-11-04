import type { Dispatch, SetStateAction } from "react";
import type {
  SupplementPayload,
  SupplementEditorData,
  SupplementUnit,
  SupplementDraft,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { ReplaceFileHelp } from "./TextSupplementShared";
import { bboxUnionRatio, correctionChange } from "./positions";
export const operationNames: Record<string, string> = {
  insert_missing_lines: "补漏掉的文字",
  correct_text: "改错字",
  restore_heading: "补/修标题",
  revert: "撤销这处",
};
function Emphasis({ text }: { text: string }) {
  return (
    <>
      {text
        .split(/([0-9０-９]+(?:[.．][0-9０-９]+)?|不|禁|忌|慎|勿|无|mg|ml|μg|克|毫升|℃|%)/g)
        .map((v, i) => (i % 2 ? <strong key={i}>{v}</strong> : v))}
    </>
  );
}

export function TextSupplementForm({
  form,
  data,
  body,
  editing,
  busy,
  setForm,
  setChecked,
  setRegionIndex,
  setDrawing,
  save,
}: {
  form: SupplementPayload;
  data: SupplementEditorData;
  body: SupplementUnit[];
  editing?: SupplementDraft;
  busy: boolean;
  setForm: Dispatch<SetStateAction<SupplementPayload | null>>;
  setChecked: Dispatch<SetStateAction<boolean>>;
  setRegionIndex: Dispatch<SetStateAction<number>>;
  setDrawing: Dispatch<SetStateAction<boolean>>;
  save: () => void;
}) {
  const points = (id?: string | null) => Array.from(body.find((u) => u.unit_id === id)?.text || "");
  const anchor = form.anchor,
    first = form.ranges[0];
  const ordered = [...form.ranges].sort((a,b) => body.findIndex(u => u.unit_id === a.unit_id) - body.findIndex(u => u.unit_id === b.unit_id));
  const leading = ordered[0], trailing = form.ranges.at(-1);
  const before = leading
    ? points(leading.unit_id)
        .slice(Math.max(0, leading.start - 20), leading.start)
        .join("") || points(body[body.findIndex(u => u.unit_id === leading.unit_id) - 1]?.unit_id).slice(-20).join("")
    : anchor?.offset != null
      ? points(anchor.anchor_unit_id)
          .slice(Math.max(0, anchor.offset - 20), anchor.offset)
          .join("")
      : points(anchor?.relation === "before" ? anchor.prev_unit_id : anchor?.anchor_unit_id)
          .slice(-20)
          .join("");
  const tail = (id?: string | null, offset = 0) => {
    const rest = points(id).slice(offset);
    return rest.slice(0, 80).join("") + (rest.length > 80 ? "…" : "");
  };
  const after = trailing
    ? tail(trailing.unit_id, trailing.end) || tail(body[body.findIndex(u => u.unit_id === trailing.unit_id) + 1]?.unit_id)
    : anchor?.offset != null
      ? points(anchor.anchor_unit_id)
          .slice(anchor.offset, anchor.offset + 20)
          .join("")
      : points(anchor?.relation === "before" ? anchor.anchor_unit_id : anchor?.next_unit_id)
          .slice(0, 20)
          .join("");
  const count =
    form.operation_kind === "correct_text"
      ? correctionChange(
          first?.expected_text || "",
          form.text,
          data.limits.max_operation_codepoints.hard,
        ).count
      : Array.from(form.text).length;
  return (
    <div
      className="space-y-3 rounded-xl border border-border bg-card p-4 shadow-sm"
      data-testid="text-supplement-form"
    >
      <strong>{editing ? "修改补录" : "新补录"}</strong>
      <div className="flex flex-wrap gap-3 text-sm">
        {Object.entries(operationNames)
          .filter(([k]) => k !== "revert")
          .map(([k, label]) => (
            <label key={k}>
              <input
                type="radio"
                checked={form.operation_kind === k}
                disabled={
                  form.operation_kind === "revert" ||
                  (k === "correct_text" && !form.ranges.length) ||
                  (k === "insert_missing_lines" && !!form.ranges.length)
                }
                onChange={() => {
                  setForm({
                    ...form,
                    operation_kind: k,
                    text: k === "restore_heading" && !form.text ? "【】" : form.text,
                  });
                  setChecked(false);
                }}
              />{" "}
              {label}
            </label>
          ))}
      </div>
      {/【[^】]*】/.test(form.text) ? (
        <p className="text-xs text-warning-fg">
          标题后面的内容会归到这个章节，请选紧挨着正确正文的位置。
        </p>
      ) : null}
      {form.operation_kind === "revert" ? (
        <p className="text-sm text-warning-fg">
          将恢复旧识别内容，可能包含原错字。确认表示你要撤销这处。
        </p>
      ) : null}
      {form.ranges.length ? (
        <p className="whitespace-pre-wrap text-sm">
          原来：
          <del className="bg-danger-bg">{form.ranges.map((r) => r.expected_text).join("｜")}</del>
        </p>
      ) : null}
      <label className="block text-sm">
        {form.ranges.length ? "改成" : "补的内容（逐字照原图抄）"}
        <textarea
          className="mt-1 w-full rounded-md border border-input bg-background p-2"
          rows={3}
          value={form.text}
          readOnly={form.operation_kind === "revert"}
          onChange={(e) => {
            setForm({ ...form, text: e.target.value });
            setChecked(false);
          }}
        />
      </label>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span>
          {count} 字 / 上限 {data.limits.max_operation_codepoints.hard}
        </span>
        <span>原图位置：{form.comparison_regions.length ? "已框选 ✓" : "未框选"}</span>
        {Array.from({ length: form.ranges.length === 2 ? 2 : 1 }, (_, i) => (
          <Button
            key={i}
            variant="outline"
            size="sm"
            onClick={() => {
              setRegionIndex(i);
              setDrawing(true);
            }}
          >
            框选{form.ranges.length === 2 ? `第 ${i + 1} 片` : ""}
          </Button>
        ))}
      </div>
      <div className="whitespace-pre-wrap rounded-lg bg-surface-subtle p-3 text-sm">
        <span className="text-xs text-muted-foreground">预览 · 补录后这里读起来是：</span>
        {form.ranges.length ? (
          <p data-testid="preview-change">
            <span data-testid="preview-before" className="text-muted-foreground">{before}</span>
            <del className="bg-danger-bg">{form.ranges.map(r => r.expected_text).join("｜")}</del>
            {" → "}<ins data-testid="preview-new" className="bg-success-bg text-success-fg no-underline"><Emphasis text={form.text} /></ins>
            <span data-testid="preview-after" className="text-muted-foreground">{after}</span>
          </p>
        ) : <>
        <p data-testid="preview-before" className="text-muted-foreground">
          {before || "（页首）"}
        </p>
        <p data-testid="preview-new">
          <ins className="bg-success-bg text-success-fg no-underline">
            <Emphasis text={form.text} />
          </ins>
        </p>
        <p data-testid="preview-after" className="text-muted-foreground">
          {after || "（页尾）"}
        </p>
        </>}
        {anchor?.offset != null && /^\s*【[^】]+】/.test(form.text) ? (
          <p className="text-xs text-muted-foreground">将在插入处分段，标题从独立段落开始。</p>
        ) : null}
        {form.operation_kind === "restore_heading" ? (
          <p className="text-xs text-muted-foreground">预计其后正文归入该标题，生效后检查章节。</p>
        ) : null}
      </div>
      {count > data.limits.max_operation_codepoints.soft ||
      data.summary.effective_count + 1 > data.limits.max_effective_operations_per_document.soft ||
      bboxUnionRatio(form.comparison_regions.map((r) => r.bbox)) >
        data.limits.max_operation_bbox_ratio.soft ? (
        <div className="rounded-lg bg-warning-bg p-3 text-sm">
          <strong>这么大一块更适合换文件</strong>
          <p>
            补录只用来补几行或改几个字。整页或大段没识别出来，或者原件本身缺页、裁边，请换一份完整清晰的
            PDF。
          </p>
          <ReplaceFileHelp />
          <label>
            <input
              type="checkbox"
              checked={form.small_scope_ack}
              onChange={(e) => setForm({ ...form, small_scope_ack: e.target.checked })}
            />{" "}
            我确认这只是几行，继续
          </label>
        </div>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={() => setForm(null)}>
          取消
        </Button>
        <Button
          disabled={
            busy ||
            (!form.anchor && !form.ranges.length && form.operation_kind !== "revert") ||
            (!form.text && form.operation_kind !== "revert") ||
            (form.operation_kind === "correct_text" && count === 0) ||
            count > data.limits.max_operation_codepoints.hard ||
            bboxUnionRatio(form.comparison_regions.map((r) => r.bbox)) >
              data.limits.max_operation_bbox_ratio.hard
          }
          onClick={save}
        >
          存为草稿
        </Button>
      </div>
    </div>
  );
}
