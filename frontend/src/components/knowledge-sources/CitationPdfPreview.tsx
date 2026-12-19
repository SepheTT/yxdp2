"use client";

import React, {useEffect, useRef, useState} from "react";
import dynamic from "next/dynamic";
import {userHeaders, type KnowledgeSourceMeta} from "@/lib/api";
import {fetchCitationLocation, fetchKnowledgeSourceMeta, knowledgeSourceDownloadUrl, type CitationLocation, type KnowledgeSourceOwner} from "@/lib/knowledge-source-preview";
import {originalPageError} from "@/components/result-view/OriginalPage";

const PdfCanvas = dynamic(() => import("./CitationPdfCanvas").then(module => module.CitationPdfCanvas), {ssr: false});

export function CitationPdfPreview({owner, sourceRef, title, initialPage, meta}: {
  owner: KnowledgeSourceOwner; sourceRef: string; title: string; initialPage?: number | null;
  meta?: KnowledgeSourceMeta;
}) {
  const url = knowledgeSourceDownloadUrl(owner, sourceRef);
  const [loaded, setLoaded] = useState<{url: string; blob: string; location?: CitationLocation["citation_location"]} | null>(null);
  const [failed, setFailed] = useState("");
  const openedAt = useRef(0);
  useEffect(() => {
    let active = true;
    let blob = "";
    const abort = new AbortController();
    openedAt.current = 0;
    setLoaded(null);
    setFailed("");
    void (async () => {
      const metadata = meta || await fetchKnowledgeSourceMeta(owner, sourceRef);
      if (metadata.preview_supported !== "pdf") {
        if (active) setFailed("该资料不支持 PDF 原页预览。");
        return;
      }
      const locationResult = metadata as KnowledgeSourceMeta & CitationLocation;
      const result = locationResult.citation_location !== undefined
        ? locationResult : await fetchCitationLocation(owner, sourceRef, true).catch(() => null);
      if (!active) return;
      const response = await fetch(url, {headers: userHeaders(), cache: "no-store", signal: abort.signal});
      if (!response.ok) throw new Error("原文暂不可查看");
      const file = await response.blob();
      // The file is authorized independently; compare the actual bytes with
      // the SHA bound to the location before drawing any yellow rectangle.
      let location = result?.citation_location;
      if (location) {
        let sha = response.headers.get("X-Source-File-Sha256");
        if (globalThis.crypto?.subtle) {
          const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
          sha = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
        }
        if (sha !== location.source_file_sha256) throw new Error("原文版本已变化");
      }
      if (!active) return;
      blob = URL.createObjectURL(file);
      setLoaded({url, blob, location});
    })().catch(() => {if (active) setFailed(originalPageError);});
    return () => {
      active = false;
      abort.abort();
      if (blob) {
        const delay = Math.max(0, openedAt.current + 60000 - Date.now());
        if (delay) setTimeout(() => URL.revokeObjectURL(blob), delay);
        else URL.revokeObjectURL(blob);
      }
    };
  }, [url, meta]); // URL contains the complete owner/source identity.
  return failed ? <p role="status">{failed}</p>
    : loaded?.url === url ? <PdfCanvas key={loaded.blob} url={loaded.blob} location={loaded.location}
      initialPage={initialPage} title={title} onOpen={() => {openedAt.current = Date.now();}} />
    : <p>正在加载原页…</p>;
}
