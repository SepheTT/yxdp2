"use client";

import React from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  localPolicyNotes: string;
  onChange: (value: string) => void;
};

export function ClinicalLogicPanel({ localPolicyNotes, onChange }: Props) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">临床判断指导</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          用自然语言描述本院、本科室或您个人的临床判断逻辑和特殊规则。系统在执行检查项时会参考这些内容作为判定依据。
        </p>
        <div className="space-y-1.5">
          <Label htmlFor="clinical-logic-notes">判断指导说明</Label>
          <Textarea
            id="clinical-logic-notes"
            placeholder={"例如：\n· 对于使用华法林的患者，如果 INR>3.0 但没有出血表现，应标为「需关注」而非「不合理」\n· 我院消化内科要求所有内镜检查后 24 小时内必须有病程记录\n· 对 80 岁以上患者，抗凝治疗门槛应更严格\n· 围术期预防用药我院执行标准为≤48小时（比指南宽松）"}
            value={localPolicyNotes}
            onChange={(e) => onChange(e.target.value)}
            rows={8}
            className="resize-y text-sm"
          />
        </div>
      </CardContent>
    </Card>
  );
}
