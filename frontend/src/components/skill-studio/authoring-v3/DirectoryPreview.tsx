"use client";

import { FileText, FolderOpen } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import type { AbilityAuthoringFormInput, AuthoringFormPrepared } from "@/lib/api";
import { assetPath } from "./form-content";

export function DirectoryPreview({ form, prepared, names, busy, disabled, onPreview }: {
  form: AbilityAuthoringFormInput; prepared: AuthoringFormPrepared | null; names: Record<string, string>;
  busy: boolean; disabled: boolean; onPreview: (path: string) => void;
}) {
  const paths = prepared?.preview ? ["SKILL.md", ...prepared.preview.bundle_files.map(file => file.path)] : ["SKILL.md", "README.md"];
  return <Card className="min-w-0"><CardHeader><CardTitle className="text-base">将生成的目录</CardTitle>
    <p className="text-xs leading-5 text-muted-foreground">随填写更新 · 点 SKILL.md 查看服务器拼装结果。有检查项时会同时整理清单。</p></CardHeader>
    <CardContent className="min-w-0 space-y-3 text-sm">
      <p className="flex min-w-0 items-start gap-2 font-medium"><FolderOpen className="size-4 shrink-0" /><span className="break-all">{form.name || "未命名能力"}/</span></p>
      {paths.map(path => <Button key={path} variant="ghost" size="sm" disabled={busy || disabled}
        className="h-auto w-full min-w-0 justify-start py-2 text-left" onClick={() => onPreview(path)}>
        <FileText className="size-4 shrink-0" /><span className="min-w-0 whitespace-normal break-all">{path}</span>
      </Button>)}
      {!prepared?.preview && <p className="text-xs text-muted-foreground">待服务器确认正文和文件落点。</p>}
      {!prepared?.preview && form.assets.length > 0 && <div className="space-y-2 border-t pt-3">
        <p className="text-xs font-medium">待确认的随附文件</p>
        {form.assets.map(asset => <p key={asset.file_id} className="break-all text-xs text-muted-foreground">{names[asset.file_id] || "文件信息待加载"} · 预定落点：{assetPath(asset.role, names[asset.file_id] || "待确认")}</p>)}
      </div>}
      {!!prepared?.external_assets?.length && <div className="space-y-2 border-t pt-3">
        <p className="text-xs font-medium">外部文件</p>{prepared.external_assets.map(asset => <div key={asset.file_id} className="text-xs">
          <p className="break-all">{asset.name}</p><p className="text-muted-foreground">保存在文件库，尚未进入目录</p>
        </div>)}
      </div>}
      <p className="border-t pt-3 text-xs text-muted-foreground">依据资料仅绑定用于检索原文，不放进目录。</p>
    </CardContent>
  </Card>;
}
