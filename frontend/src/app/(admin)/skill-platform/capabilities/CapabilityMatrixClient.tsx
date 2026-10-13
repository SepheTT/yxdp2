"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ExternalLink, RefreshCw } from "lucide-react";

import {
  ApiRequestError,
  listSkillPlatformProducts,
  type SkillPlatformProduct,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";

type BadgeVariant = "success" | "info" | "secondary" | "warning" | "outline";

type ProductBadge = {
  label: string;
  variant: BadgeVariant;
  title?: string;
};

type CreationLinkProps = React.AnchorHTMLAttributes<HTMLAnchorElement> & {
  href: string;
};

type CreationLinkComponent = React.ComponentType<CreationLinkProps>;

export type ProductDisplayState = {
  primaryBadge: ProductBadge;
  secondaryBadges: ProductBadge[];
  actionEnabled: boolean;
  actionLabel: string;
  actionTitle: string;
  missingText: string;
  statusHint?: string;
};

const PILOT_SIGNOFF_TITLE =
  "需 Pilot 签核：当前无签核入口，创建后请联系科室管理员或在院内流程中补签/审核";

const NextCreationLink = React.forwardRef<HTMLAnchorElement, CreationLinkProps>(
  function NextCreationLink(props, ref) {
    return <Link ref={ref} {...props} />;
  },
);

export function missingCapabilityReason(code: string) {
  if (code.startsWith("feature_flag_disabled:")) {
    return "功能开关未启用";
  }
  if (code === "runtime_not_productized") {
    return "运行能力尚未产品化";
  }
  if (code === "creator_template_missing") {
    return "创建模板缺失";
  }
  return "能力未就绪";
}

export function missingCapabilityText(item: Pick<SkillPlatformProduct, "missing_capabilities">) {
  return item.missing_capabilities.length > 0
    ? item.missing_capabilities.map(missingCapabilityReason).join(" / ")
    : "-";
}

export function getProductDisplayState(item: SkillPlatformProduct): ProductDisplayState {
  const missingText = missingCapabilityText(item);
  const secondaryBadges: ProductBadge[] = [];

  if (item.pilot_signoff_required && item.available) {
    secondaryBadges.push({
      label: "需 Pilot 签核",
      variant: "warning",
      title: PILOT_SIGNOFF_TITLE,
    });
  }

  if (item.available) {
    if (item.support_status === "pilot") {
      return {
        primaryBadge: { label: "Pilot 可用", variant: "info", title: "Pilot 功能" },
        secondaryBadges,
        actionEnabled: true,
        actionLabel: "创建",
        actionTitle: item.pilot_signoff_required ? PILOT_SIGNOFF_TITLE : "Pilot 功能",
        missingText,
        statusHint: item.pilot_signoff_required ? "Pilot，需补签核" : "Pilot 功能",
      };
    }

    return {
      primaryBadge: { label: "可用", variant: "success" },
      secondaryBadges,
      actionEnabled: true,
      actionLabel: "创建",
      actionTitle: item.pilot_signoff_required ? PILOT_SIGNOFF_TITLE : "创建该产物",
      missingText,
      statusHint: item.pilot_signoff_required ? "需补 Pilot 签核" : undefined,
    };
  }

  if (item.support_status === "planned") {
    return {
      primaryBadge: { label: "规划中", variant: "secondary" },
      secondaryBadges: [],
      actionEnabled: false,
      actionLabel: "创建",
      actionTitle: "规划中，尚未开放",
      missingText,
      statusHint: "尚未开放",
    };
  }

  if (item.support_status === "pilot") {
    return {
      primaryBadge: { label: "Pilot 缺口", variant: "warning" },
      secondaryBadges: [],
      actionEnabled: false,
      actionLabel: "创建",
      actionTitle: `Pilot 缺口：${missingText}`,
      missingText,
      statusHint: missingText === "-" ? "Pilot 能力未就绪" : missingText,
    };
  }

  return {
    primaryBadge: { label: "未就绪", variant: "warning" },
    secondaryBadges: [],
    actionEnabled: false,
    actionLabel: "创建",
    actionTitle: missingText === "-" ? "依赖能力未就绪" : `未就绪：${missingText}`,
    missingText,
    statusHint: missingText === "-" ? "依赖能力未就绪" : missingText,
  };
}

function boolLabel(value: boolean) {
  return value ? "是" : "否";
}

function capabilityText(item: SkillPlatformProduct) {
  const parts = [
    item.needs_kb_docs ? "KB" : null,
    item.needs_rule_assets ? "规则资产" : null,
    item.needs_case_pdf ? "PDF" : "非 PDF",
  ].filter(Boolean);
  return parts.join(" / ");
}

function fileTypes(item: SkillPlatformProduct) {
  return item.accepts_file_types.length > 0 ? item.accepts_file_types.join(", ") : "-";
}

function matrixErrorMessage(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "能力矩阵未启用";
    if (error.status === 401 || error.status === 403) return "当前账号无权查看能力矩阵";
    return error.detail || error.message;
  }
  return "加载能力矩阵失败";
}

