"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, Pencil, PlayCircle } from "lucide-react";
import { Button } from "@/components/ui/button";

export default function LegacySkillDetailEntryPage() {
  const { skillId } = useParams<{ skillId: string }>();

  return (
    <div className="flex min-h-[60vh] items-center justify-center bg-background px-6">
      <div className="w-full max-w-lg rounded-md border border-border bg-surface p-6 text-center shadow-sm">
        <h1 className="text-lg font-semibold text-foreground">这个能力暂时不可在这里查看</h1>
        <p className="mt-3 text-sm leading-6 text-muted-foreground">
          当前详情页还没有独立展示入口。你可以直接打开运行页开始使用，也可以进入编辑器查看能力配置。
        </p>
        <div className="mt-6 flex flex-col justify-center gap-2 sm:flex-row">
          <Button asChild>
            <Link href={`/skills/${encodeURIComponent(skillId)}/run`}>
              <PlayCircle className="size-4" />
              运行能力
            </Link>
          </Button>
          <Button variant="outline" asChild>
            <Link href={`/skills/${encodeURIComponent(skillId)}/edit`}>
              <Pencil className="size-4" />
              进入编辑器
            </Link>
          </Button>
          <Button variant="outline" asChild>
            <Link href="/skills">
              <ArrowLeft className="size-4" />
              返回能力列表
            </Link>
          </Button>
        </div>
      </div>
    </div>
  );
}
