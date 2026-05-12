export type ClinicalOverlayPolicy = {
  state: "disabled";
  badgeLabel: string;
  title: string;
  description: string;
  allowedPath: string;
  requirements: string[];
  forbiddenActions: string[];
};

const POLICY: ClinicalOverlayPolicy = {
  state: "disabled",
  badgeLabel: "V0 未开放",
  title: "临床覆盖编辑暂未开放",
  description: "Foundation V0 不提供可编辑覆盖层。任何临床规则或资源覆盖都必须通过创建新版本来完成。",
  allowedPath: "创建新的 skill_version，重新编译、重新 dryrun，并经过第二审批后再发布。",
  requirements: [
    "新版本必须拥有新的 canonical method_compile_hash。",
    "覆盖来源必须进入 method_source_doc_id / source_doc_ids 审计字段。",
    "发布前必须重新 dryrun approval。",
    "临床覆盖发布必须有第二审批人。",
  ],
  forbiddenActions: [
    "不允许在历史版本上原地修改覆盖层。",
    "不允许客户端声明或保存覆盖事实。",
    "不允许让覆盖草稿改变现有 method_compile_hash。",
  ],
};

export function getClinicalOverlayPolicy(): ClinicalOverlayPolicy {
  return {
    ...POLICY,
    requirements: [...POLICY.requirements],
    forbiddenActions: [...POLICY.forbiddenActions],
  };
}

export function canEditClinicalOverlay(policy: ClinicalOverlayPolicy = POLICY): boolean {
  return policy.state !== "disabled";
}