export function CapabilityMatrixRow({
  item,
  CreationLink = NextCreationLink,
}: {
  item: SkillPlatformProduct;
  CreationLink?: CreationLinkComponent;
}) {
  const display = getProductDisplayState(item);

  return (
    <TableRow>
      <TableCell>
        <div className="flex flex-col gap-1">
          <div className="font-medium text-foreground">{item.title}</div>
          <div className="text-caption text-muted-foreground">
            {item.product_id}
          </div>
        </div>
      </TableCell>
      <TableCell>
        <div className="flex flex-col gap-1">
          <div className="flex flex-wrap gap-1">
            <Badge variant={display.primaryBadge.variant} title={display.primaryBadge.title}>
              {display.primaryBadge.label}
            </Badge>
            {display.secondaryBadges.map((badge) => (
              <Badge key={badge.label} variant={badge.variant} title={badge.title}>
                {badge.label}
              </Badge>
            ))}
          </div>
          {display.statusHint ? (
            <div className="max-w-[180px] truncate text-caption text-muted-foreground" title={display.actionTitle}>
              {display.statusHint}
            </div>
          ) : null}
        </div>
      </TableCell>
      <TableCell>
        <div className="space-y-1 text-caption text-muted-foreground">
          <div>review: {item.review_type}</div>
          <div>method: {item.method_type}</div>
          <div>variant: {item.domain_variant || "-"}</div>
        </div>
      </TableCell>
      <TableCell className="text-caption">
        <div className="space-y-1">
          <div>{item.runtime_adapter}</div>
          <div className="text-muted-foreground">scope: {item.skill_scope}</div>
        </div>
      </TableCell>
      <TableCell className="text-caption">
        <div className="space-y-1">
          <div>{fileTypes(item)}</div>
          <div className="text-muted-foreground">case PDF: {boolLabel(item.needs_case_pdf)}</div>
        </div>
      </TableCell>
      <TableCell className="text-caption text-muted-foreground">
        {capabilityText(item)}
      </TableCell>
      <TableCell className="max-w-[240px] text-caption text-muted-foreground">
        {display.missingText}
      </TableCell>
      <TableCell>
        {display.actionEnabled ? (
          <Button asChild variant="ghost" size="sm" title={display.actionTitle}>
            <CreationLink href="/skill-studio/create?returnTo=%2Fskill-platform%2Fcapabilities">
              <ExternalLink className="size-4" />
              {display.actionLabel}
            </CreationLink>
          </Button>
        ) : (
          <Button type="button" variant="ghost" size="sm" disabled title={display.actionTitle}>
            <ExternalLink className="size-4" />
            {display.actionLabel}
          </Button>
        )}
        {display.actionEnabled && <p className="mt-1 text-xs text-muted-foreground">请在表单中选择处理类型</p>}
      </TableCell>
    </TableRow>
  );
}

export function CapabilityMatrixClient() {
  const [items, setItems] = useState<SkillPlatformProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  async function loadProducts() {
    setLoading(true);
    setError(null);
    try {
      const data = await listSkillPlatformProducts();
      setItems(data.items);
    } catch (err) {
      setError(matrixErrorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadProducts();
  }, []);

  const counts = useMemo(() => {
    return items.reduce(
      (acc, item) => {
        acc.total += 1;
        if (item.available) acc.available += 1;
        if (item.support_status === "pilot") acc.pilot += 1;
        if (item.missing_capabilities.length > 0) acc.gapped += 1;
        return acc;
      },
      { total: 0, available: 0, pilot: 0, gapped: 0 },
    );
  }, [items]);

  return (
    <main className="min-h-screen bg-background">
      <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-6 py-6">
        <header className="flex flex-col gap-4 border-b border-border pb-5 md:flex-row md:items-end md:justify-between">
          <div className="space-y-2">
            <h1 className="text-page-title font-semibold tracking-normal text-foreground">
              历史能力 · 临床能力矩阵
            </h1>
            <p className="max-w-3xl text-body text-muted-foreground">
              历史能力，仅供兼容与审计查阅；当前平台能力请查看统一能力清单。
            </p>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void loadProducts()}
            disabled={loading}
          >
            <RefreshCw className={cn("size-4", loading ? "animate-spin" : "")} />
            刷新
          </Button>
        </header>

        <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="border border-border bg-card px-4 py-3">
            <div className="text-caption text-muted-foreground">产物类型</div>
            <div className="mt-1 text-2xl font-semibold text-foreground">{counts.total}</div>
          </div>
          <div className="border border-border bg-card px-4 py-3">
            <div className="text-caption text-muted-foreground">当前可用</div>
            <div className="mt-1 text-2xl font-semibold text-foreground">{counts.available}</div>
          </div>
          <div className="border border-border bg-card px-4 py-3">
            <div className="text-caption text-muted-foreground">Pilot</div>
            <div className="mt-1 text-2xl font-semibold text-foreground">{counts.pilot}</div>
          </div>
          <div className="border border-border bg-card px-4 py-3">
            <div className="text-caption text-muted-foreground">缺能力</div>
            <div className="mt-1 text-2xl font-semibold text-foreground">{counts.gapped}</div>
          </div>
        </section>

        <section className="border border-border bg-card">
          {error ? (
            <div className="px-6 py-10 text-body text-muted-foreground">{error}</div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="min-w-[220px]">产物</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>三轴</TableHead>
                  <TableHead>运行时</TableHead>
                  <TableHead>输入</TableHead>
                  <TableHead>依赖</TableHead>
                  <TableHead>缺口</TableHead>
                  <TableHead className="w-[120px]">入口</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading ? (
                  <TableRow>
                    <TableCell colSpan={8} className="py-10 text-center text-muted-foreground">
                      加载中
                    </TableCell>
                  </TableRow>
                ) : items.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={8} className="py-10 text-center text-muted-foreground">
                      暂无产物类型
                    </TableCell>
                  </TableRow>
                ) : (
                  items.map((item) => <CapabilityMatrixRow key={item.product_id} item={item} />)
                )}
              </TableBody>
            </Table>
          )}
        </section>
      </div>
    </main>
  );
}
