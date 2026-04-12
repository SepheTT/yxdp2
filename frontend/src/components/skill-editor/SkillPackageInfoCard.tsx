"use client";

import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { SkillPackage } from "@/lib/api";

function isHttpUrl(value?: string | null): boolean {
  return typeof value === "string" && /^https?:\/\//i.test(value.trim());
}

function labelValue(label: string, value?: string | null): JSX.Element | null {
  const text = String(value ?? "").trim();
  if (!text) {
    return null;
  }
  return (
    <div className="space-y-1">
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="break-all text-sm text-foreground">{text}</div>
    </div>
  );
}

export function SkillPackageInfoCard({
  packageId,
  packageData,
  loading,
  error,
}: {
  packageId?: string | null;
  packageData?: SkillPackage | null;
  loading?: boolean;
  error?: string | null;
}) {
  if (!packageId) {
    return (
      <Card>
        <CardHeader className="py-3">
          <CardTitle className="text-sm">来源 Package</CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          当前版本没有关联导入 package。
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle className="text-sm">来源 Package</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap gap-2">
          <Badge variant="secondary" className="font-mono text-[10px]">
            {packageId}
          </Badge>
          {packageData?.source_type ? (
            <Badge variant="outline" className="text-[10px]">
              {packageData.source_type}
            </Badge>
          ) : null}
          {packageData?.pack_format ? (
            <Badge variant="outline" className="text-[10px]">
              {packageData.pack_format}
            </Badge>
          ) : null}
          {packageData?.import_status ? (
            <Badge variant="outline" className="text-[10px]">
              {packageData.import_status}
            </Badge>
          ) : null}
        </div>

        {loading ? (
          <div className="text-sm text-muted-foreground">加载 package 详情中...</div>
        ) : error ? (
          <div className="text-sm text-danger-fg">{error}</div>
        ) : packageData ? (
          <div className="grid gap-4">
            {labelValue("Source Repo", packageData.source_repo)}
            {labelValue("Source Path", packageData.source_path)}
            {labelValue("Source Branch", packageData.source_branch)}
            {labelValue("Bundle Root", packageData.bundle_root_path)}
            {labelValue("Compatibility", packageData.compatibility_status)}
            {packageData.source_ref ? (
              isHttpUrl(packageData.source_ref) ? (
                <div className="space-y-1">
                  <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                    Source Ref
                  </div>
                  <Link
                    href={packageData.source_ref}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="break-all text-sm text-info-fg hover:underline"
                  >
                    {packageData.source_ref}
                  </Link>
                </div>
              ) : (
                labelValue("Source Ref", packageData.source_ref)
              )
            ) : null}
          </div>
        ) : (
          <div className="text-sm text-muted-foreground">
            当前版本已关联 package，但详情暂不可用。
          </div>
        )}

        <div className="pt-1">
          <Link
            href={`/skill-packages/${packageId}`}
            className="text-sm text-info-fg hover:underline"
          >
            查看 package 详情
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
