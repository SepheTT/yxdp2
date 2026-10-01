"use client";
import React, { useEffect, useState } from "react";
import { getRuntimeCapabilityCatalog, type RuntimeCapabilityCatalog } from "@/lib/api";
import { PageSectionCard } from "@/components/shared/PageSectionCard";

export function RuntimeCapabilityCatalogSection() {
  const [catalog, setCatalog] = useState<RuntimeCapabilityCatalog | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void getRuntimeCapabilityCatalog().then((data) => { if (live) setCatalog(data); })
      .catch(() => { if (live) setError("输入与工具目录暂不可用"); });
    return () => { live = false; };
  }, []);
  return <PageSectionCard title="输入与工具" description="创建助手与本页读取同一宿主目录；实际运行仍按固定版本、上下文与资源权限授权。">
    <div className="space-y-4 p-6">
      {error ? <p role="alert">{error}</p> : !catalog ? <p role="status">正在读取输入与工具…</p> : <>
        <p>输入：{catalog.input_types.map((input) => `${input.id}${input.input_only ? "（仅输入）" : ""}${!input.available ? "（不可用）" : ""}`).join("、")}</p>
        <table className="w-full text-left text-sm"><thead><tr><th>工具</th><th>上下文与效果</th><th>证据边界</th><th>状态</th></tr></thead>
          <tbody>{catalog.tools.map((tool) => <tr key={tool.id} className="border-b align-top">
            <td className="py-3">{tool.label}<div className="text-xs text-muted-foreground">{tool.id}</div></td>
            <td>{tool.required_input_types.join("、")} · {tool.required_context.join("、")}<div>{tool.effect === "read" ? "只读" : "写入"}</div></td>
            <td>{tool.evidence_boundary}</td><td>{tool.available ? "可用（须满足上下文与权限）" : `不可用：${tool.unavailable_reason}`}</td>
          </tr>)}</tbody></table>
      </>}
    </div>
  </PageSectionCard>;
}
