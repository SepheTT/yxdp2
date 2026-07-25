"use client";

import { useState } from "react";
import Link from "next/link";
import { LogOut, Home, Settings, User, Wrench } from "lucide-react";
import { ThemeSwitch } from "@/components/theme-switch";
import { AccountDialog } from "@/components/account/AccountDialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useAuth } from "@/lib/auth-context";

const ROLE_LABELS: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "只读",
};

const ACCESS_PROFILE_LABELS: Record<string, string> = {
  standard: "标准工作台",
  chat_first: "任务优先",
};

export function ChatShellHeader() {
  const { user, logout } = useAuth();
  const role = user?.role || "member";
  const accessProfileLabel = user?.access_profile
    ? ACCESS_PROFILE_LABELS[user.access_profile] ?? user.access_profile
    : null;
  const isChatFirst = user?.access_profile === "chat_first";
  const [accountDialogOpen, setAccountDialogOpen] = useState(false);

  return (
    <header className="border-b border-border-faint bg-background/90 backdrop-blur-md">
      <div className="flex h-14 items-center gap-3 px-4 md:px-5">
        <div className="pl-12 md:pl-0" aria-hidden="true" />

        <div className="ml-auto flex items-center gap-2">
          {isChatFirst ? null : (
            <Button variant="outline" size="sm" asChild className="hidden md:inline-flex">
              <Link href="/">
                <Home className="mr-1.5 h-4 w-4" />
                返回工作台
              </Link>
            </Button>
          )}

          <ThemeSwitch className="ml-0" />

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="sm" className="gap-2 px-2.5">
                <User className="h-4 w-4" />
                <span className="hidden max-w-[120px] truncate sm:inline">
                  {user?.display_name || user?.username || "未登录"}
                </span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              <div className="px-2 py-1.5 text-sm">
                <div className="font-medium">{user?.display_name || user?.username}</div>
                <div className="text-xs text-muted-foreground">
                  {user?.username} · {ROLE_LABELS[user?.role || ""] || user?.role}
                  {accessProfileLabel ? ` · ${accessProfileLabel}` : ""}
                </div>
              </div>
              <DropdownMenuSeparator />
              {isChatFirst ? (
                <>
                  {/* Defer dialog open by one tick: opening a Radix Dialog inside
                      DropdownMenu's onSelect (which closes the menu) causes their
                      scroll-lock counters to race, leaving body `pointer-events:none`
                      after dialog cancel. Same workaround as my-skills/page.tsx:796. */}
                  <DropdownMenuItem onSelect={() => setTimeout(() => setAccountDialogOpen(true), 0)}>
                    <Settings className="mr-2 h-4 w-4" />
                    账户设置
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                </>
              ) : (
                <>
                  <DropdownMenuItem asChild>
                    <Link href="/">
                      <Home className="mr-2 h-4 w-4" />
                      返回工作台
                    </Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/settings">
                      <Settings className="mr-2 h-4 w-4" />
                      个人设置
                    </Link>
                  </DropdownMenuItem>
                  {role === "admin" ? (
                    <DropdownMenuItem asChild>
                      <Link href="/platform-config">
                        <Wrench className="mr-2 h-4 w-4" />
                        平台配置
                      </Link>
                    </DropdownMenuItem>
                  ) : null}
                  <DropdownMenuSeparator />
                </>
              )}
              <DropdownMenuItem
                onClick={() => logout()}
                className="cursor-pointer text-red-600 focus:bg-red-50 focus:text-red-600"
              >
                <LogOut className="mr-2 h-4 w-4" />
                退出登录
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
      <AccountDialog open={accountDialogOpen} onOpenChange={setAccountDialogOpen} />
    </header>
  );
}
