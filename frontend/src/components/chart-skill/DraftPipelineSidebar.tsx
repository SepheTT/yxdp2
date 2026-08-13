"use client";

import { RefreshCw } from "lucide-react";
import type { ChartAuthoringResponse, ChartValidationResult } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Separator } from "@/components/ui/separator";
import { ValidationPanel } from "./ValidationPanel";

type Props = {
  authoring: ChartAuthoringResponse;
  validation: ChartValidationResult | null;
  enabledExtensionCount: number;
  kbBindingCount: number;
  hasLocalPolicy: boolean;
  requiredCaseViews: string[];
  onRequiredCaseViewsChange: (views: string[]) => void;
  onValidate: () => void;
};

const CASE_VIEW_OPTIONS = [
  { value: "patient_facts", label: "自动整理患者信息" },
  { value: "clinical_typing", label: "自动进行临床分型" },
  { value: "missing_critical_info", label: "自动检查关键信息缺失" },
] as const;

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function shortenHash(value?: string | null): string {
  const text = String(value || "").trim();
  return text.length > 16 ? `${text.slice(0, 12)}...${text.slice(-6)}` : text;
}

export function DraftPipelineSidebar({
  authoring,
  validation,
  enabledExtensionCount,
  kbBindingCount,
  hasLocalPolicy,
  requiredCaseViews,
  onRequiredCaseViewsChange,
  onValidate,
}: Props) {
  const version = authoring.version;
  const sources = authoring.resolved_sources;
  const chartCatalog = asRecord(version.chart_qc_catalog);
  const catalogId = String(chartCatalog?.catalog_id || version.catalog_id || "").trim();
  const catalogStatus = String(chartCatalog?.production_status || "").trim();
  const clinicalSignoff = String(chartCatalog?.clinical_signoff || "").trim();
  const catalogRuleCount =
    typeof chartCatalog?.rule_count === "number" ? chartCatalog.rule_count : version.rule_count;

  return (
    <aside className="w-72 shrink-0 border-l border-faint bg-secondary overflow-y-auto">
      <div className="p-4 space-y-4">
        {/* Version summary */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">版本信息</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 text-xs">
            <div className="flex justify-between">
              <span className="text-muted-foreground">版本</span>
              <span>{version.version_label}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">规则数</span>
              <span>{catalogRuleCount}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">校验</span>
              <span>{version.validation_result || "未校验"}</span>
            </div>
          </CardContent>
        </Card>

        {catalogId ? (
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">规则库绑定</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs">
              <div className="break-all font-mono text-[11px] leading-5 text-foreground">{catalogId}</div>
              <div className="flex flex-wrap gap-1.5">
                {version.catalog_version ? <Badge variant="secondary">{version.catalog_version}</Badge> : null}
                {catalogStatus ? <Badge variant="outline">{catalogStatus}</Badge> : null}
                {clinicalSignoff ? <Badge variant="outline">{clinicalSignoff}</Badge> : null}
              </div>
              {version.catalog_hash ? (
                <div className="break-all rounded-sm bg-background px-2 py-1 font-mono text-[10px] text-muted-foreground">
                  {shortenHash(version.catalog_hash)}
                </div>
              ) : null}
              <p className="leading-5 text-muted-foreground">
                规则来自 catalog，当前页面只编辑执行分组与补充说明；不要把完整规则逐条复制进审查单元。
              </p>
            </CardContent>
          </Card>
        ) : null}

        {/* Data sources */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">数据来源</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 text-xs">
            {Object.entries(sources).map(([key, value]) => {
              const labels: Record<string, string> = {
                section_schema: "文书方案",
                facts_contract: "事实契约",
                report_template: "报告模板",
                authoring_meta: "创作元信息",
              };
              return (
                <div key={key} className="flex justify-between">
                  <span className="text-muted-foreground">{labels[key] || key}</span>
                  <span
                    className={
                      value === "stored"
                        ? "text-success-fg"
                        : value === "preset"
                          ? "text-info-fg"
                          : "text-warning-fg"
                    }
                  >
                    {value === "stored" ? "已保存" : value === "preset" ? "预设" : "缺失"}
                  </span>
                </div>
              );
            })}
          </CardContent>
        </Card>

        {/* Configuration summary */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">配置摘要</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 text-xs">
            <div className="flex justify-between">
              <span className="text-muted-foreground">扩展事实包</span>
              <span>{enabledExtensionCount} 已启用</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">知识库文献</span>
              <span
                className={
                  kbBindingCount > 0
                    ? "text-success-fg"
                    : "text-warning-fg"
                }
              >
                {kbBindingCount} 篇
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">本地策略</span>
              <span>{hasLocalPolicy ? "已配置" : "未配置"}</span>
            </div>
          </CardContent>
        </Card>

        {/* System preparation */}
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm">系统准备工作</CardTitle>
              <Badge variant={requiredCaseViews.includes("patient_facts") ? "success" : "secondary"}>
                病例事实抽取{requiredCaseViews.includes("patient_facts") ? "已接入" : "未启用"}
              </Badge>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {CASE_VIEW_OPTIONS.map((opt) => (
              <label key={opt.value} className="flex items-center gap-2 text-xs cursor-pointer">
                <Checkbox
                  checked={requiredCaseViews.includes(opt.value)}
                  onCheckedChange={(checked) => {
                    if (checked) {
                      onRequiredCaseViewsChange([...requiredCaseViews, opt.value]);
                    } else {
                      onRequiredCaseViewsChange(requiredCaseViews.filter((v) => v !== opt.value));
                    }
                  }}
                />
                {opt.label}
              </label>
            ))}
            <p className="text-[10px] text-muted-foreground pt-1">
              勾选“自动整理患者信息”后，运行时先形成带原文定位的病例事实，再交给当前 Skill 判断；事实契约和证据门禁保持不变。
            </p>
          </CardContent>
        </Card>

        <Separator />

        {/* Validation */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <h3 className="text-sm font-medium">发布检查</h3>
            <Button variant="ghost" size="sm" onClick={onValidate}>
              <RefreshCw className="h-3 w-3" />
            </Button>
          </div>
          <ValidationPanel validation={validation} />
        </div>
      </div>
    </aside>
  );
}
