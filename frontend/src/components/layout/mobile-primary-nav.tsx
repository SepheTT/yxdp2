"use client"

import React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { glyphIcon } from "@/components/icons/ui-glyphs"
import { cn } from "@/lib/utils"

// 名称与图标与侧栏保持一致（UI v2）。
// 注意：这里刻意保留「运行记录」——移动端底部栏本来就是一份独立的 4 项清单（不含「定时任务」），
// 并且 sidebar-flag-wiring 测试断言它必须存在、且为 grid-cols-4。要一起删需同步改那条断言。
const BASE_ITEMS = [
  // 图标必须和竖栏/设计稿同一枚：设计稿的「新建会话」是 chat（对话气泡），
  // 不是 chatAi（终端框+星芒）。这里原来写的是 chatAi，同一个标签两个图标。
  { label: "新建会话", href: "/chat", icon: glyphIcon("chat") },
  { label: "能力库", href: "/my-skills", icon: glyphIcon("skills") },
  { label: "知识库", href: "/library", icon: glyphIcon("knowledge") },
  { label: "运行记录", href: "/skill-runs", icon: glyphIcon("runs") },
]

export function getMobilePrimaryNavItems(chatEnabled: boolean) {
  return chatEnabled ? BASE_ITEMS : BASE_ITEMS.filter((item) => item.href !== "/chat")
}

export function MobilePrimaryNavView({
  enabled,
  chatEnabled,
  pathname,
}: {
  enabled: boolean
  chatEnabled: boolean
  pathname: string
}) {
  if (!enabled) return null
  const items = getMobilePrimaryNavItems(chatEnabled)

  return (
    <nav
      aria-label="主要导航"
      className={cn(
        // UI v2：白色玻璃条 + 极淡顶边，选中项用品牌蓝 + 浅蓝药丸（原来是实心灰底 + bg-accent 方块）
        "fixed inset-x-0 bottom-0 z-40 grid h-[calc(64px+env(safe-area-inset-bottom))] border-t border-[rgba(113,141,184,.18)] bg-[rgba(255,255,255,.86)] pb-[env(safe-area-inset-bottom)] backdrop-blur-[12px] shadow-[0_-6px_20px_rgba(74,103,153,.06)] md:hidden",
        chatEnabled ? "grid-cols-4" : "grid-cols-3",
      )}
    >
      {items.map((item) => {
        // 「新建会话」只在 /chat 本页高亮（进入某个会话后不该再保持选中）；
        // 其它项继续沿用"子页面也算选中"的规则。
        const active = item.href === "/chat"
          ? pathname === "/chat"
          : pathname === item.href || pathname.startsWith(`${item.href}/`)
        const Icon = item.icon
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "m-1 flex min-h-11 min-w-0 flex-col items-center justify-center gap-1 rounded-[12px] text-[12px] font-[450] text-[#556887] transition-colors",
              active &&
                "bg-[linear-gradient(100deg,rgba(216,230,255,.84),rgba(235,238,255,.68))] font-[650] text-ui-brand",
            )}
          >
            <Icon className="size-5" aria-hidden="true" />
            <span>{item.label}</span>
          </Link>
        )
      })}
    </nav>
  )
}

export function MobilePrimaryNav({
  enabled,
  chatEnabled,
}: {
  enabled: boolean
  chatEnabled: boolean
}) {
  return (
    <MobilePrimaryNavView
      enabled={enabled}
      chatEnabled={chatEnabled}
      pathname={usePathname()}
    />
  )
}
