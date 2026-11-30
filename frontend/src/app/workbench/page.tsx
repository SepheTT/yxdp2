"use client";

/**
 * 工作台（药师工作台）—— 用户口径 2026-10-02：
 *   "工作台新建一个页面，点工作台就跳到一个新的链接；页面目前就一个功能：病例管理，
 *    点病例管理跳到现在那个病例页面。左边放功能（先放一个病例，后面会放其他功能），
 *    右边起统计作用（先只放一个病例的统计，后面也会放很多，要预留出口）。"
 *
 * 结构（桌面两栏 / 窄屏上下叠）：
 *   ① 横幅：标题 + 副标题 + 插画（沿用能力库那套横幅底图与配色，保持全站一致）
 *   ② 左栏「功能入口」：卡片网格（auto-fill），加功能 = 往 WORKBENCH_FEATURES 里加一条
 *   ③ 右栏「统计」：卡片列（sticky），加统计面板 = 往下面多放一张 <StatPanel/>
 *   两栏末尾各留一个虚线占位块，明确"还会长东西"，避免后续加卡片时还要改布局。
 *
 * 数据：统计数字全部来自真实接口（patient-records 的 versions / encounters 分页 total），
 * 用 limit=1 只要 total，不拉数据；取不到就显示 "—"，不编数字。
 */
import { useEffect, useState } from "react";
import Link from "next/link";
import { BarChart3, BookOpen, ChevronRight, ClipboardCheck, ClipboardList, Clock, FolderOpen, Layers, ListChecks, Stethoscope, Users } from "lucide-react";

import { Main } from "@/components/layout/main";
import { isHidden } from "@/config/uiVisibility";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";
import { useAuth } from "@/lib/auth-context";
import {
  getFeatureFlagsResult,
  listPatientRecordEncounters,
  listPatientRecordVersions,
} from "@/lib/api";
import {
  canAccessProductCapability,
  getProductCapability,
  type ProductCapabilityEntry,
  type ProductRole,
} from "@/lib/product-capabilities";

/** 功能入口。加新功能：在这里加一条即可（卡片网格会自动排布）。 */
type WorkbenchFeature = {
  key: string;
  title: string;
  description: string;
  href: string;
  icon: React.ElementType;
  /** 图标底：深色渐变 + 白色字形（与能力库卡片同一套口径）。 */
  gradient: string;
  /** 来自能力登记表的卡片：文案、路径、准入判断都以登记表为准（见 visibleFeatures）。 */
  capability?: ProductCapabilityEntry;
  /** 跟随平台功能开关的卡片：开关**明确为 false** 才隐藏（见 visibleFeatures / visibleSystemApps）。 */
  flag?: "scheduler" | "skill_studio" | "skill_market";
};

/**
 * 用户口径（2026-10-08）："上游是不是新建了一个用药写法词库页面？假如有的话，在工作台我的
 * 应用内加上" —— 上游确有该页面（`frontend/src/app/(admin)/vocabulary/page.tsx`，
 * 随 2026-10 合并进来；登记表条目 `knowledge_admin.vocabulary`），本地侧此前只在侧边栏
 * 定义过入口（`layout/sidebar-data.ts:95` 的 VOCABULARY_ITEM）。
 *
 * 文案/路径直接取登记表，避免两处各写一份；显示与否复用登记表的同一条准入判断
 * （`canAccessProductCapability` 内部对 `knowledge_admin.vocabulary` 有专门分支：仅 admin
 * 或获授权的审核药师，且排除 chat_first 用户）——否则没权限的人点进来会被 AuthGuard 弹回
 * 首页，白点一下。想撤掉这张卡：删掉下面 `...(VOCABULARY_CAPABILITY ? [...] : [])` 一段即可。
 */
