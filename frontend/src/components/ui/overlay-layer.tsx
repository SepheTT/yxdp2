"use client";

import * as React from "react";

type Layer = { id: string; level: number; ancestors: string[] };
const LayerContext = React.createContext<Layer | null>(null);
// Portalled and sibling dialogs share an opening-order stack. This also covers
// a confirm dialog declared beside (rather than inside) its parent drawer.
const activeLayers = new Map<string, Layer>();

export function useOverlayRoot(props: { open?: boolean; defaultOpen?: boolean; onOpenChange?: (open: boolean) => void }) {
  const parent = React.useContext(LayerContext);
  const id = React.useId();
  const [localOpen, setLocalOpen] = React.useState(props.defaultOpen ?? false);
  const open = props.open ?? localOpen;
  const [level, setLevel] = React.useState((parent?.level ?? 0) + 1);
  React.useEffect(() => {
    if (!open) return;
    // Ignore descendants when both levels are initially mounted open.
    const preceding = [...activeLayers.values()].filter(layer => !layer.ancestors.includes(id));
    const next = Math.max((parent?.level ?? 0) + 1, ...preceding.map(layer => layer.level + 1));
    activeLayers.set(id, { id, level: next, ancestors: [...(parent?.ancestors ?? []), ...(parent ? [parent.id] : [])] });
    setLevel(next);
    return () => { activeLayers.delete(id); };
  }, [open, id, parent?.id]);
  return {
    open,
    onOpenChange: (value: boolean) => { setLocalOpen(value); props.onOpenChange?.(value); },
    layer: { id, level, ancestors: [...(parent?.ancestors ?? []), ...(parent ? [parent.id] : [])] },
  };
}

export const OverlayLayerProvider = LayerContext.Provider;
export function useOverlayLayer() { return React.useContext(LayerContext)?.level ?? 1; }

/**
 * 弹层内的浮层（Select / DropdownMenu / Popover / Tooltip）挂在 body 上，默认 z-50，
 * 会被层级 120+ 的弹窗遮罩盖住而点不到。处于某一层弹窗内时，把它提到该层内容之上、
 * 下一层遮罩之下；不在弹窗里时返回原样式（保持 z-50）。Radix 的定位包装层会读取内容
 * 元素的 z-index，因此写在内容的行内样式上即可。
 */
export function usePopperLayerStyle(style?: React.CSSProperties): React.CSSProperties | undefined {
  const layer = React.useContext(LayerContext);
  if (!layer) return style;
  return { ...style, zIndex: 100 + layer.level * 20 + 10 };
}

export function overlayContentStyle(level: number, className = ""): React.CSSProperties {
  const explicit = className.match(/max-w-\[(?:min\()?(\d+)px/);
  const width = explicit ? `${Math.min(960, Math.max(360, Number(explicit[1])))}px`
    : /max-w-(?:full|5xl|6xl|7xl)/.test(className) ? "960px"
    : /max-w-(?:2xl|3xl|4xl)/.test(className) ? "760px" : "560px";
  return { zIndex: 100 + level * 20 + 1, "--clinical-drawer-width": width } as React.CSSProperties;
}

/** Fixed drawer chrome with a single scrolling content region. Nested forms
 * remain intact so submit semantics, focus and controlled fields are preserved. */
export function OverlayContent({ level, children, headerTypes, footerTypes }: {
  level: number;
  children: React.ReactNode;
  headerTypes: React.ElementType[];
  footerTypes: React.ElementType[];
}) {
  if (level > 1) return <>{children}</>;
  const headers: React.ReactNode[] = [], body: React.ReactNode[] = [], footers: React.ReactNode[] = [];
  React.Children.toArray(children).forEach(child => {
    const type = React.isValidElement(child) ? child.type : null;
    if (type && headerTypes.includes(type as React.ElementType)) headers.push(child);
    else if (type && footerTypes.includes(type as React.ElementType)) footers.push(child);
    else body.push(child);
  });
  return <>{headers}<div className="clinical-overlay-body">{body}</div>{footers}</>;
}
