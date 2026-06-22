type ArtifactDisplayTypeInput = {
  downloadFilename?: string | null;
  title?: string | null;
  contentType?: string | null;
  previewable?: boolean;
};

const EXTENSION_LABELS: Record<string, string> = {
  csv: "CSV",
  doc: "DOC",
  docx: "DOCX",
  htm: "HTML",
  html: "HTML",
  json: "JSON",
  log: "Text",
  md: "Markdown",
  mdx: "Markdown",
  pdf: "PDF",
  ppt: "PPT",
  pptx: "PPTX",
  svg: "SVG",
  ts: "TS",
  tsx: "TSX",
  tsv: "TSV",
  txt: "Text",
  xls: "XLS",
  xlsx: "XLSX",
  zip: "ZIP",
};

function extensionFromName(value?: string | null): string | null {
  if (!value) return null;
  const withoutQuery = value.trim().split(/[?#]/, 1)[0];
  const baseName = withoutQuery.split(/[\\/]/).pop() || withoutQuery;
  const match = /\.([A-Za-z0-9]{1,10})$/.exec(baseName);
  if (!match || !/[A-Za-z]/.test(match[1])) return null;
  return match[1].toLowerCase();
}

export function getArtifactDisplayTypeLabel(input: ArtifactDisplayTypeInput): string {
  const downloadExtension = extensionFromName(input.downloadFilename);
  if (downloadExtension) {
    return EXTENSION_LABELS[downloadExtension] || downloadExtension.toUpperCase();
  }

  const titleExtension = extensionFromName(input.title);
  if (titleExtension && EXTENSION_LABELS[titleExtension]) {
    return EXTENSION_LABELS[titleExtension];
  }

  if (input.previewable === false) return "File";

  switch (input.contentType) {
    case "markdown":
      return "Markdown";
    case "html":
      return "HTML";
    case "svg":
      return "SVG";
    case "code":
      return "Code";
    case "text":
      return "Text";
    default:
      return "Document";
  }
}
