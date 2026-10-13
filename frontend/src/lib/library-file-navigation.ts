import type { LibraryFile } from "./api";

export function getFileCategory(file: LibraryFile): "my_files" | "chat_attachments" | "ai_generated" | "system_knowledge_base" {
  if (file.source_channel === "system_kb_upload") {
    return "system_knowledge_base";
  }
  if (file.source_channel === "chat_upload") {
    return "chat_attachments";
  }
  if (file.source_channel === "chat_artifact") {
    return "ai_generated";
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