const VOCABULARY_CAPABILITY = getProductCapability("knowledge_admin.vocabulary");
const MEDCASES_CAPABILITY = getProductCapability("patient_records.medcases");
const AGENT_GROUPS_CAPABILITY = getProductCapability("patient_records.agent_groups");
const BATCH_JOBS_CAPABILITY = getProductCapability("patient_records.batch_jobs");
const PHARMACIST_WORKBENCH_CAPABILITY = getProductCapability("home.pharmacist_workbench");
const TASK_CENTER_CAPABILITY = getProductCapability("home.task_center");

const WORKBENCH_FEATURES: WorkbenchFeature[] = [
  {
    key: "patient-records",
    // 用户口径（2026-10-02）："病例管理改成病例中心"，副标题"查看自己上传的病历"。
    title: "病例中心",
    description: "查看自己上传的病历",
    href: "/patient-records",
    icon: FolderOpen,
    gradient: "linear-gradient(135deg,#4d93f8,#3072f0)",
  },
  ...(MEDCASES_CAPABILITY
    ? [{
        key: MEDCASES_CAPABILITY.id,
        title: MEDCASES_CAPABILITY.label,
        description: MEDCASES_CAPABILITY.description,
        href: MEDCASES_CAPABILITY.route,
        icon: ClipboardList,
        gradient: "linear-gradient(135deg,#20c6b2,#10a697)",
        capability: MEDCASES_CAPABILITY,
      }]
    : []),
  ...(AGENT_GROUPS_CAPABILITY
    ? [{
        key: AGENT_GROUPS_CAPABILITY.id,
        title: AGENT_GROUPS_CAPABILITY.label,
        description: AGENT_GROUPS_CAPABILITY.description,
        href: AGENT_GROUPS_CAPABILITY.route,
        icon: Users,
        gradient: "linear-gradient(135deg,#ffa94d,#f08c00)",
        capability: AGENT_GROUPS_CAPABILITY,
      }]
    : []),
  ...(BATCH_JOBS_CAPABILITY
    ? [{
        key: BATCH_JOBS_CAPABILITY.id,
        title: BATCH_JOBS_CAPABILITY.label,
        description: BATCH_JOBS_CAPABILITY.description,
        href: BATCH_JOBS_CAPABILITY.route,
        icon: ListChecks,
        gradient: "linear-gradient(135deg,#748ffc,#4c6ef5)",
        capability: BATCH_JOBS_CAPABILITY,
      }]
    : []),
  ...(PHARMACIST_WORKBENCH_CAPABILITY
    ? [{
        key: PHARMACIST_WORKBENCH_CAPABILITY.id,
        title: PHARMACIST_WORKBENCH_CAPABILITY.label,
        description: PHARMACIST_WORKBENCH_CAPABILITY.description,
        href: PHARMACIST_WORKBENCH_CAPABILITY.route,
        icon: Stethoscope,
        gradient: "linear-gradient(135deg,#38d9a9,#0ca678)",
        capability: PHARMACIST_WORKBENCH_CAPABILITY,
      }]
    : []),
  ...(TASK_CENTER_CAPABILITY
    ? [{
        key: TASK_CENTER_CAPABILITY.id,
        title: TASK_CENTER_CAPABILITY.label,
        description: TASK_CENTER_CAPABILITY.description,
        href: TASK_CENTER_CAPABILITY.route,
        icon: ClipboardCheck,
        gradient: "linear-gradient(135deg,#ffd43b,#f59f00)",
        capability: TASK_CENTER_CAPABILITY,
      }]
    : []),
  ...(VOCABULARY_CAPABILITY && !isHidden("vocabulary")
    ? [{
        key: VOCABULARY_CAPABILITY.id,
        title: VOCABULARY_CAPABILITY.label,
        description: VOCABULARY_CAPABILITY.description,
        href: VOCABULARY_CAPABILITY.route,
        // 图标与侧边栏那条入口一致；底色取能力库那套 avatar 色板里的紫色（蓝已被病例中心占用）。
        icon: BookOpen,
        gradient: "linear-gradient(135deg,#b46cf9,#9d44f0)",
        capability: VOCABULARY_CAPABILITY,
      }]
    : []),
];

