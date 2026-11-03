"use client"

import React from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { Briefcase, FileText, Home, ListChecks, Users } from "lucide-react"
import { cn } from "@/lib/utils"

const BASE_ITEMS = [
  { label: "工作站", href: "/", icon: Home },
  { label: "患者", href: "/patient-records", icon: Users },
  { label: "智能体", href: "/my-skills", icon: Briefcase },
  { label: "运行记录", href: "/skill-runs", icon: FileText },
  { label: "药学助手", href: "/chat", icon: ListChecks },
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
        "fixed inset-x-0 bottom-0 z-40 grid h-[calc(64px+env(safe-area-inset-bottom))] border-t border-faint bg-surface-raised pb-[env(safe-area-inset-bottom)] md:hidden",
        chatEnabled ? "grid-cols-5" : "grid-cols-4",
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
              active && "bg-accent font-medium text-primary",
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
