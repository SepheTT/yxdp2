"use client";

import { useState } from "react";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import type { AuthoringFormAssetRole } from "@/lib/api";
import { assetPath, assetRoles } from "./form-content";

export type UploadedAsset = { file_id: string; original_name: string };
export function AssetRoleSelect({ role, name, disabled, onChange }: {
  role: AuthoringFormAssetRole; name: string; disabled?: boolean; onChange: (role: AuthoringFormAssetRole) => void;
}) {
  return <Select value={role} disabled={disabled} onValueChange={value => onChange(value as AuthoringFormAssetRole)}>
    <SelectTrigger aria-label={`${name}的用途`} className="w-full min-w-0 sm:w-36"><SelectValue /></SelectTrigger>
    <SelectContent>{assetRoles.map(item => <SelectItem key={item.key} value={item.key}>{item.title}</SelectItem>)}</SelectContent>
  </Select>;
}
export function AssetRoleDialog({ files, onConfirm, onClose }: {
  files: UploadedAsset[]; onConfirm: (assets: { file_id: string; role: AuthoringFormAssetRole }[]) => void; onClose: () => void;
}) {
  const [roles, setRoles] = useState<Record<string, AuthoringFormAssetRole>>({});
  return <Dialog open={files.length > 0} onOpenChange={open => { if (!open) onClose(); }}>
    <DialogContent className="max-h-[85vh] min-w-0 overflow-y-auto sm:max-w-xl">
      <DialogHeader><DialogTitle>这些文件用来做什么？</DialogTitle><DialogDescription>文件已保存在文件库，选好用途再加入本次填写。核对后按原内容复制到能力目录（图片、PDF、表格同样适用）；参考文件不会自动成为知识库依据。</DialogDescription></DialogHeader>
      <div className="space-y-3">{files.map(file => <div key={file.file_id} className="min-w-0 space-y-2 rounded-md border p-3">
        <p className="break-all text-sm font-medium">{file.original_name}</p>
        <AssetRoleSelect role={roles[file.file_id] || "input_sample"} name={file.original_name}
          onChange={role => setRoles(value => ({ ...value, [file.file_id]: role }))} />
        <p className="break-all text-xs text-muted-foreground">预定落点：{assetPath(roles[file.file_id] || "input_sample", file.original_name)} · 待服务器核对</p>
      </div>)}</div>
      <details className="text-xs leading-6"><summary className="cursor-pointer text-primary">这几种文件有什么区别？</summary>
        {assetRoles.map(role => <p key={role.key}>{role.title}：{role.hint}。</p>)}</details>
      <DialogFooter><Button variant="outline" onClick={onClose}>暂不加入</Button>
        <Button onClick={() => onConfirm(files.map(file => ({ file_id: file.file_id, role: roles[file.file_id] || "input_sample" })))}>确认用途</Button></DialogFooter>
    </DialogContent>
  </Dialog>;
}
