"use client"

import Link from "next/link"
import { useRouter } from "next/navigation"
import { useCallback, useEffect, useState } from "react"
import { CheckCircle2, Loader2, RefreshCcw, Search, XCircle } from "lucide-react"
import {
  type AgentExposureDiagnosticList,
  listAgentExposureDiagnostics,
  listUsers,
  type UserItem,
} from "@/lib/api"
import {
  agentExposureSimulationLabel,
  buildAgentExposureQuery,
  isAgentExposureAdmin,
} from "./policy"
import { useAuth } from "@/lib/auth-context"
import { getSkillStudioProductProfileHref, withStudioReturnTo } from "@/lib/skill-studio-navigation"
import { Header } from "@/components/layout/header"
import { Main } from "@/components/layout/main"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card"
import { DataTablePagination } from "@/components/ui/data-table-pagination"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"

const ALL = "__all__"
const ACTOR = "__actor__"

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
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : "曝光诊断加载失败")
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

  const simulationLabel = result ? agentExposureSimulationLabel(result.subject) : null

  return (
    <>

      <Main>
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-3"><h1 className="text-page-title">智能体曝光诊断</h1><div className="flex gap-2">        <Button variant="outline" size="sm" disabled={loading} onClick={() => setRefreshNonce((value) => value + 1)}>{loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}刷新</Button><Button variant="outline" size="sm" asChild><Link href="/skills">返回能力管理</Link></Button></div></div>
            <CardDescription>解释 Skill 为什么能或不能进入未来产品目录。模拟用户只改变诊断视角，不改变管理员身份，也不授权启动。</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-3 lg:grid-cols-[minmax(220px,1fr)_minmax(220px,1fr)_180px_160px_auto]">
              <Select value={subject} onValueChange={(value) => { setSubject(value); setPage(1) }}>
                <SelectTrigger><SelectValue placeholder="诊断视角" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value={ACTOR}>当前管理员</SelectItem>
                  {users.map((item) => <SelectItem key={item.user_id} value={item.user_id}>{item.display_name || item.username} · {item.role}</SelectItem>)}
                </SelectContent>
              </Select>
              <Input value={keywordInput} onChange={(event) => setKeywordInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") applyFilters() }} placeholder="名称、编码或 Skill ID" />
              <Input value={reasonInput} onChange={(event) => setReasonInput(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") applyFilters() }} placeholder="原因代码（可选）" />
              <Select value={eligibility} onValueChange={(value) => { setEligibility(value); setPage(1) }}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value={ALL}>全部结果</SelectItem><SelectItem value="eligible">门禁通过</SelectItem><SelectItem value="excluded">当前排除</SelectItem></SelectContent>
              </Select>
              <Button onClick={applyFilters}><Search className="size-4" />查询</Button>
            </div>

            {simulationLabel ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-caption text-warning-fg">{simulationLabel}</div>
            ) : null}
            {error ? <div className="rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-caption text-danger-fg">{error}</div> : null}

            <div className="space-y-3">
              {(result?.items ?? []).map((item) => (
                <article key={item.skill_id} className="rounded-md border border-faint bg-card p-4">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="font-semibold">{item.skill_name || item.skill_id}</h2>
                        <Badge variant={item.eligible ? "success" : "warning"}>{item.eligible ? <CheckCircle2 className="mr-1 size-3.5" /> : <XCircle className="mr-1 size-3.5" />}{item.eligible ? "通过" : "排除"}</Badge>
                        <Badge variant="outline">{item.visibility_scope || "未设置"}</Badge>
                      </div>
                      <div className="mt-1 text-caption-light text-muted-foreground"><code>{item.skill_id}</code> · 解析版本 <code>{item.resolved_version_id ?? "无"}</code> · 关系 {item.relationship ?? "无"}</div>
                    </div>
                    <Button variant="outline" size="sm" asChild>
                      <Link href={withStudioReturnTo(getSkillStudioProductProfileHref(item.skill_id), "/skills/agent-exposure")}>
                        打开产品展示
                      </Link>
                    </Button>
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">{item.reason_codes.length ? item.reason_codes.map((code, index) => <Badge key={code} variant={index === 0 ? "warning" : "secondary"}>{code}</Badge>) : <span className="text-caption text-success-fg">无排除原因</span>}</div>
                  {item.remediation.length ? <ul className="mt-3 list-disc space-y-1 pl-5 text-caption-light text-muted-foreground">{item.remediation.map((text, index) => <li key={`${item.reason_codes[index]}-${index}`}>{text}</li>)}</ul> : null}
                </article>
              ))}
              {!loading && result?.items.length === 0 ? <div className="rounded-md border border-dashed p-8 text-center text-caption text-muted-foreground">没有匹配的 Skill。</div> : null}
            </div>

            {result ? <DataTablePagination page={result.page} pageSize={result.page_size} total={result.total} onPageChange={setPage} onPageSizeChange={(size) => { setPageSize(size); setPage(1) }} pageSizeOptions={[20, 50, 100]} /> : null}
          </CardContent>
        </Card>
      </Main>
    </>
  )
}
