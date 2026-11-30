"use client";

import { useEffect, useState } from "react";
import {
  ACCESS_PROFILE_OPTIONS,
  type UserItem,
  type UserListResponse,
  type CreateUserPayload,
  type UpdateUserPayload,
  type DepartmentItem,
  listUsers,
  createUser,
  updateUser,
  setClinicalReviewer,
  resetUserPassword,
  listDepartments,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { roleBadgeVariant } from "@/lib/badge-styles";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Switch } from "@/components/ui/switch";
import { Skeleton } from "@/components/ui/skeleton";
import { KeyRound, Loader2, Pencil, Plus, Search, Users } from "lucide-react";
import { toast } from "sonner";
import { applyClinicalReviewerUserUpdate } from "@/lib/clinical-reviewer-update";
import type { HospitalUserFields } from "@/lib/hospital-api";
import { FilexBindingDialog } from "./filex-binding-dialog";

/** 院内：用户列表与表单多出的病案导入外部用户 ID、办公文档绑定状态。 */
type HospitalUserItem = UserItem & HospitalUserFields;
type MedExtForm = { med_ext_id?: string | null };

/** 空白视为解除绑定：编辑传 null，新建不传。 */
function medExtValue(value: string | null | undefined, clearAs: null | undefined): string | null | undefined {
  if (value === undefined) return undefined;
  const trimmed = (value ?? "").trim();
  return trimmed ? trimmed : clearAs;
}

function MedcaseBindingField({ id, value, onChange }: {
  id: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>病案导入外部用户 ID</Label>
      <Input id={id} value={value} onChange={(event) => onChange(event.target.value)}
        maxLength={40} autoComplete="off" spellCheck={false}
        placeholder="例如 D100001" aria-describedby={`${id}-help`} />
      <p id={`${id}-help`} className="text-xs text-muted-foreground">
        此 ID 决定用户可查看的外部导入任务。清空并保存可解除绑定。
      </p>
    </div>
  );
}

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "只读用户",
};

const VIEWER_DESCRIPTION = "可查看有权访问的内容，不能管理用户或发布内容。";

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  try {
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success";
}) {
  return (
    <div
      title={hint}
      className={[
        "flex min-h-[38px] items-center justify-between gap-2 rounded-md border px-2 py-1 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : "border-faint bg-card",
      ].join(" ")}
    >
      <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{value}</div>
    </div>
  );
}

