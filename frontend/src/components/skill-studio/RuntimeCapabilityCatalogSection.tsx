"use client";
import React, { useEffect, useState } from "react";
import { getRuntimeCapabilityCatalog, type RuntimeCapabilityCatalog, type CatalogCategory } from "@/lib/api";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { useAuth } from "@/lib/auth-context";

export const CATALOG_CATEGORY_LABELS: Record<CatalogCategory, string> = {
  input: "输入类型", material: "材料获取", knowledge: "知识", computation: "计算",
  judgement: "判断", output: "输出形式", guarantee: "底线保证（系统强制）",
};
const STATUS = { trial: "试用 · 真实业务待验收", accepted: "已验收", unavailable: "当前不可用" };

export function RuntimeCapabilityCatalogSection() {
  const { user } = useAuth();
  const admin = user?.role === 'admin';
  const [catalog, setCatalog] = useState<RuntimeCapabilityCatalog | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    void getRuntimeCapabilityCatalog().then((data) => { if (live) setCatalog(data); })
      .catch(() => { if (live) setError("平台能力清单暂不可用"); });
    return () => { live = false; };
  }, []);
  return <PageSectionCard title="平台能力清单" description="创建助手、选择校验与本页共用一份清单。运行仍由宿主按当前版本、上下文与权限授权。">
    <div className="space-y-6 p-6">
      {error ? <p role="alert">{error}</p> : !catalog ? <p role="status">正在读取平台能力…</p> : <>
        <p className="text-sm text-muted-foreground">{catalog.availability_scope}。试用与可接线不代表真实业务验收通过；没有已验收病历样板时，普通用户仍可按原方式创建其他能力和流程。</p>
        {catalog.categories.map((category) => <section key={category} aria-label={CATALOG_CATEGORY_LABELS[category]} className="space-y-3">
          <h3 className="font-semibold">{CATALOG_CATEGORY_LABELS[category]}</h3>
          {!catalog.entries.some((e) => e.category === category) ? <p className="text-sm text-muted-foreground">当前没有对你开放的条目。</p> :
            catalog.entries.filter((e) => e.category === category).map((entry) => <article key={`${entry.id}:${entry.version}:${entry.variant ?? ""}`} className="rounded-md border p-4 space-y-2">
              <div className="flex flex-wrap justify-between gap-2"><h4 className="font-medium">{entry.label}</h4><span className="text-sm">{admin && entry.status === "accepted" && entry.acceptance_stale ? "已批准·更新后待测试" : STATUS[entry.status]} · {entry.selectable ? "满足前提可选择" : "不可选择"}</span></div>
              {admin && entry.acceptance_stale && <p role="status" className="text-sm text-muted-foreground">程序更新后，这项能力还没有重新测试，请管理员安排验证。</p>}
              <dl className="text-sm grid gap-1">
                <div><dt className="inline font-medium">能做什么：</dt><dd className="inline">{entry.explanation.what}</dd></div>
                <div><dt className="inline font-medium">何时用：</dt><dd className="inline">{entry.explanation.when}</dd></div>
                <div><dt className="inline font-medium">何时不用：</dt><dd className="inline">{entry.explanation.when_not}</dd></div>
                <div><dt className="inline font-medium">例子：</dt><dd className="inline">{entry.explanation.example}</dd></div>
                <div><dt className="inline font-medium">证据边界：</dt><dd className="inline">{entry.evidence_boundary}</dd></div>
              </dl>
              <details className="text-sm"><summary className="cursor-pointer">身份、输入输出与验收详情</summary>
                <p>{entry.id} · 版本 {entry.version}{entry.variant ? ` · ${entry.variant}` : ""}</p>
                {entry.bindings.map((binding) => <div key={binding.id} className="mt-2">
                  <p>{binding.id} · {binding.availability.available ? "满足前提可接线" : "不可用"}</p>
                  <p>前提：{binding.availability.prerequisites.join("、") || "无额外前提"}</p>
                  <p>可声明位置：{binding.selectable_as.join("、") || "系统强制，不能自行声明"}</p>
                  <pre className="overflow-auto whitespace-pre-wrap">{JSON.stringify({ inputs: binding.inputs, parameters: binding.parameters, outputs: binding.outputs, budgets: binding.budgets }, null, 2)}</pre>
                  <p>验收：{binding.acceptance_refs.map((r) => `${r.kind} / ${r.status}`).join("；")}</p>
                  {binding.acceptance_refs.filter(r => r.status === "stale" && r.approved_by).map(r => <p key={r.record_id}>
                    {r.record_id} · 批准人 {r.approved_by} · {r.approved_at} · 验收指纹 {r.implementation_hash} · 当前指纹 {binding.implementation_hash} · 报告 {r.result_ref}
                  </p>)}
                </div>)}
                {entry.metadata_gaps.length > 0 && <p>待补信息：{entry.metadata_gaps.join("、")}</p>}
              </details>
            </article>)}
        </section>)}
      </>}
    </div>
  </PageSectionCard>;
}
