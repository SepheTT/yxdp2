"use client";
import React, { useState } from "react";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { API_BASE, getAuthToken } from "@/lib/api";

export function LabelSourceDetails({sessionId, messageId, sourceRef, metadata}: {
  sessionId: string; messageId: string; sourceRef: string;
  metadata: {match_label: string; package_version: string; data_license: string};
}) {
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  async function verify() {
    setLoading(true);
    try {
      const response = await fetch(`${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/evidence-sources/${encodeURIComponent(sourceRef)}`,
        {headers: {Authorization: `Bearer ${getAuthToken()}`}});
      const result = await response.json();
      setNotice(response.ok ? "当前原文与本次引用一致。" : result?.detail === "label_source_package_changed"
        ? "说明书库版本已变，不能按旧引用展开。" : response.status === 403
          ? "当前没有查看此来源的权限。" : "原文或版本已变化，不能按旧引用展开。");
    } catch { setNotice("来源服务暂时不可用，请稍后重试。"); }
    finally { setLoading(false); }
  }
  return <div className="mt-2 text-xs text-muted-foreground">
    <p>{metadata.match_label} · 授权状态：{metadata.data_license}</p>
    <AdminTechnicalDetails>{() => <p>数据包 {metadata.package_version}</p>}</AdminTechnicalDetails>
    <button type="button" disabled={loading} className="mt-1 underline underline-offset-2" onClick={() => void verify()}>核对当前来源</button>
    <p aria-live="polite">{loading ? "正在读取并核对来源…" : notice}</p>
  </div>;
}
