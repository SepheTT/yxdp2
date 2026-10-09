"use client";

import { useEffect, useState, type ReactNode } from "react";
import { getWorkflowV2CallContract, type WorkflowV2CallContract as CallContract } from "@/lib/api";

/** Exact pinned fields only: a failed read must never fall back to latest fields. */
export function WorkflowV2CallContract({ skillId, versionId, children, loadContract = getWorkflowV2CallContract }: {
  skillId: string;
  versionId: string;
  children: (contract: CallContract) => ReactNode;
  loadContract?: typeof getWorkflowV2CallContract;
}) {
  const [state, setState] = useState<{ identity: string; contract?: CallContract; error?: boolean }>();
  const identity = `${skillId}/${versionId}`;
  useEffect(() => {
    let current = true;
    loadContract(skillId, versionId).then((contract) => {
      if (current) setState({ identity, contract });
    }).catch(() => { if (current) setState({ identity, error: true }); });
    return () => { current = false; };
  }, [identity, skillId, versionId, loadContract]);
  if (state?.identity !== identity) return <p role="status">正在核对这个版本的输入…</p>;
  const contract = state.contract;
  if (state.error || !contract || contract.skill_id !== skillId || contract.version_id !== versionId) {
    return <p role="alert">未能读取这个版本的调用合同。请重新打开步骤后重试。</p>;
  }
  if (!contract.callable) return <p role="alert">这个能力版本当前不可调用。请选择可调用版本。</p>;
  return <div className="space-y-2">
    <p className="text-xs text-muted-foreground">固定版本：{contract.version_label || "已选发布版本"}</p>
    {(contract.input_fields ?? []).filter((field) => !field.type).map((field) => (
      <p key={field.key} role="status" className="text-xs text-muted-foreground">
        输入「{field.label || field.key}」：当前流程不能确认此输入类型，请在专业编辑中核对。
      </p>
    ))}
    {children(contract)}
  </div>;
}
