"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  BookOpen,
  ClipboardList,
  Loader2,
  MessageSquare,
  Sparkles,
} from "lucide-react";
import { createChatSession } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const SUGGESTIONS = [
  {
    title: "新建对话",
    description: "从空白上下文开始提问，适合继续临床检索或快速追问。",
    icon: MessageSquare,
    actionLabel: "立即开始",
    kind: "new" as const,
  },
  {
    title: "开始专项任务",
    description: "上传病历文档，转到任务创建页发起完整的药学点评流程。",
    icon: ClipboardList,
    actionLabel: "去创建任务",
    href: "/reviews/new",
    kind: "link" as const,
  },
  {
    title: "查看任务看板",
    description: "回到任务列表查看最近运行状态、报告详情和失败重试入口。",
    icon: Sparkles,
    actionLabel: "打开看板",
    href: "/reviews",
    kind: "link" as const,
  },
  {
    title: "打开资料库",
    description: "浏览已上传的知识文档，后续可以在对话中直接引用这些资料。",
    icon: BookOpen,
    actionLabel: "进入资料库",
    href: "/kb",
    kind: "link" as const,
  },
];

export default function ChatIndexPage() {
  const router = useRouter();
  const [creating, setCreating] = useState(false);

  async function handleCreateSession(): Promise<void> {
    try {
      setCreating(true);
      const session = await createChatSession();
      router.push(`/chat/${session.session_id}`);
    } finally {
      setCreating(false);
    }
  }

  return (
    <div className="h-full overflow-auto bg-[radial-gradient(circle_at_top,rgba(15,118,110,0.12),transparent_38%),linear-gradient(180deg,rgba(15,23,42,0.02),transparent_28%)]">
      <div className="mx-auto flex min-h-full max-w-6xl flex-col justify-center px-6 py-10 md:px-8">
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(360px,0.9fr)]">
          <section className="relative overflow-hidden rounded-[14px] border border-border bg-card/95 p-8 shadow-sm backdrop-blur">
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.14),transparent_34%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]" />
            <div className="relative space-y-6">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="info">AI 对话工作台</Badge>
                <Badge variant="secondary">可引用资料</Badge>
                <Badge variant="secondary">可插入技能 Prompt</Badge>
              </div>

              <div className="space-y-4">
                <div className="inline-flex size-14 items-center justify-center rounded-2xl border border-primary/20 bg-primary/10 text-primary shadow-sm">
                  <MessageSquare className="size-7" />
                </div>
                <div className="space-y-3">
                  <h1 className="max-w-[14ch] text-3xl font-semibold tracking-tight text-foreground md:text-4xl">
                    把指南、知识库和专项技能放进同一个对话
                  </h1>
                  <p className="max-w-[56ch] text-sm leading-7 text-muted-foreground md:text-base">
                    你可以新建对话、插入审查技能提示词、附加文件，也可以先去任务页发起完整的循证分析工作流。
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap gap-3">
                <Button size="lg" onClick={() => void handleCreateSession()} disabled={creating}>
                  {creating ? <Loader2 className="size-4 animate-spin" /> : <MessageSquare className="size-4" />}
                  新建对话
                </Button>
                <Button variant="outline" size="lg" asChild>
                  <Link href="/reviews">
                    查看任务看板
                    <ArrowRight className="size-4" />
                  </Link>
                </Button>
              </div>
            </div>
          </section>

          <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-2">
            {SUGGESTIONS.map((item) => {
              const Icon = item.icon;

              if (item.kind === "new") {
                return (
                  <button
                    key={item.title}
                    type="button"
                    onClick={() => void handleCreateSession()}
                    disabled={creating}
                    className="group flex min-h-[188px] flex-col justify-between rounded-[14px] border border-border bg-card/90 p-5 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/30 hover:shadow-md disabled:cursor-wait disabled:opacity-70"
                  >
                    <div className="space-y-4">
                      <div className="flex size-11 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                        {creating ? <Loader2 className="size-5 animate-spin" /> : <Icon className="size-5" />}
                      </div>
                      <div className="space-y-2">
                        <div className="text-base font-medium text-foreground">{item.title}</div>
                        <p className="text-sm leading-6 text-muted-foreground">{item.description}</p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 text-sm font-medium text-primary">
                      {item.actionLabel}
                      <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
                    </div>
                  </button>
                );
              }

              return (
                <Link
                  key={item.title}
                  href={item.href}
                  className="group flex min-h-[188px] flex-col justify-between rounded-[14px] border border-border bg-card/90 p-5 shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/30 hover:shadow-md"
                >
                  <div className="space-y-4">
                    <div className="flex size-11 items-center justify-center rounded-2xl bg-muted text-foreground">
                      <Icon className="size-5" />
                    </div>
                    <div className="space-y-2">
                      <div className="text-base font-medium text-foreground">{item.title}</div>
                      <p className="text-sm leading-6 text-muted-foreground">{item.description}</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 text-sm font-medium text-primary">
                    {item.actionLabel}
                    <ArrowRight className="size-4 transition-transform group-hover:translate-x-0.5" />
                  </div>
                </Link>
              );
            })}
          </section>
        </div>

        <div className="mt-6 flex flex-wrap gap-2 text-xs text-muted-foreground">
          <Badge variant="outline">建议先引用资料再提问</Badge>
          <Badge variant="outline">支持会话内切换模型</Badge>
          <Badge variant="outline">支持插入已发布 Skill 的提示词模板</Badge>
        </div>
      </div>
    </div>
  );
}
