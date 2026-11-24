"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useCallback, useEffect, useState } from "react"
import { CheckCircle2, Loader2, RefreshCcw, Search, XCircle } from "lucide-react"
import {
  type AgentExposureDiagnostic,
  type AgentExposureDiagnosticList,
  getCapabilityEditor,
  listAgentExposureDiagnostics,
  listUsers,
  type UserItem,
} from "@/lib/api"
import {
  agentExposureSimulationLabel,
  buildAgentExposureQuery,
  exposureReason,
  EXPOSURE_REASONS,
  isAgentExposureAdmin,
} from "./policy"
import { useAuth } from "@/lib/auth-context"
import { withStudioReturnTo } from "@/lib/skill-studio-navigation"
import { Header } from "@/components/layout/header"
import { Main } from "@/components/layout/main"
import { PageHeader } from "@/components/shared/PageHeader"
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails"
import { Skeleton } from "@/components/ui/skeleton"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { DataTablePagination } from "@/components/ui/data-table-pagination"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"

const ALL = "__all__"
const ACTOR = "__actor__"
const ROLE_LABELS: Record<string, string> = { admin: "管理员", member: "成员", viewer: "只读用户" }
const SCOPE_LABELS: Record<string, string> = { system: "平台可用", shared: "分享后可用", user: "个人可用" }
const EDITOR_REASONS = new Set(["no_published_version", "skill_not_published", "launch_contract_unavailable", "output_contract_unavailable"])
const RETURN_TO = "/skills/agent-exposure"

function ExposureAction({ item, code }: { item: AgentExposureDiagnostic; code: string }) {
  const router = useRouter()
  const [editorPending, setEditorPending] = useState(false)
  const [editorUnavailable, setEditorUnavailable] = useState(false)
  const id = encodeURIComponent(item.skill_id)
  const version = item.diagnostic_version_id || item.resolved_version_id
  let href: string | undefined
  let label = "前往能力管理"
  if (code === "skill_archived" || code === "bundle_not_ready") {
    href = "/skills?focus=" + id
    if (code === "skill_archived") label = "前往恢复"
  } else if (code === "runtime_not_ready") {
    href = "/sandbox-settings"
    label = "查看运行环境"
  } else if (code === "multiple_published_versions" || code === "stale_version_pin") {
    href = withStudioReturnTo("/skills/" + id + "?tab=versions", RETURN_TO)
    label = "核对版本"
  }
  if (href) return <Button size="sm" variant="outline" asChild><Link href={href}>{label}</Link></Button>
  if (EDITOR_REASONS.has(code) && version && !editorUnavailable) {
    return <Button size="sm" variant="outline" disabled={editorPending} onClick={async () => {
      setEditorPending(true)
      try {
        const editor = await getCapabilityEditor(item.skill_id, version)
        if (editor?.editor_url) {
          router.push(withStudioReturnTo(editor.editor_url, RETURN_TO))
          return
        }
        setEditorUnavailable(true)
      } catch {
        setEditorUnavailable(true)
      } finally {
        setEditorPending(false)
      }
    }}>{editorPending ? "正在确认入口…" : "前往创作工作区"}</Button>
  }
  return <details className="text-sm">
    <summary className="cursor-pointer text-primary">查看处理说明</summary>
    <p className="mt-1 text-muted-foreground">{exposureReason(code)[1]}</p>
  </details>
}

