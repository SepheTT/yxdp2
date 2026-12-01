import { useState } from "react";
import { Button } from "@/components/ui/button";
import { downloadReportWord } from "@/lib/api";
import { downloadBlob } from "@/lib/artifact-export";
import type { ReportBlueprintView as ReportView } from "@/lib/report-blueprint";

export function ReportBlueprintView({ view, runId, draftId, itemIndex, batchPreview }: {
  view: ReportView; runId: string; draftId?: string; itemIndex?: number; batchPreview?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function download() {
    setBusy(true);
    setError("");
    try {
      downloadBlob(await downloadReportWord(runId, draftId, itemIndex), "单份报告.docx");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Word 下载失败，请重试。");
    } finally {
      setBusy(false);
    }
  }

  const title = batchPreview ? "批量汇总预览" : "单份报告";
  return <section className="space-y-4" aria-label={title}>
    <div className="flex items-center justify-between gap-3">
      <h2 className="font-semibold">{title}</h2>
      {!batchPreview && <Button type="button" variant="outline" disabled={busy} onClick={() => void download()}>下载 Word</Button>}
    </div>
    {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
    {view.note && <p role="status">{view.note}</p>}
    {view.blocks.map(block => <section key={block.id} className="space-y-2">
      <h3 className="font-medium">{block.title}</h3>
      {block.text && <p className="whitespace-pre-wrap break-words">{block.text}</p>}
      {!!block.columns?.length && <div className="overflow-auto rounded-md border">
        <table className="w-full text-left text-sm">
          <thead><tr className="border-b bg-muted">{block.columns.map((column, index) =>
            <th className="px-3 py-2 align-top" scope="col" key={index}>{column}</th>)}</tr></thead>
          <tbody>{block.rows?.map((row, index) => <tr className="border-b last:border-0" key={index}>
            {row.map((value, column) => <td className="whitespace-pre-wrap break-words px-3 py-2 align-top" key={column}>{value}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
      {block.sentences?.map((sentence, index) => <div key={index} className="space-y-1">
        {(sentence.text || sentence.note) && <p className="whitespace-pre-wrap">{sentence.text}{sentence.note && <span className="text-warning-fg">（{sentence.note}）</span>}</p>}
        {!!sentence.checks?.length && <p className="text-sm font-medium">{sentence.checks.join("、")}</p>}
        {sentence.refs.map((reference, position) => <p key={position} className="text-sm text-muted-foreground">{reference}</p>)}
      </div>)}
      {block.note && <p className="text-sm text-muted-foreground">{block.note}</p>}
    </section>)}
  </section>;
}
