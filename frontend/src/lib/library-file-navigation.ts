import type { LibraryFile } from "./api";

export function getFileCategory(file: LibraryFile): "my_files" | "chat_attachments" | "ai_generated" | "system_knowledge_base" {
  if (file.source_channel === "chat_upload") {
    return "chat_attachments";
  }
  if (file.source_channel === "chat_artifact") {
    return "ai_generated";
  }
  // The system KB tab lists every system-wide document, however it arrived.
  if (file.source_channel === "system_kb_upload" || file.visibility_scope === "system") {
    return "system_knowledge_base";
  }
  return "my_files";
}

export function getFileHref(file: LibraryFile): string {
  const category = getFileCategory(file);
  const params = new URLSearchParams();
  params.set("file_id", file.file_id);
  params.set("category", category);
  if (category === "system_knowledge_base") {
    params.set("scope", "system");
  } else if (category === "my_files") {
    // The personal list remains personal; shared search hits open by ID.
    params.set("scope", "user");
  }
  return `/library?${params.toString()}`;
}

/**
 * The 未归类 node's folder id. The list endpoint reads it as "files with no
 * folder"; it is never a real folder, so it must not be offered as a move or
 * upload target.
 */
export const UNFILED_FOLDER_ID = "__unfiled__";

/** Where a 系统知识库 file came from, in plain words. */
export function systemSourceLabel(sourceChannel: string | null | undefined): string {
  if (sourceChannel === "system_kb_upload") return "资料库上传";
  if (sourceChannel === "content_release") return "随内容发布导入";
  return "早期导入";
}
