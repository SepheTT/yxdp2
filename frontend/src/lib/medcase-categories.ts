import type { MedcaseCategory } from "@/lib/hospital-api";

export {
  assignMedcaseCategories, createMedcaseCategory, deleteMedcaseCategory,
  listMedcaseCategories, renameMedcaseCategory, type MedcaseCategory,
} from "@/lib/hospital-api";

export const MEDCASE_DND_MIME = "application/x-medcase-id";

export function categoryPath(categories: MedcaseCategory[], id: string): string {
  const names: string[] = [];
  const seen = new Set<string>();
  let node = categories.find((item) => item.id === id);
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    names.unshift(node.name);
    const parentId = node.parent_id;
    node = categories.find((item) => item.id === parentId);
  }
  return names.join(" / ");
}
