"use client";

import { useEffect, useState } from "react";
import {
  type DepartmentItem,
  listDepartments,
  createDepartment,
  updateDepartment,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Building2, Loader2, Pencil, Plus } from "lucide-react";
import { toast } from "sonner";

export default function DepartmentsPage(): JSX.Element {
  const [items, setItems] = useState<DepartmentItem[]>([]);
  const [loading, setLoading] = useState(false);

  // Create dialog
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createId, setCreateId] = useState("");
  const [createName, setCreateName] = useState("");

  // Edit dialog
  const [editOpen, setEditOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [editDept, setEditDept] = useState<DepartmentItem | null>(null);
  const [editName, setEditName] = useState("");

  useEffect(() => {
    void load();
  }, []);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listDepartments({ include_inactive: true });
      setItems(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载部门列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleCreate(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!createId.trim() || !createName.trim()) {
      toast.error("部门 ID 和名称为必填项");
      return;
    }
    setCreating(true);
    try {
      await createDepartment({ department_id: createId.trim(), name: createName.trim() });
      toast.success("部门创建成功");
      setCreateOpen(false);
      setCreateId("");
      setCreateName("");
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建部门失败");
    } finally {
      setCreating(false);
    }
  }

  function openEdit(dept: DepartmentItem): void {
    setEditDept(dept);
    setEditName(dept.name);
    setEditOpen(true);
  }

  async function handleEdit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!editDept) return;
    setEditing(true);
    try {
      await updateDepartment(editDept.department_id, { name: editName.trim() });
      toast.success("部门信息已更新");
      setEditOpen(false);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新部门失败");
    } finally {
      setEditing(false);
    }
  }

  async function handleToggleActive(dept: DepartmentItem): Promise<void> {
    const action = dept.is_active ? "停用" : "启用";
    try {
      await updateDepartment(dept.department_id, { is_active: !dept.is_active });
      toast.success(`部门已${action}`);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `${action}部门失败`);
    }
  }

  return (
    <>
      <Header />
      <Main>
        <div className="mb-4 flex items-center justify-between">
          <h1 className="text-2xl font-bold tracking-tight">部门管理</h1>
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="mr-2 h-4 w-4" />
            新建部门
          </Button>
        </div>

        <PageSectionCard title="部门列表">
          {loading ? (
            <div className="p-6 text-center text-muted-foreground">加载中...</div>
          ) : items.length === 0 ? (
            <div className="p-6 text-center text-muted-foreground">暂无部门数据</div>
          ) : (
            <div className="overflow-x-auto px-6 py-5">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[160px]">部门 ID</TableHead>
                    <TableHead className="w-[200px]">部门名称</TableHead>
                    <TableHead className="w-[100px]">状态</TableHead>
                    <TableHead className="w-[140px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {items.map((dept) => (
                    <TableRow key={dept.department_id}>
                      <TableCell className="font-mono text-sm">{dept.department_id}</TableCell>
                      <TableCell className="font-medium">{dept.name}</TableCell>
                      <TableCell>
                        <Badge variant={dept.is_active ? "success" : "secondary"}>
                          {dept.is_active ? "启用" : "停用"}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <div className="flex gap-1">
                          <Button variant="ghost" size="sm" onClick={() => openEdit(dept)} title="编辑">
                            <Pencil className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleToggleActive(dept)}
                            title={dept.is_active ? "停用" : "启用"}
                          >
                            {dept.is_active ? "停用" : "启用"}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </PageSectionCard>

        {/* Create Department Dialog */}
        <Dialog open={createOpen} onOpenChange={setCreateOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>新建部门</DialogTitle>
              <DialogDescription>创建新的部门。部门 ID 创建后不可修改。</DialogDescription>
            </DialogHeader>
            <form onSubmit={handleCreate} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="dept-id">部门 ID *</Label>
                <Input
                  id="dept-id"
                  value={createId}
                  onChange={(e) => setCreateId(e.target.value)}
                  placeholder="如 pharmacy, icu"
                  required
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="dept-name">部门名称 *</Label>
                <Input
                  id="dept-name"
                  value={createName}
                  onChange={(e) => setCreateName(e.target.value)}
                  placeholder="如 药学部、重症医学科"
                  required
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

        {/* Edit Department Dialog */}
        <Dialog open={editOpen} onOpenChange={setEditOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>编辑部门</DialogTitle>
              <DialogDescription>
                修改部门 {editDept?.department_id} 的名称
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleEdit} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="edit-dept-name">部门名称</Label>
                <Input
                  id="edit-dept-name"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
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
      </Main>
    </>
  );
}
