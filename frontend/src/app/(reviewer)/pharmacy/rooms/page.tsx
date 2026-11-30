"use client";

import { useEffect, useState } from "react";
import { Loader2, Pencil, Plus } from "lucide-react";
import { toast } from "sonner";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardContent } from "@/components/ui/card";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import {
  type PharmacyResponsibleUser,
  type PharmacyRoom,
  createPharmacyRoom,
  listPharmacyResponsibleUsers,
  listPharmacyRooms,
  updatePharmacyRoom,
} from "@/lib/hospital-api";

type RoomForm = {
  name: string;
  manager_user_id: string;
  senior_manager_user_id: string;
};

const EMPTY_FORM: RoomForm = { name: "", manager_user_id: "", senior_manager_user_id: "" };

export default function PharmacyRoomsPage() {
  const [rooms, setRooms] = useState<PharmacyRoom[]>([]);
  const [users, setUsers] = useState<PharmacyResponsibleUser[]>([]);
  const [loading, setLoading] = useState(true);

  const [createOpen, setCreateOpen] = useState(false);
  const [editingRoom, setEditingRoom] = useState<PharmacyRoom | null>(null);
  const [form, setForm] = useState<RoomForm>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    void load();
  }, []);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const [roomItems, userItems] = await Promise.all([
        listPharmacyRooms({ include_inactive: true }),
        listPharmacyResponsibleUsers(),
      ]);
      setRooms(roomItems);
      setUsers(userItems);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载药房基础数据失败");
    } finally {
      setLoading(false);
    }
  }

  function openCreate(): void {
    setEditingRoom(null);
    setForm(EMPTY_FORM);
    setCreateOpen(true);
  }

  function openEdit(room: PharmacyRoom): void {
    setEditingRoom(room);
    setForm({
      name: room.name,
      manager_user_id: room.manager_user_id || "",
      senior_manager_user_id: room.senior_manager_user_id || "",
    });
    setCreateOpen(true);
  }

  async function handleSave(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    if (!form.name.trim()) {
      toast.error("药房名称为必填项");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        name: form.name.trim(),
        manager_user_id: form.manager_user_id,
        senior_manager_user_id: form.senior_manager_user_id,
      };
      if (editingRoom) {
        await updatePharmacyRoom(editingRoom.room_id, payload);
        toast.success("药房信息已更新");
      } else {
        await createPharmacyRoom(payload);
        toast.success("药房已创建");
      }
      setCreateOpen(false);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存药房失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleToggle(room: PharmacyRoom): Promise<void> {
    try {
      await updatePharmacyRoom(room.room_id, { is_active: !room.is_active });
      toast.success(room.is_active ? "药房已停用" : "药房已启用");
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新药房状态失败");
    }
  }

  return (
    <>
      <Header />
      <Main>
        <div className="clinical-list-heading">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">维护药房基础数据</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              负责人和高级负责人从平台用户中选择；负责人即药库负责人，高级负责人即总负责人。
            </p>
          </div>
          <Button onClick={openCreate}>
            <Plus className="mr-2 h-4 w-4" />
            新建药房
          </Button>
        </div>

        <Card className="gap-0 overflow-hidden"><CardContent className="px-0">
          {loading ? (
            <div role="status" aria-label="正在加载药房列表" aria-busy="true"><SectionSkeleton rows={5} variant="table" /></div>
          ) : rooms.length === 0 ? (
            <div className="p-6 text-center text-muted-foreground">暂无药房，请先新建药房</div>
          ) : (
            <TableFrame contentClassName="px-6 py-5">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[220px]">药房名称</TableHead>
                    <TableHead className="w-[180px]">负责人</TableHead>
                    <TableHead className="w-[180px]">高级负责人</TableHead>
                    <TableHead className="w-[90px]">状态</TableHead>
                    <TableHead className="w-[150px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rooms.map((room) => (
                    <TableRow key={room.room_id}>
                      <TableCell className="font-medium">{room.name}</TableCell>
                      <TableCell>{room.manager_name || "—"}</TableCell>
                      <TableCell>{room.senior_manager_name || "—"}</TableCell>
                      <TableCell>
                        <Badge variant={room.is_active ? "success" : "secondary"}>
                          {room.is_active ? "启用" : "停用"}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <div className="flex gap-1">
                          <Button variant="ghost" size="sm" onClick={() => openEdit(room)} title="编辑">
                            <Pencil className="h-4 w-4" />
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => void handleToggle(room)}
                            title={room.is_active ? "停用" : "启用"}
                          >
                            {room.is_active ? "停用" : "启用"}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableFrame>
          )}
        </CardContent></Card>

        <Dialog open={createOpen} onOpenChange={setCreateOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>{editingRoom ? "编辑药房" : "新建药房"}</DialogTitle>
              <DialogDescription>
                药房名称用于近效期分析报表的归属；两个负责人用于报表等级对应的负责人列。
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleSave} className="space-y-4">
              <div className="space-y-2">
                <Label htmlFor="room-name">药房名称 *</Label>
                <Input
                  id="room-name"
                  value={form.name}
                  onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value }))}
                  placeholder="如 门诊西药房"
                  required
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="room-manager">负责人（药库负责人）</Label>
                <select
                  id="room-manager"
                  className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                  value={form.manager_user_id}
                  onChange={(event) => setForm((prev) => ({ ...prev, manager_user_id: event.target.value }))}
                >
                  <option value="">未设置</option>
                  {users.map((user) => (
                    <option key={user.user_id} value={user.user_id}>{user.name}</option>
                  ))}
                </select>
              </div>
              <div className="space-y-2">
                <Label htmlFor="room-senior-manager">高级负责人（总负责人）</Label>
                <select
                  id="room-senior-manager"
                  className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm"
                  value={form.senior_manager_user_id}
                  onChange={(event) => setForm((prev) => ({ ...prev, senior_manager_user_id: event.target.value }))}
                >
                  <option value="">未设置</option>
                  {users.map((user) => (
                    <option key={user.user_id} value={user.user_id}>{user.name}</option>
                  ))}
                </select>
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => setCreateOpen(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={saving}>
                  {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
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
