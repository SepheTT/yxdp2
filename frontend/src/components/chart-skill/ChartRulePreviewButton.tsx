"use client";

import { useCallback, useMemo, useState } from "react";
import { BookOpenText, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { listSkillVersions, type SkillVersion } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

type RulePreviewItem = {
  id: string;
  group: string;
  field: string;
  check: string;
  suggestion: string;
  ruleRef: string;
  singleReject: boolean;
};

type RulePreviewSection = {
  title: string;
  sectionType: string;
  resultFileKey: string;
  itemCount: number;
  items: RulePreviewItem[];
};

type GlobalRulePreview = {
  id: string;
  checkpoint: string;
  condition: string;
  action: string;
  severity: string;
};

type RulePreviewData = {
  sourceTitle: string;
  sourcePath: string;
  notes: string;
  ruleCount: number;
  catalogId?: string;
  catalogVersion?: string;
  catalogHash?: string;
  singleRejectRules: string[];
  sections: RulePreviewSection[];
  globalRules: GlobalRulePreview[];
  reportSeverityRulesCount: number;
};

type Props = {
  skillId: string;
  skillName: string;
  buttonLabel?: string;
  buttonVariant?: React.ComponentProps<typeof Button>["variant"];
  buttonSize?: React.ComponentProps<typeof Button>["size"];
  className?: string;
};

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
}

function compactText(items: Array<unknown>, separator = "；"): string {
  return items
    .map((item) => String(item || "").trim())
    .filter(Boolean)
    .join(separator);
}

function buildCatalogRulePreview(version: SkillVersion, catalog: Record<string, unknown>): RulePreviewData | null {
  const rules = Array.isArray(catalog.rules)
    ? catalog.rules.map(asRecord).filter((item): item is Record<string, unknown> => Boolean(item))
    : [];
  if (rules.length === 0) {
    return null;
  }

  const sourceDocs = Array.isArray(catalog.source_docs)
    ? catalog.source_docs.map(asRecord).filter((item): item is Record<string, unknown> => Boolean(item))
    : [];
  const sourceTitle = sourceDocs.length > 0
    ? sourceDocs.map((doc) => String(doc.doc_id || doc.path || "规则来源")).join(" / ")
    : "Chart QC Catalog";
  const sourcePath = sourceDocs.map((doc) => String(doc.path || doc.hash || "")).filter(Boolean).join("\n");

  const grouped = new Map<string, RulePreviewSection>();
  for (const rule of rules) {
    const sectionRoles = asStringArray(rule.section_roles);
    const category = String(rule.category || sectionRoles.join(" / ") || "通用规则").trim();
    const sectionType = sectionRoles.join(", ") || category;
    const requiredFacts = asStringArray(rule.required_facts);
    const systemData = asStringArray(rule.system_data_requirement);
    const parameters = asRecord(rule.parameters);
    const parameterText = parameters
      ? Object.entries(parameters)
          .map(([key, value]) => `${key}: ${Array.isArray(value) ? value.join(", ") : String(value)}`)
          .join("；")
      : "";
    const item: RulePreviewItem = {
      id: String(rule.rule_id || rule.rule_code || rule.source_rule_ref || ""),
      group: category,
      field: String(rule.title || rule.rule_name || rule.rule_summary || "未命名规则"),
      check: compactText([
        rule.determinability ? `判定方式：${rule.determinability}` : "",
        rule.checker_type ? `检查器：${rule.checker_type}` : "",
        requiredFacts.length ? `所需事实：${requiredFacts.join(", ")}` : "",
        systemData.length ? `需系统数据：${systemData.join(", ")}` : "",
        parameterText ? `参数：${parameterText}` : "",
      ]),
      suggestion: compactText([
        rule.case_evidence_requirement ? `病历证据：${rule.case_evidence_requirement}` : "",
        rule.standard_evidence_requirement ? `标准依据：${rule.standard_evidence_requirement}` : "",
        rule.fallback_status ? `无法判定时：${rule.fallback_status}` : "",
        rule.report_bucket ? `报告分组：${rule.report_bucket}` : "",
      ]),
      ruleRef: compactText([rule.rule_id || rule.rule_code, rule.source_rule_ref], " · "),
      singleReject: Boolean(rule.single_reject),
    };
    const existing = grouped.get(category) ?? {
      title: category,
      sectionType,
      resultFileKey: "",
      itemCount: 0,
      items: [],
    };
    existing.items.push(item);
    existing.itemCount = existing.items.length;
    grouped.set(category, existing);
  }

  return {
    sourceTitle,
    sourcePath,
    notes: String(catalog.production_status || "") && String(catalog.clinical_signoff || "")
      ? `状态：${String(catalog.production_status)}；签核：${String(catalog.clinical_signoff)}`
      : "",
    ruleCount: typeof catalog.rule_count === "number" ? catalog.rule_count : rules.length,
    catalogId: String(catalog.catalog_id || version.catalog_id || ""),
    catalogVersion: String(catalog.catalog_version || version.catalog_version || ""),
    catalogHash: String(catalog.catalog_hash || version.catalog_hash || ""),
    singleRejectRules: rules
      .filter((rule) => Boolean(rule.single_reject))
      .map((rule) => compactText([rule.rule_id || rule.rule_code, rule.title || rule.rule_name], " · ")),
    sections: Array.from(grouped.values()),
    globalRules: [],
    reportSeverityRulesCount: 0,
  };
}

