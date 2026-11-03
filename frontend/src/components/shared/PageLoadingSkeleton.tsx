import { Skeleton } from "@/components/ui/skeleton";

type Variant = "list" | "directory" | "settings" | "workspace" | "library";
export function routeSkeletonVariant(path: string): Variant {
  const pathname = path.split("?")[0];
  if (pathname === "/platform-config") return "directory";
  if (pathname === "/admin-settings") return "settings";
  if (pathname === "/") return "workspace";
  if (pathname === "/library") return "library";
  return "list";
}

export function PageLoadingSkeleton({ variant = "list", label = "正在加载页面" }: { variant?: Variant; label?: string }) {
  const rows = <div className="space-y-3">{Array.from({ length: 6 }, (_, index) => <Skeleton key={index} className="h-10 w-full" />)}</div>;
  return <div className={`clinical-route-skeleton clinical-route-skeleton--${variant}`} role="status" aria-busy="true" aria-label={label}>
    <span className="sr-only">{label}</span>
    <div aria-hidden="true">
      {variant !== "workspace" ? <div className="clinical-skeleton-toolbar"><Skeleton className="h-6 w-40" /><Skeleton className="ml-auto h-8 w-24" /></div> : null}
      {variant === "directory" ? <div className="clinical-skeleton-directory">{[0, 1, 2].map(group => <div className="clinical-skeleton-panel" key={group}><Skeleton className="mb-5 h-5 w-32" />{rows}</div>)}</div>
        : variant === "settings" ? <div className="clinical-skeleton-settings"><div className="clinical-skeleton-panel">{rows}</div><div className="clinical-skeleton-panel space-y-6">{[0, 1, 2].map(row => <div key={row} className="space-y-3"><Skeleton className="h-5 w-40" /><Skeleton className="h-10 w-full" /></div>)}</div></div>
        : variant === "library" ? <div className="clinical-skeleton-library"><div className="clinical-skeleton-panel">{rows}</div><div className="clinical-skeleton-panel"><Skeleton className="mb-5 h-9 w-full" />{rows}</div></div>
        : variant === "workspace" ? <><div className="clinical-skeleton-workspace-filter"><Skeleton className="h-9 w-full" /></div><div className="clinical-skeleton-workspace"><div className="clinical-skeleton-panel">{rows}</div><div className="clinical-skeleton-panel">{rows}</div><div className="clinical-skeleton-panel">{rows}</div></div></>
        : <div className="clinical-skeleton-panel"><div className="mb-5 flex gap-3"><Skeleton className="h-9 flex-1" /><Skeleton className="h-9 w-36" /><Skeleton className="h-9 w-24" /></div>{rows}</div>}
    </div>
  </div>;
}
