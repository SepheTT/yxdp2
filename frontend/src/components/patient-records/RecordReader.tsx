"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { patientRecordPageImage } from "@/lib/api";
import { candidateBox, patientRecordError, type IdentityCandidate } from "@/lib/patient-records";
import { unitBoxPercent, uncoveredBoxes } from "@/lib/patient-record-reading";
import type { PatientRecordUnit, PatientRecordPage } from "@/lib/api";

export function RecordReader({
  versionId,
  page,
  pageCount,
  onPage,
  candidate,
  selectedUnit,
  pageQuality,
  keyboardEnabled = true,
}: {
  versionId: string;
  page: number;
  pageCount: number;
  onPage: (page: number) => void;
  candidate?: IdentityCandidate | null;
  selectedUnit?: PatientRecordUnit | null;
  pageQuality?: PatientRecordPage | null;
  keyboardEnabled?: boolean;
}) {
  const [image, setImage] = useState<{ key: string; url: string } | null>(null);
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [entry, setEntry] = useState(String(page));
  const [retry, setRetry] = useState(0);
  const pageKey = `${versionId}:${page}`;
  const visibleImage = image?.key === pageKey ? image.url : null;
  const visibleError = error?.key === pageKey ? error.message : "";
  useEffect(() => setEntry(String(page)), [page]);
  useEffect(() => {
    let active = true;
    setImage(null);
    setError(null);
    void patientRecordPageImage(versionId, page)
      .then((url) => {
        if (active) setImage({ key: `${versionId}:${page}`, url });
        else URL.revokeObjectURL(url);
      })
      .catch((reason) => {
        if (active) setError({ key: `${versionId}:${page}`, message: patientRecordError(reason) });
      });
    return () => {
      active = false;
    };
  }, [versionId, page, retry]);
  useEffect(
    () => () => {
      if (image) URL.revokeObjectURL(image.url);
    },
    [image],
  );
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!keyboardEnabled) return;
      const target = event.target as HTMLElement | null;
      if (
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        target?.closest("input,textarea,select,button,[role=dialog],[contenteditable=true]")
      )
        return;
      if (event.key === "ArrowLeft" && page > 1) {
        event.preventDefault();
        onPage(page - 1);
      }
      if (event.key === "ArrowRight" && page < pageCount) {
        event.preventDefault();
        onPage(page + 1);
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [page, pageCount, onPage, keyboardEnabled]);
  const coverageBoxes = uncoveredBoxes(pageQuality?.page_no === page ? pageQuality : null);
  const box = candidateBox(candidate);
  const unitBox = selectedUnit?.page_no === page ? unitBoxPercent(selectedUnit) : null;
  function jump() {
    const wanted = Number(entry);
    if (Number.isInteger(wanted) && wanted >= 1 && wanted <= pageCount) onPage(wanted);
    else setEntry(String(page));
  }
  return (
    <section
      tabIndex={0}
      className="min-w-0 rounded-lg border border-border bg-card p-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring"
      aria-label="病历原件"
    >
      <div className="flex flex-wrap items-center gap-2 pb-3">
        <Button variant="outline" size="sm" onClick={() => onPage(page - 1)} disabled={page <= 1}>
          上一页
        </Button>
        <label className="flex items-center gap-1 text-sm">
          第{" "}
          <Input
            aria-label="跳转页码"
            className="h-8 w-16"
            inputMode="numeric"
            value={entry}
            onChange={(event) => setEntry(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") jump();
            }}
          />{" "}
          / {pageCount} 页
        </label>
        <Button variant="outline" size="sm" onClick={jump}>
          跳转
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => onPage(page + 1)}
          disabled={page >= pageCount}
        >
          下一页
        </Button>
        <div className="ml-auto flex items-center gap-1">
          <Button
            variant="outline"
            size="sm"
            aria-label="缩小原页"
            onClick={() =>
              setZoom((value) => Math.max(0.5, Math.round((value - 0.25) * 100) / 100))
            }
          >
            −
          </Button>
          <span className="w-12 text-center text-sm">{Math.round(zoom * 100)}%</span>
          <Button
            variant="outline"
            size="sm"
            aria-label="放大原页"
            onClick={() => setZoom((value) => Math.min(3, Math.round((value + 0.25) * 100) / 100))}
          >
            +
          </Button>
        </div>
      </div>
      <div className="max-h-[75vh] min-h-72 overflow-auto rounded-md bg-muted/50 p-2 text-center">
        {visibleError ? (
          <div role="alert" className="p-10 text-sm">
            {visibleError}{" "}
            <Button variant="outline" onClick={() => setRetry((value) => value + 1)}>
              重试
            </Button>
          </div>
        ) : null}
        {!visibleImage && !visibleError ? (
          <p className="p-10 text-sm text-muted-foreground">正在加载第 {page} 页…</p>
        ) : null}
        {visibleImage ? (
          <div
            className="relative mx-auto w-fit"
            style={{ width: `${Math.round(zoom * 100)}%`, maxWidth: "none" }}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={visibleImage} alt={`病历原件第 ${page} 页`} className="block h-auto w-full" />
            {candidate?.page_no === page && box ? (
              <span
                aria-label="号码在原页中的位置"
                className="pointer-events-none absolute border-2 border-amber-500 bg-amber-300/25"
                style={{
                  left: `${box[0]}%`,
                  top: `${box[1]}%`,
                  width: `${box[2]}%`,
                  height: `${box[3]}%`,
                }}
              />
            ) : null}
            {coverageBoxes.map((b, index) => (
              <span key={index} aria-label="可能未识别的区域"
                className="pointer-events-none absolute border-2 border-dashed border-amber-600 bg-amber-300/10 dark:border-amber-300"
                style={{ left: `${b[0]}%`, top: `${b[1]}%`, width: `${b[2]}%`, height: `${b[3]}%` }} />
            ))}
            {unitBox ? (
              <span
                aria-label="所选内容在原页中的位置"
                className="pointer-events-none absolute border-[3px] border-amber-500 bg-amber-300/25"
                style={{
                  left: `${unitBox[0]}%`, top: `${unitBox[1]}%`,
                  width: `${unitBox[2]}%`, height: `${unitBox[3]}%`,
                }}
              />
            ) : null}
          </div>
        ) : null}
      </div>
      {candidate?.page_no === page && !box ? (
        <p className="mt-2 text-xs text-muted-foreground">
          已定位到第 {page} 页，暂不能精确标出号码位置。
        </p>
      ) : null}
      {selectedUnit?.page_no === page && !unitBox ? (
        <p role="status" className="mt-2 text-xs text-muted-foreground">
          已定位到第 {page} 页，暂不能精确框选。
        </p>
      ) : null}
    </section>
  );
}
