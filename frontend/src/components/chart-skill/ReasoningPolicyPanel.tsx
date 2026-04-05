"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  localPolicyNotes: string;
  onChange: (value: string) => void;
};

export function ReasoningPolicyPanel({ localPolicyNotes, onChange }: Props) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">判定策略</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          本地策略说明会作为上下文传递给推理引擎，用于补充规则之外的判断倾向和科室偏好。
        </p>
        <div className="space-y-1.5">
          <Label htmlFor="policy-notes">本地策略说明</Label>
          <Textarea
            id="policy-notes"
            placeholder="例：本科室对PPI使用持保守态度，超过14天的PPI使用需要明确指征。对于卒中患者双抗方案，严格按照指南21天+90天分期..."
            value={localPolicyNotes}
            onChange={(e) => onChange(e.target.value)}
            rows={5}
            className="resize-none text-sm"
          />
        </div>
      </CardContent>
    </Card>
  );
}
