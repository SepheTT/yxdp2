"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogPortal } from "@/components/ui/dialog";
import { patientRecordPageImage, patientRecordTableImage, type PatientRecordUnit } from "@/lib/api";
import { patientRecordError } from "@/lib/patient-records";

import { InlineImageText } from "./InlineImageText";

const focusOnMount = (element: HTMLButtonElement | null) => element?.focus();

export function RecordTableViewer({ versionId, unit, onClose }: {
  versionId: string; unit: PatientRecordUnit; onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const [image, setImage] = useState("");
  const [fullPage, setFullPage] = useState(false);
  const [error, setError] = useState("");
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    let active = true;
    let url = "";
    setImage(""); setError(""); setFullPage(false);
    void patientRecordTableImage(versionId, unit.page_no, unit.unit_id)
      .catch(() => { setFullPage(true); return patientRecordPageImage(versionId, unit.page_no); })
      .then((value) => { url = value; if (active) setImage(value); else URL.revokeObjectURL(value); })
      .catch((reason) => { if (active) setError(patientRecordError(reason)); });
    return () => { active = false; if (url) URL.revokeObjectURL(url); };
  }, [versionId, unit.unit_id, unit.page_no]);
  const rows = unit.structure_defect ? null : unit.table_rows;
  function handleDialogKey(event: React.KeyboardEvent) {
    if (event.key === "Escape") { event.preventDefault(); onClose(); return; }
    if (event.key !== "Tab") return;
    const buttons = Array.from(dialogRef.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);
    if (!buttons.length) return;
    if (event.shiftKey && document.activeElement === buttons[0]) {
      event.preventDefault(); buttons[buttons.length - 1].focus();
    } else if (!event.shiftKey && document.activeElement === buttons[buttons.length - 1]) {
      event.preventDefault(); buttons[0].focus();
    }
  }
  // Portal to body so the app header/sidebar stacking context cannot cover the dialog.
  return (<Dialog open modal={false}><DialogPortal>
    <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={`第 ${unit.page_no} 页表格`} tabIndex={-1}
      onKeyDown={handleDialogKey}
      className="fixed inset-0 z-50 overflow-y-auto bg-background p-3 text-foreground shadow-2xl sm:p-6">
      <div className="mx-auto max-w-[1600px] space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">第 {unit.page_no} 页 · 表格对照</h2>
          {/* Portal children mount after the first effect; focus when the button attaches. */}
          <Button ref={focusOnMount} variant="outline" onClick={onClose}>关闭表格</Button>
        </div>
        {(unit.scan_origin || unit.table_scan_origin) ? (
          <p className="text-sm text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</p>
        ) : null}
        {unit.page_handwriting_signal ? (
          <p className="text-sm text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</p>
        ) : null}
        {unit.structure_defect ? (
          <p role="status" className="rounded border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
            这张表的行列未能可靠对应。请以左侧原图和下方原始识别文字为准。
          </p>
        ) : unit.structure_note ? <p className="text-sm text-muted-foreground">{unit.structure_note}</p> : null}
        <div className="grid min-w-0 gap-4 lg:grid-cols-2">
          <section className="min-w-0 rounded border border-border bg-card p-3" aria-label="表格原图">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h3 className="font-medium">{fullPage ? "原件整页" : "原图中的表格区域"}</h3>
              <div className="flex gap-1">
                <Button variant="outline" size="sm" aria-label="缩小表格原图" onClick={() => setZoom(Math.max(0.5, zoom - 0.25))}>−</Button>
                <span className="self-center text-sm">{Math.round(zoom * 100)}%</span>
                <Button variant="outline" size="sm" aria-label="放大表格原图" onClick={() => setZoom(Math.min(3, zoom + 0.25))}>+</Button>
              </div>
            </div>
            {fullPage ? <p className="mb-2 text-xs text-muted-foreground">表格区域无法可靠裁剪，已显示整页。</p> : null}
            {error ? <p role="alert">原图暂时无法读取：{error}</p> : null}
            {!image && !error ? <p role="status">正在加载原图…</p> : null}
            <div className="max-h-[75vh] overflow-auto bg-muted/40">
              {image ? <img src={image} alt={`第 ${unit.page_no} 页的表格原图`} style={{ width: `${zoom * 100}%`, maxWidth: "none" }} /> : null}
            </div>
          </section>
          <section className="min-w-0 rounded border border-border bg-card p-3" aria-label="识别出的表格">
            <h3 className="mb-2 font-medium">{rows ? "识别出的表格" : "原始识别文字"}</h3>
            {unit.content?.inline_images?.length ? <p className="mb-3 whitespace-pre-wrap break-words text-sm">原文文字：<InlineImageText text={unit.full_text} images={unit.content.inline_images} /></p> : null}
            {rows ? (
              <div className="max-h-[75vh] overflow-auto">
                <table className="w-max min-w-full border-collapse text-left text-sm"><tbody>
                  {rows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((cell, cellIndex) => {
                    const Tag = cell.header ? "th" : "td";
                    return <Tag key={cellIndex} rowSpan={cell.row_span} colSpan={cell.col_span}
                      className="border border-border px-2 py-1 align-top">
                      {cell.state === "blank" ? <span className="text-muted-foreground">空白</span>
                        : cell.state === "unrecognized" ? <span className="text-amber-700 dark:text-amber-300">无法识别</span>
                          : cell.text}
                    </Tag>;
                  })}</tr>)}
                </tbody></table>
              </div>
            ) : <p className="max-h-[75vh] overflow-auto whitespace-pre-wrap break-words text-sm">
              {unit.raw_table_text || unit.full_text || "没有可显示的识别文字。"}
            </p>}
            <p className="mt-3 text-xs text-muted-foreground">跨页表格按当前页片段显示；原件只框选整表。</p>
          </section>
        </div>
      </div>
    </div>
  </DialogPortal></Dialog>);
}
