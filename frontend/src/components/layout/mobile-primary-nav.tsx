"use client"

import React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Briefcase, FileText, FolderOpen, ListChecks } from "lucide-react"
import { cn } from "@/lib/utils"

const BASE_ITEMS = [
  { label: "任务", href: "/chat", icon: ListChecks },
  { label: "能力", href: "/my-skills", icon: Briefcase },
  { label: "知识", href: "/library", icon: FolderOpen },
  { label: "运行记录", href: "/skill-runs", icon: FileText },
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
        "fixed inset-x-0 bottom-0 z-40 grid h-[calc(64px+env(safe-area-inset-bottom))] border-t border-border-faint bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl md:hidden",
        chatEnabled ? "grid-cols-4" : "grid-cols-3",
      )}
    >
      {items.map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`)
        const Icon = item.icon
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "m-1 flex min-h-11 min-w-0 flex-col items-center justify-center gap-1 rounded-md text-caption text-muted-foreground",
              active && "bg-primary/10 font-medium text-primary",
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
