export type RichArtifactType = "document" | "table" | "chart" | "file";
export type RichArtifactRenderer = "document.v1" | "table.v1" | "chart.v1" | "file.v1";
export type RichChartKind = "bar" | "pie" | "line";
export type RichTableColumnType = "text" | "number" | "date";

export type RichArtifactCapabilities = {
  copy?: "rendered" | "data" | "fallback" | "none";
  download?: "fallback" | "image" | "none";
  edit?: "fallback" | "none";
  export?: Array<"csv" | "json" | "png" | "svg" | "pdf" | "docx">;
  viewSource?: boolean;
};

export type RichArtifactPathSource = {
  kind: "path";
  artifactId: string;
  path: string;
  contentType?: string;
  title?: string;
};

export type RichTableSpecV1 = {
  columns: Array<{ key: string; label: string; type?: RichTableColumnType }>;
  rows: Array<Record<string, string | number | boolean | null>>;
};

export type RichChartSpecV1 =
  | {
      chart_kind: "bar";
      data: Array<Record<string, string | number | null>>;
      encoding: { x: string; y: string; series?: string };
    }
  | {
      chart_kind: "pie";
      data: Array<Record<string, string | number | null>>;
      encoding: { category: string; value: string };
    }
  | {
      chart_kind: "line";
      data: Array<Record<string, string | number | null>>;
      encoding: { x: string; y: string; series?: string };
    };

export type RichArtifactEntry = {
  id: string;
  role: "primary" | "supporting";
  artifactType: RichArtifactType;
  renderer: RichArtifactRenderer;
  title: string;
  source:
    | RichArtifactPathSource
    | { kind: "inline_table"; spec: RichTableSpecV1 }
    | { kind: "inline_chart"; spec: RichChartSpecV1 };
  fallback?: RichArtifactPathSource;
  capabilities: RichArtifactCapabilities;
};

export type RichArtifactValidationError = {
  code: string;
  target?: string;
  message: string;
};

export type RichArtifactManifestValidation = {
  valid: boolean;
  entries: RichArtifactEntry[];
  primaryId: string | null;
  errors: RichArtifactValidationError[];
};

const ID_RE = /^[A-Za-z0-9._-]{1,80}$/;
const MAX_TITLE_CHARS = 120;
const MAX_TABLE_COLUMNS = 24;
const MAX_TABLE_ROWS = 500;
const MAX_TABLE_CELL_CHARS = 1000;
const MAX_CHART_POINTS = 200;

export function rendererForArtifactType(type: RichArtifactType): RichArtifactRenderer {
  switch (type) {
    case "document":
      return "document.v1";
    case "table":
      return "table.v1";
    case "chart":
      return "chart.v1";
    case "file":
      return "file.v1";
  }
}

export function capabilitiesForRichArtifact(type: RichArtifactType): RichArtifactCapabilities {
  switch (type) {
    case "table":
      return { copy: "data", download: "fallback", edit: "none", export: ["csv", "json"], viewSource: true };
    case "chart":
      return { copy: "data", download: "image", edit: "none", export: ["png", "svg", "json"], viewSource: true };
    case "file":
      return { copy: "none", download: "fallback", edit: "none", export: [], viewSource: false };
    case "document":
    default:
      return { copy: "rendered", download: "fallback", edit: "fallback", export: ["pdf", "docx"], viewSource: true };
  }
}

export function validateRichArtifactManifest(input: unknown): RichArtifactManifestValidation {
  const errors: RichArtifactValidationError[] = [];
  if (!isRecord(input)) {
    return { valid: false, entries: [], primaryId: null, errors: [err("manifest_shape_invalid", "manifest must be an object")] };
  }
  if (input.schema_version !== "yxdp2.rich_artifact.v1") {
    errors.push(err("schema_version_unsupported", "unsupported rich artifact schema"));
  }
  if (input.producer !== "default_agent") {
    errors.push(err("producer_unsupported", "producer must be default_agent"));
  }
  if (!Array.isArray(input.artifacts)) {
    errors.push(err("artifacts_missing", "manifest requires artifact entries"));
    return { valid: false, entries: [], primaryId: null, errors };
  }

  const ids = new Set<string>();
  const entries: RichArtifactEntry[] = [];
  for (const raw of input.artifacts) {
    const parsed = normalizeRichArtifactEntry(raw, ids);
    if (parsed.entry) entries.push(parsed.entry);
    errors.push(...parsed.errors);
  }

  const requestedPrimary = typeof input.primary_artifact_id === "string" ? input.primary_artifact_id.trim() : "";
  let primaryId: string | null = null;
  if (requestedPrimary) {
    primaryId = entries.some((entry) => entry.id === requestedPrimary) ? requestedPrimary : null;
    if (!primaryId) errors.push(err("primary_missing", "primary_artifact_id does not reference a valid entry", requestedPrimary));
  } else {
    const primaryEntries = entries.filter((entry) => entry.role === "primary");
    if (primaryEntries.length === 1) {
      primaryId = primaryEntries[0].id;
    } else if (primaryEntries.length > 1) {
      errors.push(err("duplicate_primary", "multiple primary artifacts are valid"));
    }
  }

  return { valid: errors.length === 0, entries, primaryId, errors };
}

