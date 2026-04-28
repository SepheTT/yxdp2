"use client";

import { GitCompareArrows, Loader2, RotateCcw } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import type { SkillNormalizerPreview } from "../types";

type RevisionPanelProps = {
  value: string;
  onChange: (value: string) => void;
  onRevise: () => void;
  submitting: boolean;
  reviewTypeDirty: boolean;
  currentPreview: SkillNormalizerPreview | null;
  previousPreview: SkillNormalizerPreview | null;
};

function PreviewSnapshot({
  title,
  preview,
}: {
  title: string;
  preview: SkillNormalizerPreview | null;
}) {
  return (
    <div className="rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] p-4">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="text-sm font-medium text-foreground">{title}</div>
        <Badge variant="outline">{preview ? "已生成" : "暂无"}</Badge>
      </div>
      {preview ? (
        <div className="space-y-3 text-sm text-muted-foreground">
          <p>触发条件：{preview.trigger_conditions.slice(0, 2).join("；") || "—"}</p>
          <p>判断要点：{preview.judgment_points.slice(0, 2).join("；") || "—"}</p>
          <p>章节：{preview.required_sections.slice(0, 3).join(" / ") || "—"}</p>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">还没有上一版预览。</p>
      )}
    </div>
  );
}

export default function RevisionPanel({
  value,
  onChange,
  onRevise,
  submitting,
  reviewTypeDirty,
  currentPreview,
  previousPreview,
}: RevisionPanelProps) {
  return (
    <div className="space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">修订区</div>
          <p className="text-sm text-muted-foreground">
            v1 走“重写 NL 后整体重生”的路径，不做字段级 diff。这里修改后会直接重新调用 revise API。
          </p>
        </div>
        <Button type="button" onClick={onRevise} disabled={submitting || !value.trim()}>
          {submitting ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="mr-1 h-3.5 w-3.5" />}
          修改 NL 重新生成
        </Button>
      </div>

      {reviewTypeDirty ? (
        <Alert className="border-amber-200 bg-amber-50">
          <GitCompareArrows className="h-4 w-4" />
          <AlertTitle>review 类型选择已变更</AlertTitle>
          <AlertDescription>
            当前 preview 还没吸收新的 review 类型，请点右上角按钮重新生成，让后端按你刚选的值重跑。
          </AlertDescription>
        </Alert>
      ) : null}

      <Textarea
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="min-h-[220px] rounded-2xl bg-white px-4 py-4 text-sm leading-7"
        placeholder="在这里继续优化你的方法描述..."
      />

      <div className="grid gap-4 xl:grid-cols-2">
        <PreviewSnapshot title="上一版 preview" preview={previousPreview} />
        <PreviewSnapshot title="当前 preview" preview={currentPreview} />
      </div>
    </div>
  );
}
