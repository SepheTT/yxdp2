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
  resetUserPassword,
  listDepartments,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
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

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "访客",
};

const ACCESS_PROFILE_BADGE_LABEL: Record<string, string> = {
  standard: "标准工作台",
  chat_first: "聊天优先",
};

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
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="text-badge tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-badge leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
}

export default function UsersPage(): JSX.Element {
  const [data, setData] = useState<UserListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("");
  const [page, setPage] = useState(1);
  const pageSize = 15;
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);

  // Create dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createForm, setCreateForm] = useState<CreateUserPayload>({
    username: "",
    password: "",
    role: "member",
    access_profile: "standard",
    display_name: "",
    email: "",
  });

  // Edit dialog
  const [editOpen, setEditOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editUser, setEditUser] = useState<UserItem | null>(null);
  const [editForm, setEditForm] = useState<UpdateUserPayload>({});

  // Reset password dialog
  const [resetOpen, setResetOpen] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [resetUserId, setResetUserId] = useState("");
  const [resetUsername, setResetUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");

  useEffect(() => {
    void load();
    void listDepartments().then(setDepartments).catch(() => {});
  }, [page, roleFilter]);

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
    setCreating(true);
    try {
      await createUser(createForm);
      toast.success("用户创建成功");
      setCreateOpen(false);
      setCreateForm({
        username: "",
        password: "",
        role: "member",
        access_profile: "standard",
        display_name: "",
        email: "",
      });
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建用户失败");
    } finally {
      setCreating(false);
    }
  }

  function openEdit(user: UserItem): void {
    setEditUser(user);
    setEditForm({
      role: user.role,
      access_profile: user.access_profile,
      display_name: user.display_name || "",
      email: user.email || "",
      department: user.department || "",
      is_active: user.is_active,
      is_department_head: user.is_department_head,
    });
    setEditOpen(true);
  }

  async function handleEdit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!editUser) return;
    setEditing(true);
    try {
      const updatedUser = await updateUser(editUser.user_id, editForm);
      toast.success("用户信息已更新");
      if (updatedUser.access_profile_repaired) {
        toast.info("系统已将该用户的工作模式自动修正为标准工作台。");
      }
      setEditOpen(false);
      setEditUser(null);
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
      <Header breadcrumbs={[{ label: "管理" }, { label: "用户管理" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Users</Badge>
              <div className="space-y-2">
                <h1 className="text-section-heading text-foreground">用户管理</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  统一查看账号角色、启停状态和创建时间，继续沿用当前创建用户、编辑和重置密码弹窗流程。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">当前页用户 {items.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">管理员 {adminCount} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">已启用 {activeCount} 个</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <MetricCard label="总用户数" value={String(total)} hint="按当前查询条件返回的总量。" />
              <MetricCard label="当前页启用" value={String(activeCount)} hint="当前页内处于正常状态的账号。" tone="success" />
              <MetricCard label="管理员" value={String(adminCount)} hint="当前页内拥有管理员角色的账号。" />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="用户列表"
          description="支持分页浏览、角色筛选和弹窗编辑用户信息。"
          action={(
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="mr-2 h-4 w-4" />
              创建用户
            </Button>
          )}
        >
          <div className="flex flex-wrap gap-3 border-b border-border-faint px-6 py-4">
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
                <SelectItem value="viewer">访客</SelectItem>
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
                      <TableHead className="w-[100px]">角色</TableHead>
                      <TableHead className="w-[120px]">部门</TableHead>
                      <TableHead className="w-[80px]">主管</TableHead>
                      <TableHead className="w-[80px]">状态</TableHead>
                      <TableHead className="w-[180px]">创建时间</TableHead>
                      <TableHead className="w-[140px]">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((user) => (
                      <TableRow key={user.user_id}>
                        <TableCell className="font-medium">{user.username}</TableCell>
                        <TableCell>{user.display_name || "-"}</TableCell>
                        <TableCell>
                          <div className="flex flex-col gap-1">
                            <div>
                              <Badge variant={roleBadgeVariant(user.role)}>
                                {ROLE_LABEL[user.role] ?? user.role}
                              </Badge>
                            </div>
                            {user.access_profile !== "standard" ? (
                              <div>
                                <Badge variant="secondary">
                                  {ACCESS_PROFILE_BADGE_LABEL[user.access_profile] ?? user.access_profile}
                                </Badge>
                              </div>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell>{user.department || "-"}</TableCell>
                        <TableCell>
                          {user.is_department_head ? (
                            <Badge variant="default">是</Badge>
                          ) : (
                            <span className="text-muted-foreground">-</span>
                          )}
                        </TableCell>
                        <TableCell>
                          <Badge variant={user.is_active ? "success" : "secondary"}>
                            {user.is_active ? "正常" : "停用"}
                          </Badge>
                        </TableCell>
                        <TableCell>{formatDateTime(user.created_at)}</TableCell>
                        <TableCell>
                          <div className="flex gap-1">
                            <Button variant="ghost" size="sm" onClick={() => openEdit(user)} title="编辑">
                              <Pencil className="h-4 w-4" />
                            </Button>
                            <Button variant="ghost" size="sm" onClick={() => openResetPassword(user)} title="重置密码">
                              <KeyRound className="h-4 w-4" />
                            </Button>
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>

              {totalPages > 1 ? (
                <div className="flex items-center justify-end gap-2 border-t border-border-faint px-6 py-4">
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
                    <SelectItem value="viewer">访客</SelectItem>
                  </SelectContent>
                </Select>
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
                  {createForm.role === "admin"
                    ? "管理员首期固定为标准工作台；如需使用 Chat，可登录后手动进入 /chat。"
                    : ACCESS_PROFILE_OPTIONS.find((option) => option.value === (createForm.access_profile || "standard"))?.description}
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
              <div className="space-y-2">
                <Label htmlFor="create-department">部门</Label>
                <Select
                  value={createForm.department || "__none__"}
                  onValueChange={(v) =>
                    setCreateForm((f) => ({ ...f, department: v === "__none__" ? "" : v }))
                  }
                >
                  <SelectTrigger id="create-department">
                    <SelectValue placeholder="未分配" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">未分配</SelectItem>
                    {departments.map((d) => (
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
                    <SelectItem value="viewer">访客</SelectItem>
                  </SelectContent>
                </Select>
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
                  {editForm.role === "admin"
                    ? "管理员首期固定为标准工作台；如需使用 Chat，可登录后手动进入 /chat。"
                    : ACCESS_PROFILE_OPTIONS.find((option) => option.value === (editForm.access_profile || "standard"))?.description}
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
              <div className="space-y-2">
                <Label htmlFor="edit-department">部门</Label>
                <Select
                  value={editForm.department || "__none__"}
                  onValueChange={(v) =>
                    setEditForm((f) => ({ ...f, department: v === "__none__" ? "" : v }))
                  }
                >
                  <SelectTrigger id="edit-department">
                    <SelectValue placeholder="未分配" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__none__">未分配</SelectItem>
                    {departments.map((d) => (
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
