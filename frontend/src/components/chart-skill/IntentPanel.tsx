"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  clinicalIntent: string;
  logicNotes: string;
  onIntentChange: (value: string) => void;
  onNotesChange: (value: string) => void;
};

export function IntentPanel({
  clinicalIntent,
  logicNotes,
  onIntentChange,
  onNotesChange,
}: Props) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">临床意图</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="clinical-intent">技能目标</Label>
          <Textarea
            id="clinical-intent"
            placeholder="描述这个技能要解决什么临床问题..."
            value={clinicalIntent}
            onChange={(e) => onIntentChange(e.target.value)}
            rows={3}
            className="resize-none"
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="logic-notes">逻辑说明</Label>
          <Textarea
            id="logic-notes"
            placeholder="补充审核逻辑、重点关注方向..."
            value={logicNotes}
            onChange={(e) => onNotesChange(e.target.value)}
            rows={3}
            className="resize-none"
          />
        </div>
      </CardContent>
    </Card>
  );
}
