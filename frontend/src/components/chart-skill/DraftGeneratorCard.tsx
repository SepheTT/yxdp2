"use client";

import { useCallback, useState } from "react";
import { toast } from "sonner";
import { Loader2, Sparkles, CheckCircle2, Info } from "lucide-react";
import {
  chartStudioGenerateDraft,
  type ChartDraftResponse,
  type ChartDraftSuggestion,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  skillId: string;
  clinicalIntent: string;
  onApplySuggestions: (draft: ChartDraftResponse) => void;
};

function sourceIcon(source: string) {
  switch (source) {
    case "preset":
      return <Info className="h-3 w-3 text-blue-500" />;
    case "intent_inference":
      return <Sparkles className="h-3 w-3 text-amber-500" />;
    default:
      return <CheckCircle2 className="h-3 w-3 text-muted-foreground" />;
  }
}

function sourceLabel(source: string): string {
  switch (source) {
    case "preset": return "预设";
    case "intent_inference": return "意图推断";
    default: return source;
  }
}

export function DraftGeneratorCard({ skillId, clinicalIntent, onApplySuggestions }: Props) {
  const [generating, setGenerating] = useState(false);
  const [draft, setDraft] = useState<ChartDraftResponse | null>(null);

  const handleGenerate = useCallback(async () => {
    setGenerating(true);
    try {
      const result = await chartStudioGenerateDraft(skillId, {
        clinical_intent: clinicalIntent,
      });
      setDraft(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "生成失败");
    } finally {
      setGenerating(false);
    }
  }, [skillId, clinicalIntent]);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">草稿生成器</CardTitle>
          <Button
            size="sm"
            variant="outline"
            disabled={generating}
            onClick={handleGenerate}
          >
            {generating ? (
              <Loader2 className="mr-1 h-3 w-3 animate-spin" />
            ) : (
              <Sparkles className="mr-1 h-3 w-3" />
            )}
            生成建议
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          根据临床意图自动生成配置建议，可选择性采纳
        </p>
      </CardHeader>
      <CardContent>
        {!draft ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            点击"生成建议"开始
          </p>
        ) : (
          <div className="space-y-3">
            {draft.suggestions.map((suggestion, idx) => (
              <div
                key={idx}
                className="flex items-start gap-2 rounded-md border p-3 text-sm"
              >
                {sourceIcon(suggestion.source)}
                <div className="flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-medium">{suggestion.field}</span>
                    <Badge variant="outline" className="text-[10px]">
                      {sourceLabel(suggestion.source)}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted-foreground mt-0.5">
                    {suggestion.reason}
                  </p>
                  <p className="text-xs mt-0.5">{suggestion.value_summary}</p>
                </div>
              </div>
            ))}

            <Button
              size="sm"
              className="w-full"
              onClick={() => onApplySuggestions(draft)}
            >
              <CheckCircle2 className="mr-1 h-3 w-3" />
              采纳全部建议
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
