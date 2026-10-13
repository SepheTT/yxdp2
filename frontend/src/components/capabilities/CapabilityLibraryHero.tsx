"use client";

import { Search } from "lucide-react";
import type { FormEvent, ReactNode } from "react";

/**
 * 能力库顶部横幅 + 搜索。照药智云工作台那个开头抄的：
 * 参考实现 chocwell-yaozhiyun-platform/src/components/BannerCarousel.tsx:211-299。
 *
 * ⚠️ 尺寸/间距一律写成**字面 px**，不用 h-12 / text-base 这类 rem 档位：
 * 参考页根字号 16px，我们这边根字号是 14px，同一串 Tailwind 类会整体缩到 0.875 倍
 * （实测：参考页 h-12 = 48px，我们这边 = 42px，标题会小 4px、副标题小 2px），
 * 所以这里按参考页**实际渲染出来的像素值**写死，两边才是同一个大小。
 *
 * 参考页原值（蓝色主题，BannerCarousel.tsx:115-132 / 249-299）：
 *   · 高度 h-[360px] sm:h-[380px]，下边框 slate-100
 *   · 背景两层：① 宽幅图 + 左侧白渐隐（rgba .96/.84/.24/.04，36%/68%）；
 *              ② 蓝色主题罩 linear-gradient(180deg,#c8daf5,#e8f0fa 50%,#fff) @ 0.18
 *   · 内容区：顶部对齐，px-6/sm:px-12/lg:px-16（24/48/64px），pt-24/sm:pt-28（96/112px）
 *   · 标题 text-[34px] sm:text-[44px] / 700 / #2a3f5a / mb-3(12px)
 *   · 副标题 text-sm sm:text-base（14/16px）/ #6a7f9a / max-w-[620px]
 *
 * ❗**运行中的参考页与仓库源码不是同一版**（2026-09-26 用两张同为 1920×879 的截图逐像素量的）。
 *   两张截图同尺寸 ⇒ 同机同缩放（1.247，Windows 125%）。用"我们横幅 380px → 图上量到 474px"标定这个比例后：
 * 横幅高度：参考页实测 **≈417px**（用"插画色→页面底色"的过渡行定位：522px ÷ 1.25），所以取 **420px**。
 * 同时把内容上边距从 112px 提到 **128px**：参考页标题墨迹顶在 133.6 CSS，我们按 128 上边距算出来是
 * ≈139（差 5px），底部留白 108 vs 参考 103 —— 用户口径（2026-09-26）："比着原图，[420] 感觉高了……
 * [380] 又感觉矮了"，根子就是高度对了但内容没跟着往下走、底部空一大块。两处一起对齐后观感一致。
 * 想再调高度就改这一行的 sm:h-[...]，想调内容位置改 sm:pt-[...]。
 *     · 标题墨迹 56px → 44.9 CSS → **48px**（源码 44）
 *     · 副标题墨迹 20px → 16.0 CSS → **18px**（源码 16）
 *     · 胶囊高 68px → 54.5 CSS → **56px**（源码 48）；胶囊宽 ≈ 946px → **≈758 CSS → 760px**
 *       （源码里 form 是 max-w-720、外层容器 max-w-760；运行版看起来用的是外层那个 760）
 *   另外颜色量出来是 **#1e3a8a / #3b82f6**，即 themePalettes.expert（专家主题），不是 user 那套。
 *   所以这里一律按**运行中的参考页**取值，与它对齐。
 *   · 搜索：mt-8(32px) h-12(48px) max-w-[720px] rounded-full 白 90% + backdrop-blur，
 *          图标 16px，输入 14px，按钮 bg-primary px-4 py-1.5 text-xs（手机端隐藏按钮）
 *
 * 本地化差异（只这三处）：标题用本页自己的 title、副标题保留本页原文、搜索接本页 `q` 筛选
 * （参考页是跳智能体商店）；另外不做轮播（参考页 4 张 / 6s 一切），这里是单张静态。
 */
const BANNER_FONT = '"Noto Sans SC", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