/**
 * 系统应用：平台自带的功能入口。
 * 用户口径（2026-10-13）："工作台，我的应用下方，再加一个系统应用模块，定时任务、运行记录，
 * 链接从新建会话页的定时任务、运行记录取" —— 两条路径逐字取新建会话页那排快捷标签
 * （`components/chat/NewTaskComposer.tsx` 的 QUICK_CHIPS）：定时任务 `/scheduled-tasks`、
 * 运行记录 `/skill-runs`。
 *
 * 这里给「定时任务」挂上 `flag: "scheduler"`（用户口径 2026-10-13："跟开关一起隐藏吧"）——
 * 与新建会话页那条标签同一条判断（见下面 visibleSystemApps）。
 * 「运行记录」不挂开关：新建会话页那条本来就不跟开关（它也没有对应开关），
 * 移动端底部栏同样无条件列着它。 */
const WORKBENCH_SYSTEM_APPS: WorkbenchFeature[] = [
  {
    key: "scheduled-tasks",
    title: "定时任务",
    description: "按计划自动执行已发布的能力",
    href: "/scheduled-tasks",
    icon: Clock,
    flag: "scheduler",
    // 底色取本页统计卡那套青绿渐变（与「就诊记录」同一支），与我的应用那两张区分开。
    gradient: "linear-gradient(135deg,#20c6b2,#10a697)",
  },
  {
    key: "skill-runs",
    title: "运行记录",
    description: "查看每次执行的过程与结果",
    href: "/skill-runs",
    icon: BarChart3,
    gradient: "linear-gradient(135deg,#fca658,#fa8229)",
  },
];

