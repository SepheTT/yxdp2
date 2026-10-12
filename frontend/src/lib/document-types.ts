/** Canonical library upload/identity classification values and labels. */
export const DOCUMENT_TYPES = [
  { value: "guideline", label: "指南" },
  { value: "paper", label: "论文" },
  { value: "consensus", label: "共识" },
  { value: "policy", label: "制度" },
  { value: "other", label: "其他" },
  { value: "drug_label", label: "药品说明书" },
] as const;
export type DocumentType = typeof DOCUMENT_TYPES[number]["value"];
export function documentTypeLabel(value: string) {
  return DOCUMENT_TYPES.find(t => t.value === value)?.label ?? value;
}
