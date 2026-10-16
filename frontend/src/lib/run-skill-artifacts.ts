import type { ArtifactMeta, ChatInlineArtifact } from "./api";
import type { CheckRunnerReportValue } from "@/components/skill-run/CheckRunnerReport";
import type { KnowledgeGrounding } from "./knowledge-grounding";
import {
  validateRichArtifactManifest,
  type RichArtifactEntry,
} from "./rich-artifacts";

export type RunSkillArtifactFile = {
  name: string;
  path?: string;
  size_bytes?: number;
};

export type SessionFileResult = {
  artifactId: string;
  title: string;
  sourceRunId?: string;
  sourceArtifactPath?: string;
  sizeBytes?: number;
};

export type RunSkillResultPayload = {
  skill_name?: string;
  output?: string;
  output_format?: string;
  run_id?: string;
  answer_surface?: string;
  surface_reason?: string;
  warnings?: string[];
  artifacts?: RunSkillArtifactFile[];
  inline_artifact?: ChatInlineArtifact | null;
  knowledge_grounding?: KnowledgeGrounding;
  answer_projection?: {
    mode?: string;
    primary_artifact?: boolean;
    auto_open?: boolean;
    reason?: string;
    artifact_id?: string;
    content_type?: string;
    line_count?: number;
    char_count?: number;
    rich_primary_id?: string;
    rich_artifact?: unknown;
    rich_artifacts?: unknown[];
    hidden_sidecar_paths?: string[];
  };
  results?: Array<Record<string, unknown>>;
  /** Host-saved structured result of the run (e.g. a check_runner/v1 report). */
  output_object?: unknown;
  /** v5: artifact metas embedded in tool_result JSON (stream + replay unified) */
  artifact_metas?: ArtifactMeta[];
  session_files?: Array<{
    artifact_id?: string;
    title?: string;
    source_run_id?: string;
    source_artifact_path?: string;
    size_bytes?: number;
  }>;
  session_files_auto_open?: boolean;
  trace?: {
    terminal_result?: {
      terminal_reason?: string;
      status?: string;
      child_run_id?: string;
      artifacts?: RunSkillArtifactFile[];
      artifact_metas?: ArtifactMeta[];
    };
  };
};

export type RunSkillPanelData = {
  id: string;
  type: "html" | "markdown" | "svg" | "text";
  code: string;
  language: string;
  title?: string;
  interactive?: boolean;
  artifactId?: string;
  currentVersion?: number;
  editable?: boolean;
  storedArtifact?: {
    runId: string;
    filename: string;
    summary?: string;
  };
  richArtifact?: RichArtifactEntry;
};

export type RunSkillOutputDisplayType = "html" | "markdown" | "text";

export type RunSkillDownloadMessagePart = {
  type?: string;
  text?: unknown;
  toolInvocation?: {
    toolCallId?: unknown;
    toolName?: unknown;
    result?: unknown;
  };
};

export type HiddenPinnedRunDownload = {
  toolCallId: string;
  runId: string;
  artifacts: RunSkillArtifactFile[];
};

export function isHiddenPinnedRunSkillPart(
  parts: readonly RunSkillDownloadMessagePart[] | undefined,
  index: number,
): boolean {
  const part = parts?.[index];
  if (!part || part.type !== "tool-invocation") return false;
  const invocation = part.toolInvocation;
  if (!invocation || invocation.toolName !== "run_skill") return false;
  const toolCallId = String(invocation.toolCallId || "");
  if (!toolCallId.startsWith("pinned-")) return false;
  return Boolean(parts?.slice(index + 1).some((p) => p.type === "text"));
}

export function parseRunSkillResult(result: unknown): RunSkillResultPayload | null {
  if (!result) return null;
  if (typeof result === "string") {
    try {
      return JSON.parse(result) as RunSkillResultPayload;
    } catch {
      return null;
    }
  }
  if (typeof result === "object") {
    return result as RunSkillResultPayload;
  }
  return null;
}

