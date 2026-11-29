import type { LibraryFile } from "./api";
import { canQueryDocument, resolveAvailabilityState } from "./document-availability";

export const ordinaryFileExtensions = [".pdf", ".txt", ".md", ".docx"];

export function libraryMaterialIssue(file: LibraryFile, extensions: string[] = ordinaryFileExtensions) {
  if (!extensions.some(ext => file.original_name.toLowerCase().endsWith(ext))) return "文件格式不适用";
  if (file.lifecycle_status !== "active" || file.stored_file_exists === false || file.storage_status === "missing"
      || file.is_authoring_attachment) return "原件暂不可用";
  if (!file.original_name.toLowerCase().endsWith(".pdf")) return "";
  if (file.doc_id && file.active_parse_run_id && file.active_retrieval_projection_id && canQueryDocument(file)) return "";
  const confirmedUnreadable = file.latest_parse_run_id && !file.active_retrieval_projection_id
    && file.latest_ingest_failure_code === "ocr_quality_rejected"
    && file.document_quality?.issues.some(issue => issue.action === "upload_clear_copy" && issue.pages?.length);
  if (confirmedUnreadable) return "";
  return resolveAvailabilityState(file) === "failed" ? "暂不能核对原文，请更换或重新解析" : "等待原文解析";
}
