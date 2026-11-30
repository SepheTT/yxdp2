/**
 * Document formats the ingest pipeline (canonical_ingest_service) can actually
 * parse and index. Keep this list in sync with SUPPORTED_SOURCE_SUFFIXES there.
 *
 * RTF is accepted by the raw upload route but has no ingest support, so it is
 * deliberately excluded: offering it in the picker only produces files that
 * upload and then fail to become searchable.
 */
export const LIBRARY_DOCUMENT_EXTENSIONS = [
  ".pdf",
  ".doc",
  ".docx",
  ".txt",
  ".md",
  ".markdown",
  ".csv",
  ".tsv",
  ".xlsx",
  ".xls",
  ".html",
  ".htm",
] as const;

export const LIBRARY_DOCUMENT_ACCEPT = LIBRARY_DOCUMENT_EXTENSIONS.join(",");

export function isLibraryDocumentFile(name: string): boolean {
  const lower = String(name || "").toLowerCase();
  return LIBRARY_DOCUMENT_EXTENSIONS.some((ext) => lower.endsWith(ext));
}
