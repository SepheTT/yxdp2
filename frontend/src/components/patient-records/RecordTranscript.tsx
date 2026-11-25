"use client";

import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";
import type { PatientRecordPage, PatientRecordPageContent, PatientRecordUnit } from "@/lib/api";
import { safeTableRows } from "@/lib/patient-record-reading";

import { InlineImageText } from "./InlineImageText";

const NUMERIC_ALIGNMENT = new Set(["结构来自 OCR、数值尚未对齐", "表格结构与原文数值尚未对齐"]);

function UnitBody({ unit, page, onTable }: {
  unit: PatientRecordUnit; page: PatientRecordPage; onTable?: (unit: PatientRecordUnit) => void;
}) {
  if (unit.unit_type === "image_region" || unit.unit_type === "unrecognized_region") {
    return (
      <p className="text-sm text-muted-foreground">
        {unit.unit_type === "image_region" ? "这里是图片，文字可能没有完整识别。" : "这一区域尚未识别。"}
      </p>
    );
  }
  if (unit.unit_type === "table") {
    const ocrStructure = unit.table_ref?.ocr_structure_reference;
    const html = unit.table_ref?.raw_structure?.html || ocrStructure?.raw_structure?.html || "";
    const rows = unit.structure_defect ? null : unit.table_rows?.map((row) => row.map((cell) => ({
      text: cell.text, rowSpan: cell.row_span, colSpan: cell.col_span, header: cell.header,
    }))) ?? safeTableRows(html || unit.full_text);
    const issues = unit.content?.structure_issues ?? [];
    const numericAlignment = page.recognition_method === "text_layer+ocr" &&
      (unit.quality?.numeric_alignment === "not_aligned" || issues.some((issue) => NUMERIC_ALIGNMENT.has(issue)));
    return (
      <div className="my-2 space-y-2">
        {onTable ? (
          <Button variant="outline" size="sm" onKeyDown={(event) => event.stopPropagation()}
            onClick={(event) => { event.stopPropagation(); onTable(unit); }}>
            查看表格
          </Button>
        ) : null}
        {unit.structure_defect === true ? (
          <p className="text-sm text-amber-700 dark:text-amber-300">
            这张表的行列未能可靠对应，请以原图为准。
          </p>
        ) : null}
        {unit.structure_note ? (
          <p className="text-sm text-muted-foreground">{unit.structure_note}</p>
        ) : null}
        {unit.content?.inline_images?.length ? (
          <p className="whitespace-pre-wrap break-words text-sm"><InlineImageText text={unit.full_text} images={unit.content.inline_images} /></p>
        ) : null}
        {rows ? (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <tbody>
                {rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {row.map((cell, cellIndex) => {
                      const Tag = cell.header ? "th" : "td";
                      return (
                        <Tag key={cellIndex} rowSpan={cell.rowSpan} colSpan={cell.colSpan}
                          className="border border-border px-2 py-1 align-top">
                          {cell.text}
                        </Tag>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="whitespace-pre-wrap break-words text-sm">{unit.raw_table_text || unit.table_ref?.raw_structure?.text || unit.full_text}</p>}
        {numericAlignment && ocrStructure && unit.full_text ? (
          <p className="whitespace-pre-wrap break-words text-sm">原文文字：<InlineImageText text={unit.full_text} images={unit.content?.inline_images} /></p>
        ) : null}
      </div>
    );
  }
  return <p className="whitespace-pre-wrap break-words text-sm leading-7"><InlineImageText text={unit.full_text || "这段文字未能识别。"} images={unit.content?.inline_images} /></p>;
}

function UnitList({ units, page, selectedId, onSelect, onTable }: {
  units: PatientRecordUnit[]; page: PatientRecordPage; selectedId: string | null;
  onSelect: (unit: PatientRecordUnit) => void; onTable?: (unit: PatientRecordUnit) => void;
}) {
  return (
    <ol className="space-y-1">
      {units.map((unit) => (
        <li key={unit.unit_id}>
          <div role="button" tabIndex={0}
            aria-label={`定位第 ${page.page_no} 页的第 ${unit.order_index + 1} 段：${unit.full_text.slice(0, 80)}`}
            aria-pressed={selectedId === unit.unit_id}
            className={[
              "-mx-1 cursor-pointer rounded-sm px-1 py-1 hover:bg-primary/5",
              "focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring",
              selectedId === unit.unit_id ? "bg-primary/10" : "",
            ].join(" ")}
            onClick={() => onSelect(unit)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onSelect(unit);
              }
            }}>
            <UnitBody unit={unit} page={page} onTable={onTable} />
          </div>
        </li>
      ))}
    </ol>
  );
}

export function RecordTranscript({ content, selectedId, onSelect, onTable, onOriginal, onRetry, retrying, canRetry }: {
  content: PatientRecordPageContent; selectedId: string | null;
  onSelect: (unit: PatientRecordUnit) => void; onTable?: (unit: PatientRecordUnit) => void;
  onOriginal: () => void;
  onRetry: () => void; retrying: boolean; canRetry: boolean;
}) {
  const { page } = content;
  const uncovered = page.quality_signals.some((signal) => signal.code === "uncovered_content" && signal.triggered);
  const inlineHandwriting = page.quality_signals.some((signal) => signal.code === "inline_handwriting" && signal.triggered);
  const handwriting = page.quality_signals.some((signal) => signal.code === "suspected_handwriting" && signal.triggered);
  const units = [...content.units].sort((a, b) => a.order_index - b.order_index);
  const otherText = content.other_text ?? [];
  const otherRef = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (otherRef.current) otherRef.current.open = Boolean(selectedId && otherText.some((item) => item.unit_id === selectedId));
  }, [content.page.page_no, selectedId]);
  return (
    <section className="max-h-[75vh] min-w-0 overflow-y-auto rounded-lg border border-border bg-card p-4"
      aria-label="如实转录">
      <h2 className="mb-3 text-base font-semibold">第 {page.page_no} 页 · 如实转录</h2>
      {page.status !== "failed" && [...units, ...otherText].some(unit => unit.scan_origin || unit.table_scan_origin) && (
        <p className="mb-3 text-sm text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</p>
      )}
      {inlineHandwriting ? <p className="mb-3 text-sm text-amber-700 dark:text-amber-300">本页含手写内容，关键内容请看原页</p> : handwriting ? <p className="mb-3 text-sm text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</p> : null}
      {uncovered ? (
        <div role="status" className="mb-3 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-900 dark:text-amber-200">
          本页可能有内容未识别，请查看原页
          <Button variant="link" size="sm" onClick={onOriginal}>看原页</Button>
        </div>
      ) : null}
      {page.quality_grade && page.quality_grade !== "较可靠" ? (
        <div className="mb-3 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm">
          <strong>{page.quality_grade}</strong>
          {!units.length && page.quality_reasons.some((reason) => reason.includes("水印")) ? (
            <p>本页可能只识别到了水印，请核对原页。</p>
          ) : null}
          {page.quality_reasons.length ? <p>{page.quality_reasons.filter((reason) => !uncovered || reason !== "本页可能有内容未识别，请查看原页").join("；")}</p> : null}
        </div>
      ) : null}
      {page.status === "failed" ? (
        <div role="alert" className="space-y-2 text-sm">
          <p>这一页识别失败：{page.failure_reason || "暂时无法获取转录"}</p>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={onOriginal}>看原页</Button>
            {canRetry ? (
              <Button variant="outline" size="sm" disabled={retrying} onClick={onRetry}>
                {retrying ? "正在提交…" : "重试识别"}
              </Button>
            ) : null}
          </div>
        </div>
      ) : units.length ? (
        <UnitList units={units} page={page} selectedId={selectedId} onSelect={onSelect} onTable={onTable} />
      ) : (
        <p className="text-sm text-muted-foreground">
          {page.status === "pending" || page.status === "running" || page.status === "retry_pending"
            ? "这一页还在处理，可以先看原页。" : "这一页没有可显示的转录内容，请核对原页。"}
          <Button variant="link" size="sm" onClick={onOriginal}>看原页</Button>
        </p>
      )}
      {otherText.length ? (
        <details ref={otherRef} className="mt-4 border-t border-border pt-3 text-sm text-muted-foreground">
          <summary className="cursor-pointer focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
            页面上的其他文字（可能是水印或页眉）
          </summary>
          <div className="mt-2">
            <UnitList units={otherText} page={page} selectedId={selectedId} onSelect={onSelect} />
          </div>
        </details>
      ) : null}
    </section>
  );
}
