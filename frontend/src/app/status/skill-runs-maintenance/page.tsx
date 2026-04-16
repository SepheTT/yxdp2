"use client";

import Link from "next/link";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useSkillRunsMaintenanceStatus } from "@/components/skill-run/SkillRunsMaintenanceNotice";

function retryWindowLabel(retryAfterSeconds: number): string {
  if (!Number.isFinite(retryAfterSeconds) || retryAfterSeconds <= 0) {
    return "稍后";
  }
  const minutes = Math.max(1, Math.ceil(retryAfterSeconds / 60));
  return `约 ${minutes} 分钟后`;
}

export default function SkillRunsMaintenanceStatusPage(): JSX.Element {
  const status = useSkillRunsMaintenanceStatus();

  return (
    <>
      <Header
        fixed
        breadcrumbs={[
          { label: "状态" },
          { label: "技能运行维护" },
        ]}
      />
      <Main>
        <div className="mx-auto max-w-3xl space-y-6">
          <Card className="rounded-[12px] border-border-faint">
            <CardHeader>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={status?.create_accept === false ? "warning" : "success"}>
                  {status?.create_accept === false ? "维护中" : "已恢复"}
                </Badge>
                <Badge variant="outline">skill-runs</Badge>
              </div>
              <CardTitle>技能运行入口状态</CardTitle>
              <CardDescription>
                这里展示 `/api/v1/skill-runs` 当前是否接受新的运行创建请求。
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {status ? (
                <>
                  <Alert>
                    <AlertDescription>
                      {status.message}
                      {status.create_accept
                        ? " 你现在可以正常从技能入口重新发起运行。"
                        : ` 新建运行暂时关闭，预计 ${retryWindowLabel(status.retry_after_seconds)} 可恢复。`}
                    </AlertDescription>
                  </Alert>
                  <div className="rounded-[12px] border border-border-faint bg-secondary px-4 py-4 text-sm text-muted-foreground">
                    <div>影响范围：`/skills/[skillId]/run`、`/skills/[skillId]/chat`、`/skills/[skillId]/case` 的新建运行。</div>
                    <div className="mt-2">不受影响：已有运行详情查看、历史报告访问、技能配置浏览。</div>
                  </div>
                </>
              ) : (
                <div className="space-y-3">
                  <Skeleton className="h-16 w-full rounded-[12px]" />
                  <Skeleton className="h-24 w-full rounded-[12px]" />
                </div>
              )}
              <div className="flex flex-wrap gap-3">
                <Button asChild>
                  <Link href="/my-skills">回到我的技能</Link>
                </Button>
                <Button variant="outline" asChild>
                  <Link href="/skill-runs">查看任务看板</Link>
                </Button>
                <Button variant="outline" asChild>
                  <Link href="/chat">打开 AI 对话</Link>
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}
