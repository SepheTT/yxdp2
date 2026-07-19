"use client"

import { useCallback, useEffect, useMemo, useState } from "react"
import { AlertTriangle, CheckCircle2, Loader2, Power, PowerOff, Save } from "lucide-react"
import { toast } from "sonner"
import {
  type AgentProductCategory,
  type AgentProductProfile,
  ApiRequestError,
  getAgentProductProfile,
  updateAgentProductProfile,
} from "@/lib/api"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"

const CATEGORIES: Array<{ value: AgentProductCategory; label: string }> = [
  { value: "medication_review", label: "用药点评" },
  { value: "clinical_quality", label: "临床质控" },
  { value: "knowledge_assistance", label: "知识辅助" },
  { value: "content_creation", label: "内容创作" },
  { value: "data_analysis", label: "数据分析" },
  { value: "workflow_automation", label: "流程自动化" },
  { value: "general_productivity", label: "通用效率" },
  { value: "other", label: "其他" },
]

const EMPTY_PROFILE: AgentProductProfile = {
  schema_version: "agent_product_profile_v1",
  agent_enabled: false,
}

export function profileForSave(profile: AgentProductProfile, enabled: boolean): AgentProductProfile {
  const next: AgentProductProfile = { ...profile, agent_enabled: enabled }
  if (enabled) return next
  if (!next.display_name?.trim()) delete next.display_name
  if (!next.short_description?.trim()) delete next.short_description
  if (!next.use_cases?.length) delete next.use_cases
  if (!next.product_category) delete next.product_category
  if (!next.tags?.length) delete next.tags
  return next
}

function lines(value: string): string[] {
  return value.split("\n").map((item) => item.trim()).filter(Boolean)
}

function tags(value: string): string[] {
  return value.split(/[，,]/).map((item) => item.trim()).filter(Boolean)
}

