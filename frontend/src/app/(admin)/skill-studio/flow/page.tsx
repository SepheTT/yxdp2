"use client";

import Link from "next/link";
import { ArrowLeft, Boxes } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export default function FlowEditorPage() {
  return (
    <>
      <Header breadcrumbs={[{ label: "Skill Studio", href: "/skill-studio" }, { label: "流程编辑器" }]} />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(16,185,129,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="space-y-4">
            <Badge variant="outline" className="bg-background/70">Flow Editor</Badge>
            <div className="space-y-2">
              <h1 className="text-3xl font-semibold tracking-tight text-foreground">流程编辑器</h1>
              <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                这里会承载后续的拖拽式节点编排体验，包括 LLM 调用、条件分支、KB 检索和代码执行节点。目前仍是预告页。
              </p>
            </div>
          </div>
        </section>

        <EmptyState
          icon={<Boxes className="h-12 w-12" />}
          title="流程编辑器正在开发中"
          description="拖拽式编排 LLM 调用、条件分支、KB 检索和代码执行节点的能力还在建设中，后续会以独立工作台形式开放。"
          action={(
            <Link href="/skill-studio">
              <Button variant="outline">
                <ArrowLeft className="mr-2 h-4 w-4" />
                返回 Skill Studio
              </Button>
            </Link>
          )}
        />
      </Main>
    </>
  );
}
