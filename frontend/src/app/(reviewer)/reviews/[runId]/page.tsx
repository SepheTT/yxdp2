import Link from "next/link";
import { notFound } from "next/navigation";
import { AlertTriangle, ArrowRight, History, Sparkles } from "lucide-react";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

function todayUtcDate(): string {
  return new Date().toISOString().slice(0, 10);
}

export default function LegacyReviewDetailPage({
  params,
}: {
  params: { runId: string };
}): JSX.Element {
  const runId = params.runId;
  const sunsetDate = (process.env.NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE || "").trim();

  if (sunsetDate && todayUtcDate() >= sunsetDate) {
    notFound();
  }

  return (
    <>
      <Header
        fixed
        breadcrumbs={[
          { label: "任务看板", href: "/skill-runs" },
          { label: "旧详情入口迁移" },
        ]}
      />
      <Main>
        <div className="mx-auto max-w-4xl space-y-6">
          <section className="rounded-[12px] border border-border-faint bg-white px-6 py-6">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="warning">旧详情即将下线</Badge>
                <Badge variant="outline">legacy reviews</Badge>
              </div>
              <div className="space-y-2">
                <h1 className="text-2xl font-semibold tracking-tight">请改用统一运行详情页</h1>
                <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                  <code className="rounded bg-secondary px-1 py-0.5 text-xs">/reviews/{runId}</code>
                  已不再作为正式详情入口。新的 skill run 详情统一收口到
                  <code className="ml-1 rounded bg-secondary px-1 py-0.5 text-xs">/skill-runs/{runId}</code>；
                  历史 review 运行记录会在 cutover 后按计划清理。
                </p>
              </div>
            </div>
          </section>

          <Alert>
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              如果这是历史 review 记录，可先尝试打开统一运行详情；若数据已清理，再从 Skill 入口重新发起运行。
            </AlertDescription>
          </Alert>

          <div className="grid gap-4 md:grid-cols-3">
            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Sparkles className="h-4 w-4" />
                  统一运行详情
                </CardTitle>
                <CardDescription>打开 canonical skill run 页面，并直接进入病历拆解 tab。</CardDescription>
              </CardHeader>
              <CardContent>
                <Button asChild className="w-full">
                  <Link href={`/skill-runs/${runId}?tab=case-processing&processingTab=pages`}>
                    查看病历拆解
                    <ArrowRight className="ml-2 h-4 w-4" />
                  </Link>
                </Button>
              </CardContent>
            </Card>

            <Card className="rounded-[12px] border-border-faint">
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                  <History className="h-4 w-4" />
                  我的技能
                </CardTitle>
                <CardDescription>从正式 Skill 入口重新发起运行。</CardDescription>
              </CardHeader>
              <CardContent>
                <Button variant="outline" asChild className="w-full">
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
                  <AlertTriangle className="h-4 w-4" />
                  旧详情 Sunset
                </CardTitle>
                <CardDescription>
                  {sunsetDate
                    ? `该迁移说明页会保留到 ${sunsetDate}（UTC 日期）为止。`
                    : "尚未配置 sunset 日期，当前会继续展示迁移说明页。"}
                </CardDescription>
              </CardHeader>
              <CardContent className="text-xs leading-6 text-muted-foreground">
                历史运行若已清理，将不会再兼容跳回统一详情页。
              </CardContent>
            </Card>
          </div>
        </div>
      </Main>
    </>
  );
}
