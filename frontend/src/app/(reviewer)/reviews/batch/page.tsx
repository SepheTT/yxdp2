"use client";

import Link from "next/link";
import { ArrowRight, ClipboardList, Layers3, Sparkles } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export default function LegacyBatchReviewPage(): JSX.Element {
  return (
    <>
      <Header
        fixed
        breadcrumbs={[
          { label: "任务看板", href: "/skill-runs" },
          { label: "旧批量入口迁移" },
        ]}
      />
      <Main>
        <div className="mx-auto max-w-4xl space-y-6">
          <section className="rounded-[12px] border border-border-faint bg-white px-6 py-6">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="warning">批量入口已下线</Badge>
                <Badge variant="outline">skill-first</Badge>
              </div>
              <div className="space-y-2">
                <h1 className="text-2xl font-semibold tracking-tight">请从 Skill 入口逐个发起运行</h1>
                <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                  旧的 ` /reviews/batch ` 已不再承担正式创建入口。当前平台统一采用 skill-first 方式发起运行；
                  如需批量能力，请等待后续的 skill bundle / composite run 能力，而不是继续使用旧 review 批处理链路。
                </p>
              </div>
            </div>
          </section>

          <Alert>
            <AlertDescription>
              如果你要处理多份文档，请先从“我的技能”或“技能市场”选择对应 Skill，再进入 chat、case workspace 或 general run 壳逐个发起运行。
            </AlertDescription>
          </Alert>

          <div className="grid gap-4 md:grid-cols-3">
            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <ClipboardList className="h-4 w-4" />
                  我的技能
                </CardTitle>
                <CardDescription>从你已安装或常用的 Skill 直接开始运行。</CardDescription>
              </CardHeader>
              <CardContent>
                <Button asChild className="w-full">
                  <Link href="/my-skills">
                    去选择 Skill
                    <ArrowRight className="ml-2 h-4 w-4" />
                  </Link>
                </Button>
              </CardContent>
            </Card>

            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Sparkles className="h-4 w-4" />
                  技能市场
                </CardTitle>
                <CardDescription>浏览可用 Skill，再进入对应正式入口壳。</CardDescription>
              </CardHeader>
              <CardContent>
                <Button variant="outline" asChild className="w-full">
                  <Link href="/market">
                    打开技能市场
                    <ArrowRight className="ml-2 h-4 w-4" />
                  </Link>
                </Button>
              </CardContent>
            </Card>

            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Layers3 className="h-4 w-4" />
                  统一运行详情
                </CardTitle>
                <CardDescription>已创建的新运行统一在 `/skill-runs/运行ID` 查看。</CardDescription>
              </CardHeader>
              <CardContent>
                <Button variant="outline" asChild className="w-full">
                  <Link href="/skill-runs">
                    返回任务看板
                    <ArrowRight className="ml-2 h-4 w-4" />
                  </Link>
                </Button>
              </CardContent>
            </Card>
          </div>
        </div>
      </Main>
    </>
  );
}
