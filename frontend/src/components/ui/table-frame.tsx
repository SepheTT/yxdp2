import * as React from "react";

import { cn } from "@/lib/utils";

type TableFrameProps = React.ComponentProps<"div"> & {
  /** 撑满父级 flex 容器（父级负责限高）；默认按视口限高。 */
  fill?: boolean;
  /** 内层滚动内容的类名，用于个别页面需要留白或边框时覆盖。 */
  contentClassName?: string;
};

/**
 * 表格滚动容器：横竖滚动、吸顶表头、常驻滚动条统一在这里，页面只写 Table。
 *
 * - 默认按视口限高（`100vh - 320px`），表格超长时在框内滚动，横滚条钉在底边；
 * - `fill` 用于父级已经限高的全高面板（`min-h-0 flex-1`）；
 * - 参考样式：`/med-cases/reports`。
 */
export function TableFrame({
  fill,
  contentClassName,
  className,
  children,
  ...props
}: TableFrameProps) {
  return (
    <div
      data-slot="table-frame"
      className={cn("table-frame", fill && "table-frame-fill", className)}
      {...props}
    >
      <div data-slot="table-frame-content" className={cn("table-frame-content", contentClassName)}>
        {children}
      </div>
    </div>
  );
}
