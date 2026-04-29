"use client";

import { AlertTriangle, CheckCircle2, ShieldAlert } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import type { SkillNormalizerPreview } from "../types";

type PreviewPanelProps = {
  preview: SkillNormalizerPreview;
  publishable: boolean;
};

function PreviewList({
  title,
  items,
  tone = "default",
}: {
  title: string;
  items: string[];
  tone?: "default" | "danger" | "warning";
}) {
  return (
    <div
      className={[
        "rounded-2xl border p-4",
        tone === "danger"
          ? "border-rose-200 bg-rose-50/80"
          : tone === "warning"
            ? "border-amber-200 bg-amber-50/80"
            : "border-border bg-white",
      ].join(" ")}
    >
      <div className="mb-3 text-sm font-medium text-foreground">{title}</div>
      <ul className="space-y-2">
        {items.length ? (
          items.map((item) => (
            <li key={item} className="flex gap-2 text-sm leading-6 text-foreground">
              <span className="mt-2 h-1.5 w-1.5 rounded-full bg-primary/60" />
              <span>{item}</span>
            </li>
          ))
        ) : (
          <li className="text-sm text-muted-foreground">暂无内容</li>
        )}
      </ul>
    </div>
  );
}

export default function PreviewPanel({ preview, publishable }: PreviewPanelProps) {
  const redMarkers = preview.degraded_markers.filter((item) => item.severity === "red");
  const yellowMarkers = preview.degraded_markers.filter((item) => item.severity === "yellow");

  return (
    <div className="space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">Preview</div>
          <p className="text-sm text-muted-foreground">
            这里展示的是医生视角的产出摘要，不暴露 blueprint、schema 或其它技术字段。
          </p>
        </div>
        <Badge variant={publishable ? "success" : "warning"}>
          {publishable ? "当前可进入发布准备" : "当前仍需修订"}
        </Badge>
      </div>

      {redMarkers.length ? (
        <Alert className="border-rose-200 bg-rose-50">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>存在红标降级提醒</AlertTitle>
          <AlertDescription>
            {redMarkers.map((item) => item.message).join("；")}
          </AlertDescription>
        </Alert>
      ) : null}

      {!redMarkers.length && yellowMarkers.length ? (
        <Alert className="border-amber-200 bg-amber-50">
          <AlertTriangle className="h-4 w-4" />
          <AlertTitle>存在黄色提醒</AlertTitle>
          <AlertDescription>
            {yellowMarkers.map((item) => item.message).join("；")}
          </AlertDescription>
        </Alert>
      ) : null}

      {publishable && !redMarkers.length && !yellowMarkers.length ? (
        <Alert className="border-emerald-200 bg-emerald-50">
          <CheckCircle2 className="h-4 w-4" />
          <AlertTitle>Preview 结构已闭合</AlertTitle>
          <AlertDescription>
            触发条件、判断要点和证据要求已经生成完毕，可以进入 dry-run 验证。
          </AlertDescription>
        </Alert>
      ) : null}

      <div className="grid gap-4 xl:grid-cols-2">
        <PreviewList title="触发条件" items={preview.trigger_conditions} />
        <PreviewList
          title="判断要点"
          items={preview.judgment_points}
          tone={redMarkers.length ? "danger" : yellowMarkers.length ? "warning" : "default"}
        />
        <PreviewList title="需要关注的病历章节" items={preview.required_sections} />
        <div className="space-y-4 rounded-2xl border border-border bg-white p-4">
          <div>
            <div className="mb-2 text-sm font-medium text-foreground">输出样式</div>
            <p className="text-sm leading-6 text-foreground">{preview.output_format}</p>
          </div>
          <div className="border-t border-border pt-4">
            <div className="mb-2 text-sm font-medium text-foreground">证据要求</div>
            <p className="text-sm leading-6 text-foreground">{preview.evidence_requirement}</p>
          </div>
        </div>
      </div>

      {preview.degraded_markers.length ? (
        <div className="grid gap-3">
          {preview.degraded_markers.map((marker) => (
            <div
              key={[marker.code, marker.message, marker.affected_line_name].join("-")}
              className={[
                "rounded-2xl border px-4 py-3 text-sm",
                marker.severity === "red"
                  ? "border-rose-200 bg-rose-50 text-rose-900"
                  : marker.severity === "yellow"
                    ? "border-amber-200 bg-amber-50 text-amber-900"
                    : "border-border bg-[rgba(248,250,252,0.8)] text-foreground",
              ].join(" ")}
            >
              <div className="mb-1 flex items-center gap-2">
                <Badge variant={marker.severity === "red" ? "danger" : marker.severity === "yellow" ? "warning" : "outline"}>
                  {marker.code}
                </Badge>
                {marker.affected_line_name ? (
                  <span className="text-xs text-muted-foreground">影响行：{marker.affected_line_name}</span>
                ) : null}
              </div>
              <div>{marker.message}</div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
