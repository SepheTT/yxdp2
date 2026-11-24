import type { LibraryFile } from "@/lib/api";
import { resolveAvailabilityState } from "@/lib/document-availability";

const SOURCE_EXTENSIONS = [".pdf", ".docx", ".md", ".txt"];

export function supportsLibraryDocumentSource(filename: string) {
  const lower = filename.toLowerCase();
  return SOURCE_EXTENSIONS.some(extension => lower.endsWith(extension));
}

export function getLibraryFileQaAvailability(file: LibraryFile) {
  if (file.lifecycle_status !== "active") {
    return { kind: "unavailable", reason: file.lifecycle_status === "deleted" ? "这份文件已删除。" : "这份文件已归档。" } as const;
  }
  if (file.is_authoring_attachment) return { kind: "unavailable", reason: "这份附件随能力使用。" } as const;
  if (!supportsLibraryDocumentSource(file.original_name)) {
    return { kind: "unavailable", reason: "这类文件可查阅，暂不支持问原文。" } as const;
  }

  const summary = file.document_source_qa_summary;
  if (summary?.state === "available" || summary?.state === "available_with_limits") {
    return { kind: "available", limited: summary.state === "available_with_limits" } as const;
  }
  const processing = resolveAvailabilityState(file);
  if (processing === "deferred" || summary?.reason === "ingest_deferred") {
    return { kind: "deferred" } as const;
  }
  if (summary?.reason === "document_not_readable") {
    return { kind: "unavailable", reason: "当前账号无权问这份原文，请联系资料管理员。" } as const;
  }
  const inFlight = file.availability_state === "processing"
    || ["pending", "running"].includes(file.parse_status ?? "")
    || ["pending", "queued", "running", "processing"].includes(file.index_status ?? "")
    || ["queued", "running"].includes(file.latest_ingest_request_status ?? "");
  if (summary?.state === "processing" || (!summary && inFlight)) {
    return { kind: "processing" } as const;
  }
  if (summary?.state === "failed" || processing === "failed") {
    return { kind: "failed" } as const;
  }
  return {
    kind: "unavailable",
    reason: file.doc_id ? "暂时无法确认能否问原文，请刷新后查看。" : "这份文件仅供查阅。",
  } as const;
}

export function libraryFileQaLabel(kind: ReturnType<typeof getLibraryFileQaAvailability>["kind"]) {
  if (kind === "available") return "能";
  return kind === "processing" ? "不能（处理中）" : "不能";
}