/**
 * A host-saved check_runner/v1 object report carried by a run_skill result.
 * Only the shape the shared report component reads is accepted; anything else
 * keeps the ordinary text rendering.
 */
export function checkRunnerReportFromRunSkillResult(
  parsedResult: RunSkillResultPayload | null,
): CheckRunnerReportValue | null {
  const value = parsedResult?.output_object;
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const report = value as Record<string, unknown>;
  const binding = report.binding as Record<string, unknown> | undefined;
  const tableRef = binding?.table_ref as Record<string, unknown> | undefined;
  const completion = report.completion as Record<string, unknown> | undefined;
  if (
    report.schema_version !== "check_runner/v1"
    || report.kind !== "object"
    || !["checks", "units", "cells", "basis", "pairs"].every((key) => Array.isArray(report[key]))
    || !tableRef || typeof tableRef !== "object" || !Array.isArray(tableRef.row_indices)
    || !completion || typeof completion !== "object"
  ) {
    return null;
  }
  return value as CheckRunnerReportValue;
}

/** Cells a reader sees: issues-only reports hide cleared cells but keep issues, needs-manual and unfinished checks. */
export function visibleCheckCells(report: CheckRunnerReportValue): CheckRunnerReportValue["cells"] {
  return report.result_scope === "issues"
    ? report.cells.filter(c => ["issue", "manual_required", "not_checked"].includes(c.code))
    : report.cells;
}

