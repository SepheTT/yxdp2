"use client";
import { ReferenceSourceContext } from "../ReferenceSourceContext";
import { shortLocalTime } from "@/lib/local-time";
import { useContext, useEffect, useState } from "react";
import {
  fetchSupplementPageImage,
  getLibraryFile,
  getTextSupplementDetail,
  type LibraryFile,
  type SupplementRegion,
  type SupplementConfirmation,
  type SupplementDraft,
  type SupplementOperation,
} from "@/lib/api";
import { LibraryFilePreviewDialog } from "../LibraryFilePreviewDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

export function SupplementStatus({
  draft,
}: {
  draft: Pick<SupplementDraft, "ui_state" | "ui_state_label"> &
    Partial<Pick<SupplementDraft, "reason_code">>;
}) {
  const variant = (
    {
      pending: "warning",
      confirmed: "info",
      applying: "info",
      active: "success",
      failed: "danger",
      needs_reanchor: "warning",
      superseded: "outline",
      rejected: "outline",
    } as const
  )[draft.ui_state];
  return (
    <>
      <Badge variant={variant}>
        {draft.ui_state === "applying" ? "◌ " : ""}
        {draft.ui_state_label}
      </Badge>
      {draft.ui_state === "rejected" && draft.reason_code === "replace_file" ? (
        <span className="inline-flex items-center gap-1">
          <Badge variant="outline">应换文件</Badge>
          <ReplaceFileHelp />
        </span>
      ) : null}
    </>
  );
}
export function ConfirmationLine({ value }: { value?: SupplementConfirmation | null }) {
  if (!value) return null;
  return (
    <p className="text-xs text-muted-foreground">
      确认：
      {value.confirmer_type === "claude_proxy" ? (
        <>
          <Badge variant="outline">代核</Badge> Claude 代核（对照原件第 {value.page_no} 页）· 授权：
          {value.account_snapshot?.display_name || value.account_snapshot?.username}{" "}
          {shortLocalTime(value.authorized_at)}
        </>
      ) : (
        value.confirmed_by?.display_name || value.confirmed_by?.username
      )}{" "}
      · {shortLocalTime(value.confirmed_at)}
      {value.decision === "confirm_revert" ? " · 确认撤销意图" : ""}
    </p>
  );
}
export function ReplaceFileHelp() {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="link" size="sm">
          怎么换文件
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-80 space-y-2 text-sm">
        <p>① 上传完整的资料 PDF（优先能选中文字的正式版）；</p>
        <p>② 在新文件的“管理版本”里选“设为新版，替代它”并核对；</p>
        <p>③ 发布新版。旧文件和以前的回答都会保留。</p>
        <a className="text-primary underline" href="/library">
          去资料库上传
        </a>
      </PopoverContent>
    </Popover>
  );
}

function Snapshot({
  doc,
  render,
  regions,
}: {
  doc: string;
  render: string;
  regions: SupplementRegion[];
}) {
  const [url, setUrl] = useState(""),
    [size, setSize] = useState<[number, number]>([1000, 1000]);
  useEffect(() => {
    let alive = true,
      object = "";
    void fetchSupplementPageImage(doc, render)
      .then((blob) => {
        if (alive) {
          object = URL.createObjectURL(blob);
          setUrl(object);
          const img = new Image();
          img.onload = () => {
            if (alive) setSize([img.naturalWidth, img.naturalHeight]);
          };
          img.src = object;
        }
      })
      .catch(() => {
        if (alive) setUrl("");
      });
    return () => {
      alive = false;
      if (object) URL.revokeObjectURL(object);
    };
  }, [doc, render]);
  const [w, h] = size;
  const box = regions.length
    ? [
        Math.min(...regions.map((r) => r.bbox[0])),
        Math.min(...regions.map((r) => r.bbox[1])),
        Math.max(...regions.map((r) => r.bbox[2])),
        Math.max(...regions.map((r) => r.bbox[3])),
      ]
    : [0, 0, 1000, 1000];
  const crop = [
    (Math.max(0, box[0] - 10) * w) / 1000,
    (Math.max(0, box[1] - 10) * h) / 1000,
    (Math.min(1000, box[2] - box[0] + 20) * w) / 1000,
    (Math.min(1000, box[3] - box[1] + 20) * h) / 1000,
  ];
  return url ? (
    <a href={url} target="_blank" rel="noreferrer">
      <svg
        role="img"
        aria-label="确认时保存的原图局部"
        viewBox={crop.join(" ")}
        className="max-h-48 w-full"
      >
        <image href={url} width={w} height={h} />
        {regions.map((r, i) => (
          <rect
            key={i}
            x={(r.bbox[0] * w) / 1000}
            y={(r.bbox[1] * h) / 1000}
            width={((r.bbox[2] - r.bbox[0]) * w) / 1000}
            height={((r.bbox[3] - r.bbox[1]) * h) / 1000}
            fill="transparent"
            stroke="#1B5FE0"
            strokeWidth={2}
          />
        ))}
      </svg>
    </a>
  ) : (
    <span className="text-xs">确认快照暂不可用</span>
  );
}
function OriginalPdf({ fileId, page }: { fileId: string; page: number }) {
  const [file, setFile] = useState<LibraryFile | null>(null),
    [open, setOpen] = useState(false),
    [error, setError] = useState("");
  return (
    <>
      <Button
        variant="link"
        size="sm"
        onClick={() =>
          void getLibraryFile(fileId)
            .then((f) => {
              setFile(f);
              setOpen(true);
              setError("");
            })
            .catch(() => setError("原 PDF 暂不可用，请在资料详情中检查原文件。"))
        }
      >
        在原 PDF 中查看
      </Button>
      {error ? <p className="text-xs text-danger-fg">{error}</p> : null}
      <LibraryFilePreviewDialog file={file} initialPage={page} open={open} onOpenChange={setOpen} />
    </>
  );
}
export function SupplementDetail({ doc, item }: { doc: string; item: SupplementOperation }) {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button">
          <Badge variant="info">
            {item.operation_kind === "correct_text" || (item.operation_kind === "restore_heading" && item.ranges.length > 0)
              ? "含更正"
              : item.ranges.length || item.anchor?.offset != null
                ? "含补录"
                : "已补录"}
          </Badge>
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-96 space-y-2">
        <strong>补录详情</strong>
        <p className="whitespace-pre-wrap text-sm">
          原来：{item.display_change?.before_text || item.ranges.map((r) => r.expected_text).join("｜") || "（没有）"}
        </p>
        <p className="whitespace-pre-wrap text-sm">现在：{item.display_change?.after_text ?? item.effective_text ?? item.text}</p>
        <p className="text-xs">对照：原件第 {item.page_no} 页</p>
        <Snapshot
          doc={doc}
          render={item.confirmation_receipt.render_id}
          regions={item.comparison_regions}
        />
        <p className="text-xs">
          拟稿：{item.drafted_by || "账号记录见补录清单"} · {item.import_key ? "批量导入" : "手工"}{" "}
          · {shortLocalTime(item.drafted_at)}
        </p>
        <ConfirmationLine value={item.confirmation_receipt} />
        <OriginalPdf fileId={item.base.file_id} page={item.page_no} />
        <p className="text-xs text-muted-foreground">
          {item.activated_at ? `生效：${shortLocalTime(item.activated_at)}。` : ""}原件未改动，确认快照保持不变。
        </p>
      </PopoverContent>
    </Popover>
  );
}