export default function AgentExposurePage() {
  const { user } = useAuth()
  const router = useRouter()
  const [result, setResult] = useState<AgentExposureDiagnosticList | null>(null)
  const [users, setUsers] = useState<UserItem[]>([])
  const [subject, setSubject] = useState(ACTOR)
  const [keywordInput, setKeywordInput] = useState("")
  const [reasonInput, setReasonInput] = useState("")
  const [keyword, setKeyword] = useState("")
  const [reason, setReason] = useState("")
  const [eligibility, setEligibility] = useState(ALL)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [refreshNonce, setRefreshNonce] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState("")

  useEffect(() => {
    if (user && !isAgentExposureAdmin(user.role)) router.replace("/")
  }, [router, user])

  useEffect(() => {
    if (!isAgentExposureAdmin(user?.role)) return
    void listUsers({ page: 1, page_size: 100 }).then((response) => setUsers(response.items)).catch(() => setUsers([]))
  }, [user?.role])

  const load = useCallback(async () => {
    if (!isAgentExposureAdmin(user?.role)) return
    setLoading(true)
    setError("")
    try {
      setResult(await listAgentExposureDiagnostics(buildAgentExposureQuery({
        subject,
        page,
        pageSize,
        keyword,
        reason,
        eligibility,
      })))
    } catch {
      setError("暂时无法读取检查结果，请刷新重试。")
    } finally {
      setLoading(false)
    }
  }, [eligibility, keyword, page, pageSize, reason, refreshNonce, subject, user?.role])

  useEffect(() => { void load() }, [load])
  if (!user || !isAgentExposureAdmin(user.role)) return null

  function applyFilters() {
    setKeyword(keywordInput.trim())
    setReason(reasonInput.trim())
    setPage(1)
    setRefreshNonce((value) => value + 1)
  }

  const simulatedUser = result && users.find((entry) => entry.user_id === result.subject.user_id)
  const simulationLabel = result ? agentExposureSimulationLabel(result.subject, simulatedUser ? simulatedUser.display_name || simulatedUser.username : undefined) : null

  return (
    <>
      <Header>
        <Button variant="outline" size="sm" disabled={loading} onClick={() => setRefreshNonce((value) => value + 1)}>{loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}刷新</Button>
      </Header>
      <Main className="space-y-6">
        <PageHeader title="对话展示检查" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <Card className="pt-4">
          <CardContent className="space-y-4">
            <div className="grid gap-3 lg:grid-cols-[minmax(220px,1fr)_minmax(220px,1fr)_180px_160px_auto]">
              <Select value={subject} onValueChange={(value) => { setSubject(value); setPage(1) }}>
                <SelectTrigger><SelectValue placeholder="诊断视角" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={ACTOR}>当前管理员</SelectItem>
                  {users.map((item) => <SelectItem key={item.user_id} value={item.user_id}>{item.display_name || item.username} · {ROLE_LABELS[item.role] || "角色待核对"}</SelectItem>)}
                </SelectContent>
              </Select>
              <Input value={keywordInput} onChange={(event) => setKeywordInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") applyFilters() }} placeholder="搜索能力名称" />
              <Select value={reasonInput || ALL} onValueChange={(value) => setReasonInput(value === ALL ? "" : value)}>
                <SelectTrigger aria-label="原因"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>全部原因</SelectItem>
                  {Object.entries(EXPOSURE_REASONS).map(([code, [label]]) => <SelectItem key={code} value={code}>{label}</SelectItem>)}
                </SelectContent>
              </Select>
              <Select value={eligibility} onValueChange={(value) => { setEligibility(value); setPage(1) }}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value={ALL}>全部结果</SelectItem><SelectItem value="eligible">符合要求</SelectItem><SelectItem value="excluded">暂不能展示</SelectItem></SelectContent>
              </Select>
              <Button onClick={applyFilters}><Search className="size-4" />查询</Button>
            </div>

            {simulationLabel ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-caption text-warning-fg">{simulationLabel}</div>
            ) : null}
            {error ? <div className="rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-caption text-danger-fg">{error}</div> : null}

            <div className="space-y-3">
              {loading && !result && <Skeleton className="h-20 w-full" />}
              {!error && (result?.items ?? []).map((item) => {
                const codes = [...new Set([item.primary_reason, ...item.reason_codes].filter((code): code is string => Boolean(code)))]
                const code = codes[0]
                return (
                  <article key={item.skill_id} className="space-y-2 rounded-md border border-faint bg-card p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="font-semibold">{item.skill_name || "能力未记录"}</h2>
                        <Badge variant={item.eligible ? "success" : "warning"}>{item.eligible ? <CheckCircle2 className="mr-1 size-3.5" /> : <XCircle className="mr-1 size-3.5" />}{item.eligible ? "符合要求" : "暂不能展示"}</Badge>
                        <Badge variant="outline">{SCOPE_LABELS[item.visibility_scope ?? ""] || "范围待核对"}</Badge>
                      </div>
                      {code && <ExposureAction key={code} item={item} code={code} />}
                    </div>
                    {code && <p className="text-sm">{exposureReason(code)[0]}</p>}
                    {codes.length > 1 && <details className="text-sm text-muted-foreground">
                      <summary className="cursor-pointer">其他原因</summary>
                      <ul className="ml-5 list-disc">{codes.slice(1).map((other) => <li key={other}>{exposureReason(other)[0]}</li>)}</ul>
                    </details>}
                    {item.skill_name && (
                      <Link className="inline-block text-sm text-primary" href={withStudioReturnTo("/skills/" + encodeURIComponent(item.skill_id), RETURN_TO)}>查看能力</Link>
                    )}
                    <AdminTechnicalDetails>{() => <pre className="whitespace-pre-wrap break-all">{JSON.stringify({
                      skill_id: item.skill_id, version: item.resolved_version_id, relationship: item.relationship, reason_codes: codes, subject_user_id: item.subject?.user_id,
                    }, null, 2)}</pre>}</AdminTechnicalDetails>
                  </article>
                )
              })}
              {!loading && !error && result?.items.length === 0 && <div className="rounded-md border border-dashed p-8 text-center text-caption text-muted-foreground">没有匹配的能力。</div>}
            </div>

            {result ? <DataTablePagination page={result.page} pageSize={result.page_size} total={result.total} onPageChange={setPage} onPageSizeChange={(size) => { setPageSize(size); setPage(1) }} pageSizeOptions={[20, 50, 100]} /> : null}
          </CardContent>
        </Card>
      </Main>
    </>
  )
}
