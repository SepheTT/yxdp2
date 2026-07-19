"use client"

import { useCallback, useEffect, useState } from "react"
import { CheckCircle2, Loader2, RefreshCcw, XCircle } from "lucide-react"
import { type AgentExposureDiagnostic, getAgentExposureDiagnostic } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"

export function diagnosticReasonRows(item: AgentExposureDiagnostic): Array<{ code: string; remediation: string }> {
  return item.reason_codes.map((code, index) => ({
    code,
    remediation: item.remediation[index] ?? "按现有 Skill 生命周期与运行策略修复后重新诊断。",
  }))
}

export function AgentExposureDiagnosticsPanel({ skillId, isAdmin }: { skillId: string; isAdmin: boolean }) {
  const [item, setItem] = useState<AgentExposureDiagnostic | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")

  const load = useCallback(async () => {
    if (!isAdmin) return
    setLoading(true)
    setError("")
    try {
      setItem(await getAgentExposureDiagnostic(skillId))
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "曝光诊断加载失败")
    } finally {
      setLoading(false)
    }
  }, [isAdmin, skillId])

  useEffect(() => { void load() }, [load])
  if (!isAdmin) return null

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle>曝光诊断</CardTitle>
            <CardDescription>直接使用后端可见性策略和运行版本解析；这里只解释结果，不授予启动权限。</CardDescription>
          </div>
          <Button variant="outline" size="sm" disabled={loading} onClick={() => void load()}>{loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}刷新</Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {error ? <div className="rounded-md border border-danger-border bg-danger-bg p-3 text-caption text-danger-fg">{error}</div> : null}
        {item ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={item.eligible ? "success" : "warning"}>{item.eligible ? <CheckCircle2 className="mr-1 size-3.5" /> : <XCircle className="mr-1 size-3.5" />}{item.eligible ? "门禁通过" : "当前不曝光"}</Badge>
              <Badge variant="outline">关系：{item.relationship ?? "无"}</Badge>
              <Badge variant="outline">解析版本：{item.resolved_version_id ?? "无"}</Badge>
            </div>
            {item.reason_codes.length > 0 ? (
              <div className="space-y-2">
                {diagnosticReasonRows(item).map((reason, index) => (
                  <div key={reason.code} className="rounded-md border border-border-faint bg-secondary p-3">
                    <div className="flex items-center justify-between gap-2"><code className="text-caption">{reason.code}</code>{index === 0 ? <Badge variant="warning">主原因</Badge> : null}</div>
                    <p className="mt-1 text-caption-light text-muted-foreground">{reason.remediation}</p>
                  </div>
                ))}
              </div>
            ) : <div className="text-caption text-success-fg">所有当前门禁均已通过。</div>}
            <div className="grid gap-3 text-caption md:grid-cols-2">
              <div><span className="text-muted-foreground">诊断版本：</span><code>{item.diagnostic_version_id ?? "无"}</code></div>
              <div><span className="text-muted-foreground">解析版本：</span><code>{item.resolved_version_id ?? "无"}</code></div>
              <div><span className="text-muted-foreground">原始解析原因：</span><code>{item.raw_resolver_reason ?? "无"}</code></div>
              <div><span className="text-muted-foreground">输出类型：</span>{item.output_object_types?.join("、") || "无"}</div>
            </div>
          </>
        ) : loading ? <div className="text-caption text-muted-foreground">正在读取真实门禁结果…</div> : null}
      </CardContent>
    </Card>
  )
}
