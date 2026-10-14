"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth-context";

export default function NotFound() {
  const router = useRouter();
  const { user } = useAuth();
  const home = user?.access_profile === "chat_first" ? "/chat" : "/";
  return <main className="flex min-h-[60vh] flex-col items-center justify-center gap-6 p-8">
    <div className="text-center">
      <p className="text-sm text-muted-foreground">404</p>
      <h1 className="mt-3 text-2xl font-semibold">页面不存在或已被移除</h1>
      <p className="mt-3 text-sm text-muted-foreground">请检查网址，或返回可用页面继续。</p>
    </div>
    <div className="flex gap-3">
      <Button asChild><Link href={home}>返回首页</Link></Button>
      <Button variant="outline" onClick={() => window.history.length > 1 ? router.back() : router.replace(home)}>返回上一页</Button>
    </div>
  </main>;
}
