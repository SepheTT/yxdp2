"use client";

import React from "react";
import { FileText } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * 文件类型徽标（"引用文件的图标"）：竖版文档 + 右上折角的造型，按扩展名给颜色和字样。
 *
 * 来源与沿革：原来这段（FILE_BADGES / fileBadgeFor + 那段 span 造型）只写在
 * AnswerSourceWorkspace 的引用卡片里。用户口径（2026-09-28）：
 * "标题前面的图标换成我们新做的图标，就是引用文件的图标" —— PDF 预览弹窗的标题前面
 * 也要用同一枚，所以抽成这个共用组件，**样式与原来逐字一致**，避免两处各写一份写歪。
 *
 * 不在表里的扩展名（或没有扩展名）回落到灰底文档图标（lucide FileText）。
 */
const FILE_BADGES: Record<string, { label: string; background: string; shadow: string }> = {
  pdf: {
    label: "PDF",
    // 设计图实测的粉红渐变
    background: "linear-gradient(180deg,#fe7d8a 0%,#fd6f7e 50%,#fc6a7a 100%)",
    shadow: "rgba(233,110,126,0.4)",
  },
  doc: { label: "DOC", background: "#2f6fd0", shadow: "rgba(47,111,208,0.35)" },
  docx: { label: "DOCX", background: "#2f6fd0", shadow: "rgba(47,111,208,0.35)" },
  xls: { label: "XLS", background: "#1f9d63", shadow: "rgba(31,157,99,0.35)" },
  xlsx: { label: "XLSX", background: "#1f9d63", shadow: "rgba(31,157,99,0.35)" },
  csv: { label: "CSV", background: "#1f9d63", shadow: "rgba(31,157,99,0.35)" },
  ppt: { label: "PPT", background: "#e08a2b", shadow: "rgba(224,138,43,0.35)" },
  pptx: { label: "PPTX", background: "#e08a2b", shadow: "rgba(224,138,43,0.35)" },
  md: { label: "MD", background: "#4b5563", shadow: "rgba(75,85,99,0.32)" },
  markdown: { label: "MD", background: "#4b5563", shadow: "rgba(75,85,99,0.32)" },
  txt: { label: "TXT", background: "#64748b", shadow: "rgba(100,116,139,0.32)" },
  json: { label: "JSON", background: "#0f766e", shadow: "rgba(15,118,110,0.32)" },
  html: { label: "HTML", background: "#d9482f", shadow: "rgba(217,72,47,0.32)" },
};

export function fileBadgeFor(fileName: string): { label: string; background: string; shadow: string } | null {
  const match = /\.([A-Za-z0-9]+)\s*$/.exec(fileName || "");
  if (!match) return null;
  return FILE_BADGES[match[1].toLowerCase()] ?? null;
}

/** 造型统一在这里：竖版文档 + 右上折角（clip-path），尺寸默认 26×32（引用卡片里的尺寸）。 */
export function FileTypeBadge({
  fileName,
  size = "md",
  className,
}: {
  fileName: string;
  /** md = 26×32（引用卡片）；sm = 21×26（弹窗标题那种一行高的地方） */
  size?: "md" | "sm";
  className?: string;
}) {
  const badge = fileBadgeFor(fileName);
  const dims = size === "sm"
    ? { h: 26, w: 21, corner: 6, pt: 6, text: 5.2, fileText: 12 }
    : { h: 32, w: 26, corner: 8, pt: 7, text: 6.5, fileText: 14 };
  const shape = {
    borderRadius: "5px",
    clipPath: `polygon(0 0, calc(100% - ${dims.corner}px) 0, 100% ${dims.corner}px, 100% 100%, 0 100%)`,
  } as const;

  if (!badge) {
    return (
      <span
        aria-hidden="true"
        className={cn("relative flex shrink-0 items-center justify-center bg-[#eef2f8]", className)}
        style={{
          ...shape,
          height: dims.h,
          width: dims.w,
          paddingTop: size === "sm" ? 2 : 3,
          filter: "drop-shadow(0 1px 2px rgba(123,151,198,0.22))",
        }}
      >
        <FileText style={{ width: dims.fileText, height: dims.fileText }} className="text-[#7c8da8]" />
      </span>
    );
  }

  return (
    <span
      aria-hidden="true"
      className={cn(
        "relative flex shrink-0 items-center justify-center font-bold leading-none tracking-[0.2px] text-white",
        className,
      )}
      style={{
        ...shape,
        height: dims.h,
        width: dims.w,
        paddingTop: dims.pt,
        background: badge.background,
        filter: `drop-shadow(0 1px 2px ${badge.shadow})`,
        fontSize: badge.label.length > 3 ? dims.text - 0.5 : dims.text,
      }}
    >
      {badge.label}
    </span>
  );
}