function buildRulePreview(version: SkillVersion | null): RulePreviewData | null {
  if (!version) {
    return null;
  }

  const chartQcCatalog = asRecord(version.chart_qc_catalog);
  if (chartQcCatalog) {
    const catalogPreview = buildCatalogRulePreview(version, chartQcCatalog);
    if (catalogPreview) {
      return catalogPreview;
    }
  }

  const authoringMeta = asRecord(version.authoring_meta) ?? {};
  const factsContract = asRecord(version.facts_contract) ?? {};
  const reportTemplate = asRecord(version.report_template) ?? {};
  const compiledDsl = asRecord(version.compiled_dsl) ?? {};

  const outputs = Array.isArray(factsContract.outputs) ? factsContract.outputs : [];
  const sections: RulePreviewSection[] = outputs
    .map((output) => {
      const record = asRecord(output);
      const checklist = asRecord(record?.checklist);
      const items = Array.isArray(checklist?.items) ? checklist.items : [];
      return {
        title: String(record?.checklist_category || record?.section_type || "未命名规则组"),
        sectionType: String(record?.section_type || record?.checklist_category || "未命名文书"),
        resultFileKey: String(record?.result_file_key || ""),
        itemCount: items.length,
        items: items
          .map((item) => {
            const rule = asRecord(item);
            return {
              id: String(rule?.id || ""),
              group: String(rule?.group || "规则"),
              field: String(rule?.field || "未命名字段"),
              check: String(rule?.check || ""),
              suggestion: String(rule?.suggestion || ""),
              ruleRef: String(rule?.rule_ref || ""),
              singleReject: Boolean(rule?.single_reject),
            };
          })
          .filter((item) => item.id || item.field || item.check),
      };
    })
    .filter((section) => section.itemCount > 0);

  const globalRules = (Array.isArray(compiledDsl.rules) ? compiledDsl.rules : [])
    .map((item) => {
      const rule = asRecord(item);
      return {
        id: String(rule?.rule_id || ""),
        checkpoint: String(rule?.checkpoint || "未命名全局规则"),
        condition: String(rule?.condition || ""),
        action: String(rule?.action || ""),
        severity: String(rule?.severity || ""),
      };
    })
    .filter((item) => item.id || item.checkpoint);

  const severityRules = Array.isArray(reportTemplate.severity_rules)
    ? reportTemplate.severity_rules
    : [];

  return {
    sourceTitle: String(authoringMeta.source_document_title || "未配置规则来源"),
    sourcePath: String(authoringMeta.source_document_path || ""),
    notes: String(authoringMeta.local_policy_notes || version.logic_notes || ""),
    ruleCount:
      typeof authoringMeta.rule_count === "number"
        ? authoringMeta.rule_count
        : sections.reduce((sum, section) => sum + section.itemCount, 0),
    singleRejectRules: asStringArray(authoringMeta.single_reject_rules),
    sections,
    globalRules,
    reportSeverityRulesCount: severityRules.length,
  };
}

