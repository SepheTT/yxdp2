export type HomeRole = "viewer" | "member" | "admin";

export type HomeFeatureFlags = {
  chat: boolean;
  skill_market: boolean;
  skill_studio: boolean;
};

export type HomeCapabilityLink = {
  title: string;
  desc: string;
  href: string;
  icon: "chat" | "capability" | "market" | "create" | "tasks" | "knowledge" | "management";
};

export function buildHomeCapabilityLinks(role: HomeRole, flags: HomeFeatureFlags): HomeCapabilityLink[] {
  const canUse = role !== "viewer";
  return [
    ...(canUse && flags.chat ? [{
      title: "直接说需求",
      desc: "从一句话和文件开始，让 AI 助手匹配下一步",
      href: "/chat",
      icon: "chat" as const,
    }] : []),
    {
      title: role === "viewer" ? "可用能力" : "我的能力",
      desc: "统一查看智能体和技能，并进入真实运行入口",
      href: "/my-skills",
      icon: "capability" as const,
    },
    ...(canUse && flags.skill_market ? [{
      title: "能力广场",
      desc: "发现和安装可分发能力",
      href: "/market",
      icon: "market" as const,
    }] : []),
    ...(canUse && flags.skill_studio ? [{
      title: "创建能力",
      desc: role === "admin" ? "进入完整能力创作与发布工作台" : "用 AI 辅助创建能力",
      href: role === "admin" ? "/skill-studio" : "/skill-studio/ai-create?returnTo=%2Fmy-skills",
      icon: "create" as const,
    }] : []),
    {
      title: "查看任务",
      desc: "回到历史结果、报告、失败原因和产出文件",
      href: "/skill-runs",
      icon: "tasks" as const,
    },
    {
      title: "知识",
      desc: "浏览个人、对话、AI 产物和授权资料",
      href: "/library",
      icon: "knowledge" as const,
    },
    ...(role === "admin" ? [{
      title: "管理中心",
      desc: "进入人员权限、能力治理、平台集成和运维审计",
      href: "/platform-config",
      icon: "management" as const,
    }] : []),
  ];
}
