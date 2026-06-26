import assert from "node:assert/strict";

import { capabilityInputLine, capabilityOutputLine, capabilityUseLine } from "./skill-card-copy";

assert.equal(
  capabilityUseLine({
    clinical_intent: "用于快速核对住院患者的用药风险。",
    display_description: "general-medication-review",
    skill_category: "drug",
  }),
  "用于快速核对住院患者的用药风险。",
);

assert.equal(
  capabilityUseLine({
    display_description: "Generate, edit, and read PowerPoint presentations.",
    skill_category: "general",
  }),
  "适合资料整理、调研、写作或文件生成。",
);

assert.equal(
  capabilityUseLine({
    display_description: "面向 Excel/XLS/CSV 处方表的批量点评。",
    skill_category: "drug",
  }),
  "面向 Excel/XLS/CSV 处方表的批量点评。",
);

assert.equal(
  capabilityInputLine({
    launch_contract: {
      mode: "chat",
      entry_label: "对话",
      result_surface: "chat_session",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "session",
    },
  }),
  "需要：直接描述需求",
);

assert.equal(
  capabilityInputLine({
    launch_contract: {
      mode: "job",
      entry_label: "运行",
      result_surface: "artifact_preview",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "runs",
      accepts_file_types: ["pdf", ".xlsx", "csv"],
    },
  }),
  "需要：上传 PDF / XLSX / CSV",
);

assert.equal(
  capabilityOutputLine({
    launch_contract: {
      mode: "job",
      entry_label: "运行",
      result_surface: "artifact_preview",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "runs",
    },
  }),
  "产出：可预览或下载的结果文件",
);