export function SupplementHistory({ doc, draft }: { doc: string; draft: string }) {
  const referenceSource = useContext(ReferenceSourceContext);
  const [history, setHistory] = useState<Awaited<
      ReturnType<typeof getTextSupplementDetail>
    > | null>(null),
    [error, setError] = useState("");
  return (
    <details
      className="text-xs"
      onToggle={(e) => {
        if (e.currentTarget.open && !history)
          void getTextSupplementDetail(doc, draft, referenceSource)
            .then(setHistory)
            .catch(() => setError("历史暂时无法加载，请重试。"));
      }}
    >
      <summary className="cursor-pointer">历史</summary>
      {error ? <p>{error}</p> : null}
      {history?.revision_history.map((r) => (
        <div key={r.revision} className="my-2 rounded border p-2">
          <p>
            修订 {r.revision} · {r.created_by_name || "账号记录未提供"} ·{" "}
            {shortLocalTime(r.created_at)}
          </p>
          <p className="whitespace-pre-wrap">{r.payload.text}</p>
        </div>
      ))}
      {history?.history.map((event, i) => (
        <p className="my-1" key={i}>
          {shortLocalTime(event.created_at)} ·{" "}
          {({ confirm: "确认", reject: "拒绝", apply: "提交应用" } as Record<string, string>)[
            event.event_kind
          ] || event.event_kind}
          {event.event_kind === "confirm" ? (
            <ConfirmationLine value={event.payload as unknown as SupplementConfirmation} />
          ) : null}
        </p>
      ))}
    </details>
  );
}

export function supplementSummary(p: import("@/lib/api").SupplementPayload & {display_change?: import("@/lib/api").SupplementDisplayChange}, units: {unit_id: string; text: string}[] = [], change = p.display_change): string {
  if (change) return change.before_text ? `${change.before_text} → ${change.after_text}` : change.after_text;
  if (p.ranges.length === 1 && p.operation_kind !== "revert") {
    const r = p.ranges[0], unit = units.find(u => u.unit_id === r.unit_id);
    if (unit) {
      const points = Array.from(unit.text), before = points.slice(Math.max(0, r.start - 12), r.start).join(""), after = points.slice(r.end, r.end + 12).join("");
      return `${before}${r.expected_text}${after} → ${before}${p.text}${after}`;
    }
  }
  if (p.operation_kind === "revert")
    return (
      (p.inverse_preview || [])
        .map((c) => `${c.before_text || "（没有）"} → ${c.after_text || "（删除这段）"}`)
        .filter(Boolean)
        .join("；") || "被撤销的补录内容"
    );
  return p.ranges.length
    ? `${p.ranges.map((r) => r.expected_text).join("｜")} → ${p.text}`
    : p.text;
}
export function DraftSource({ draft }: { draft: SupplementDraft }) {
  return (
    <p className="text-xs text-muted-foreground">
      拟稿：{draft.created_by_name || "账号记录未提供"} ·{" "}
      {draft.payload.import_key ? "批量导入" : "手工"} · {shortLocalTime(draft.created_at)}
    </p>
  );
}
