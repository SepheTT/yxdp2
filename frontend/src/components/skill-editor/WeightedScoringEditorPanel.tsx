"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Loader2, PlayCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Textarea } from "@/components/ui/textarea";
import type { SkillVersion, WeightedScoringPreviewResult } from "@/lib/api";
import { previewWeightedScoring } from "@/lib/api";

type WeightedScoringEditorPanelProps = {
  skillId: string;
  version: SkillVersion | null;
  showToast?: (type: "success" | "error", message: string) => void;
};

const PREVIEW_JSON_MAX_BYTES = 32 * 1024;
const PREVIEW_JSON_MAX_DEPTH = 6;

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function displayText(value: unknown, fallback = "未填写"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function readWeightedScoringConfig(version: SkillVersion | null): Record<string, unknown> | null {
  const bundle = asRecord(version?.authoring_bundle);
  if (bundle.archetype !== "weighted_scoring") {
    return null;
  }
  const config = asRecord(bundle.archetype_config);
  return Object.keys(config).length > 0 ? config : null;
}

function defaultValuesText(): string {
  return JSON.stringify(
    {
      drug_profile: {
        consistency_evaluation_passed: true,
        safety: { serious_adverse_reaction_signal: "未见明确严重风险信号" },
        special_population: { risk_level: "老年/肝肾功能异常/妊娠等人群说明充分" },
      },
      guideline: { recommendation_level: "强推荐或一线选择" },
      procurement: { supply_stability_level: "近 12 月供应稳定" },
      price: { decrease_percent: 35 },
    },
    null,
    2,
  );
}

function jsonDepth(value: unknown, depth = 0): number {
  if (Array.isArray(value)) {
    if (!value.length) return depth + 1;
    return Math.max(...value.map((item) => jsonDepth(item, depth + 1)));
  }
  if (value && typeof value === "object") {
    const entries = Object.values(value as Record<string, unknown>);
    if (!entries.length) return depth + 1;
    return Math.max(...entries.map((item) => jsonDepth(item, depth + 1)));
  }
  return depth + 1;
}

function parseValues(text: string): { values: Record<string, unknown>; error?: string } {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { values: {}, error: "结构化输入 JSON 格式不正确" };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { values: {}, error: "结构化输入必须是对象" };
  }
  let serialized = "";
  try {
    serialized = JSON.stringify(parsed);
  } catch {
    return { values: {}, error: "结构化输入嵌套过深，请控制在 6 层以内" };
  }
  const byteLength = new TextEncoder().encode(serialized).length;
  if (byteLength > PREVIEW_JSON_MAX_BYTES) {
    return { values: {}, error: "结构化输入过大，请控制在 32KB 以内" };
  }
  try {
    if (jsonDepth(parsed) > PREVIEW_JSON_MAX_DEPTH) {
      return { values: {}, error: "结构化输入嵌套过深，请控制在 6 层以内" };
    }
  } catch {
    return { values: {}, error: "结构化输入嵌套过深，请控制在 6 层以内" };
  }
  return { values: parsed as Record<string, unknown> };
}