function normalizeRichArtifactEntry(raw: unknown, ids: Set<string>): { entry: RichArtifactEntry | null; errors: RichArtifactValidationError[] } {
  const errors: RichArtifactValidationError[] = [];
  if (!isRecord(raw)) return { entry: null, errors: [err("entry_shape_invalid", "artifact entry must be an object")] };

  const id = typeof raw.id === "string" ? raw.id.trim() : "";
  if (!ID_RE.test(id) || ids.has(id)) {
    return { entry: null, errors: [err(ids.has(id) ? "duplicate_entry_id" : "artifact_id_invalid", "artifact id is invalid", id)] };
  }
  ids.add(id);

  const role = raw.role === "primary" || raw.role === "supporting" ? raw.role : null;
  const title = typeof raw.title === "string" ? raw.title.trim() : "";
  const artifactType = isRichArtifactType(raw.artifact_type) ? raw.artifact_type : null;
  const renderer = typeof raw.renderer === "string" ? raw.renderer : "";
  if (!role) errors.push(err("role_invalid", "role must be primary or supporting", id));
  if (!title || title.length > MAX_TITLE_CHARS) errors.push(err("title_invalid", "title is required and must be <= 120 chars", id));
  if (!artifactType || renderer !== rendererForArtifactType(artifactType)) {
    errors.push(err("renderer_unsupported", "artifact type and renderer do not match", id));
  }
  if (!role || !title || !artifactType || renderer !== rendererForArtifactType(artifactType)) {
    return { entry: null, errors };
  }

  const source = normalizeSource(raw.source, artifactType, id, errors);
  if (!source) return { entry: null, errors };
  const fallback = normalizeFallback(raw.fallback, artifactType, id, errors);
  if ((artifactType === "table" || artifactType === "chart") && !fallback) {
    errors.push(err("fallback_missing", "table/chart primary requires fallback", id));
  }
  if (errors.length) return { entry: null, errors };

  return {
    entry: {
      id,
      role,
      artifactType,
      renderer: rendererForArtifactType(artifactType),
      title,
      source,
      fallback,
      capabilities: capabilitiesForRichArtifact(artifactType),
    },
    errors,
  };
}

function normalizeSource(
  raw: unknown,
  artifactType: RichArtifactType,
  id: string,
  errors: RichArtifactValidationError[],
): RichArtifactEntry["source"] | null {
  if (!isRecord(raw)) {
    errors.push(err("source_invalid", "source must be an object", id));
    return null;
  }
  if (artifactType === "document" || artifactType === "file") {
    const source = normalizePathSource(raw);
    if (!source) errors.push(err("path_source_invalid", "path source is required", id));
    return source;
  }
  if (raw.kind !== "inline") {
    errors.push(err(`${artifactType}_source_invalid`, `${artifactType}.v1 requires inline spec`, id));
    return null;
  }
  if (artifactType === "table") {
    const spec = validateTableSpec(raw.spec, id, errors);
    return spec ? { kind: "inline_table", spec } : null;
  }
  const spec = validateChartSpec(raw.spec, id, errors);
  return spec ? { kind: "inline_chart", spec } : null;
}

function normalizeFallback(
  raw: unknown,
  artifactType: RichArtifactType,
  id: string,
  errors: RichArtifactValidationError[],
): RichArtifactPathSource | undefined {
  if (raw == null) return undefined;
  const fallback = isRecord(raw) ? normalizePathSource(raw) : null;
  if (!fallback && (artifactType === "table" || artifactType === "chart")) {
    errors.push(err("fallback_invalid", "fallback path is invalid", id));
  }
  return fallback || undefined;
}

