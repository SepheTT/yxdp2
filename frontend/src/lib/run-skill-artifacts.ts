import type { ArtifactMeta, ChatInlineArtifact } from "./api";

export type RunSkillArtifactFile = {
  name: string;
  path?: string;
  size_bytes?: number;
};

export type RunSkillResultPayload = {
  skill_name?: string;
  output?: string;
  output_format?: string;
  run_id?: string;
  warnings?: string[];
  artifacts?: RunSkillArtifactFile[];
  inline_artifact?: ChatInlineArtifact | null;
  results?: Array<Record<string, unknown>>;
  /** v5: artifact metas embedded in tool_result JSON (stream + replay unified) */
  artifact_metas?: ArtifactMeta[];
};

export type RunSkillPanelData = {
  id: string;
  type: "html" | "markdown" | "svg";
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
};

export type RunSkillOutputDisplayType = "html" | "markdown" | "text";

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

  return null;
}

export function openRunSkillArtifact(
  parsedResult: RunSkillResultPayload | null,
  toolCallId: string,
  onOpenArtifact?: (data: RunSkillPanelData) => void,
): boolean {
  if (!onOpenArtifact) return false;
  const panelData = buildRunSkillPanelData(parsedResult, toolCallId);
  if (!panelData) return false;
  onOpenArtifact(panelData);
  return true;
}

export function formatArtifactSize(sizeBytes?: number): string {
  if (!sizeBytes) return "";
  return `${(sizeBytes / 1024).toFixed(1)}KB`;
}