export function ChartRulePreviewButton({
  skillId,
  skillName,
  buttonLabel = "规则依据/清单",
  buttonVariant = "outline",
  buttonSize = "sm",
  className,
}: Props) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [version, setVersion] = useState<SkillVersion | null>(null);

  const preview = useMemo(() => buildRulePreview(version), [version]);

  const handleOpen = useCallback(async (nextOpen: boolean) => {
    setOpen(nextOpen);
    if (!nextOpen) {
      return;
    }
    if (version || loading) {
      return;
    }
    setLoading(true);
    try {
      const versions = await listSkillVersions(skillId);
      const selected = versions.find((item) => item.is_published) ?? versions[0] ?? null;
      setVersion(selected);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "加载规则清单失败");
    } finally {
      setLoading(false);
    }
  }, [loading, skillId, version]);

  return (
    <>
      <Button
        size={buttonSize}
        variant={buttonVariant}
        className={className}
        onClick={() => void handleOpen(true)}
      >
        <BookOpenText className="h-3.5 w-3.5" />
        {buttonLabel}
      </Button>

      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setOpen(false);
          } else {
            void handleOpen(true);
          }
        }}
      >
        <DialogContent
          data-testid="chart-rule-preview-dialog"
          className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(760px,86vh)] sm:w-[92vw] sm:!max-w-[1100px]"
        >
          <DialogHeader className="shrink-0 border-b border-faint px-6 py-4 pr-12">
            <DialogTitle className="truncate">{skillName || "规则清单"}</DialogTitle>
            <DialogDescription>
              直接查看这条病历质控 skill 的规则依据、全局复核逻辑和分段检查项。
            </DialogDescription>
          </DialogHeader>
          {loading ? (
            <div className="flex min-h-0 flex-1 items-center justify-center">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            </div>
          ) : !preview ? (
            <div className="flex min-h-0 flex-1 items-center justify-center px-6 py-4">
              <div className="rounded-md border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
                暂未读取到规则清单。
              </div>
            </div>
          ) : (
            <Tabs defaultValue="basis" className="flex min-h-0 flex-1 flex-col gap-0">
              <div className="shrink-0 border-b border-faint px-6 py-3">
                <TabsList>
                  <TabsTrigger value="basis">规则依据</TabsTrigger>
                  <TabsTrigger value="checklists">规则清单</TabsTrigger>
                </TabsList>
              </div>
              <TabsContent value="basis" className="mt-0 min-h-0 flex-1 overflow-y-auto px-6 py-4 outline-none">
                <div className="space-y-4">
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-sm border border-border bg-secondary/40 px-3 py-3">
                      <div className="text-[12px] text-muted-foreground">结构化规则数</div>
                      <div className="mt-1 text-lg font-semibold text-foreground">{preview.ruleCount}</div>
                    </div>
                    <div className="rounded-sm border border-border bg-secondary/40 px-3 py-3">
                      <div className="text-[12px] text-muted-foreground">分段规则组</div>
                      <div className="mt-1 text-lg font-semibold text-foreground">{preview.sections.length}</div>
                    </div>
                    <div className="rounded-sm border border-border bg-secondary/40 px-3 py-3">
                      <div className="text-[12px] text-muted-foreground">全局复核规则</div>
                      <div className="mt-1 text-lg font-semibold text-foreground">{preview.globalRules.length}</div>
                    </div>
                    <div className="rounded-sm border border-border bg-secondary/40 px-3 py-3">
                      <div className="text-[12px] text-muted-foreground">严重缺陷升级规则</div>
                      <div className="mt-1 text-lg font-semibold text-foreground">{preview.reportSeverityRulesCount}</div>
                    </div>
                  </div>

                  <div className="grid gap-4 lg:grid-cols-[1.15fr_0.85fr]">
                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">规则来源</CardTitle>
                      </CardHeader>
                      <CardContent className="space-y-2 text-sm text-muted-foreground">
                        <div className="font-medium text-foreground">
                          {preview.sourceTitle || "未配置规则来源"}
                        </div>
                        {preview.catalogId ? (
                          <div className="flex flex-wrap gap-2">
                            <Badge variant="outline">{preview.catalogId}</Badge>
                            {preview.catalogVersion ? <Badge variant="secondary">{preview.catalogVersion}</Badge> : null}
                          </div>
                        ) : null}
                        {preview.catalogHash ? (
                          <div className="rounded-sm bg-secondary px-3 py-2 font-mono text-[12px] text-muted-foreground break-all">
                            catalog_hash: {preview.catalogHash}
                          </div>
                        ) : null}
                        {preview.sourcePath ? (
                          <div className="rounded-sm bg-secondary px-3 py-2 font-mono text-[12px] text-muted-foreground break-all">
                            {preview.sourcePath}
                          </div>
                        ) : null}
                        {preview.notes ? (
                          <p className="leading-6">{preview.notes}</p>
                        ) : null}
                      </CardContent>
                    </Card>

                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">单项否决规则</CardTitle>
                      </CardHeader>
                      <CardContent className="flex flex-wrap gap-2">
                        {preview.singleRejectRules.length > 0 ? preview.singleRejectRules.map((rule) => (
                          <Badge key={rule} variant="secondary">{rule}</Badge>
                        )) : (
                          <p className="text-sm text-muted-foreground">未标注单项否决规则。</p>
                        )}
                      </CardContent>
                    </Card>

                    <Card className="lg:col-span-2">
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">全局复核逻辑</CardTitle>
                      </CardHeader>
                      <CardContent>
                        {preview.globalRules.length > 0 ? (
                          <div className="grid gap-3 lg:grid-cols-2">
                            {preview.globalRules.map((rule) => (
                              <div key={rule.id} className="rounded-sm border border-border px-3 py-3">
                                <div className="flex items-start justify-between gap-3">
                                  <div className="text-sm font-medium text-foreground">{rule.checkpoint}</div>
                                  {rule.severity ? <Badge variant="outline">{rule.severity}</Badge> : null}
                                </div>
                                {rule.condition ? (
                                  <p className="mt-2 text-[12px] leading-5 text-muted-foreground">
                                    触发条件：{rule.condition}
                                  </p>
                                ) : null}
                                {rule.action ? (
                                  <p className="mt-1 text-[12px] leading-5 text-muted-foreground">
                                    输出动作：{rule.action}
                                  </p>
                                ) : null}
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p className="text-sm text-muted-foreground">暂无全局复核逻辑。</p>
                        )}
                      </CardContent>
                    </Card>
                  </div>
                </div>
              </TabsContent>
              <TabsContent value="checklists" className="mt-0 min-h-0 flex-1 overflow-y-auto px-6 py-4 outline-none">
                {preview.sections.length === 0 ? (
                  <div className="flex h-full items-center justify-center rounded-md border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
                    暂未读取到分段规则清单。
                  </div>
                ) : (
                  <div className="space-y-4">
                    {preview.sections.map((section) => (
                      <Card key={`${section.sectionType}-${section.resultFileKey || section.title}`}>
                        <CardHeader className="pb-2">
                          <div className="flex items-center justify-between gap-3">
                            <CardTitle className="text-sm">{section.title}</CardTitle>
                            <Badge variant="outline">{section.itemCount} 条</Badge>
                          </div>
                        </CardHeader>
                        <CardContent className="space-y-3">
                          {section.items.map((item) => (
                            <div key={item.id || `${section.title}-${item.ruleRef}-${item.field}`} className="rounded-sm border border-border px-3 py-3">
                              <div className="flex flex-wrap items-center gap-2">
                                {item.ruleRef ? <Badge variant="outline">{item.ruleRef}</Badge> : null}
                                {item.group ? <Badge variant="secondary">{item.group}</Badge> : null}
                                {item.singleReject ? <Badge>单项否决</Badge> : null}
                              </div>
                              <div className="mt-2 text-sm font-medium text-foreground">
                                {item.field}
                              </div>
                              {item.check ? (
                                <p className="mt-1 text-[12px] leading-6 text-muted-foreground">
                                  {item.check}
                                </p>
                              ) : null}
                              {item.suggestion ? (
                                <p className="mt-1 text-[12px] leading-6 text-muted-foreground">
                                  整改建议：{item.suggestion}
                                </p>
                              ) : null}
                            </div>
                          ))}
                        </CardContent>
                      </Card>
                    ))}
                  </div>
                )}
              </TabsContent>
            </Tabs>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
