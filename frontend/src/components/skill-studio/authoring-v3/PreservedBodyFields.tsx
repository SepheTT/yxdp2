"use client";

import { assetName, assetRoles, inheritedAssetRole } from "./form-content";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import type { AuthoringBundleAsset, FormAssetOperation } from "@/lib/api";
import type { ReactNode } from 'react';

/** A skill the form did not build (e.g. imported): one prose box instead of the seven sections. */
export function PreservedBodyFields({ body, onChange, basisNames, basis, disabled, hasDirectory }: {
  body: string; onChange: (body: string) => void; basisNames: string[]; disabled: boolean; hasDirectory: boolean;
  basis?: ReactNode;
}) {
  return <>
    <p role="note" className="rounded-md border p-4 text-sm leading-6 text-muted-foreground">
      这是导入的技能，运行方式沿用导入时的设置，名称不变。可修改正文和附件。{basis ? '依据资料先在草稿中修改并试跑，发布时切换。' : '依据资料沿用原技能。'}
      {hasDirectory ? "原有附件会自动带到新版本，也可以在下方删除或替换。" : "这个技能导入时只有正文，没有附件。"}
    </p>
    <Card className="min-w-0">
      <CardHeader>
        <CardTitle className="text-base"><label htmlFor="form-body">正文<span className="ml-2 text-xs font-normal text-primary">必填</span></label></CardTitle>
        <p className="text-sm leading-6 text-muted-foreground">技能说明的全文，原样保存；开头的设置信息不在这里显示，也不会被改动。</p>
      </CardHeader>
      <CardContent><Textarea id="form-body" aria-label="正文" aria-required readOnly={disabled} value={body} rows={18}
        className="min-h-80 font-mono text-sm leading-6" onChange={event => { if (!disabled) onChange(event.target.value); }} /></CardContent>
    </Card>
    {basis || <Card className="min-w-0"><CardHeader><CardTitle className="text-base">依据资料</CardTitle>
      <p className="text-sm text-muted-foreground">依据资料沿用原技能的绑定，这里不能修改。</p></CardHeader>
      <CardContent className="space-y-2 text-sm">{basisNames.length ? basisNames.map((name, index) =>
        <p key={index} className="break-all rounded-md bg-secondary p-3 text-xs">{name}</p>) : <p className="text-muted-foreground">原技能没有绑定依据资料。</p>}</CardContent>
    </Card>}
  </>;
}

type InheritedFile = Pick<AuthoringBundleAsset, "asset_ref" | "path" | "sha256"> & Partial<AuthoringBundleAsset>;
const CONTROL_FILES = ["SKILL.md", "skill.pkg.json", "checksums.json"];

/** Files the kept version already has; deleting one only affects the next version. */
export function InheritedFiles({ files, operations, disabled, onChange }: {
  files: InheritedFile[]; operations: FormAssetOperation[]; disabled: boolean; onChange: (operations: FormAssetOperation[]) => void;
}) {
  const own = files.filter(f => !CONTROL_FILES.includes(f.path));
  if (!own.length) return null;
  return <div className="space-y-2"><p className="text-sm font-medium">原有附件</p>
    {own.map(f => {
      const pending = operations.find(o => o.target_ref === f.asset_ref);
      return <div key={f.asset_ref} className="flex min-w-0 items-center gap-2 rounded-md border p-3 text-sm">
        <p className="min-w-0 flex-1 break-all">{assetName(f.path)}<span className="ml-2 text-xs text-muted-foreground">{assetRoles.find(role => role.key === inheritedAssetRole(f.path))?.title || "原有附件"}</span>{pending && <span className="ml-2 text-xs text-muted-foreground">{pending.action === "delete" ? "将从新版本删除" : "将被替换"}</span>}</p>
        {pending ? <Button variant="ghost" size="sm" disabled={disabled} onClick={() => onChange(operations.filter(o => o !== pending))}>撤销</Button>
          : <Button variant="outline" size="sm" disabled={disabled} aria-label={`从新版本删除 ${assetName(f.path)}`} onClick={() => onChange([...operations, {
            operation_id: crypto.randomUUID(), action: "delete", target_ref: f.asset_ref, before_sha256: f.sha256, confirmed: true }])}>从新版本删除</Button>}
      </div>;
    })}
    <p className="text-xs text-muted-foreground">要替换某个原有附件：先上传新文件，再在新文件旁选择“替换目标”。原版本保持不变。</p>
  </div>;
}
