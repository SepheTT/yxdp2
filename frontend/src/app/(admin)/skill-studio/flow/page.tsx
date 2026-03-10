"use client";

import Link from "next/link";
import { Button } from "@/components/ui/button";
import { ArrowLeft } from "lucide-react";
import { Header } from "@/components/layout/header";

export default function FlowEditorPage() {
  return (
    <>
      <Header breadcrumbs={[{ label: 'Skill Studio', href: '/skill-studio' }, { label: '流程编辑器' }]} />
      <div className="flex flex-col items-center justify-center flex-1 space-y-4">
      <div className="text-6xl text-zinc-300">
        <svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2L2 7l10 5 10-5-10-5z" />
          <path d="M2 17l10 5 10-5" />
          <path d="M2 12l10 5 10-5" />
        </svg>
      </div>
      <h2 className="text-lg font-semibold text-zinc-700">
        流程编辑器
      </h2>
      <p className="text-sm text-zinc-500 max-w-md text-center">
        拖拽式编排 LLM 调用、条件分支、KB 检索和代码执行节点。此功能正在开发中，敬请期待。
      </p>
      <Link href="/skill-studio">
        <Button variant="outline" size="sm">
          <ArrowLeft className="h-4 w-4 mr-1.5" />
          返回 Skill Studio
        </Button>
      </Link>
    </div>
    </>
  );
}
