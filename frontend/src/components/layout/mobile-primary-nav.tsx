"use client"

import Link from "next/link"
import { usePathname } from "next/navigation"
import { Bot, FileText, FolderOpen, Home } from "lucide-react"
import { cn } from "@/lib/utils"

const ITEMS = [
  { label: "首页", href: "/", icon: Home },
  { label: "智能体", href: "/my-skills", icon: Bot },
  { label: "任务", href: "/skill-runs", icon: FileText },
  { label: "知识", href: "/library", icon: FolderOpen },
]

export function MobilePrimaryNav({ enabled, canUseAgents }: { enabled: boolean; canUseAgents: boolean }) {
  const pathname = usePathname()
  if (!enabled) return null

  return (
    <nav
      aria-label="主要导航"
      className={cn(
        "fixed inset-x-0 bottom-0 z-40 grid h-[calc(64px+env(safe-area-inset-bottom))] border-t border-border-faint bg-background/95 pb-[env(safe-area-inset-bottom)] backdrop-blur-xl md:hidden",
        canUseAgents ? "grid-cols-4" : "grid-cols-3",
      )}
    >
      {ITEMS.filter((item) => canUseAgents || item.href !== "/my-skills").map((item) => {
        const active = item.href === "/" ? pathname === "/" : pathname === item.href || pathname.startsWith(`${item.href}/`)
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