export function CapabilityLibraryHero({
  title,
  description,
  query,
  onQueryChange,
  onSubmit,
  children,
  className,
}: {
  title: string;
  description: string;
  query: string;
  onQueryChange: (value: string) => void;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  /** 底部插槽：页面把「工具栏」（类型切换 + 页面级动作）放进这里 ——
      用户口径（2026-09-27）："人家的参考 UI 里面那个切换的工具栏明明是在背景图上面的，
      到你这儿就变到背景图下面去了"。所以工具栏压在横幅内部靠底，不再是横幅下面独立一行。 */
  children?: ReactNode;
  /** 附加类名（页面用它挂进场动画 .caplib-hero，见 chat-hero.css）。 */
  className?: string;
}) {
  return (
    /* shrink-0 必须留着：壳层内容区是 flex column（sidebar.tsx 的 SidebarInset），
       横幅作为 flex item 默认 flex-shrink:1 会被整页内容挤扁 —— 实测 340px 被压到 18px。
       高度用 min-h + flex：桌面固定 380（与参考页一致），手机端内容+工具栏放不下时让它自己长高，
       否则 overflow-hidden 会把工具栏按钮裁掉。 */
    <div className={`relative isolate flex min-h-[390px] shrink-0 flex-col overflow-hidden border-b border-[#f1f5f9] sm:h-[340px] sm:min-h-[340px]${className ? ` ${className}` : ""}`}>
      {/* 第一层：宽幅背景图 + 左侧白渐隐 */}
      <div
        aria-hidden="true"
        className="absolute inset-0"
        style={{
          backgroundImage: [
            "linear-gradient(90deg, rgba(255,255,255,0.96) 0%, rgba(255,255,255,0.84) 36%, rgba(255,255,255,0.24) 68%, rgba(255,255,255,0.04) 100%)",
            "url(/banners/home-hero-ai-pharmacy-20260505.png)",
          ].join(", "),
          /* 背景图尺寸：参考页写的是 cover，但 cover 是按**元素宽度**缩放的 ——
             我们的内容列比参考页宽约 6%（我们的侧栏 231px vs 它 162px），同一张图在我们这里
             就会被放大 6%、上下多裁 6%（用户口径："那个背景图片尺寸好像也不劲儿"）。
             实测参考页里那张图的实际渲染高度 = 横幅高的 **1.30 倍**（494 / 380），
             所以这里直接按"跟高度挂钩"的 1.30 倍写死：插画尺寸与参考页一致，不再随列宽变。
             左侧多出来的那点空白由上面那层白渐隐盖住，看不出来。 */
          /* 尺寸/重复都按"两层分别给"：渐变层铺满，图片层按高度 1.30 倍（宽度不够时靠 no-repeat
             留白，再被左侧那层白渐隐盖住）。 */
          backgroundSize: "100% 100%, auto 130%",
          backgroundRepeat: "no-repeat, no-repeat",
          backgroundPosition: "center right",
        }}
      />
      {/* 手机端额外压一层很淡的白（`sm:hidden`，桌面完全不加，和参考页一致）：
          390px 下副标题长度和参考页差不多，尾字会压在药瓶/平台上，实测读不清（截图对比过）。
          这条是本页唯一一处"参考页没有"的加法，嫌不忠实可以删掉这一行。 */}
      <div aria-hidden="true" className="absolute inset-0 bg-white/35 sm:hidden" />
      {/* 第二层：蓝色主题罩（参考页 palette.washOpacity = 0.18） */}
      <div
        aria-hidden="true"
        className="absolute inset-0"
        style={{
          background: "linear-gradient(180deg, #c8daf5 0%, #e8f0fa 50%, #ffffff 100%)",
          opacity: 0.18,
        }}
      />
      {/* 第三层：内容区（顶部对齐，pt/px 与参考页同值）+ 底部插槽（工具栏）
          用户口径（2026-09-27）：先让内容上移 12px，随后又说"复原，这个高度不调了" —— pt 恢复成 96/72；
          随后（同日）"装背景图片的这个模块高度再调矮一点，调小一点儿" —— 横幅 380 → 340，
          同时把桌面端 pt 96 → 72（否则内容 358px 装不进 340，底部工具栏会被 flex 挤扁）。
          2026-09-27 追加："入场动画时背景图固定不动，标题/搜索框这些内容动" ——
          所以入场动画挂在**这一层**（caplib-hero-inner，见 chat-hero.css），横幅根节点不再有动画，
          背景图与蓝色罩层（上面两层）保持静止。 */}
      <div className="caplib-hero-inner relative mx-auto flex w-full max-w-[1400px] flex-1 flex-col items-start px-[24px] pb-[10px] pt-[60px] sm:px-[48px] sm:pb-[10px] sm:pt-[60px] lg:px-[64px]">
        <div className="w-full max-w-[760px]">
          {/* 用户口径（2026-09-27）："我框起来的这一块儿（标题+副标题+搜索框），跟他们这个对齐一下" ——
              以药智云运行版实测值为准（scale 1.42 由侧栏 14px 文字墨迹 17px÷12 定标，三处交叉验证）：
              标题墨迹 58px ⇒ 48px；副标题墨迹 20px ⇒ 16px；胶囊 720×48；标题→副标题 12px；副标题→胶囊 32px。
              （源码 BannerCarousel.tsx:255-268 是 44/16，运行版标题更大 = 48。） */}
          <h1
            className="mb-[12px] text-[34px] font-bold leading-tight sm:text-[48px]"
            style={{ fontFamily: BANNER_FONT, color: "#1e3a8a" }}
          >
            {title}
          </h1>
          <p
            className="max-w-[620px] text-[14px] leading-relaxed sm:text-[16px]"
            style={{ fontFamily: BANNER_FONT, color: "#3b82f6" }}
          >
            {description}
          </p>
          {/* 用户口径（2026-09-27）："输入框的宽度和字号，按这个截图来，这个是源头" ——
              以药智云那座页面的搜索胶囊为准。源头值（chocwell-yaozhiyun-platform
              src/components/BannerCarousel.tsx:279-297）：
                form  : h-12(48px) max-w-[720px] gap-2(8) px-4(16) rounded-full border-white/80
                icon  : h-4 w-4 (16px)
                input : text-sm(14px) placeholder:text-slate-400
                button: px-4 py-1.5 text-xs(12px) font-medium（即 56×28）
              用户那张药智云截图实测（用侧栏 14px 文字墨迹 17px ÷ 本地 12px 定标得比值≈1.42）：
                胶囊≈695 CSS 宽、高≈48；输入文字墨迹 12.7 CSS ⇒ 字号 14px；按钮 54×27 CSS
              两者一致，故按源头值落。⚠️ 一律写成**字面 px**：我们根字号 14px，若写 h-12 / text-sm
              会缩到 0.875 倍（h-12→42、text-sm→12.25），必须写死 48/14/12。
              描边保留蓝色细边（用户 15:46:23 口径："搜索框加个细点的边框吧，可以是个蓝色"）。 */}
          <form
            onSubmit={onSubmit}
            className="mt-[32px] flex h-[48px] w-full max-w-[720px] items-center gap-[8px] rounded-full border border-[color:rgba(22,119,255,0.38)] bg-white/90 pl-[16px] pr-[6px] shadow-[0_18px_48px_-30px_rgba(15,23,42,0.45)] backdrop-blur-md transition-colors focus-within:border-[color:rgba(22,119,255,0.7)] focus-within:ring-4 focus-within:ring-primary/10"
          >
            <Search className="size-[16px] shrink-0 text-[#94a3b8]" aria-hidden="true" />
            {/* 垂直居中：用户口径（2026-09-27）"输入框内的文字不垂直居中"。
                实测（3× 渲染 + 墨迹扫描）：汉字墨迹中心比胶囊几何中心高 0.55px —— 汉字在 em 框里
                天然偏上（药智云源头那张也是高 0.7px）。这里把行高按源头写死 20px（源 text-sm 的
                leading = 1.25rem，我们若不写会继承全站 1.6 = 22.4px），并用上下内边距各差 1px
                （8.5/7.5）做 0.5px 光学补偿，把墨迹压到几何中心；输入框总高仍是 8.5+20+7.5 = 36，
                与源头 py-2 + 20px 行高的 36 一致。 */}
            <input
              type="text"
              aria-label="搜索能力"
              value={query}
              onChange={(event) => onQueryChange(event.target.value)}
              placeholder="搜索能力：处方审核 / 用药指导 / 病历质控 / 用药咨询"
              className="min-w-0 flex-1 bg-transparent pt-[8.25px] pb-[7.75px] text-[14px] leading-[20px] text-[#334155] outline-none placeholder:text-[#94a3b8]"
            />
            {/* 搜索按钮：源头是 px-4 py-1.5 text-xs(12px) font-medium（56×28）。
                用户口径（2026-09-27）："搜索按钮字号加大加粗" —— 12px → 14px、font-medium → font-semibold；
                内边距 py-[6px] / 行高 16px 保持不变 ⇒ 按钮变成 60×28（只改字，不改框高）。 */}
            <button
              type="submit"
              className="hidden shrink-0 items-center justify-center rounded-full bg-primary px-[22px] py-[9px] text-[14px] leading-[16px] font-semibold text-primary-foreground transition-colors hover:bg-primary/90 sm:inline-flex"
            >
              搜索
            </button>
          </form>
        </div>
        {/* 底部工具栏插槽：mt-auto 把它压到横幅底部（压在背景图上）。 */}
        {children ? <div className="mt-auto w-full pt-[16px]">{children}</div> : null}
      </div>
    </div>
  );
}