export default function UsersPage(): JSX.Element {
  const [data, setData] = useState<(Omit<UserListResponse, "items"> & { items: HospitalUserItem[] }) | null>(null);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [page, setPage] = useState(1);
  const pageSize = 15;
  const [departments, setDepartments] = useState<DepartmentItem[] | null>(null);
  const [departmentError, setDepartmentError] = useState(false);
  const activeDepartments = departments?.filter((department) => department.is_active) ?? [];

  function departmentLabel(id: string | null | undefined) {
    if (!id?.trim()) return "未设置";
    if (!departments) return departmentError ? "部门暂不可读取" : "正在读取部门";
    const department = departments.find((item) => item.department_id === id);
    return department ? department.name + (department.is_active ? "" : "（已停用）") : "部门名称未找到";
  }

  // Create dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createForm, setCreateForm] = useState<CreateUserPayload & MedExtForm>({
    username: "",
    password: "",
    role: "member",
    access_profile: "standard",
    display_name: "",
    email: "",
    is_clinical_reviewer: false,
    clinical_reviewer_reason: "",
  });

  // Edit dialog
  const [editOpen, setEditOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editUser, setEditUser] = useState<HospitalUserItem | null>(null);
  const [editForm, setEditForm] = useState<UpdateUserPayload & MedExtForm>({});
  const [editClinicalReviewer, setEditClinicalReviewer] = useState(false);
  const [clinicalReviewerReason, setClinicalReviewerReason] = useState("");

  const [bindingUser, setBindingUser] = useState<HospitalUserItem | null>(null);

  // Reset password dialog
  const [resetOpen, setResetOpen] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [resetUserId, setResetUserId] = useState("");
  const [resetUsername, setResetUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");

  useEffect(() => {
    void load();
  }, [page, roleFilter]);

  useEffect(() => { void loadDepartments(); }, []);

  async function loadDepartments(): Promise<void> {
    setDepartmentError(false);
    try {
      setDepartments(await listDepartments({ include_inactive: true }));
    } catch {
      setDepartmentError(true);
    }
  }

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listUsers({
        q: searchQuery || undefined,
        role: roleFilter || undefined,
        page,
        page_size: pageSize,
      });
      setData(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载用户列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleCreate(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!createForm.username.trim() || !createForm.password.trim()) {
      toast.error("用户名和密码为必填项");
      return;
    }
    if (createForm.is_clinical_reviewer && createForm.role === "viewer") {
      toast.error("临床审核人必须是成员或管理员");
      return;
    }
    if (createForm.is_clinical_reviewer && (createForm.clinical_reviewer_reason || "").trim().length < 3) {
      toast.error("授予临床审核职责时必须填写原因");
      return;
    }
    if (createForm.is_clinical_reviewer && !window.confirm(
      "确认创建用户并授予临床审核职责？此操作会写入权限审计记录。",
    )) {
      return;
    }
    setCreating(true);
    try {
      await createUser({ ...createForm, med_ext_id: medExtValue(createForm.med_ext_id, undefined) } as CreateUserPayload);
      toast.success("用户创建成功");
      setCreateOpen(false);
      setCreateForm({
        username: "",
        password: "",
        role: "member",
        access_profile: "standard",
        display_name: "",
        email: "",
        is_clinical_reviewer: false,
        clinical_reviewer_reason: "",
      });
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建用户失败");
    } finally {
      setCreating(false);
    }
  }

  function openEdit(user: HospitalUserItem): void {
    setEditUser(user);
    setEditForm({
      role: user.role,
      access_profile: user.access_profile,
      display_name: user.display_name || "",
      email: user.email || "",
      is_active: user.is_active,
      is_department_head: user.is_department_head,
    });
    setEditClinicalReviewer(user.is_clinical_reviewer);
    setClinicalReviewerReason("");
    setEditOpen(true);
  }

  async function handleEdit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!editUser) return;
    const reviewerChanged = editClinicalReviewer !== editUser.is_clinical_reviewer;
    if (reviewerChanged && clinicalReviewerReason.trim().length < 3) {
      toast.error("授权或撤销临床审核职责时必须填写原因");
      return;
    }
    if (editClinicalReviewer && editForm.role === "viewer") {
      toast.error("临床审核人必须是成员或管理员");
      return;
    }
    if (reviewerChanged && !window.confirm(
      editClinicalReviewer
        ? "确认授予临床审核职责？此操作会写入权限审计记录。"
        : "确认撤销临床审核职责？此操作会写入权限审计记录。",
    )) {
      return;
    }
    setEditing(true);
    try {
      const updatedUser = await applyClinicalReviewerUserUpdate({
        userId: editUser.user_id,
        updatePayload: { ...editForm, department: departments ? editForm.department : undefined, med_ext_id: medExtValue(editForm.med_ext_id, null) } as UpdateUserPayload,
        wasClinicalReviewer: editUser.is_clinical_reviewer,
        willBeClinicalReviewer: editClinicalReviewer,
        reason: clinicalReviewerReason.trim(),
        dependencies: { updateUser, setClinicalReviewer },
      });
      toast.success("用户信息已更新");
      if (updatedUser.access_profile_repaired) {
        toast.info("系统已将该用户的工作模式自动修正为标准模式。");
      }
      setEditOpen(false);
      setEditUser(null);
      setClinicalReviewerReason("");
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新用户失败");
    } finally {
      setEditing(false);
    }
  }

  function openResetPassword(user: UserItem): void {
    setResetUserId(user.user_id);
    setResetUsername(user.username);
    setNewPassword("");
    setResetOpen(true);
  }

  async function handleResetPassword(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!newPassword.trim() || newPassword.length < 6) {
      toast.error("新密码至少 6 个字符");
      return;
    }
    setResetting(true);
    try {
      await resetUserPassword(resetUserId, newPassword);
      toast.success("密码已重置");
      setResetOpen(false);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重置密码失败");
    } finally {
      setResetting(false);
    }
  }

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.ceil(total / pageSize);
  const activeCount = items.filter((item) => item.is_active).length;
  const adminCount = items.filter((item) => item.role === "admin").length;

  return (
    <>
      <Header />
      <Main className="space-y-6">
        <PageHeader title="用户管理" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        {departmentError ? (
          <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            部门暂不可读取
            <Button variant="outline" size="sm" onClick={() => void loadDepartments()}>重试读取部门</Button>
          </div>
        ) : null}
        <section className="overflow-hidden rounded-2xl border border-faint shadow-sm">
          <div className="bg-card px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="grid gap-1.5 sm:grid-cols-3 xl:min-w-[456px]">
                <MetricCard label="总用户数" value={String(total)} hint="按当前查询条件返回的总量。" />
                <MetricCard label="当前页启用" value={String(activeCount)} hint="当前页内处于正常状态的账号。" tone="success" />
                <MetricCard label="管理员" value={String(adminCount)} hint="当前页内拥有管理员角色的账号。" />
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="用户列表"
          action={(
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="mr-2 h-4 w-4" />
              创建用户
            </Button>
          )}
        >
          <div className="flex flex-wrap gap-3 border-b border-faint px-6 py-4">
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="搜索用户名 / 显示名..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    setPage(1);
                    void load();
                  }
                }}
                className="pl-9"
              />
            </div>
            <Select
              value={roleFilter || "__all__"}
              onValueChange={(value) => {
                setRoleFilter(value === "__all__" ? "" : value);
                setPage(1);
              }}
            >
              <SelectTrigger className="w-[150px]">
                <SelectValue placeholder="角色" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="__all__">全部角色</SelectItem>
                <SelectItem value="admin">管理员</SelectItem>
                <SelectItem value="member">成员</SelectItem>
                <SelectItem value="viewer">只读用户</SelectItem>
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              onClick={() => {
                setPage(1);
                void load();
              }}
            >
              查询
            </Button>
          </div>

          {loading ? (
            <div className="space-y-3 px-6 py-5">
              {Array.from({ length: 5 }).map((_, index) => (
                <Skeleton key={index} className="h-10 w-full" />
              ))}
            </div>
          ) : items.length === 0 ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<Users className="h-10 w-10" />}
                title="暂无用户数据"
                description="可以先创建一个账号，或者调整搜索词和角色筛选条件后重试。"
                action={<Button onClick={() => setCreateOpen(true)}>创建用户</Button>}
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto px-6 py-5">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-[160px]">用户名</TableHead>
                      <TableHead className="w-[160px]">显示名</TableHead>
                      <TableHead className="w-[200px]">角色</TableHead>
                      <TableHead className="w-[120px]">部门</TableHead>
                      <TableHead className="w-[80px]">主管</TableHead>
                      <TableHead className="w-[100px]">临床审核职责</TableHead>
                      <TableHead className="w-[160px]">病案导入绑定</TableHead>
                      <TableHead className="w-[100px] whitespace-nowrap">文档管理</TableHead>
                      <TableHead className="w-[80px]">状态</TableHead>
                      <TableHead className="w-[180px]">创建时间</TableHead>
                      <TableHead className="w-[140px]">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((user) => {
                      const profile = user.access_profile === "standard"
                        ? undefined
                        : ACCESS_PROFILE_OPTIONS.find((option) => option.value === user.access_profile);
                      return <TableRow key={user.user_id}>
                        <TableCell className="font-medium">{user.username}</TableCell>
                        <TableCell>{user.display_name || "-"}</TableCell>
                        <TableCell>
                          <div className="min-w-[160px] max-w-[220px] space-y-2 whitespace-normal">
                            <div>
                              <Badge variant={roleBadgeVariant(user.role)}>{ROLE_LABEL[user.role] ?? user.role}</Badge>
                              {user.role === "viewer" ? <p className="mt-1 text-xs text-muted-foreground">{VIEWER_DESCRIPTION}</p> : null}
                            </div>
                            {profile ? (
                              <div>
                                <Badge variant="secondary">{profile.label}</Badge>
                                <p className="mt-1 text-xs text-muted-foreground">{profile.description}</p>
                              </div>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell>{departmentLabel(user.department)}</TableCell>
                        <TableCell>
                          {user.is_department_head ? (
                            <Badge variant="default">是</Badge>
                          ) : (
                            <span className="text-muted-foreground">-</span>
                          )}
                        </TableCell>
                        <TableCell>
                          {user.is_clinical_reviewer ? (
                            <Badge variant="info">已授权</Badge>
                          ) : (
                            <span className="text-muted-foreground">-</span>
                          )}
                        </TableCell>
                        <TableCell className="max-w-40 truncate" title={user.med_ext_id ?? undefined}>
                          {user.med_ext_id
                            ? <span className="font-mono text-xs">{user.med_ext_id}</span>
                            : <span className="text-muted-foreground">未绑定</span>}
                        </TableCell>
                        <TableCell>
                          <Badge variant={user.has_filex_binding ? "success" : "secondary"} className="whitespace-nowrap">
                            {user.has_filex_binding ? "已绑定" : "未绑定"}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge className="whitespace-nowrap" variant={user.is_active ? "success" : "secondary"}>
                            {user.is_active ? "正常" : "停用"}
                          </Badge>
                        </TableCell>
                        <TableCell>{formatDateTime(user.created_at)}</TableCell>
                        <TableCell>
                          <div className="flex gap-1">
                            <Button variant="ghost" size="sm" onClick={() => openEdit(user)} title="编辑">
                              <Pencil className="h-4 w-4" aria-hidden="true" />
                              编辑
                            </Button>
                            <Button variant="ghost" size="sm" onClick={() => openResetPassword(user)} title="重置密码">
                              <KeyRound className="h-4 w-4" aria-hidden="true" />
                              重置密码
                            </Button>
                            <Button variant="ghost" size="sm" onClick={() => setBindingUser(user)} aria-label={`${user.username} 的文档管理 Token`}>
                              文档管理 Token
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>;
                    })}
                  </TableBody>
                </Table>
              </div>

              {totalPages > 1 ? (
                <div className="flex items-center justify-end gap-2 border-t border-faint px-6 py-4">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={page <= 1}
                    onClick={() => setPage((current) => current - 1)}
                  >
                    上一页
                  </Button>
                  <span className="text-caption-light text-muted-foreground">
                    {page} / {totalPages} (共 {total} 条)
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={page >= totalPages}
                    onClick={() => setPage((current) => current + 1)}
                  >
                    下一页
                  </Button>
                </div>
              ) : null}
            </>
          )}
        </PageSectionCard>

        {bindingUser ? (
          <FilexBindingDialog
            user={bindingUser}
            onClose={() => setBindingUser(null)}
            onSaved={(userId, bound) => setData((current) => current && ({
              ...current,
              items: current.items.map((item) => (item.user_id === userId ? { ...item, has_filex_binding: bound } : item)),
            }))}
          />
        ) : null}

        {/* Create User Dialog */}
        <Dialog open={createOpen} onOpenChange={setCreateOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>创建用户</DialogTitle>
              <DialogDescription>
                创建新的系统用户账号
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleCreate} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="create-username">用户名 *</Label>
                <Input
                  id="create-username"
                  value={createForm.username}
                  onChange={(e) =>
                    setCreateForm((f) => ({ ...f, username: e.target.value }))
                  }
                  placeholder="登录用户名"
                  required
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-password">密码 *</Label>
                <Input
                  id="create-password"
                  type="password"
                  value={createForm.password}
                  onChange={(e) =>
                    setCreateForm((f) => ({ ...f, password: e.target.value }))
                  }
                  placeholder="至少 6 个字符"
                  required
                  minLength={6}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-role">角色</Label>
                <Select
                  value={createForm.role || "member"}
                  onValueChange={(v) =>
                    setCreateForm((f) => ({
                      ...f,
                      role: v,
                      access_profile: v === "admin" ? "standard" : (f.access_profile || "standard"),
                    }))
                  }
                >
                  <SelectTrigger id="create-role">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="admin">管理员</SelectItem>
                    <SelectItem value="member">成员</SelectItem>
                    <SelectItem value="viewer">只读用户</SelectItem>
                  </SelectContent>
                </Select>
                {createForm.role === "viewer" ? <p className="text-xs text-muted-foreground">{VIEWER_DESCRIPTION}</p> : null}
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-access-profile">工作模式</Label>
                <Select
                  value={createForm.access_profile || "standard"}
                  onValueChange={(value) =>
                    setCreateForm((f) => ({ ...f, access_profile: value as CreateUserPayload["access_profile"] }))
                  }
                  disabled={createForm.role === "admin"}
                >
                  <SelectTrigger id="create-access-profile">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {ACCESS_PROFILE_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs leading-5 text-muted-foreground">
                  {ACCESS_PROFILE_OPTIONS.find((option) => option.value === (createForm.access_profile || "standard"))?.description}
                </p>
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-display-name">显示名</Label>
                <Input
                  id="create-display-name"
                  value={createForm.display_name || ""}
                  onChange={(e) =>
                    setCreateForm((f) => ({ ...f, display_name: e.target.value }))
                  }
                  placeholder="可选"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="create-email">邮箱</Label>
                <Input
                  id="create-email"
                  type="email"
                  value={createForm.email || ""}
                  onChange={(e) =>
                    setCreateForm((f) => ({ ...f, email: e.target.value }))
                  }
                  placeholder="可选"
                />
              </div>
              <MedcaseBindingField id="create-med-ext-id" value={createForm.med_ext_id ?? ""}
                onChange={(value) => setCreateForm((form) => ({ ...form, med_ext_id: value }))} />
              <div className="space-y-2">
                <Label htmlFor="create-department">部门</Label>
                <Select
                  value={createForm.department || "__none__"}
                  disabled={!departments}
                  onValueChange={(v) =>
                    setCreateForm((f) => ({ ...f, department: v === "__none__" ? "" : v }))
                  }
                >
                  <SelectTrigger id="create-department">
                    <SelectValue placeholder="未设置" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">未设置</SelectItem>
                    {activeDepartments.map((d) => (
                      <SelectItem key={d.department_id} value={d.department_id}>
                        {d.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex items-center justify-between">
                <Label htmlFor="create-dept-head">部门主管</Label>
                <Switch
                  id="create-dept-head"
                  checked={createForm.is_department_head ?? false}
                  onCheckedChange={(checked) =>
                    setCreateForm((f) => ({ ...f, is_department_head: checked }))
                  }
                />
              </div>
              <div className="space-y-3 rounded-md border border-faint p-3">
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <Label htmlFor="create-clinical-reviewer">临床审核职责</Label>
                    <p className="mt-1 text-xs text-muted-foreground">可执行临床规则签署；授权会写入审计记录。</p>
                  </div>
                  <Switch
                    id="create-clinical-reviewer"
                    checked={createForm.is_clinical_reviewer ?? false}
                    onCheckedChange={(checked) =>
                      setCreateForm((f) => ({ ...f, is_clinical_reviewer: checked }))
                    }
                    disabled={createForm.role === "viewer"}
                  />
                </div>
                {createForm.is_clinical_reviewer ? (
                  <div className="space-y-2">
                    <Label htmlFor="create-clinical-reviewer-reason">授权原因 *</Label>
                    <Input
                      id="create-clinical-reviewer-reason"
                      value={createForm.clinical_reviewer_reason || ""}
                      onChange={(e) => setCreateForm((f) => ({ ...f, clinical_reviewer_reason: e.target.value }))}
                      placeholder="例如：负责病历质控规则签署"
                      minLength={3}
                      required
                    />
                  </div>
                ) : null}
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setCreateOpen(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={creating}>
                  {creating && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  创建
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>

        {/* Edit User Dialog */}
        <Dialog open={editOpen} onOpenChange={setEditOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>编辑用户</DialogTitle>
              <DialogDescription>
                修改用户 {editUser?.username} 的信息
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleEdit} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="edit-role">角色</Label>
                <Select
                  value={editForm.role || "member"}
                  onValueChange={(v) =>
                    setEditForm((f) => ({
                      ...f,
                      role: v,
                      access_profile: v === "admin" ? "standard" : (f.access_profile || "standard"),
                    }))
                  }
                >
                  <SelectTrigger id="edit-role">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="admin">管理员</SelectItem>
                    <SelectItem value="member">成员</SelectItem>
                    <SelectItem value="viewer">只读用户</SelectItem>
                  </SelectContent>
                </Select>
                {editForm.role === "viewer" ? <p className="text-xs text-muted-foreground">{VIEWER_DESCRIPTION}</p> : null}
              </div>
              <div className="space-y-2">
                <Label htmlFor="edit-access-profile">工作模式</Label>
                <Select
                  value={editForm.access_profile || "standard"}
                  onValueChange={(value) =>
                    setEditForm((f) => ({ ...f, access_profile: value as UpdateUserPayload["access_profile"] }))
                  }
                  disabled={editForm.role === "admin"}
                >
                  <SelectTrigger id="edit-access-profile">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {ACCESS_PROFILE_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs leading-5 text-muted-foreground">
                  {ACCESS_PROFILE_OPTIONS.find((option) => option.value === (editForm.access_profile || "standard"))?.description}
                </p>
              </div>
              <div className="space-y-2">
                <Label htmlFor="edit-display-name">显示名</Label>
                <Input
                  id="edit-display-name"
                  value={editForm.display_name || ""}
                  onChange={(e) =>
                    setEditForm((f) => ({ ...f, display_name: e.target.value }))
                  }
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="edit-email">邮箱</Label>
                <Input
                  id="edit-email"
                  type="email"
                  value={editForm.email || ""}
                  onChange={(e) =>
                    setEditForm((f) => ({ ...f, email: e.target.value }))
                  }
                />
              </div>
              <MedcaseBindingField id="edit-med-ext-id" value={editForm.med_ext_id ?? editUser?.med_ext_id ?? ""}
                onChange={(value) => setEditForm((form) => ({ ...form, med_ext_id: value }))} />
              <div className="space-y-2">
                <Label htmlFor="edit-department">部门</Label>
                <Select
                  value={(editForm.department ?? editUser?.department) || "__none__"}
                  disabled={!departments}
                  onValueChange={(v) =>
                    setEditForm((f) => ({ ...f, department: v === "__none__" ? "" : v }))
                  }
                >
                  <SelectTrigger id="edit-department">
                    <SelectValue>{departmentLabel(editForm.department ?? editUser?.department)}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">未设置</SelectItem>
                    {activeDepartments.map((d) => (
                      <SelectItem key={d.department_id} value={d.department_id}>
                        {d.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="flex items-center justify-between">
                <Label htmlFor="edit-dept-head">部门主管</Label>
                <Switch
                  id="edit-dept-head"
                  checked={editForm.is_department_head ?? false}
                  onCheckedChange={(checked) =>
                    setEditForm((f) => ({ ...f, is_department_head: checked }))
                  }
                />
              </div>
              <div className="space-y-3 rounded-md border border-faint p-3">
                <div className="flex items-center justify-between gap-4">
                  <div>
                    <Label htmlFor="edit-clinical-reviewer">临床审核职责</Label>
                    <p className="mt-1 text-xs text-muted-foreground">授权和撤销都需要原因并写入审计记录。</p>
                  </div>
                  <Switch
                    id="edit-clinical-reviewer"
                    checked={editClinicalReviewer}
                    onCheckedChange={setEditClinicalReviewer}
                    disabled={editForm.role === "viewer" && !editUser?.is_clinical_reviewer}
                  />
                </div>
                {editClinicalReviewer !== editUser?.is_clinical_reviewer ? (
                  <div className="space-y-2">
                    <Label htmlFor="edit-clinical-reviewer-reason">
                      {editClinicalReviewer ? "授权原因 *" : "撤销原因 *"}
                    </Label>
                    <Input
                      id="edit-clinical-reviewer-reason"
                      value={clinicalReviewerReason}
                      onChange={(e) => setClinicalReviewerReason(e.target.value)}
                      placeholder={editClinicalReviewer ? "说明授权职责范围" : "说明撤销原因"}
                      minLength={3}
                      required
                    />
                  </div>
                ) : null}
              </div>
              <div className="flex items-center justify-between">
                <Label htmlFor="edit-active">账号启用</Label>
                <Switch
                  id="edit-active"
                  checked={editForm.is_active ?? true}
                  onCheckedChange={(checked) =>
                    setEditForm((f) => ({ ...f, is_active: checked }))
                  }
                />
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setEditOpen(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={editing}>
                  {editing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  保存
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>

        {/* Reset Password Dialog */}
        <Dialog open={resetOpen} onOpenChange={setResetOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>重置密码</DialogTitle>
              <DialogDescription>
                为用户 {resetUsername} 设置新密码
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleResetPassword} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="reset-password">新密码</Label>
                <Input
                  id="reset-password"
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="至少 6 个字符"
                  required
                  minLength={6}
                />
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setResetOpen(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={resetting}>
                  {resetting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  确认重置
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      </Main>
    </>
  );
}