export function AgentProductProfilePanel({ skillId }: { skillId: string }) {
  const [profile, setProfile] = useState<AgentProductProfile>(EMPTY_PROFILE)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [publishRestricted, setPublishRestricted] = useState(false)
  const [approvalToken, setApprovalToken] = useState("")
  const [enableConfirmOpen, setEnableConfirmOpen] = useState(false)
  const [validationErrors, setValidationErrors] = useState<Array<{ code: string; path: string }>>([])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const record = await getAgentProductProfile(skillId)
      setProfile(record.profile ?? EMPTY_PROFILE)
      setPublishRestricted(record.publish_restricted)
      setValidationErrors(record.validation.errors)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "产品展示配置加载失败")
    } finally {
      setLoading(false)
    }
  }, [skillId])

  useEffect(() => { void load() }, [load])

  const useCasesText = useMemo(() => (profile.use_cases ?? []).join("\n"), [profile.use_cases])
  const tagsText = useMemo(() => (profile.tags ?? []).join("，"), [profile.tags])

  async function persist(next: AgentProductProfile, successMessage: string) {
    setSaving(true)
    setValidationErrors([])
    try {
      const result = await updateAgentProductProfile(skillId, next, approvalToken)
      setProfile(result.profile ?? next)
      setPublishRestricted(result.publish_restricted)
      setValidationErrors(result.validation.errors)
      setApprovalToken("")
      toast.success(successMessage)
    } catch (error) {
      if (error instanceof ApiRequestError && error.raw_detail && typeof error.raw_detail === "object") {
        const detail = error.raw_detail as { errors?: Array<{ code?: string; path?: string }> }
        setValidationErrors((detail.errors ?? []).map((item) => ({
          code: item.code ?? "agent_profile_invalid",
          path: item.path ?? "$",
        })))
      }
      toast.error(error instanceof Error ? error.message : "保存失败")
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <div className="flex min-h-40 items-center justify-center text-caption text-muted-foreground"><Loader2 className="mr-2 size-4 animate-spin" />加载产品展示配置</div>
  }

  const update = <K extends keyof AgentProductProfile>(key: K, value: AgentProductProfile[K]) => {
    setProfile((current) => ({ ...current, [key]: value }))
  }

  return (
    <div className="space-y-4">
      <Alert>
        <AlertTriangle className="size-4" />
        <AlertTitle>这里只编辑业务展示信息</AlertTitle>
        <AlertDescription>
          Prompt、输入输出、运行方式、工具权限和版本继续由现有 Skill 配置决定。本页不会创建另一套智能体草稿或发布流程，也不会自动填充市场文案。
        </AlertDescription>
      </Alert>

      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <CardTitle>产品展示</CardTitle>
              <CardDescription>面向业务人员的名称、说明、使用场景和分类。</CardDescription>
            </div>
            <Badge variant={profile.agent_enabled ? "success" : "secondary"}>
              {profile.agent_enabled ? "已启用" : "草稿未启用"}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2"><Label htmlFor="agent-display-name">展示名称</Label><span className="text-caption-light text-muted-foreground">{profile.display_name?.length ?? 0}/80</span></div>
              <Input id="agent-display-name" value={profile.display_name ?? ""} maxLength={80} onChange={(event) => update("display_name", event.target.value)} placeholder="2–80 字，由作者填写" />
            </div>
            <div className="space-y-1.5">
              <Label>产品分类</Label>
              <Select value={profile.product_category ?? ""} onValueChange={(value) => update("product_category", value as AgentProductCategory)}>
                <SelectTrigger><SelectValue placeholder="选择分类" /></SelectTrigger>
                <SelectContent>{CATEGORIES.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2"><Label htmlFor="agent-description">一句话说明</Label><span className="text-caption-light text-muted-foreground">{profile.short_description?.length ?? 0}/240</span></div>
            <Textarea id="agent-description" value={profile.short_description ?? ""} maxLength={240} rows={3} onChange={(event) => update("short_description", event.target.value)} placeholder="10–240 字，说明它解决什么问题" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2"><Label htmlFor="agent-use-cases">适用场景</Label><span className="text-caption-light text-muted-foreground">{profile.use_cases?.length ?? 0}/5</span></div>
            <Textarea id="agent-use-cases" value={useCasesText} rows={5} onChange={(event) => update("use_cases", lines(event.target.value))} placeholder="每行一个场景，1–5 项，每项 2–80 字" />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2"><Label htmlFor="agent-tags">标签</Label><span className="text-caption-light text-muted-foreground">{profile.tags?.length ?? 0}/8</span></div>
            <Input id="agent-tags" value={tagsText} onChange={(event) => update("tags", tags(event.target.value))} placeholder="用逗号分隔，最多 8 个" />
          </div>

          {publishRestricted ? (
            <div className="space-y-1.5 rounded-md border border-warning-border bg-warning-bg p-3">
              <Label htmlFor="agent-approval-token">一次性发布审批令牌</Label>
              <Input id="agent-approval-token" value={approvalToken} onChange={(event) => setApprovalToken(event.target.value)} placeholder="启用时必须填写；保存停用草稿不需要" />
            </div>
          ) : null}

          {validationErrors.length > 0 ? (
            <div className="rounded-md border border-danger-border bg-danger-bg p-3 text-caption text-danger-fg">
              <div className="font-medium">请修正以下字段</div>
              <ul className="mt-2 list-disc space-y-1 pl-5">
                {validationErrors.map((item) => <li key={`${item.code}-${item.path}`}><code>{item.path}</code> · {item.code}</li>)}
              </ul>
            </div>
          ) : null}

          <div className="flex flex-wrap justify-end gap-2 border-t border-border-faint pt-4">
            {profile.agent_enabled ? (
              <Button variant="outline" disabled={saving} onClick={() => void persist(profileForSave(profile, false), "产品展示已停用") }><PowerOff className="size-4" />停用展示</Button>
            ) : null}
            <Button variant="outline" disabled={saving} onClick={() => void persist(profileForSave(profile, false), "产品展示草稿已保存") }><Save className="size-4" />保存草稿</Button>
            {!profile.agent_enabled ? (
              <Button disabled={saving} onClick={() => setEnableConfirmOpen(true)}><Power className="size-4" />校验并启用</Button>
            ) : (
              <Button disabled={saving} onClick={() => void persist(profile, "产品展示已更新") }><CheckCircle2 className="size-4" />保存已启用配置</Button>
            )}
          </div>
        </CardContent>
      </Card>

      <AlertDialog open={enableConfirmOpen} onOpenChange={setEnableConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认启用产品展示？</AlertDialogTitle>
            <AlertDialogDescription>启用只允许该 Skill 在未来通过全部曝光门禁后被展示；它不会发布 Skill、不会改变运行版本，Phase 1 也不会开放普通用户 Agent 目录。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={() => void persist(profileForSave(profile, true), "产品展示已启用")}>确认启用</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
