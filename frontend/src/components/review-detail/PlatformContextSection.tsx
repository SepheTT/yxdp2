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
              return (
                <div key={reviewType} className="rounded-md border px-3 py-2 text-xs space-y-1">
                  {schema?.schema_name && (
                    <div className="font-medium">{schema.schema_name}</div>
                  )}
                  <div className="flex gap-4 text-muted-foreground">
                    <span>识别 {info.sections_found ?? 0} 段</span>
                    <span>{info.total_pages ?? 0} 页</span>
                    <span>{((info.total_chars ?? 0) / 1000).toFixed(1)}k 字符</span>
                    {(info.not_identified_count ?? 0) > 0 && (
                      <span className="text-amber-600">
                        {info.not_identified_count} 缺失
                      </span>
                    )}
                  </div>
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
            <div className="flex gap-3 text-xs">
              <div className="flex items-center gap-1">
                <Pill className="h-3 w-3 text-muted-foreground" />
                <span>{patientFacts.medication_count ?? 0} 种药���</span>
              </div>
              <span>{patientFacts.diagnosis_count ?? 0} 条��断</span>
              <span>
                {patientFacts.has_allergies ? (
                  <span className="flex items-center gap-0.5">
                    <CheckCircle2 className="h-3 w-3 text-green-500" />
                    有过敏史
                  </span>
                ) : (
                  <span className="text-muted-foreground">无过敏记录</span>
                )}
              </span>
            </div>
          </div>
        )}

        {/* Clinical facts */}
        {clinicalFacts && (
          <div className="flex gap-3 text-xs">
            <span className="flex items-center gap-1">
              {clinicalFacts.has_clinical_typing ? (
                <CheckCircle2 className="h-3 w-3 text-green-500" />
              ) : (
                <AlertCircle className="h-3 w-3 text-amber-500" />
              )}
              临床归纳
            </span>
            <span className="flex items-center gap-1">
              {clinicalFacts.has_missing_info ? (
                <AlertCircle className="h-3 w-3 text-amber-500" />
              ) : (
                <CheckCircle2 className="h-3 w-3 text-green-500" />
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
              <div key={reviewType} className="flex flex-wrap gap-1.5">
                {Object.entries(exts).map(([extId, info]) => (
                  <Badge key={extId} variant="outline" className="text-[10px]">
                    {extId.replace(/_v\d+$/, "")} ({info.field_count ?? 0})
                  </Badge>
                ))}
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
