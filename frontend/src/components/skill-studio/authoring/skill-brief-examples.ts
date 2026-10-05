import draft from "../../../../../tasks/platform-capability/skill-brief/skill-brief-examples.v1.json";
import { getLibraryFileTextPreview, listLibraryFiles, listLibraryFolders } from "@/lib/api";

export type BriefExample = { id: string; topic: string; title: string; rough: string; detailed: string; notes: string };
export type BriefExamples = { schema_version: string; revision: string; examples: BriefExample[] };
export const draftBriefExamples: BriefExamples = draft;

export function parseBriefExamples(value: unknown): BriefExamples {
  const asset = value as Partial<BriefExamples> | null;
  if (!asset || asset.schema_version !== "skill_brief_examples_v1" || typeof asset.revision !== "string" || !asset.revision.trim() ||
      !Array.isArray(asset.examples) || asset.examples.length === 0) throw new Error("范例文件格式不正确。");
  const ids = new Set<string>();
  for (const e of asset.examples) {
    if (!e || [e.id, e.topic, e.title, e.rough, e.detailed, e.notes].some(v => typeof v !== "string" || !v.trim()) || ids.has(e.id)) {
      throw new Error("范例内容不完整，或编号重复。");
    }
    ids.add(e.id);
  }
  return asset as BriefExamples;
}

/** Use existing Library ACLs; ambiguity/truncation never chooses a random file. */
export async function loadBriefExamples(): Promise<BriefExamples> {
  const { folders } = await listLibraryFolders("system");
  const matches = folders.filter(f => f.folder_name === "skill-brief-examples" && !f.parent_folder_id);
  if (matches.length !== 1) throw new Error("管理员尚未配置唯一的需求范例文件夹。");
  const result = await listLibraryFiles({ scope: "system", folder_id: matches[0].folder_id, lifecycle_status: "active", page_size: 100 });
  // More than one page is not proof of a unique asset; ask the maintainer to
  // clean up rather than silently reading a partial inventory.
  if (result.total > result.items.length) throw new Error("范例文件列表未完整读取，请管理员整理文件夹。");
  const files = result.items.filter(f => f.original_name === "skill-brief-examples.v1.json");
  if (files.length !== 1) throw new Error("需求范例文件缺失或有多个有效版本，请管理员核对。");
  const preview = await getLibraryFileTextPreview(files[0].file_id);
  if (preview.truncated) throw new Error("需求范例文件预览被截断，无法完整加载。");
  return parseBriefExamples(JSON.parse(preview.content));
}
