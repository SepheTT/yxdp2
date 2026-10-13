"use client";

import Link from "next/link";
import {
  Activity,
  AppWindow,
  Box,
  BookOpen,
  Building2,
  ChevronRight,
  Download,
  FileSearch,
  KeyRound,
  MessagesSquare,
  Network,
  Plug,
  Settings,
  Share2,
  Stethoscope,
  User,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

import type { ProductCapabilityEntry } from "@/lib/product-capabilities";

type ShelfItem = {
  key: string;
  label: string;
  description: string;
  route: string;
  icon: LucideIcon;
  /** 图标色块的实色底（见 ENTRY_TONES）。 */
  tone: string;
};

// Icons are a presentation concern of this page, exactly like sidebar-data.ts:
// the registry owns label/description/route and stays the single source of the
// first three groups' copy.
const ENTRY_ICONS: Record<string, LucideIcon> = {
  "people.users": User,
  "people.departments": Network,
  "platform.branding": AppWindow,
  "platform.settings": Settings,
  "platform.external_connections": Plug,
  "platform.external_apis": Share2,
  "platform.external_tenants": KeyRound,
  "platform.nanobot": MessagesSquare,
  "operations.audits": FileSearch,
  "operations.runtime_diagnostics": Stethoscope,
  "operations.api_readiness": Activity,
  "operations.offline_delivery": Download,
  "agent_admin.sandbox_settings": Box,
};

/** 图标色块的底色。用户口径（2026-09-28）："我现在要改管理中心页面，参考 GPT 给我生成的 UI" ——
 *  参考稿每个条目左边都是一个**实色圆角色块 + 白色字形**（不是线性图标），每个条目一种色。
 *  下面这些值是从参考图里逐块取样得到的（图内约 1.25 倍，色值直接可用）；
 *  参考稿没有的两个条目（API 调用方 / 运行时镜像）按同一套色系补了两个相近色。
 *  与 ENTRY_ICONS 一样，这属于本页面的表现层决定，注册表仍然只管 label/description/route。 */
const ENTRY_TONES: Record<string, string> = {
  "people.users": "#0a70ff",
  "people.departments": "#a857fd",
  "platform.branding": "#41c1fd",
  "platform.settings": "#6175fc",
  "platform.external_connections": "#fd749a",
  "platform.external_apis": "#66a1fd",
  "platform.external_tenants": "#7c8cff",
  "platform.nanobot": "#b35cfd",
  "operations.audits": "#4ec6fd",
  "operations.runtime_diagnostics": "#feb047",
  "operations.api_readiness": "#35e4bc",
  "operations.offline_delivery": "#a954fc",
  "agent_admin.sandbox_settings": "#f58f4d",
};
const DEFAULT_TONE = "#5b98fc";

// Frozen IA order. Registry order is an implementation detail of the JSON file
// and must not decide what an administrator reads first.
const REGISTRY_GROUPS: { id: string; title: string; entryIds: string[] }[] = [
  {
    id: "people",
    title: "人员与权限",
    entryIds: ["people.users", "people.departments"],
  },
  {
    id: "platform",
    title: "平台与集成",
    entryIds: [
      "platform.branding",
      "platform.settings",
      "platform.external_connections",
      "platform.external_apis",
      "platform.external_tenants",
      "platform.nanobot",
      "platform.single_sign_on",
    ],
  },
  {
    id: "operations",
    title: "运维与审计",
    entryIds: [
      "operations.audits",
      "operations.runtime_diagnostics",
      "operations.api_readiness",
      "operations.offline_delivery",
      "agent_admin.sandbox_settings",
    ],
  },
];

// The two cross-workspace jumps are not registry management entries: they lead
// to the 能力 / 知识 workspaces, which own their own professional tools.
const BUSINESS_GOVERNANCE: ShelfItem[] = [
  { key: "governance.capabilities", label: "能力治理", description: "创建、发布、测试与资产", route: "/my-skills", icon: Building2, tone: "#3d8bfd" },
  { key: "governance.knowledge", label: "知识治理", description: "知识库、规则与文档", route: "/library", icon: BookOpen, tone: "#8b5cf6" },
];

function toShelfItems(entries: ProductCapabilityEntry[], group: { id: string; entryIds: string[] }): ShelfItem[] {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const ordered = group.entryIds
    .map((id) => byId.get(id))
    .filter((entry): entry is ProductCapabilityEntry => Boolean(entry));
  const orderedIds = new Set(ordered.map((entry) => entry.id));
  // Anything newly routed into this group still renders instead of silently
  // disappearing because it is missing from the frozen order above.
  const remaining = entries.filter((entry) => (
    !orderedIds.has(entry.id) && (entry.managementGroup ?? entry.ownerDomain) === group.id
  ));
  return [...ordered, ...remaining].map((entry) => ({
    key: entry.id,
    label: entry.label,
    description: entry.description,
    route: entry.route,
    icon: ENTRY_ICONS[entry.id] ?? Settings,
    tone: ENTRY_TONES[entry.id] ?? DEFAULT_TONE,
  }));
}

function ShelfSection({ title, items }: { title: string; items: ShelfItem[] }) {
  if (items.length === 0) return null;
  return (
    <section aria-label={title} data-management-section={title} className="mgmt-section">
      {/* 分组标题照参考稿：**3px 蓝色竖条 + 粗体标题**，后面不再有那条横线。
          （用户口径 2026-09-28："我现在要改管理中心页面，参考 GPT 给我生成的 UI"。）
          注意仍然**不给条目加卡片/描边/箭头** —— 这是上游契约
          （ManagementCenterSections.dom.test.tsx 的 "no card, no arrow"），已确认保留。 */}
      <div className="flex items-center gap-[10px]">
        <span aria-hidden="true" className="h-[18px] w-[4px] shrink-0 rounded-[2px] bg-[#1677ff]" />
        {/* 用户口径（2026-09-28）："二级标题（比如人员与权限）字号加大、下间距加大" ——
            15px → 17px，蓝条 16px → 18px 保持比例；
            随后又要求"二级标题下间距缩小一点" —— 28px → 24px。 */}
        <h2 className="shrink-0 text-[17px] font-extrabold leading-[1.3] text-[#132d61]">{title}</h2>
      </div>
      <div className="mt-[24px] grid grid-cols-1 gap-x-[32px] gap-y-[30px] sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.key}
              href={item.route}
              data-management-entry={item.key}
              className="group -mx-[12px] -my-[10px] flex items-center gap-[12px] rounded-[14px] bg-white px-[12px] py-[10px] shadow-[0_4px_14px_rgba(41,83,140,0.12)] transition-colors hover:bg-[#f2f8ff]"
            >
              <span
                aria-hidden="true"
                className="grid size-[48px] shrink-0 place-items-center rounded-[14px] text-white"
                style={{ backgroundColor: item.tone }}
              >
                <Icon className="size-[22px]" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[15px] font-semibold leading-[1.35] text-[#1e427c] transition-colors group-hover:text-[#1677ff]">{item.label}</span>
                <span className="mt-[3px] line-clamp-2 text-[12px] leading-[1.5] text-[#7b8eab]">{item.description}</span>
              </span>
              {/* 右侧箭头：用户口径（2026-09-28）"你看下原UI图，功能后面有个箭头可以加吗？" → 只加箭头；
                  中途试过隐藏一版，用户看完选择"把箭头恢复吧"，所以这里恢复原样。
                  2026-10-13 用户口径："把管理中心页面卡片的箭头图标，换成我的工作台卡片箭头图标" →
                  随后明确"连外圈一起照工作台那版" —— 所以整颗箭头徽标逐字照工作台那张卡
                  （workbench/page.tsx 的 WorkbenchFeatureCard）：28px 圆 + 浅蓝底 #F1F6FD +
                  灰箭头 #9FB0C9 + hover 变 #E4EEFB/#2878e9，`›` 是 ChevronRight(size-[17px])。
                  2026-09-28 按参考图定的那版（36px 白底圆 + 柔阴影 + 加粗蓝色 `→`）就此替换；
                  卡片的 Link 已经带 `group`，所以 group-hover 这两个色照样生效。
                  代价：dom.test.tsx 里原来"禁 chevron"那条断言按这次口径放开（见那里的注释）。 */}
              <span
                aria-hidden="true"
                className="grid size-[28px] shrink-0 place-items-center rounded-full bg-[#F1F6FD] text-[#9FB0C9] transition-colors group-hover:bg-[#E4EEFB] group-hover:text-[#2878e9]"
              >
                <ChevronRight className="size-[17px]" />
              </span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}

export function ManagementCenterSections({ capabilities }: { capabilities: ProductCapabilityEntry[] }) {
  return (
    <div className="space-y-12 lg:space-y-14">
      {REGISTRY_GROUPS.map((group) => (
        <ShelfSection key={group.id} title={group.title} items={toShelfItems(capabilities, group)} />
      ))}
      <ShelfSection title="业务治理" items={BUSINESS_GOVERNANCE} />
    </div>
  );
}
