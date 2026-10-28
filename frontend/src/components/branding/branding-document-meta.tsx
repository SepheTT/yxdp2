"use client";

import { useEffect } from "react";
import { usePathname } from "next/navigation";

import { useBranding } from "@/lib/branding-context";
import { DEFAULT_PRODUCT_LOGO_SRC } from "@/lib/product-logo";

/**
 * 把后台品牌配置同步到浏览器标签：标题＝品牌标语，图标＝产品标识图。
 *
 * 标题取 branding.login_hero_title（和页面主标题同源，后台可改），把其中的换行压成空格；
 * 它没配时才退回品牌名。
 *
 * 为什么必须放客户端：品牌配置是 BrandingProvider 运行时从接口取的，Next 的静态
 * `metadata` 在构建期就定死了，拿不到它（所以 layout.tsx 里那两行只是首屏兜底）。
 *
 * 为什么依赖 pathname：切换路由时 Next 会按目标路由的 metadata 重写 <head>，所以每次
 * 路由变化都要重新贴一遍，否则标题/图标会被还原。
 */
export function BrandingDocumentMeta() {
  const { branding } = useBranding();
  const pathname = usePathname();

  useEffect(() => {
    const title = (branding.login_hero_title || branding.app_name || "")
      .replace(/\s*[\r\n]+\s*/g, " ")
      .trim();
    if (title) document.title = title;
  }, [branding.app_name, branding.login_hero_title, pathname]);

  useEffect(() => {
    const href =
      branding.product_logo_mode === "custom" && branding.product_logo_url
        ? branding.product_logo_url
        : DEFAULT_PRODUCT_LOGO_SRC;

    let link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (!link) {
      link = document.createElement("link");
      link.rel = "icon";
      document.head.appendChild(link);
    }
    link.setAttribute("href", href);
  }, [branding.product_logo_mode, branding.product_logo_url, pathname]);

  return null;
}