/** One reading line for a check report: overall verdict plus per-conclusion counts. */
export function checkRunnerReportSummary(report: CheckRunnerReportValue): string {
  const counts = new Map<string, number>();
  const cells = visibleCheckCells(report);
  for (const cell of cells) {
    const label = cell.code_label || "未标注";
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  const verdict = typeof report.verdict === "string" && report.verdict.trim() ? report.verdict.trim() : "未给出";
  const parts = Array.from(counts, ([label, count]) => `${label} ${count} 项`).join("，");
  return parts
    ? `检查结论：${verdict}（共 ${cells.length} 项：${parts}）`
    : `检查结论：${verdict}`;
}

export function sessionFilesFromRunSkillResult(
  parsedResult: RunSkillResultPayload | null,
): SessionFileResult[] {
  if (!parsedResult) return [];

  const explicit = Array.isArray(parsedResult.session_files)
    ? parsedResult.session_files
    : [];
  const terminal = parsedResult.trace?.terminal_result;
  const legacyMetas = terminal?.terminal_reason === "child_skill_success"
    && terminal.status === "success"
    && Array.isArray(terminal.artifact_metas)
    ? terminal.artifact_metas
    : [];
  const childRunId = terminal?.child_run_id;
  const legacyArtifacts = Array.isArray(terminal?.artifacts) ? terminal.artifacts : [];
  const legacyByName = new Map(
    legacyArtifacts
      .filter((artifact) => typeof artifact?.name === "string" && artifact.name.trim())
      .map((artifact) => [artifact.name.trim().split(/[\\/]/).pop() || artifact.name.trim(), artifact]),
  );

  const values = explicit.length > 0
    ? explicit.map((entry) => ({
        artifact_id: entry.artifact_id,
        title: entry.title,
        source_run_id: entry.source_run_id,
        source_artifact_path: entry.source_artifact_path,
        size_bytes: entry.size_bytes,
      }))
    : legacyMetas.map((meta) => {
        const title = typeof meta.title === "string" ? meta.title.trim() : "";
        const artifact = legacyByName.get(title.split(/[\\/]/).pop() || title);
        return {
          artifact_id: meta.artifact_id,
          title,
          source_run_id: childRunId,
          source_artifact_path: artifact?.path || artifact?.name,
          size_bytes: artifact?.size_bytes,
        };
      });

  const results: SessionFileResult[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const artifactId = typeof value.artifact_id === "string" ? value.artifact_id.trim() : "";
    if (!artifactId || seen.has(artifactId)) continue;
    seen.add(artifactId);
    results.push({
      artifactId,
      title: typeof value.title === "string" && value.title.trim() ? value.title.trim() : "生成文件",
      sourceRunId: typeof value.source_run_id === "string" && value.source_run_id.trim()
        ? value.source_run_id.trim()
        : undefined,
      sourceArtifactPath: typeof value.source_artifact_path === "string" && value.source_artifact_path.trim()
        ? value.source_artifact_path.trim()
        : undefined,
      sizeBytes: typeof value.size_bytes === "number" && Number.isFinite(value.size_bytes)
        ? value.size_bytes
        : undefined,
    });
  }
  return results;
}

function normalizeRunSkillArtifacts(value: unknown): RunSkillArtifactFile[] {
  if (!Array.isArray(value)) return [];
  const artifacts: RunSkillArtifactFile[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const candidate = item as Partial<RunSkillArtifactFile>;
    if (typeof candidate.name !== "string" || !candidate.name.trim()) continue;
    const artifact: RunSkillArtifactFile = { name: candidate.name };
    if (typeof candidate.path === "string" && candidate.path.trim()) {
      artifact.path = candidate.path;
    }
    if (typeof candidate.size_bytes === "number" && Number.isFinite(candidate.size_bytes)) {
      artifact.size_bytes = candidate.size_bytes;
    }
    artifacts.push(artifact);
  }
  return artifacts;
}

export function collectHiddenPinnedRunDownloads(
  parts: readonly RunSkillDownloadMessagePart[] | undefined,
): HiddenPinnedRunDownload[] {
  if (!parts || parts.length === 0) return [];
  const downloads: HiddenPinnedRunDownload[] = [];
  const seen = new Set<string>();

  for (let index = 0; index < parts.length; index += 1) {
    if (!isHiddenPinnedRunSkillPart(parts, index)) continue;
    const invocation = parts[index]?.toolInvocation;
    const parsed = parseRunSkillResult(invocation?.result);
    const runId = typeof parsed?.run_id === "string" ? parsed.run_id : "";
    if (!runId) continue;

    const artifacts = normalizeRunSkillArtifacts(parsed?.artifacts);
    const uniqueArtifacts: RunSkillArtifactFile[] = [];
    for (const artifact of artifacts) {
      const filePath = artifact.path || artifact.name;
      const key = `${runId}\u0000${filePath}`;
      if (seen.has(key)) continue;
      seen.add(key);
      uniqueArtifacts.push(artifact);
    }
    if (uniqueArtifacts.length > 0) {
      downloads.push({
        toolCallId: String(invocation?.toolCallId || ""),
        runId,
        artifacts: uniqueArtifacts,
      });
    }
  }

  return downloads;
}

export function getRunSkillOutputDisplayType(
  parsedResult: RunSkillResultPayload | null,
): RunSkillOutputDisplayType | null {
  if (!parsedResult || typeof parsedResult.output !== "string" || !parsedResult.output) {
    return null;
  }
  if (
    parsedResult.output_format === "html"
    || parsedResult.output_format === "markdown"
    || parsedResult.output_format === "text"
  ) {
    return parsedResult.output_format;
  }
  if (!parsedResult.output_format) {
    return "text";
  }
  return null;
}

export function isStoredHtmlArtifact(
  value: unknown,
): value is ChatInlineArtifact & { kind: "stored_html"; artifact_type: "html" } {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<ChatInlineArtifact>;
  return candidate.kind === "stored_html"
    && candidate.artifact_type === "html"
    && typeof candidate.run_id === "string"
    && typeof candidate.filename === "string";
}

export function isStoredSvgArtifact(
  value: unknown,
): value is ChatInlineArtifact & { kind: "stored_svg"; artifact_type: "svg" } {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<ChatInlineArtifact>;
  return candidate.kind === "stored_svg"
    && candidate.artifact_type === "svg"
    && typeof candidate.run_id === "string"
    && typeof candidate.filename === "string";
}

function _firstMeta(parsedResult: RunSkillResultPayload | null): ArtifactMeta | null {
  if (!parsedResult || !parsedResult.artifact_metas) return null;
  return parsedResult.artifact_metas[0] || null;
}

export function artifactPanelTypeForContentType(
  contentType?: string,
): RunSkillPanelData["type"] {
  if (contentType === "html") return "html";
  if (contentType === "markdown") return "markdown";
  if (contentType === "svg") return "svg";
  if (contentType === "text") return "text";
  return "text";
}

export function buildArtifactMetaPanelData(
  meta: ArtifactMeta,
  toolCallId: string,
): RunSkillPanelData | null {
  if (!meta || typeof meta.artifact_id !== "string" || !meta.artifact_id) return null;
  return {
    id: `artifact-${toolCallId}-${meta.artifact_id}`,
    type: artifactPanelTypeForContentType(meta.content_type),
    code: "",
    language: meta.content_type || "text",
    title: meta.title || "生成结果",
    artifactId: meta.artifact_id,
    currentVersion: meta.current_version,
    editable: meta.editable,
  };
}

function isPrimaryTextOutputMeta(parsedResult: RunSkillResultPayload, meta: ArtifactMeta | null): meta is ArtifactMeta {
  if (!meta) return false;
  if (!Array.isArray(parsedResult.artifact_metas) || parsedResult.artifact_metas.length !== 1) return false;
  if (Array.isArray(parsedResult.artifacts) && parsedResult.artifacts.length > 0) return false;
  return meta.source_type === "job_run"
    && meta.content_type === "text"
    && typeof meta.artifact_id === "string"
    && meta.artifact_id.length > 0;
}

function isSubstantialTextOutput(output: string): boolean {
  if (output.length > 500) return true;
  return output.split(/\r\n?|\n/).filter((line) => line.trim()).length >= 18;
}

function isMatchingSingleJobRunMeta(
  parsedResult: RunSkillResultPayload,
  meta: ArtifactMeta | null,
  contentType: "markdown" | "text",
): meta is ArtifactMeta {
  if (!meta) return false;
  if (!Array.isArray(parsedResult.artifact_metas) || parsedResult.artifact_metas.length !== 1) return false;
  if (Array.isArray(parsedResult.artifacts) && parsedResult.artifacts.length > 0) return false;
  return meta.source_type === "job_run"
    && meta.content_type === contentType
    && typeof meta.artifact_id === "string"
    && meta.artifact_id.length > 0;
}

function hasMatchingProducerSelectedProjection(
  parsedResult: RunSkillResultPayload,
  meta: ArtifactMeta,
): boolean {
  const projection = parsedResult.answer_projection;
  if (!projection || typeof projection !== "object") return false;
  return projection.mode === "summary_plus_artifact"
    && projection.primary_artifact === true
    && projection.auto_open === true
    && projection.artifact_id === meta.artifact_id;
}

export function findProducerSelectedArtifactMeta(
  parsedResult: RunSkillResultPayload | null,
): ArtifactMeta | null {
  if (!parsedResult) return null;
  const projection = parsedResult.answer_projection;
  if (!projection || typeof projection !== "object") return null;
  if (projection.mode !== "summary_plus_artifact") return null;
  if (projection.primary_artifact !== true) return null;
  if (projection.auto_open !== true) return null;
  if (typeof projection.artifact_id !== "string" || !projection.artifact_id) return null;
  if (Array.isArray(parsedResult.artifacts) && parsedResult.artifacts.length > 0) return null;
  const metas = Array.isArray(parsedResult.artifact_metas) ? parsedResult.artifact_metas : [];
  return metas.find((meta) => (
    meta.source_type === "job_run"
    && meta.artifact_id === projection.artifact_id
    && (meta.content_type === parsedResult.output_format || meta.content_type === "text" || meta.content_type === "markdown")
  )) || null;
}

export function normalizeRichProjectionEntry(projection: NonNullable<RunSkillResultPayload["answer_projection"]>): RichArtifactEntry | null {
  const richArtifacts = Array.isArray(projection.rich_artifacts)
    ? projection.rich_artifacts
    : projection.rich_artifact
      ? [projection.rich_artifact]
      : [];
  if (!richArtifacts.length) return null;
  const manifest = {
    schema_version: "yxdp2.rich_artifact.v1",
    producer: "default_agent",
    primary_artifact_id: projection.rich_primary_id,
    artifacts: richArtifacts,
  };
  const validation = validateRichArtifactManifest(manifest);
  if (!validation.valid || !validation.primaryId) return null;
  return validation.entries.find((entry) => entry.id === validation.primaryId) || null;
}

export function richArtifactPathArtifactId(entry: RichArtifactEntry | null): string {
  if (!entry) return "";
  if (entry.source.kind === "path") return entry.source.artifactId;
  return entry.fallback?.artifactId || "";
}

export function richArtifactDownloadPath(entry: RichArtifactEntry | null): string {
  if (!entry) return "";
  if (entry.source.kind === "path") return entry.source.path;
  return entry.fallback?.path || "";
}

export function buildDefaultAgentRichPanelDataFromProjection(
  projection: NonNullable<RunSkillResultPayload["answer_projection"]>,
  toolCallId: string,
  runId?: string,
): RunSkillPanelData | null {
  if (projection.mode !== "rich_summary_plus_artifact") return null;
  if (typeof projection.artifact_id !== "string" || !projection.artifact_id) return null;
  const entry = normalizeRichProjectionEntry(projection);
  const artifactId = richArtifactPathArtifactId(entry);
  if (!entry || artifactId !== projection.artifact_id) return null;
  const downloadPath = richArtifactDownloadPath(entry);
  return {
    id: `rich-${toolCallId}-${entry.id}`,
    type: "text",
    code: "",
    language: entry.artifactType,
    title: entry.title,
    artifactId,
    editable: false,
    richArtifact: entry,
    storedArtifact: runId && downloadPath
      ? {
          runId,
          filename: downloadPath,
        }
      : undefined,
  };
}

function hasRichProducerSelectedProjection(
  parsedResult: RunSkillResultPayload,
): { entry: RichArtifactEntry; artifactId: string } | null {
  const projection = parsedResult.answer_projection;
  if (!projection || typeof projection !== "object") return null;
  if (projection.mode !== "rich_summary_plus_artifact") return null;
  if (projection.primary_artifact !== true) return null;
  if (projection.auto_open !== true) return null;
  if (typeof projection.artifact_id !== "string" || !projection.artifact_id) return null;
  const entry = normalizeRichProjectionEntry(projection);
  const artifactId = richArtifactPathArtifactId(entry);
  if (!entry || artifactId !== projection.artifact_id) return null;
  return { entry, artifactId };
}

export function buildRunSkillPanelData(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
): RunSkillPanelData | null {
  if (!parsedResult) return null;
  const meta = _firstMeta(parsedResult);

  if (isStoredHtmlArtifact(parsedResult.inline_artifact)) {
    return {
      id: `skill-${toolCallId}`,
      type: "html",
      code: "",
      language: "html",
      title: parsedResult.inline_artifact.title || parsedResult.skill_name || "技能输出",
      interactive: true,
      artifactId: meta?.artifact_id,
      currentVersion: meta?.current_version,
      editable: meta?.editable,
      storedArtifact: {
        runId: parsedResult.inline_artifact.run_id,
        filename: parsedResult.inline_artifact.filename,
        summary: parsedResult.inline_artifact.summary,
      },
    };
  }

  if (isStoredSvgArtifact(parsedResult.inline_artifact)) {
    return {
      id: `skill-${toolCallId}`,
      type: "svg",
      code: "",
      language: "svg",
      title: parsedResult.inline_artifact.title || parsedResult.skill_name || "技能输出",
      artifactId: meta?.artifact_id,
      currentVersion: meta?.current_version,
      editable: meta?.editable,
      storedArtifact: {
        runId: parsedResult.inline_artifact.run_id,
        filename: parsedResult.inline_artifact.filename,
        summary: parsedResult.inline_artifact.summary,
      },
    };
  }

  if (!parsedResult.output) return null;

  // Only open artifact panel for content that looks like a real document/artifact,
  // not for intermediate skill output that happens to contain markdown or small HTML.
  // Stored HTML artifacts (files written to /output/) are already handled above.

  // Inline HTML: only if explicitly marked as artifact
  if (parsedResult.output_format === "html" && parsedResult.output.includes("data-artifact-mode")) {
    return {
      id: `skill-${toolCallId}`,
      type: "html",
      code: parsedResult.output,
      language: "html",
      title: parsedResult.skill_name || "技能输出",
      interactive: true,
      artifactId: meta?.artifact_id,
      currentVersion: meta?.current_version,
      editable: meta?.editable,
    };
  }

  // Markdown: open in panel if it's a substantial document (not a short chat reply)
  if (parsedResult.output_format === "markdown" && parsedResult.output.length > 500) {
    return {
      id: `skill-${toolCallId}`,
      type: "markdown",
      code: parsedResult.output,
      language: "markdown",
      title: parsedResult.skill_name || "技能输出",
      artifactId: meta?.artifact_id,
      currentVersion: meta?.current_version,
      editable: meta?.editable,
    };
  }

  if (
    parsedResult.output_format === "text"
    && isPrimaryTextOutputMeta(parsedResult, meta)
    && isSubstantialTextOutput(parsedResult.output)
  ) {
    return {
      id: `skill-${toolCallId}`,
      type: "text",
      code: parsedResult.output,
      language: "text",
      title: parsedResult.skill_name || meta.title || "技能输出",
      artifactId: meta.artifact_id,
      currentVersion: meta.current_version,
      editable: meta.editable,
    };
  }

  return null;
}

export function buildDefaultAgentProducerSelectedPanelData(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
): RunSkillPanelData | null {
  if (!parsedResult || typeof parsedResult.output !== "string" || !parsedResult.output) return null;
  const outputFormat = parsedResult.output_format;
  if (outputFormat !== "markdown" && outputFormat !== "text") return null;
  const meta = findProducerSelectedArtifactMeta(parsedResult);
  if (!meta) return null;
  if (meta.content_type !== outputFormat) return null;
  if (!hasMatchingProducerSelectedProjection(parsedResult, meta)) return null;
  if (!isSubstantialTextOutput(parsedResult.output)) return null;

  return {
    id: `skill-${toolCallId}`,
    type: outputFormat,
    code: parsedResult.output,
    language: outputFormat,
    title: parsedResult.skill_name || meta.title || "技能输出",
    artifactId: meta.artifact_id,
    currentVersion: meta.current_version,
    editable: meta.editable,
  };
}

export function buildDefaultAgentRichPanelData(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
): RunSkillPanelData | null {
  if (!parsedResult) return null;
  const rich = hasRichProducerSelectedProjection(parsedResult);
  if (!rich) return null;
  const meta = Array.isArray(parsedResult.artifact_metas)
    ? parsedResult.artifact_metas.find((candidate) => candidate.artifact_id === rich.artifactId)
    : undefined;
  const panel = buildDefaultAgentRichPanelDataFromProjection(parsedResult.answer_projection!, toolCallId, parsedResult.run_id);
  return panel ? { ...panel, currentVersion: meta?.current_version || 1 } : null;
}

export function buildRunSkillAutoOpenPanelData(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
): RunSkillPanelData | null {
  const panelData = buildRunSkillPanelData(parsedResult, toolCallId);
  if (!panelData) return null;
  return panelData.type === "text" ? null : panelData;
}

export function openRunSkillArtifact(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
  onOpenArtifact?: (data: RunSkillPanelData) => void,
): boolean {
  if (!onOpenArtifact) return false;
  const panelData = buildRunSkillAutoOpenPanelData(parsedResult, toolCallId);
  if (!panelData) return false;
  onOpenArtifact(panelData);
  return true;
}

export function formatArtifactSize(sizeBytes?: number): string {
  if (!sizeBytes) return "";
  return `${(sizeBytes / 1024).toFixed(1)}KB`;
}
