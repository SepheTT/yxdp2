import type { LaunchContract } from "@/lib/api";

type SkillCardCopySource = {
  clinical_intent?: string | null;
  display_description?: string | null;
  skill_category?: string | null;
  skill_code?: string | null;
  skill_name?: string | null;
  skill_scope?: string | null;
  launch_contract?: LaunchContract | null;
  output_object_types?: string[] | null;
};

function clean(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function looksLikeInternalCode(value: string): boolean {
  return /^[a-z0-9_.:/-]+$/i.test(value) && /[_:/-]/.test(value);
}

function lacksChineseCopy(value: string): boolean {
  const hasChinese = /[\u3400-\u9fff]/.test(value);
  const latinLetters = value.match(/[A-Za-z]/g)?.length ?? 0;
  return !hasChinese && latinLetters >= 8;
}

function formatFileType(value: string): string {
  const normalized = value.trim().replace(/^\./, "");
  if (!normalized) return "";
  if (normalized.toLowerCase() === "markdown") return "Markdown";
  if (/^[a-z0-9]+$/i.test(normalized) && normalized.length <= 5) {
    return normalized.toUpperCase();
  }
  return normalized;
}

export function capabilityUseLine(item: SkillCardCopySource): string {
  for (const description of [clean(item.display_description), clean(item.clinical_intent)]) {
    if (description && !looksLikeInternalCode(description) && !lacksChineseCopy(description)) {
      return description;
    }
  }

  const category = clean(item.skill_category);
  if (category === "drug") {
    return "适合用药审查、处方点评和药学分析。";
  }
  if (category === "disease") {
    return "适合专病风险评估和管理建议。";
  }
  if (category === "general") {
    return "适合资料整理、调研、写作或文件生成。";
  }
  return "适合按说明完成指定任务。";
}

export function capabilityInputLine(item: SkillCardCopySource): string {
  const contract = item.launch_contract;
  const fileTypes = contract?.accepts_file_types?.map(formatFileType).filter(Boolean) ?? [];

  if (fileTypes.length > 0) {
    return `需要：上传 ${fileTypes.slice(0, 3).join(" / ")}${fileTypes.length > 3 ? " 等文件" : ""}`;
  }
  if (contract?.requires_upload || contract?.needs_case_pdf || item.skill_scope === "case") {
    return "需要：上传病例或相关材料";
  }
  if (contract?.mode === "workspace") {
    return "需要：输入内容，可继续编辑";
  }
  if (contract?.mode === "chat") {
    return "需要：直接描述需求";
  }
  return "需要：按提示输入材料";
}

export function capabilityOutputLine(item: SkillCardCopySource): string {
  const surface = item.launch_contract?.result_surface;
  if (surface === "chat_session") {
    return "产出：对话回复和过程记录";
  }
  if (surface === "workspace_editor") {
    return "产出：可继续编辑的内容";
  }
  if (surface === "artifact_preview" || surface === "table_batch_report") {
    return "产出：可预览或下载的结果文件";
  }
  if (surface === "review_detail") {
    return "产出：结构化审查结果";
  }

  const outputs = item.output_object_types ?? [];
  if (outputs.some((item) => ["html", "markdown", "docx", "pptx", "xlsx", "pdf"].includes(clean(item).toLowerCase()))) {
    return "产出：可保存的文件";
  }
  return "产出：分析结果或文件";
}