function normalizePathSource(raw: Record<string, unknown>): RichArtifactPathSource | null {
  if (raw.kind !== "path") return null;
  const path = typeof raw.path === "string" ? raw.path.trim() : "";
  const artifactId = typeof raw.artifact_id === "string" ? raw.artifact_id.trim() : typeof raw.artifactId === "string" ? raw.artifactId.trim() : "";
  if (!path || !artifactId) return null;
  return {
    kind: "path",
    artifactId,
    path,
    contentType: typeof raw.content_type === "string" ? raw.content_type : undefined,
    title: typeof raw.title === "string" ? raw.title : undefined,
  };
}

function validateTableSpec(raw: unknown, id: string, errors: RichArtifactValidationError[]): RichTableSpecV1 | null {
  if (!isRecord(raw) || !Array.isArray(raw.columns) || !Array.isArray(raw.rows)) {
    errors.push(err("table_shape_invalid", "table spec must include columns and rows", id));
    return null;
  }
  if (!raw.columns.length || raw.columns.length > MAX_TABLE_COLUMNS || raw.rows.length > MAX_TABLE_ROWS) {
    errors.push(err("table_shape_invalid", "table exceeds v1 caps", id));
    return null;
  }
  const keys = new Set<string>();
  const columns: RichTableSpecV1["columns"] = [];
  for (const column of raw.columns) {
    if (!isRecord(column)) {
      errors.push(err("table_shape_invalid", "column must be an object", id));
      continue;
    }
    const key = typeof column.key === "string" ? column.key.trim() : "";
    const label = typeof column.label === "string" ? column.label.trim() : key;
    const type = isTableColumnType(column.type) ? column.type : "text";
    if (!key || keys.has(key)) {
      errors.push(err("table_shape_invalid", "column keys must be unique", id));
      continue;
    }
    keys.add(key);
    columns.push({ key, label: label || key, type });
  }
  const rows: RichTableSpecV1["rows"] = [];
  for (const row of raw.rows) {
    if (!isRecord(row)) {
      errors.push(err("table_shape_invalid", "row must be an object", id));
      continue;
    }
    const normalizedRow: Record<string, string | number | boolean | null> = {};
    for (const [key, value] of Object.entries(row)) {
      if (!keys.has(key)) {
        errors.push(err("table_shape_invalid", "row contains undeclared columns", id));
        continue;
      }
      if (typeof value === "string" && value.length > MAX_TABLE_CELL_CHARS) {
        errors.push(err("table_shape_invalid", "cell text is too long", id));
        continue;
      }
      if (typeof value === "number" && !Number.isFinite(value)) {
        errors.push(err("table_shape_invalid", "numeric table values must be finite", id));
        continue;
      }
      if (typeof value === "string" || typeof value === "number" || typeof value === "boolean" || value === null) {
        normalizedRow[key] = value;
      } else {
        errors.push(err("table_shape_invalid", "cell value type is invalid", id));
      }
    }
    rows.push(normalizedRow);
  }
  return errors.some((error) => error.target === id && error.code === "table_shape_invalid") ? null : { columns, rows };
}

