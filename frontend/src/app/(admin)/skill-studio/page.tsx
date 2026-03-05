"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { listSkills, type SkillItem } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";

const MODE_CARDS = [
  {
    title: "Prompt 编辑器",
    description: "从零开始创建技能，手动编写 Prompt 模板和输入字段",
    href: "/skill-studio/prompt",
    badge: "推荐",
    badgeVariant: "default" as const,
    enabled: true,
    icon: (
      <svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
        <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
      </svg>
    ),
  },
  {
    title: "AI 对话创建",
    description: "通过和 AI 对话，自动生成技能配置并创建",
    href: "/skill-studio/ai-create",
    badge: null,
    badgeVariant: "secondary" as const,
    enabled: true,
    icon: (
      <svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
      </svg>
    ),
  },
  {
    title: "流程编辑器",
    description: "拖拽式编排 LLM 调用、条件分支、KB 检索等节点",
    href: "/skill-studio/flow",
    badge: "即将推出",
    badgeVariant: "outline" as const,
    enabled: false,
    icon: (
      <svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 2L2 7l10 5 10-5-10-5z" />
        <path d="M2 17l10 5 10-5" />
        <path d="M2 12l10 5 10-5" />
      </svg>
    ),
  },
];

export default function SkillStudioPage() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    listSkills()
      .then(setSkills)
      .catch(() => setSkills([]))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="p-6 max-w-6xl mx-auto space-y-8">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-zinc-900">Skill Studio</h1>
        <p className="text-sm text-zinc-500 mt-1">
          创建、编辑和管理你的技能
        </p>
      </div>

      {/* Mode Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {MODE_CARDS.map((card) => (
          <Card
            key={card.title}
            className={`relative transition-shadow ${
              card.enabled
                ? "hover:shadow-md cursor-pointer"
                : "opacity-60"
            }`}
          >
            <Link
              href={card.enabled ? card.href : "#"}
              className={card.enabled ? "" : "pointer-events-none"}
            >
              <CardHeader className="pb-2">
                <div className="flex items-center justify-between">
                  <div className="text-zinc-500">{card.icon}</div>
                  {card.badge && (
                    <Badge variant={card.badgeVariant} className="text-xs">
                      {card.badge}
                    </Badge>
                  )}
                </div>
                <CardTitle className="text-base mt-3">{card.title}</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-sm text-zinc-500">{card.description}</p>
              </CardContent>
            </Link>
          </Card>
        ))}
      </div>

      {/* Skills List */}
      <div>
        <h2 className="text-lg font-semibold text-zinc-900 mb-3">
          我的技能
        </h2>
        {loading ? (
          <p className="text-sm text-zinc-400">加载中...</p>
        ) : skills.length === 0 ? (
          <p className="text-sm text-zinc-400">暂无技能，点击上方卡片开始创建</p>
        ) : (
          <div className="border border-zinc-200 rounded-lg overflow-hidden">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-zinc-50 text-zinc-500 text-left">
                  <th className="px-4 py-2.5 font-medium">名称</th>
                  <th className="px-4 py-2.5 font-medium">类型</th>
                  <th className="px-4 py-2.5 font-medium">状态</th>
                  <th className="px-4 py-2.5 font-medium">更新时间</th>
                  <th className="px-4 py-2.5 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {skills.map((s) => (
                  <tr
                    key={s.skill_id}
                    className="border-t border-zinc-100 hover:bg-zinc-50"
                  >
                    <td className="px-4 py-2.5 font-medium text-zinc-900">
                      {s.skill_name}
                    </td>
                    <td className="px-4 py-2.5">
                      <Badge
                        variant={
                          s.execution_profile === "medical_strict"
                            ? "destructive"
                            : "secondary"
                        }
                        className="text-xs"
                      >
                        {s.execution_profile === "medical_strict"
                          ? "医学"
                          : "通用"}
                      </Badge>
                    </td>
                    <td className="px-4 py-2.5">
                      <Badge
                        variant={
                          s.status === "published" ? "default" : "outline"
                        }
                        className="text-xs"
                      >
                        {s.status}
                      </Badge>
                    </td>
                    <td className="px-4 py-2.5 text-zinc-500">
                      {s.updated_at
                        ? new Date(s.updated_at).toLocaleDateString("zh-CN")
                        : "-"}
                    </td>
                    <td className="px-4 py-2.5">
                      <Link href={`/skill-studio/prompt/${s.skill_id}`}>
                        <Button variant="ghost" size="sm" className="h-7 text-xs">
                          编辑
                        </Button>
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