export default function WeightedScoringEditorPanel({
  skillId,
  version,
  showToast,
}: WeightedScoringEditorPanelProps) {
  const config = useMemo(() => readWeightedScoringConfig(version), [version]);
  const [valuesText, setValuesText] = useState(defaultValuesText);
  const [previewing, setPreviewing] = useState(false);
  const [previewResult, setPreviewResult] = useState<WeightedScoringPreviewResult | null>(null);
  const [previewResultSnapshot, setPreviewResultSnapshot] = useState("");
  const parsedValues = useMemo(() => parseValues(valuesText), [valuesText]);
  const previewPayload = useMemo(() => {
    if (!version?.skill_version_id || parsedValues.error) return null;
    return {
      base_version_id: version.skill_version_id,
      values: parsedValues.values,
    };
  }, [parsedValues.error, parsedValues.values, version?.skill_version_id]);
  const previewPayloadSnapshot = useMemo(() => {
    if (!previewPayload) return `invalid:${version?.skill_version_id || ""}:${valuesText}`;
    return JSON.stringify(previewPayload);
  }, [previewPayload, valuesText, version?.skill_version_id]);
  const previewPayloadSnapshotRef = useRef(previewPayloadSnapshot);
  const valueSources = Array.isArray(config?.value_sources) ? config.value_sources : [];
  const indicators = Array.isArray(config?.indicators) ? config.indicators : [];
  const previewStale = Boolean(
    previewResult && previewResultSnapshot && previewPayloadSnapshot !== previewResultSnapshot,
  );

  useEffect(() => {
    previewPayloadSnapshotRef.current = previewPayloadSnapshot;
  }, [previewPayloadSnapshot]);

  useEffect(() => {
    setPreviewResult(null);
    setPreviewResultSnapshot("");
  }, [skillId, version?.skill_version_id]);

  const handlePreview = useCallback(async () => {
    if (!previewPayload || parsedValues.error) {
      showToast?.("error", parsedValues.error || "缺少版本信息");
      return;
    }
    const requestSnapshot = previewPayloadSnapshot;
    setPreviewing(true);
    try {
      const result = await previewWeightedScoring(skillId, previewPayload);
      if (previewPayloadSnapshotRef.current !== requestSnapshot) {
        showToast?.("error", "结构化输入已变化，请重新运行评分预览。");
        return;
      }
      setPreviewResult(result);
      setPreviewResultSnapshot(requestSnapshot);
      const score = displayText(result.summary?.total_score, "0");
      const grade = displayText(result.summary?.grade, "未分级");
      if (result.degraded_reason === "weighted_scoring_no_input_values") {
        showToast?.("error", "未提供可评分字段，请补充资料后重新运行。");
      } else {
        showToast?.("success", `评分预览完成：${score} 分，${grade}`);
      }
    } catch (err) {
      showToast?.("error", err instanceof Error ? err.message : "评分预览失败");
    } finally {
      setPreviewing(false);
    }
  }, [parsedValues.error, previewPayload, previewPayloadSnapshot, showToast, skillId]);

  if (!config || !version) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-sm">加权评分</CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">当前版本不是 weighted_scoring archetype。</CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-3">
          <CardTitle className="text-sm">加权评分</CardTitle>
          <Badge variant="secondary">Phase 4a</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
          Phase 4a 是确定性评分预览，不保存版本、不写 review_artifact；药事会正式结论需按原始资料复核。
        </div>

        <section className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-sm font-medium">结构化输入</h3>
            <Button
              size="sm"
              className="h-8"
              disabled={previewing || Boolean(parsedValues.error)}
              onClick={handlePreview}
              title={parsedValues.error || undefined}
            >
              {previewing ? (
                <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" />
              ) : (
                <PlayCircle className="mr-1 h-3.5 w-3.5" />
              )}
              运行评分预览
            </Button>
          </div>
          <Textarea
            rows={10}
            value={valuesText}
            className="font-mono text-xs"
            onChange={(event) => setValuesText(event.target.value)}
          />
          {parsedValues.error ? <p className="text-xs text-destructive">{parsedValues.error}</p> : null}
        </section>

        {previewResult ? (
          <section className="space-y-3 rounded-md border border-border p-3">
            {previewStale ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                结构化输入已变化，当前显示的是上一次预览结果。请重新运行评分预览。
              </div>
            ) : null}
            {previewResult.degraded_reason === "weighted_scoring_no_input_values" ? (
              <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
                未提供可评分字段，无法形成可靠综合评价。请补充药品资料、价格或院内采购记录后重新运行。
              </div>
            ) : null}
            <div className="grid gap-2 md:grid-cols-3">
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">总分</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.total_score)}</div>
              </div>
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">等级</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.grade)}</div>
              </div>
              <div className="rounded-md bg-muted/50 p-2 text-xs">
                <div className="text-muted-foreground">完整性</div>
                <div className="mt-1 text-base font-semibold">{displayText(previewResult.summary?.completeness)}</div>
              </div>
            </div>
            <div className="max-h-48 overflow-auto rounded-md border border-border">
              <table className="w-full text-xs">
                <thead className="bg-muted/60 text-muted-foreground">
                  <tr>
                    <th className="px-2 py-1 text-left">指标</th>
                    <th className="px-2 py-1 text-left">权重</th>
                    <th className="px-2 py-1 text-left">规则得分</th>
                    <th className="px-2 py-1 text-left">折算</th>
                    <th className="px-2 py-1 text-left">依据</th>
                  </tr>
                </thead>
                <tbody>
                  {(previewResult.indicator_scores ?? []).map((row, index) => (
                    <tr key={index} className="border-t border-border">
                      <td className="px-2 py-1">
                        <div>{displayText(row.indicator)}</div>
                        {row.indicator_id ? (
                          <div className="mt-0.5 text-[11px] text-muted-foreground">{displayText(row.indicator_id)}</div>
                        ) : null}
                      </td>
                      <td className="px-2 py-1">{displayText(row.weight)}</td>
                      <td className="px-2 py-1">{displayText(row.points)}</td>
                      <td className="px-2 py-1">{displayText(row.weighted_score)}</td>
                      <td className="px-2 py-1">{displayText(row.basis)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}

        <Separator />

        <section className="grid gap-3 lg:grid-cols-2">
          <div className="space-y-2">
            <h3 className="text-sm font-medium">数据字段</h3>
            <div className="max-h-56 overflow-auto rounded-md border border-border">
              {valueSources.map((item, index) => {
                const source = asRecord(item);
                return (
                  <div key={index} className="border-b border-border px-3 py-2 text-xs last:border-b-0">
                    <div className="font-medium">{displayText(source.label ?? source.source_id)}</div>
                    <div className="mt-1 text-muted-foreground">{displayText(source.data_path)}</div>
                  </div>
                );
              })}
            </div>
          </div>
          <div className="space-y-2">
            <h3 className="text-sm font-medium">指标树</h3>
            <div className="max-h-56 overflow-auto rounded-md border border-border">
              {indicators.map((item, index) => {
                const indicator = asRecord(item);
                const children = Array.isArray(indicator.children) ? indicator.children : [];
                return (
                  <div key={index} className="border-b border-border px-3 py-2 text-xs last:border-b-0">
                    <div className="font-medium">{displayText(indicator.label ?? indicator.id)}</div>
                    <div className="mt-1 space-y-1 text-muted-foreground">
                      {children.map((child, childIndex) => {
                        const childRecord = asRecord(child);
                        return (
                          <div key={childIndex}>
                            {displayText(childRecord.label ?? childRecord.id)} · 权重 {displayText(childRecord.weight)}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      </CardContent>
    </Card>
  );
}
