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
      title: "对话",
      desc: "从一句话和文件开始，让 AI 助手匹配下一步",
      href: "/chat",
      icon: "chat" as const,
    }] : []),
    {
      title: "能力",
      desc: canUse ? "查看你可以使用的能力" : "查看有权访问的能力",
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
      desc: "填写工作方法，保存并继续创建能力",
      href: "/skill-studio/create?returnTo=%2Fmy-skills",
      icon: "create" as const,
    }] : []),
    {
      title: "运行记录",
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

export function describeHomeCapabilityLinks(links: HomeCapabilityLink[]): string {
  const chat = links.some((link) => link.icon === "chat") ? "对话、" : "";
  const management = links.some((link) => link.icon === "management") ? "，也可进入管理中心" : "";
  return `查看${chat}能力、运行记录与知识${management}。`;
}