/** 应用卡（「我的应用」与「系统应用」共用一套外观，改样式只改这里）。 */
function WorkbenchFeatureCard({ feature }: { feature: WorkbenchFeature }) {
  const Icon = feature.icon;
  return (
    <Link
      href={feature.href}
      className="wb-feature group flex min-h-[88px] items-center gap-[14px] rounded-[16px] border border-[#E9F0F9] bg-white px-[16px] py-[14px] !shadow-[0_2px_8px_rgba(41,83,140,0.06)] transition-[transform,box-shadow,border-color] duration-200 hover:-translate-y-[2px] hover:border-[#D7E5F7] hover:!shadow-[0_8px_20px_-8px_rgba(41,83,140,0.22)]"
      data-testid={`workbench-feature-${feature.key}`}
    >
      <span
        className="grid size-[52px] shrink-0 place-items-center rounded-[15px]"
        style={{ background: feature.gradient }}
        aria-hidden="true"
      >
        <Icon className="size-[26px] text-white" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[17px] font-bold leading-[1.35] text-[#10244A]">{feature.title}</span>
        {/* 这里原本是 `line-clamp-1 block`：`block` 会把 line-clamp-1 的
            display:-webkit-box 覆盖掉（实测计算值 display=block、webkitLineClamp=1、
            overflow=hidden），截断失效。2026-10-08 加「用药写法词库」卡片时暴露：
            该描述 24 字被排成 3 行（59px），整行卡片由设计的 88px 被拉到 116px。
            去掉 `block` 后恢复单行 + 省略号；病例中心那条描述只有一行，不受影响。 */}
        <span className="mt-[4px] line-clamp-1 text-[14px] leading-[1.4] text-[#7B8EAB]">
          {feature.description}
        </span>
      </span>
      {/* 右端圆形箭头按钮（参考图同款）：小圆 + › */}
      <span className="grid size-[28px] shrink-0 place-items-center rounded-full bg-[#F1F6FD] text-[#9FB0C9] transition-colors group-hover:bg-[#E4EEFB] group-hover:text-[#2878e9]">
        <ChevronRight className="size-[17px]" aria-hidden="true" />
      </span>
    </Link>
  );
}

type StatRow = {
  key: string;
  label: string;
  hint: string;
  gradient: string;
  icon: React.ElementType;
  value: number | null;
};

export default function WorkbenchPage(): JSX.Element {
  const { user } = useAuth();
  const [stats, setStats] = useState<Record<string, number | null>>({
    versions: null,
    encounters: null,
    voided: null,
  });
  const [loadFailed, setLoadFailed] = useState(false);
  /** 功能开关（只为「系统应用」里挂了 flag 的卡片服务）。null = 还没读到，见 visibleSystemApps。 */
  const [flags, setFlags] = useState<{ scheduler?: boolean; skill_studio?: boolean; skill_market?: boolean } | null>(null);

  useEffect(() => {
    void getFeatureFlagsResult()
      .then((result) =>
        setFlags({
          scheduler: result.flags.scheduler,
          skill_studio: result.flags.skill_studio,
          skill_market: result.flags.skill_market,
        }),
      )
      .catch(() => setFlags(null));
  }, []);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        // limit=1：只需要分页里的 total，不拉明细
        const [versions, encounters, voided] = await Promise.all([
          listPatientRecordVersions("active", undefined, 1, 0),
          listPatientRecordEncounters("active", undefined, 1, 0),
          listPatientRecordEncounters("voided", undefined, 1, 0),
        ]);
        if (cancelled) return;
        setStats({
          versions: versions.total,
          encounters: encounters.total,
          voided: voided.total,
        });
      } catch {
        if (!cancelled) setLoadFailed(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  /**
   * 登记表来源的卡片（目前只有「用药写法词库」）按登记表准入判断显示。
   * 登录态还没到时先不显示：AuthGuard 也是拿同一条判断决定放不放行，早显示只会"闪一下又被弹走"。
   */
  const visibleFeatures = WORKBENCH_FEATURES.filter((feature) => {
    if (!feature.capability) return true;
    if (!user) return false;
    return canAccessProductCapability(feature.capability, {
      role: user.role as ProductRole,
      accessProfile: user.access_profile,
      isDepartmentHead: user.is_department_head,
      isClinicalReviewer: user.is_clinical_reviewer,
    });
  });

  /**
   * 系统应用：与新建会话页那排快捷标签**同一条开关口径**（NewTaskComposer 的 visibleChips，
   * 表达式逐字一致）：`flags[flag] === false` 才隐藏。
   * `getFeatureFlagsResult()` 读失败时按平台策略回落到"上次已知值 / 安全默认值"
   * （`feature-flag-policies.ts`：scheduler 的 safeDefault=false），所以那种情况下这张卡
   * 会和新建会话页那条标签**一起**隐藏 —— 两边同源，不会一边显示一边不显示。
   * 运行记录没有开关，恒显示。
   */
  const visibleSystemApps = WORKBENCH_SYSTEM_APPS.filter((feature) => {
    if (feature.flag && flags && flags[feature.flag] === false) return false;
    return true;
  });

  const patientRows: StatRow[] = [
    {
      key: "versions",
      label: "病例总数",
      hint: "当前有效的病例版本",
      gradient: "linear-gradient(135deg,#4d93f8,#3072f0)",
      icon: ClipboardList,
      value: stats.versions,
    },
    {
      key: "encounters",
      label: "就诊记录",
      hint: "有效就诊次数",
      gradient: "linear-gradient(135deg,#20c6b2,#10a697)",
      icon: Layers,
      value: stats.encounters,
    },
    {
      key: "voided",
      label: "已作废",
      hint: "作废的就诊记录",
      gradient: "linear-gradient(135deg,#fca658,#fa8229)",
      icon: ClipboardList,
      value: stats.voided,
    },
  ];

  return (
    <Main className="relative !px-[24px] !pb-[64px] sm:!px-[40px] lg:!px-[48px]">
      {/* 手机端「打开产品导航」按钮。
          用户口径（2026-10-15）："手机模式下没有展开侧边栏的那个图标呀，就是工作台"。
          根因：这一页没有渲染 `Header` 顶栏（`header.tsx` 里那个 `md:hidden` 的 SidebarTrigger
          就在顶栏里），而 /workbench 没像 /chat、/library、/platform-config、能力库页那样
          自己补一颗 —— 手机端于是没有任何入口能打开侧边栏（底部主导航只有 4 项）。
          用全站唯一实现 `ProductMobileNavTrigger`（标准写在该文件里：40×40 / 圆角 10 /
          图标 26px / `bare` = 不带底色）；这四个没顶栏的页面用的都是 `bare`，
          这里保持一致。放在**正常流**里、横幅上方，而不是像那几页那样绝对定位浮在头部装饰上：
          工作台的头部是一张有圆角的横幅卡片（不是通栏 hero），浮上去会压住卡片左上角。 */}
      <div className="mb-[10px] flex md:hidden">
        <ProductMobileNavTrigger bare />
      </div>
      {/* 版面照原 UI（用户口径 2026-10-02："去看一下 UI 图，banner 图的宽度是占满的吗？"）：
          **横幅不是通栏** —— 它只占**左栏**（与下面「功能入口」同宽同左边界），
          右边那一列（统计）**从顶部起就与横幅并排**。
          用户口径（2026-10-15）："统计板块应该放在 banner 图下方" —— 手机端单列时
          统计要**紧跟横幅**（横幅 → 统计 → 我的应用 → 系统应用），所以 DOM 顺序按手机排：
          横幅 / 统计 / 应用；桌面端再显式摆回两栏（横幅左上、统计右栏跨两行、应用左下）。
          这样两种视口各自的阅读顺序都对，且桌面几何与改动前完全一致。 */}
      {/* Main 自带 `[&>*+*]:mt-6`：这层网格现在是第二个子节点，会被自动加上 21px 上边距
          （手机上还要再加上上面那颗按钮的 10px）。桌面端因此会被整体推下去 → 用 `!mt-0` 抵消，
          间距全部由这层网格自己的 gap 控制，桌面几何与改动前一致。 */}
      <div className="!mt-0 grid w-full grid-cols-1 gap-[20px] lg:grid-cols-[minmax(0,2.6fr)_minmax(0,1fr)]">
      <div className="min-w-0 lg:col-start-1 lg:row-start-1">
      {/* ① 横幅：一张带圆角、有边距的卡片（不是通栏铺满）。
          图用**不带字**的那版（2125×740），标题/副标题由这里用 HTML 渲染上去
          （好处：改文案不用重出图）。换图 = 覆盖
          `frontend/public/banners/workbench-hero.png`。
          卡片比例按原设计量出来的 ≈3.7:1（比源图 2.87:1 更宽），所以用 cover
          竖向裁掉一些上下波带，插画（在右侧）与左侧留白都不受影响。 */}
      {/* 手机端（<sm）横幅单独给一个更高的比例：
          用户口径（2026-10-15）："手机模式下工作台顶部 banner 图太挤了，文字太挤了"。
          原来 sm 以下也按 1044/283 算（390 宽视口实测横幅只有 342×92.7），
          标题 28px + 副标题 14px 两行正好把 92.7px 塞满 → 上下没有留白，副标题还会折行。
          改成 12/5（≈2.4:1，实测 342×142.5）后文字块只占约一半高度，留白回来了；
          sm 及以上仍用原比例（1440 视口实测 790.1×214.2，与改动前一致）。 */}
      <section
        aria-label="我的工作台横幅"
        className="relative aspect-[12/5] w-full overflow-hidden rounded-[20px] bg-center bg-cover bg-no-repeat sm:aspect-[1044/283]"
        style={{
          backgroundImage: "url(/banners/workbench-hero.png)",
        }}
      >
        {/* 底色对齐能力库横幅（用户口径 2026-10-02："工作台的背景取技能库的背景颜色"）。
            实测两张图的底色差异：能力库横幅左侧空白 rgb(253,253,254)（近白）、
            我们这张原图是 rgb(254,239,236)（偏粉）。所以把能力库那两层原样盖上来：
              ① 白渐隐（左浓右淡，保住右侧插画）
              ② 蓝色罩 linear-gradient(180deg,#c8daf5,#e8f0fa 50%,#fff) @ 0.18
            数值与 CapabilityLibraryHero 里的逐字一致，两页底色就是同一个观感。 */}
        <div
          aria-hidden="true"
          className="absolute inset-0"
          style={{
            backgroundImage:
              "linear-gradient(90deg, rgba(255,255,255,0.96) 0%, rgba(255,255,255,0.84) 36%, rgba(255,255,255,0.24) 68%, rgba(255,255,255,0.04) 100%)",
          }}
        />
        <div
          aria-hidden="true"
          className="absolute inset-0"
          style={{
            background: "linear-gradient(180deg, #c8daf5 0%, #e8f0fa 50%, #ffffff 100%)",
            opacity: 0.18,
          }}
        />
        {/* 第三层：左下角补一点底色（用户口径 2026-10-05："Banner 图左下侧部分有点浅"）。
            实测（Playwright 截图像素采样，横幅元素 860×233）：
              左下角 (0.03,0.85)=(253,252,253)、(0.10,0.88)=(254,251,252) —— 整条横幅最白的地方；
              中左 (0.03,0.55)=(251,251,253)；左上 (0.03,0.30)=(249,249,252)。
            原因：原图那一角本身就是近白 (253,254,254)，再被上面那层左侧白渐隐（0.96→0.84）压到纯白，
            而中左还留着淡粉，于是左下看着"浅、发白"。
            做法：以左下角为锚点、向右上淡出（20deg 顺着原图那条斜向波带），把原图那一角本来的粉调
            补回来（约压深 10 级），不动右侧插画、也不动左侧中部的观感。
            改值/删除：这一层就是唯一的多余叠加，整块删掉即回到 2026-10-05 之前的样子。 */}
        <div
          aria-hidden="true"
          className="absolute inset-0"
          style={{
            background:
              "linear-gradient(20deg, rgba(255,214,214,0.30) 0%, rgba(255,214,214,0.12) 26%, rgba(255,214,214,0) 52%)",
          }}
        />
        <div className="wb-hero-inner absolute inset-0 z-10 flex flex-col justify-center px-[28px] sm:px-[32px] lg:px-[40px]">
          {/* 字号/颜色按 UI 参考图像素测量对齐（2026-10-02），随后按用户口径再收一档：
              "标题和副标题字号小一点儿，它们之间的间距也小一点，整个图再宽一点儿" ——
              标题 44→40px、副标题 22→18px、间距 16→10px；横幅宽度靠上面两栏比例 2.6:1
              与页面左右内边距 64→48px 一起放（横幅宽 = 左栏宽，和「我的应用」对齐）。 */}
          {/* 字号：手机端再收一档（24/13，见上方横幅比例注释），sm 及以上维持原值
              （40/18，与 2026-10-02 量出来的 UI 参考图一致）。 */}
          <h1
            className="text-[24px] font-bold leading-tight sm:text-[40px]"
            style={{ color: "#334155" }}
          >
            我的工作台
          </h1>
          <p
            className="mt-[4px] text-[13px] leading-snug sm:mt-[10px] sm:text-[18px] sm:leading-relaxed"
            style={{ color: "#456292" }}
          >
            支持病历上传、智能管理，快速查阅与分析
          </p>
        </div>
      </section>
      </div>

        {/* 统计：手机端这里就是「横幅下方」的位置（DOM 顺序：横幅 → 统计 → 应用）；
            桌面端靠 lg:col-start-2 / lg:row-span-2 回到右栏顶部，与横幅**顶部对齐**。
            用户口径（2026-10-02）："统计概览 这几个字删了" —— 去掉栏目标题，
            直接以「病例概览」卡片开头（栏目标题只留给读屏：aside 上的 aria-label）；
            同日："10月3日星期六 去了" —— 卡片头部右侧那个日期也去掉。 */}
        <aside aria-label="统计" className="min-w-0 lg:col-start-2 lg:row-start-1 lg:row-span-2">
          <StatPanel title="病例概览" rows={patientRows} failed={loadFailed} />
        </aside>

        <div className="min-w-0 lg:col-start-1 lg:row-start-2">

        {/* 左栏下半：应用/功能入口。
            2026-10-02 按参考图逐项对齐：标题「我的应用」18px 粗体；卡片每行 3 张、
            高 ≈72px（副标题单行）、内边距 12px、图标块 44、右端**圆形箭头按钮**；
            「更多」也做成同款卡片（灰色加号块 + 灰字），不再用虚线空框。 */}
        <section aria-label="我的应用" className="min-w-0">
          <h2 className="mb-[14px] text-[18px] font-bold text-[#10244A]">我的应用</h2>
          <div className="grid grid-cols-1 gap-[14px] sm:grid-cols-2 xl:grid-cols-3">
            {visibleFeatures.map((feature) => (
              <WorkbenchFeatureCard key={feature.key} feature={feature} />
            ))}
          </div>
        </section>

        {/* 系统应用：用户口径（2026-10-13）"工作台，我的应用下方，再加一个系统应用模块"
            —— 定时任务 / 运行记录，链接与新建会话页那排快捷标签一致（见 WORKBENCH_SYSTEM_APPS）。
            外观与「我的应用」同一套卡片（共用 WorkbenchFeatureCard），只是分一组、不加虚线占位位。
            两张卡都被开关挡掉时整组不渲染（现在只有「定时任务」挂开关，所以只剩运行记录时这组还在）。 */}
        {visibleSystemApps.length ? (
          <section aria-label="系统应用" className="mt-[20px] min-w-0">
            <h2 className="mb-[14px] text-[18px] font-bold text-[#10244A]">系统应用</h2>
            <div className="grid grid-cols-1 gap-[14px] sm:grid-cols-2 xl:grid-cols-3">
              {visibleSystemApps.map((feature) => (
                <WorkbenchFeatureCard key={feature.key} feature={feature} />
              ))}
            </div>
          </section>
        ) : null}
        </div>
      </div>
    </Main>
  );
}

function StatPanel({
  title,
  rows,
  failed,
}: {
  title: string;
  rows: StatRow[];
  failed?: boolean;
}) {
  return (
    <div className="wb-panel rounded-[16px] border border-[#E9F0F9] bg-white px-[16px] py-[16px] !shadow-[0_2px_8px_rgba(41,83,140,0.06)]">
      {/* 卡片头：只有标题（右侧的日期已按用户口径去掉） */}
      <div className="mb-[14px]">
        <h3 className="text-[16px] font-bold text-[#10244A]">{title}</h3>
      </div>
      {/* 行的排法照参考图：**图标 → 数字 → 文字**（不是"文字在左、数字右对齐"）。
          图标块 40×40、数字 24px 粗体、文字 14px 单行灰。 */}
      <ul className="space-y-[14px]">
        {rows.map((row) => {
          const Icon = row.icon;
          return (
            <li key={row.key} className="flex items-center gap-[16px]" title={row.hint}>
              <span
                className="grid size-[40px] shrink-0 place-items-center rounded-[12px]"
                style={{ background: row.gradient }}
                aria-hidden="true"
              >
                <Icon className="size-[20px] text-white" />
              </span>
              <span
                className="shrink-0 text-[24px] font-bold leading-none text-[#10244A]"
                title={failed ? "统计接口暂不可用" : undefined}
              >
                {row.value === null ? "—" : row.value}
              </span>
              <span className="min-w-0 flex-1 text-[14px] text-[#7B8EAB]">{row.label}</span>
            </li>
          );
        })}
      </ul>
      {failed ? (
        <p className="mt-[12px] text-[12px] text-[#c98a00]">统计暂时取不到（接口不可用），刷新重试。</p>
      ) : null}
    </div>
  );
}
