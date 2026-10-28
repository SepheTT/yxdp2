"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { getManagementCapabilities } from "@/lib/product-capabilities";
import { Main } from "@/components/layout/main";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";
import { PendingEncounterTrials } from "@/components/skills/PendingEncounterTrials";
import { ManagementCenterSections } from "./ManagementCenterSections";

export default function PlatformConfigPage() {
  const { user } = useAuth();
  const router = useRouter();

  // Guard: only admin can access
  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  if (!user || user.role !== "admin") {
    return null;
  }

  // Capability and knowledge professional entries live in their own
  // workspaces now, so this directory no longer depends on any feature flag.
  const capabilities = getManagementCapabilities({ role: "admin", accessProfile: "standard" });

  return (
    <>
      {/* 用户口径（2026-09-28）："管理中心顶部栏去掉" —— 整条 Header 顶栏已删除
          （它同时承载侧栏收起按钮、新建任务、搜索），标题改到内容区顶部，
          数值照参考稿：大标题 + 灰色副标题。
          副作用（用户已确认接受）：这一页没有侧栏收起按钮，也没有新建任务/搜索入口；
          手机端因此没有"打开产品导航"按钮，需要时用 ProductMobileNavTrigger 补回。 */}
      {/* 左右间距：用户口径（2026-09-28）"整个页面左右间距加大" —— Main 自带 `px-4 md:px-6 xl:px-8`
          （本机 14px 根字号下等于 14/21/28px），这里覆盖成 32/48px。
          底部留白：同一条指令系列的"整个页面底部的下间距留出一块空白" —— 覆盖 Main 自带的
          `py-6`（21px）为 88px。
          背景那两层用的是负偏移，必须跟着改成同样的值，否则贴不到页面边缘。 */}
      <Main className="relative !px-[32px] !pb-[88px] sm:!px-[48px]">
        {/* 手机端「打开产品导航」按钮。用户口径（2026-09-28）："手机模式下，加展开图标，
            和新建会话一样的展开图标就行" —— 就是全站唯一实现 ProductMobileNavTrigger，
            写法与 /chat（chat/layout.tsx:108-113）和能力库页（CapabilityLibraryPage.tsx:497-499）
            完全一致：绝对定位 left:12 / top:10、`bare` 无底色、md 以下才显示。
            这也补回了删掉顶栏后"手机端没有任何入口能打开导航"的死路。
            因为按钮浮在左上角，标题块在手机端要往下让出空间（下面那个 mt-[40px]）。 */}
        <div className="absolute left-[12px] top-[10px] z-30 md:hidden">
          <ProductMobileNavTrigger bare />
        </div>
        {/* 背景装饰。用户口径（2026-09-28）："另外管理中心之前参考的 html，能不能把背景图拿过来"。
            实情：你发的那几份 HTML 草稿（index.html / index_optimized.html / 全院用药AI助手_*.html）
            里的背景全是 CSS 渐变，没有任何图片文件；管理中心那份参考是今天发的那张 PNG，
            装饰是**画在图片里**的。所以这里是从那张参考图里裁出来的右上角装饰
            （733×242，存 frontend/public/banners/mgmt-center-hero.png），
            用 radial 遮罩把左/下边缘羽化掉，避免出现一张生硬的矩形图；
            位置贴页面右上角（用负偏移吃掉 Main 自身的内边距），窄屏不显示。
            纯装饰：aria-hidden + pointer-events-none，不参与布局与可访问性树。 */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -top-[21px] -right-[48px] -left-[48px] hidden h-[300px] overflow-hidden lg:block"
        >
          <div
            className="absolute inset-0"
            style={{
              background: "linear-gradient(102deg, #f6fafe 0%, #f1f8fe 34%, #eaf4fe 66%, #e3f0fe 100%)",
              WebkitMaskImage: "linear-gradient(to bottom, #000 0%, rgba(0,0,0,0.72) 52%, transparent 100%)",
              maskImage: "linear-gradient(to bottom, #000 0%, rgba(0,0,0,0.72) 52%, transparent 100%)",
            }}
          />
          <img
            src="/banners/mgmt-center-hero.png"
            alt=""
            className="absolute top-0 right-0 w-[660px] max-w-[64%] select-none"
            style={{
              WebkitMaskImage: "radial-gradient(122% 122% at 100% 0%, #000 40%, rgba(0,0,0,0.55) 66%, transparent 88%)",
              maskImage: "radial-gradient(122% 122% at 100% 0%, #000 40%, rgba(0,0,0,0.55) 66%, transparent 88%)",
            }}
          />
        </div>
        {/* 用户口径（2026-09-28）："管理中心 / 组织、平台与运行管理 这两个字号加大，上下间距加大" ——
            标题 28 → 32px、副标题 14 → 16px；两者之间 6 → 8px；
            整块的上/下留白也加大：上 6px、下 24 → 34px。 */}
        {/* `!` 是必须的：Main 自带 `[&>*+*]:mt-6`（21px），那条任意变体选择器在样式表里排在
            `mt-[40px]` 之后，会把手机端给展开按钮让出的 40px 压回 21px（实测标题上沿 42px、
            和 40×40+top10 的按钮重叠）。 */}
        <div className="mgmt-title relative z-10 !mt-[40px] mb-[34px] md:!mt-[6px]">
          <h1 className="text-[32px] font-bold leading-[1.2] text-[#102b62]">管理中心</h1>
          <p className="mt-[8px] text-[16px] leading-[1.4] text-[#7b8eab]">组织、平台与运行管理</p>
        </div>
        {/* 内容层必须 relative + z-10：背景那层是定位元素，按绘制顺序会盖在静态内容之上，
            实测把「人员与权限」整组压成了灰字。 */}
        <div className="relative z-10">
          <ManagementCenterSections capabilities={capabilities} />
        </div>
        {/* 上游 a14073a5b 起在管理中心顶部展示"待处理的会诊试跑"：保留本地版布局，
            只把这块内容接进来。 */}
        <PendingEncounterTrials />
      </Main>
    </>
  );
}
