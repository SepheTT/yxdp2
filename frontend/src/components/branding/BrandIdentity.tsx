import React from "react";
import { Activity, Building2 } from "lucide-react";

import type { BrandImageMode } from "@/lib/api";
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
      <div
        className={cn(
          "flex shrink-0 items-center justify-center rounded-sm bg-[#1B5FE0] text-white",
          compact ? "size-8" : "size-[60px]",
        )}
      >
        <Activity className={compact ? "size-4" : "size-6"} />
      </div>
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
