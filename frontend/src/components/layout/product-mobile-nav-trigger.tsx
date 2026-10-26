"use client";

/**
 * 手机端「打开产品导航」按钮 —— **全站唯一实现**（标准的单一真源）。
 *
 * 用户口径（2026-09-26）："展开按钮只有在新建会话的时候才没有背景底色，
 * 在其他的页面都要有底色……我已经把展开按钮的标准制定好了"。
 * 所以标准就写在这里，任何页面都不要再自己写一份（出现第二份实现就是 bug）：
 *
 *   · 外形 1:1 照 `/portal` 参考页的 `.pp-nav-trigger`：40×40 盒、圆角 10px、
 *     图标 lucide `Menu` 26px、颜色 `#13244a`、位置放在 `left:12 / top:10`；
 *   · **只有新建会话页**（`bare`）不带底色；**其它所有页面**都带半透明白底 + 轻模糊，
 *     否则按钮浮在标题/正文上会和后面的内容糊在一起分不清；
 *   · 注：尺寸用 px 字面值，不走 Tailwind 的 `size-10`（根字号 14px 下只有 35px）。
 *
 * 用法：
 *   · 新建会话页：`<ProductMobileNavTrigger bare />`
 *   · 其它页面：  `<ProductMobileNavTrigger />`
 */
import { Menu } from "lucide-react";

import { SidebarTrigger } from "@/components/ui/sidebar";
import { cn } from "@/lib/utils";

export function ProductMobileNavTrigger({
  bare = false,
  className,
  ...props
}: React.ComponentProps<typeof SidebarTrigger> & { bare?: boolean }) {
  return (
    <SidebarTrigger
      aria-label="打开产品导航"
      data-testid="product-mobile-nav-trigger"
      className={cn(
        "h-[40px] w-[40px] rounded-[10px] text-[#13244a] shadow-none",
        bare
          ? "bg-transparent hover:bg-transparent"
          : "bg-white/70 backdrop-blur-sm hover:bg-white/85",
        className,
      )}
      icon={<Menu className="size-[26px]" aria-hidden="true" />}
      {...props}
    />
  );
}

export default ProductMobileNavTrigger;
