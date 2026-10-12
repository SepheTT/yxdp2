import type { AuthoringFormAssetRole, AbilityAuthoringFormInput } from "@/lib/api";

export const noBasisNotice = "没有提供依据资料，回答只能依靠模型自身知识，同一问题多次回答的结论和格式可能不一致；如需稳定、有出处的回答，请上传指南/说明书等作为依据。";

export const emptyForm: AbilityAuthoringFormInput = {
  mode: "ability", processing: "material", record_variant: "general_record_check", name: "",
  purpose: "", input: "", checks: "", steps: "", output: "", basis: "", notes: "",
  assets: [], basis_file_ids: [],
};
export const sections = [
  { key: "purpose", title: "用途 · 什么时候用", hint: "写清要帮谁完成什么工作，以及什么时候使用。", required: true },
  { key: "input", title: "输入说明", hint: "说明要上传什么、从哪里取信息；同一条记录怎么认。", required: true },
  { key: "checks", title: "检查项和判断规则", hint: "逐项写要查什么、凭什么判断；不知道时怎么办。", required: false },
  { key: "steps", title: "处理步骤", hint: "按顺序写工作过程，数量或抽样范围也放在这里。", required: false },
  { key: "output", title: "输出要求", hint: "写清结果给谁看、需要哪些栏目、是否要下载文件。", required: true },
  { key: "basis", title: "依据资料说明", hint: "说明判断应依照什么资料，再从知识库选择相应原文。", required: false },
  { key: "notes", title: "注意事项和举例", hint: "补充容易误解的情况、例外，以及交给人工处理的情况。", required: false },
] as const;
export type FieldKey = typeof sections[number]["key"];
export const processingOptions = [
  { key: "material", title: "一份材料", hint: "读一份文件或一段文字，按你的要求整理结果。" },
  { key: "table", title: "表格逐行或分组", hint: "逐行检查，或把同一处方号等多行合在一起检查，再汇总。" },
  { key: "encounter", title: "一次住院病历", hint: "围绕一次住院的病历，逐项检查并整理报告。" },
] as const;
export const assetRoles: { key: AuthoringFormAssetRole; title: string; folder: string; hint: string }[] = [
  { key: "input_sample", title: "输入样例", folder: "assets/samples/input/", hint: "展示使用时会提供的材料" },
  { key: "output_sample", title: "输出样例", folder: "assets/samples/output/", hint: "展示期望的结果，供以后对照" },
  { key: "template", title: "模板", folder: "assets/templates/", hint: "表头或报告格式" },
  { key: "reference", title: "参考文件", folder: "references/", hint: "随能力附带的参考材料，原文件放进目录，不作为知识库依据" },
  { key: "script", title: "脚本", folder: "scripts/", hint: "已有的文字脚本" },
  { key: "readme", title: "使用说明", folder: "README.md", hint: "告诉使用者上传什么、怎么看结果，只能有一份" },
];
export function assetPath(role: AuthoringFormAssetRole, name: string) {
  return role === "readme" ? "README.md" : assetRoles.find(item => item.key === role)!.folder + name;
}

// Writing references only: never preload a clinical rule or replace the user's text.
export const examples: { title: string; fields: Record<FieldKey, string> }[] = [
  { title: "处方点评", fields: {
    purpose: "药师检查处方中的用药，找出需要核对的问题并汇总。",
    input: "上传处方表。同一处方号的多行属于同一张处方，合并后处理。",
    checks: "核对重复用药。列出药名与原文；资料不足时标为需人工核对。",
    steps: "先按处方号合并，再查依据、逐项核对，最后按实际处方数汇总。",
    output: "输出汇总与明细，每条包含问题、原文和依据位置。",
    basis: "依照选定指南与药品说明书；查不到依据的条目交给药师核对。",
    notes: "不要把缺少信息当作合理，结果由药师核对。",
  } },
  { title: "病历用药梳理", fields: {
    purpose: "帮助药师梳理一次住院的用药过程，便于查阅和核对。",
    input: "选择一次住院病历，以病程记录和医嘱中的时间、药名为准。",
    checks: "核对药物起止时间与调整原因；无法确定的地方列出缺失信息。",
    steps: "按时间整理医嘱，再结合病程记录说明变化，保留原文位置。",
    output: "按药物列出使用时间、剂量变化、记录来源和待核对事项。",
    basis: "需要作判断时检索选定资料，保留引用位置。",
    notes: "只描述记录能支持的内容，缺失的调整原因不要补写。",
  } },
  { title: "审核后出报告", fields: {
    purpose: "将已经人工审核的结果整理成报告，交给同事阅读。",
    input: "上传已经审核的结果，包含原结论、依据和审核意见。",
    checks: "核对每条结论是否有来源；缺失的内容列为待补充。",
    steps: "保留原结论，按类别汇总，再整理报告和待补充清单。",
    output: "输出报告正文、结论汇总和待补充事项。",
    basis: "沿用输入中已经核对的引用；新增判断需另查选定资料。",
    notes: "不改写审核结论，不把待补充项当作已确认。",
  } },
];
