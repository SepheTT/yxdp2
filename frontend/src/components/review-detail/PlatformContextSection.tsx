"use client";

import {
  FileText,
  Brain,
  Blocks,
  Pill,
  CheckCircle2,
  AlertCircle,
} from "lucide-react";
import type { PlatformContext } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  context: PlatformContext;
};

export function PlatformContextSection({ context }: Props) {
  const sectionSchemas = context.section_schemas || {};
  const docSections = context.document_sections || {};
  const patientFacts = context.patient_facts_summary;
  const clinicalFacts = context.clinical_facts_summary;
  const extensionFacts = context.extension_facts || {};
  const extensionStatus = context.extension_facts_status || "skipped";
  const showReviewTypeLabel = Object.keys(docSections).length > 1;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-sm">平台底座上下文</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Document sections */}
        {Object.keys(docSections).length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <FileText className="h-3.5 w-3.5" />
              文书分段
            </div>
            {Object.entries(docSections).map(([reviewType, info]) => {
              const schema = sectionSchemas[reviewType];
              const sectionNames = (info as Record<string, unknown>).section_names as Array<{section_type?: string; instance_name?: string}> | undefined;
              const notIdentified = (info as Record<string, unknown>).not_identified as string[] | undefined;
              return (
                <div key={reviewType} className="rounded-md border border-faint px-3 py-2 text-xs space-y-1.5 mb-1.5">
                  {schema?.schema_name && (
                    <div className="font-medium">
                      {schema.schema_name}
                      {showReviewTypeLabel && <span className="text-muted-foreground ml-1">({reviewType})</span>}
                    </div>
                  )}
                  <div className="flex gap-4 text-muted-foreground">
                    <span>识别 {info.sections_found ?? 0} 段</span>
                    <span>{info.total_pages ?? 0} 页</span>
                    <span>{((info.total_chars ?? 0) / 1000).toFixed(1)}k 字符</span>
                  </div>
                  {sectionNames && sectionNames.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {sectionNames.map((s, i) => (
                        <Badge key={i} variant="outline" className="text-[10px]">
                          {s.instance_name || s.section_type || "未知"}
                        </Badge>
                      ))}
                    </div>
                  )}
                  {notIdentified && notIdentified.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      <span className="text-warning-fg text-[10px]">缺失：</span>
                      {notIdentified.map((s, i) => (
                        <Badge key={i} variant="destructive" className="text-[10px]">
                          {s}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* Patient facts */}
        {patientFacts && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <Brain className="h-3.5 w-3.5" />
              患者事实
            </div>
            <div className="space-y-1.5 text-xs">
              <div className="flex gap-3">
                <div className="flex items-center gap-1">
                  <Pill className="h-3 w-3 text-muted-foreground" />
                  <span>{patientFacts.medication_count ?? 0} 种药物</span>
                </div>
                <span>{patientFacts.diagnosis_count ?? 0} 条诊断</span>
                <span>
                  {patientFacts.has_allergies ? (
                    <span className="flex items-center gap-0.5">
                      <CheckCircle2 className="h-3 w-3 text-success-fg" />
                      有过敏史
                    </span>
                  ) : (
                    <span className="text-muted-foreground">无过敏记录</span>
                  )}
                </span>
              </div>
              {patientFacts.medications && patientFacts.medications.length > 0 && (
                <div>
                  <span className="text-muted-foreground">药物：</span>
                  <span>{patientFacts.medications.join("、")}</span>
                </div>
              )}
              {patientFacts.diagnoses && patientFacts.diagnoses.length > 0 && (
                <div>
                  <span className="text-muted-foreground">诊断：</span>
                  <span>{patientFacts.diagnoses.join("、")}</span>
                </div>
              )}
              {patientFacts.allergies && patientFacts.allergies.length > 0 && (
                <div>
                  <span className="text-muted-foreground">过敏：</span>
                  <span>{patientFacts.allergies.join("、")}</span>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Clinical facts */}
        {clinicalFacts && (
          <div className="flex gap-3 text-xs">
            <span className="flex items-center gap-1">
              {clinicalFacts.has_clinical_typing ? (
                <CheckCircle2 className="h-3 w-3 text-success-fg" />
              ) : (
                <AlertCircle className="h-3 w-3 text-warning-fg" />
              )}
              临床归纳
            </span>
            <span className="flex items-center gap-1">
              {clinicalFacts.has_missing_info ? (
                <AlertCircle className="h-3 w-3 text-warning-fg" />
              ) : (
                <CheckCircle2 className="h-3 w-3 text-success-fg" />
              )}
              缺口检测
            </span>
          </div>
        )}

        {/* Extension facts */}
        {Object.keys(extensionFacts).length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <Blocks className="h-3.5 w-3.5" />
              扩展事实
              <Badge
                variant={extensionStatus === "ready" ? "default" : "secondary"}
                className="text-[10px] ml-1"
              >
                {extensionStatus}
              </Badge>
            </div>
            {Object.entries(extensionFacts).map(([reviewType, exts]) => (
              <div key={reviewType} className="space-y-1">
                {showReviewTypeLabel && <div className="text-[10px] text-muted-foreground">{reviewType}</div>}
                {Object.entries(exts).map(([extId, info]) => {
                  const fields = (info as Record<string, unknown>).fields as Record<string, string> | undefined;
                  return (
                    <div key={extId} className="rounded-md border border-faint px-2 py-1.5 text-xs">
                      <div className="font-medium">{extId.replace(/_v\d+$/, "")} ({info.field_count ?? 0} 字段)</div>
                      {fields && Object.keys(fields).length > 0 && (
                        <div className="mt-1 space-y-0.5 text-muted-foreground">
                          {Object.entries(fields).map(([k, v]) => (
                            <div key={k} className="break-words line-clamp-3">
                              <span className="font-medium">{k}：</span>{v}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
