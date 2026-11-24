"use client";

import { useState, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";
import { downloadLibraryFile, type AuthoringBundleAsset, type AuthoringFormCommonInput, type AuthoringFormAssetRole, type AuthoringFormPrepared, type FormAssetOperation, type LibraryFile } from "@/lib/api";
import { AssetRoleSelect } from "./AssetRoleDialog";
import { InheritedFiles } from "./PreservedBodyFields";
import { assetName, assetPath, assetRoles, inheritedAssetRole, mainAssetRoles, materialCopy } from "./form-content";

type MaterialTarget = Pick<AuthoringBundleAsset, "asset_ref" | "path" | "sha256"> & Partial<AuthoringBundleAsset>;

/** All entry points edit the same form assets; mutation and invalidation stay with the form owner. */
export function AttachedMaterials({ assets, names, files, prepared, appliedAssets, operations, inherited, workflow, disabled, uploading, error, note, choices, buttons = mainAssetRoles, advanced = false, onlyButtons = false,
  onUpload, onRoleChange, onRemove, onReplace, onAdd, onOperations }: {
  assets: AuthoringFormCommonInput["assets"]; names: Record<string, string>; files: Record<string, LibraryFile>;
  prepared: AuthoringFormPrepared | null; appliedAssets: MaterialTarget[]; operations: FormAssetOperation[];
  inherited: boolean; workflow: boolean; disabled: boolean; uploading: boolean; error: string | null; note?: string; choices?: ReactNode; buttons?: AuthoringFormAssetRole[]; advanced?: boolean; onlyButtons?: boolean;
  onUpload: (role: AuthoringFormAssetRole) => void; onRoleChange: (fileId: string, role: AuthoringFormAssetRole) => void;
  onRemove: (id: string) => void; onReplace: (target: MaterialTarget, fileId: string) => void;
  onAdd: (id: string) => void; onOperations: (operations: FormAssetOperation[]) => void;
}) {
  const [preview, setPreview] = useState<LibraryFile | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const inheritedFiles = inherited ? appliedAssets.filter(f => !assets.some(a => a.file_id === f.source_file_id)) : [];
  // Scripts and the custom readme only get their own folded group where advanced files belong (step ④, full page).
  function group(inner: boolean) {
    const inGroup = (role?: AuthoringFormAssetRole) => onlyButtons ? !!role && buttons.includes(role) : !advanced || (role === "script" || role === "readme") === inner;
    const roles = inner ? ["script", "readme"] as AuthoringFormAssetRole[] : buttons;
    return <div className="min-w-0 space-y-3">
      <div className="flex flex-wrap gap-2">{roles.map(key => {
        const role = assetRoles.find(item => item.key === key)!;
        return <Button key={key} variant="outline" size="sm" title={role.hint} disabled={disabled || uploading} onClick={() => onUpload(key)}>{role.title}</Button>;
      })}</div>
      {assets.filter(a => inGroup(a.role)).map(asset => {
        const name = names[asset.file_id] || materialCopy.unavailable;
        const external = prepared?.external_assets?.some(item => item.file_id === asset.file_id);
        const replaceTarget = appliedAssets.find(f => f.path === assetPath(asset.role, name) && f.source_file_id !== asset.file_id);
        const canReplace = inherited && !appliedAssets.some(f => f.source_file_id === asset.file_id) && appliedAssets.length > 0;
        return <div key={asset.file_id} className="min-w-0 space-y-2 rounded-md border p-3">
          <div className="flex min-w-0 items-center gap-3">
            <p title={name} className="min-w-0 flex-1 truncate text-sm font-medium">{name}</p>
            <AssetRoleSelect disabled={disabled} role={asset.role} name={name} onChange={role => onRoleChange(asset.file_id, role)} />
            <Button variant="ghost" size="sm" disabled={disabled} aria-label={`${materialCopy.remove} ${name}`} onClick={() => onRemove(asset.file_id)}><X className="size-4" /></Button>
          </div>
          <p className="text-xs text-muted-foreground">{assetRoles.find(item => item.key === asset.role)?.hint}</p>
          {external && <p className="text-xs text-muted-foreground">{materialCopy.external}</p>}
          {(asset.role === "output_sample" || asset.role === "template") && <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={!files[asset.file_id]} aria-label={`${materialCopy.preview} ${name}`} onClick={() => setPreview(files[asset.file_id])}>{materialCopy.preview}</Button>
            <Button variant="outline" size="sm" aria-label={`${materialCopy.download} ${name}`} onClick={() => void downloadLibraryFile(asset.file_id, name).catch(() => setDownloadError(materialCopy.downloadError))}>{materialCopy.download}</Button>
          </div>}
          {canReplace && <label className="block text-xs">{materialCopy.replaceTarget}
            <select aria-label={`替换目标 ${name}`} value="" disabled={disabled} onChange={event => {
              const target = appliedAssets.find(f => f.asset_ref === event.target.value); if (target) onReplace(target, asset.file_id);
            }}><option value="">{materialCopy.newFile}</option>{appliedAssets.filter(f => !["SKILL.md", "skill.pkg.json", "checksums.json"].includes(f.path)).map(f =>
              <option key={f.asset_ref} value={f.asset_ref}>{assetName(f.path)}</option>)}</select>
          </label>}
          {replaceTarget && <Button variant="outline" size="sm" disabled={disabled} onClick={() => onReplace(replaceTarget, asset.file_id)}>{materialCopy.replace} {assetName(replaceTarget.path)}</Button>}
          {external && !workflow && <Button variant="outline" size="sm" disabled={disabled} onClick={() => onAdd(asset.file_id)}>{materialCopy.add}</Button>}
        </div>;
      })}
      <InheritedFiles files={inheritedFiles.filter(f => inGroup(inheritedAssetRole(f.path)))} operations={operations} disabled={disabled} onChange={onOperations} />
    </div>;
  }
  return <Card className="min-w-0" role="region" aria-label={materialCopy.label}><CardHeader><CardTitle className="text-base">{materialCopy.title}</CardTitle>
    {note && <p className="text-sm text-muted-foreground">{note}</p>}</CardHeader>
    <CardContent className="min-w-0 space-y-3">
      {choices}
      {choices && <h3 className="text-sm font-medium">其他材料</h3>}
      {uploading && <p role="status" className="text-sm">{materialCopy.uploading}</p>}
      {(error || downloadError) && <p role="alert" className="text-sm text-danger-fg">{error || downloadError}</p>}
      {group(false)}
      {!assets.length && !inheritedFiles.length && <p className="text-sm text-muted-foreground">{inherited ? materialCopy.inherited : materialCopy.empty}</p>}
      {advanced && <details className="rounded-md border p-3"><summary className="cursor-pointer text-sm">{materialCopy.advanced}</summary><div className="mt-3">{group(true)}</div></details>}
      <LibraryFilePreviewDialog file={preview} open={!!preview} onOpenChange={open => { if (!open) setPreview(null); }} />
    </CardContent>
  </Card>;
}