function validateChartSpec(raw: unknown, id: string, errors: RichArtifactValidationError[]): RichChartSpecV1 | null {
  if (!isRecord(raw) || !Array.isArray(raw.data) || !isRecord(raw.encoding)) {
    errors.push(err("chart_encoding_invalid", "chart spec must include data and encoding", id));
    return null;
  }
  const kind = raw.chart_kind;
  if (kind !== "bar" && kind !== "pie" && kind !== "line") {
    errors.push(err("chart_encoding_invalid", "chart kind is invalid", id));
    return null;
  }
  if (!raw.data.length || raw.data.length > MAX_CHART_POINTS) {
    errors.push(err("chart_encoding_invalid", "chart data exceeds v1 caps", id));
    return null;
  }
  const encoding = raw.encoding;
  const numericKey = kind === "pie" ? stringField(encoding.value) : stringField(encoding.y);
  const labelKey = kind === "pie" ? stringField(encoding.category) : stringField(encoding.x);
  if (!numericKey || !labelKey) {
    errors.push(err("chart_encoding_invalid", "kind-specific encoding is missing", id));
    return null;
  }
  for (const point of raw.data) {
    if (!isRecord(point) || !Number.isFinite(point[numericKey])) {
      errors.push(err("chart_encoding_invalid", "numeric chart values must be finite numbers", id));
      return null;
    }
    if (kind === "pie" && typeof point[numericKey] === "number" && point[numericKey] < 0) {
      errors.push(err("chart_encoding_invalid", "pie chart values must be non-negative", id));
      return null;
    }
  }
  if (kind === "pie") {
    return {
      chart_kind: "pie",
      data: raw.data as Array<Record<string, string | number | null>>,
      encoding: { category: labelKey, value: numericKey },
    };
  }
  return {
    chart_kind: kind,
    data: raw.data as Array<Record<string, string | number | null>>,
    encoding: {
      x: labelKey,
      y: numericKey,
      series: stringField(encoding.series) || undefined,
    },
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isRichArtifactType(value: unknown): value is RichArtifactType {
  return value === "document" || value === "table" || value === "chart" || value === "file";
}

function isTableColumnType(value: unknown): value is RichTableColumnType {
  return value === "text" || value === "number" || value === "date";
}

function stringField(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function err(code: string, message: string, target?: string): RichArtifactValidationError {
  return { code, message, target };
}

export const richArtifactFixtures = {
  table: {
    id: "medication-table",
    role: "primary",
    artifactType: "table",
    renderer: "table.v1",
    title: "药品清单",
    source: {
      kind: "inline_table",
      spec: {
        columns: [
          { key: "name", label: "药品名称", type: "text" },
          { key: "category", label: "类别", type: "text" },
          { key: "count", label: "数量", type: "number" },
        ],
        rows: [
          { name: "阿司匹林", category: "抗血小板", count: 1 },
          { name: "二甲双胍", category: "降糖药", count: 2 },
          { name: "氨氯地平", category: "降压药", count: 1 },
        ],
      },
    },
    fallback: { kind: "path", artifactId: "art-medications", path: "medications.md", title: "药品清单.md" },
    capabilities: capabilitiesForRichArtifact("table"),
  } satisfies RichArtifactEntry,
  barChart: {
    id: "medication-category-bar",
    role: "primary",
    artifactType: "chart",
    renderer: "chart.v1",
    title: "药品类别数量",
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "bar",
        data: [
          { category: "降压药", value: 4 },
          { category: "降糖药", value: 3 },
          { category: "抗凝药", value: 2 },
        ],
        encoding: { x: "category", y: "value" },
      },
    },
    fallback: { kind: "path", artifactId: "art-chart-data", path: "chart-data.md", title: "图表数据.md" },
    capabilities: capabilitiesForRichArtifact("chart"),
  } satisfies RichArtifactEntry,
  pieChart: {
    id: "medication-category-pie",
    role: "primary",
    artifactType: "chart",
    renderer: "chart.v1",
    title: "药品类别占比",
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "pie",
        data: [
          { category: "降压药", value: 4 },
          { category: "降糖药", value: 3 },
          { category: "抗凝药", value: 2 },
        ],
        encoding: { category: "category", value: "value" },
      },
    },
    fallback: { kind: "path", artifactId: "art-chart-data", path: "chart-data.md", title: "图表数据.md" },
    capabilities: capabilitiesForRichArtifact("chart"),
  } satisfies RichArtifactEntry,
  lineChart: {
    id: "medication-line",
    role: "primary",
    artifactType: "chart",
    renderer: "chart.v1",
    title: "用药数量趋势",
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "line",
        data: [
          { day: "D1", value: 2 },
          { day: "D2", value: 4 },
          { day: "D3", value: 3 },
        ],
        encoding: { x: "day", y: "value" },
      },
    },
    fallback: { kind: "path", artifactId: "art-line-data", path: "line-data.md", title: "趋势数据.md" },
    capabilities: capabilitiesForRichArtifact("chart"),
  } satisfies RichArtifactEntry,
  document: {
    id: "medication-report",
    role: "primary",
    artifactType: "document",
    renderer: "document.v1",
    title: "药品审阅报告",
    source: { kind: "path", artifactId: "art-report", path: "report.md", contentType: "markdown", title: "报告.md" },
    capabilities: capabilitiesForRichArtifact("document"),
  } satisfies RichArtifactEntry,
  file: {
    id: "download-file",
    role: "primary",
    artifactType: "file",
    renderer: "file.v1",
    title: "可下载明细",
    source: { kind: "path", artifactId: "art-xlsx", path: "details.xlsx", contentType: "code", title: "details.xlsx" },
    capabilities: capabilitiesForRichArtifact("file"),
  } satisfies RichArtifactEntry,
};
