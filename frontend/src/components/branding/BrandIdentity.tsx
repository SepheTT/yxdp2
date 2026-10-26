import React from "react";
import { Building2 } from "lucide-react";

import type { BrandImageMode } from "@/lib/api";
import { DEFAULT_PRODUCT_LOGO_SRC } from "@/lib/product-logo";
import { cn } from "@/lib/utils";

export function hasInstitutionIdentity(
  name: string,
  mode: BrandImageMode,
  imageUrl: string | null,
): boolean {
  if (mode === "custom" && imageUrl) return true;
  return mode === "default" || Boolean(name.trim());
}

export function InstitutionIdentity({
  name,
  mode,
  imageUrl,
  compact = false,
  className,
}: {
  name: string;
  mode: BrandImageMode;
  imageUrl: string | null;
  compact?: boolean;
  className?: string;
}) {
  if (!hasInstitutionIdentity(name, mode, imageUrl)) return null;
  if (mode === "custom" && imageUrl) {
    return (
      <img
        src={imageUrl}
        alt={name || "机构标识"}
        className={cn(
          "max-w-full object-contain object-left",
          compact ? "max-h-9" : "max-h-[72px]",
          "mix-blend-multiply",
          className,
        )}
      />
    );
  }
  return (
    <div className={cn("flex items-center gap-2 text-[#10244A]", className)}>
      {mode === "default" ? (
        <Building2 className={cn("shrink-0 text-[#118B63]", compact ? "size-5" : "size-8")} />
      ) : null}
      {name ? (
        <span
          className={cn(
            "min-w-0 break-words font-semibold",
            compact ? "text-[10px]" : "text-xl",
          )}
        >
          {name}
        </span>
      ) : null}
    </div>
  );
}

export function ProductIdentity({
  appName,
  appSubtitle,
  mode,
  imageUrl,
  compact = false,
  className,
}: {
  appName: string;
  appSubtitle: string;
  mode: BrandImageMode;
  imageUrl: string | null;
  compact?: boolean;
  className?: string;
}) {
  const mark =
    mode === "custom" && imageUrl ? (
      <img
        src={imageUrl}
        alt="产品标识"
        className={cn("shrink-0 object-contain", compact ? "size-8" : "size-[60px]")}
      />
    ) : mode === "default" ? (
      /* 用户口径（2026-09-28）："品牌与登录页，能不能把默认logo图标换成我们现在的logo？" ——
         系统默认的产品标识不再是「#1B5FE0 蓝底 + lucide Activity 字形」，改成平台内置标识图片
         （/portal-logo.svg，与侧栏、浏览器 favicon、/portal 用的是同一个常量）。
         尺寸/裁切与自定义图片分支完全一致，所以 default 与 custom 两种模式外形相同。 */
      <img
        src={DEFAULT_PRODUCT_LOGO_SRC}
        alt=""
        className={cn("shrink-0 object-contain", compact ? "size-8" : "size-[60px]")}
      />
    ) : null;

  return (
    <div
      className={cn(
        "flex items-center",
        mark ? (compact ? "gap-2" : "gap-4") : "gap-0",
        className,
      )}
    >
      {mark}
      <div className="min-w-0">
        <div
          className={cn(
            "truncate font-semibold tracking-tight text-[#10244A]",
            compact ? "text-[12px]" : "text-[26px]",
          )}
        >
          {appName}
        </div>
        {appSubtitle ? (
          <div className={cn("truncate text-[#657893]", compact ? "text-[8px]" : "text-[17px]")}>
            {appSubtitle}
          </div>
        ) : null}
      </div>
    </div>
  );
}
