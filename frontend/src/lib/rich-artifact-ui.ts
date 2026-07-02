import type { RichArtifactEntry, RichArtifactType } from "./rich-artifacts";

export function richArtifactTypeLabel(input: RichArtifactEntry | RichArtifactType | null | undefined): string {
  const type = typeof input === "string" ? input : input?.artifactType;
  if (type === "table") return "表格";
  if (type === "chart") return "图表";
  if (type === "document") return "文档";
  if (type === "file") return "文件";
  return "Artifact";
}

export function normalizeRichArtifactPath(path: string | null | undefined): string {
  const raw = String(path || "").trim().replace(/\\/g, "/");
  const withoutLeadingSlash = raw.replace(/^\/+/, "");
  const withoutOutputPrefix = withoutLeadingSlash.startsWith("output/")
    ? withoutLeadingSlash.slice("output/".length)
    : withoutLeadingSlash;
  const segments = withoutOutputPrefix.split("/").filter(Boolean);
  if (!segments.length || segments.some((segment) => segment === "." || segment === "..")) return "";
  return segments.join("/");
}

export function richArtifactPrimaryPath(entry: RichArtifactEntry | null | undefined): string {
  if (!entry) return "";
  if (entry.fallback?.path) return entry.fallback.path;
  if (entry.source.kind === "path") return entry.source.path;
  return "";
}

export function richArtifactPathsMatch(left: string | null | undefined, right: string | null | undefined): boolean {
  const normalizedLeft = normalizeRichArtifactPath(left);
  const normalizedRight = normalizeRichArtifactPath(right);
  return !!normalizedLeft && normalizedLeft === normalizedRight;
}

export function richArtifactChipSuffix(entry: RichArtifactEntry | null | undefined): string {
  return entry ? `· ${richArtifactTypeLabel(entry)}` : "";
}

export function shouldShowRichArtifactCopyAction(entry: RichArtifactEntry | null | undefined): boolean {
  const mode = entry?.capabilities.copy;
  return !!mode && mode !== "none";
}

export function shouldShowRichArtifactDownloadAction(entry: RichArtifactEntry | null | undefined): boolean {
  const mode = entry?.capabilities.download;
  return !!mode && mode !== "none";
}

export function richArtifactCopyTooltip(entry: RichArtifactEntry | null | undefined, copied: boolean): string {
  if (copied) return "已复制";
  const mode = entry?.capabilities.copy;
  if (mode === "data") return "复制结构化数据";
  if (mode === "rendered") return "复制内容";
  if (mode === "fallback") return "复制完整内容";
  return "暂无可复制内容";
}

export function richArtifactDownloadTooltip(entry: RichArtifactEntry | null | undefined): string {
  const mode = entry?.capabilities.download;
  if (mode === "image") return "下载图表图片";
  if (entry?.artifactType === "file") return "下载原始文件";
  if (mode === "fallback") return "下载完整内容";
  return "暂无可下载内容";
}
