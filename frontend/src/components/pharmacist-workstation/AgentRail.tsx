"use client";

import Link from "next/link";
import { Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import type { SkillItem } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import type { AgentGroup } from "@/lib/hospital-api";
import { AgentConversation } from "./AgentConversation";
import { agentKey, pickRemembered, recall, remember } from "./workstation-memory";
import styles from "./workstation.module.css";

type Props = {
  patient: PatientRecordEncounter;
  group: AgentGroup | null;
  groupLoading: boolean;
  groupError: string;
  groupsEmpty: boolean;
  members: NonNullable<AgentGroup["members"]>;
  skillById: Map<string, SkillItem>;
  encounterSkillIds: Set<string>;
  canWrite: boolean;
  patientReady: boolean;
  onRunAgent: (skill: SkillItem) => void;
  onRunFinished: () => void;
  actionError: string;
};

/**
 * Right rail: one sub-agent at a time, picked from a dropdown. The conversation
 * stays inline (the run executes in a worker and reports stream back here); the
 * resulting report is also listed in the middle.
 */
export function AgentRail({ patient, group, groupLoading, groupError, groupsEmpty, members,
  skillById, encounterSkillIds, canWrite, patientReady, onRunAgent, onRunFinished, actionError }: Props) {
  const [selectedId, setSelectedId] = useState("");
  const memberKey = members.map((member) => member.agent_id).join("|");

  const groupId = group?.id || "";
  useEffect(() => {
    if (!members.length) { setSelectedId(""); return; }
    // 刷新后回到这个组里上次选的子智能体（本浏览器记住）。
    if (!members.some((member) => member.agent_id === selectedId)) {
      setSelectedId(pickRemembered(members, (member) => member.agent_id, groupId ? recall(agentKey(groupId)) : ""));
    }
    // The member key is the real input; members is a fresh array on empty groups.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [memberKey, groupId]);

  const choose = (agentId: string) => {
    setSelectedId(agentId);
    if (groupId) remember(agentKey(groupId), agentId);
  };

  const selected = members.find((member) => member.agent_id === selectedId) || null;
  const skill = selected ? skillById.get(selected.agent_id) : undefined;
  const runnable = Boolean(skill?.runnable_version_id) && skill?.can_run !== false && encounterSkillIds.has(selected?.agent_id || "");
  const reason = !patientReady ? "这位患者的病历尚未就绪。"
    : !selected ? ""
      : !skill ? "当前账号看不到这个智能体。"
        : !skill.runnable_version_id ? "这个智能体还没有可运行版本。"
          : !encounterSkillIds.has(selected.agent_id) ? "这个智能体不接收患者病历。"
            : "这个智能体当前不可运行。";

  return <aside className={styles.aiCol} aria-label="药学助手">
    {/*<div className={styles.aiHead}>
      <span className={styles.aiLogo} aria-hidden="true"><Sparkles size={17} /></span>
      <div className={styles.aiTitle}>
        <strong>药学助手</strong>
        <span className={styles.aiStatus}>{group ? `子智能体 · ${group.name}` : "选择智能体组"}</span>
      </div>
    </div>*/}
    <div className={styles.agentRailBody}>
      {groupsEmpty ? <div className={styles.agentRailEmpty}>
        <strong>还没有智能体组</strong>
        <p>先在“智能体组”中创建分组并添加智能体。</p>
        <Link href="/med-cases/agent-groups">管理智能体组</Link>
      </div>
        : groupLoading ? <p role="status" className={styles.message}>正在加载子智能体…</p>
          : groupError ? <p role="alert" className={styles.error}>{groupError}</p>
            : !group ? <p className={styles.note}>先在上方选择一个智能体组。</p>
              : !members.length ? <div className={styles.agentRailEmpty}>
                <strong>这个智能体组还没有配置智能体</strong>
                <p>在“智能体组”里给「{group.name}」添加成员后，这里会显示可问答的子智能体。</p>
                <Link href="/med-cases/agent-groups">去配置成员</Link>
              </div>
                : <>
                  <label className={styles.agentRailPick}>
                    <span>子智能体</span>
                    <select aria-label="子智能体" value={selectedId}
                      onChange={(event) => choose(event.target.value)}>
                      {members.map((member) => <option key={member.agent_id} value={member.agent_id}>
                        {skillById.get(member.agent_id)?.skill_name || member.name || "智能体不可用"}
                      </option>)}
                    </select>
                  </label>
                  {selected ? <div>
                    {!runnable ? <p className={styles.note}>{canWrite ? reason : "当前账号只读，开始问答需要成员权限。"}</p>
                      : skill ? <>
                        <AgentConversation patient={patient} skill={skill} canWrite={canWrite}
                          patientReady={patientReady} onFinished={onRunFinished}
                          onOpenRunPage={() => onRunAgent(skill)} />
                      </> : null}
                  </div> : null}
                </>}
      {actionError ? <p role="alert" className={styles.error}>{actionError}</p> : null}
    </div>
  </aside>;
}
