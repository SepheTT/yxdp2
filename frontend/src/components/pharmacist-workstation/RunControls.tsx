"use client";

import Link from "next/link";
import type { SkillItem } from "@/lib/api";
import styles from "./workstation.module.css";

export type RunKind = "agent" | "group";

export type RunControlsProps = {
  agentKind: RunKind;
  onAgentKind: (value: RunKind) => void;
  skills: SkillItem[];
  skillsLoading: boolean;
  skillsError: string;
  skillId: string;
  onSkillId: (value: string) => void;
  versionId: string;
  workflowError: string;
  selectionCount: number;
  canWrite: boolean;
  /** false shows the disabled note; "hidden" removes the action entirely. */
  schedulerEnabled: boolean | "hidden";
  onLaunch: () => void;
  onSchedule: () => void;
  launchLabel?: string;
  compact?: boolean;
};

/**
 * Shared agent picker for the batch bar and the per-patient care tab. The
 * caller owns the selection; this control only decides which published skill
 * runs and reports why a run is blocked.
 */
export function RunControls({
  agentKind, onAgentKind, skills, skillsLoading, skillsError, skillId, onSkillId,
  versionId, workflowError, selectionCount, canWrite, schedulerEnabled,
  onLaunch, onSchedule, launchLabel, compact = false,
}: RunControlsProps) {
  if (!canWrite) {
    return <p className={styles.note}>当前账号可查看患者与运行结果。运行智能体和设置任务需要成员权限。</p>;
  }
  const kindLabel = agentKind === "group" ? "智能体组" : "智能体";
  const label = launchLabel ?? `运行${kindLabel}`;
  return <div className={compact ? styles.runControlsCompact : styles.runControls}>
    <div role="group" aria-label="运行类型" className={styles.runKindTabs}>
      {([["agent", "智能体"], ["group", "智能体组"]] as const).map(([value, text]) => (
        <button type="button" key={value} aria-pressed={agentKind === value} onClick={() => onAgentKind(value)}>{text}</button>
      ))}
    </div>
    <select id="workstation-skill" aria-label={agentKind === "group" ? "选择智能体组" : "选择智能体"} className={styles.skillSelect}
      value={skillId} onChange={(event) => onSkillId(event.target.value)}>
      <option value="">{skillsLoading ? "正在加载…" : `选择${kindLabel}`}</option>
      {skills.map((item) => <option key={item.skill_id} value={item.skill_id}>{item.skill_name}</option>)}
    </select>
    {skillsError ? <p role="alert" className={styles.error}>{skillsError}</p>
      : !skillsLoading && !skills.length ? <p className={styles.note}>暂无可运行的{agentKind === "group" ? "病历工作流" : "病历智能体"}。<Link href="/my-skills">前往智能体中心</Link></p> : null}
    {workflowError ? <p role="status" className={styles.note}>{workflowError}</p> : null}
    <div className={styles.runActions}>
      <button className={styles.primaryBtn} type="button" aria-label={`${label}${selectionCount ? `（${selectionCount}）` : ""}`}
        disabled={!versionId || Boolean(workflowError) || !selectionCount} onClick={onLaunch}>
        {label}{selectionCount ? `（${selectionCount}）` : ""}
      </button>
      {schedulerEnabled === true ? <button type="button" className={styles.ghostBtn} disabled={!versionId || Boolean(workflowError)} onClick={onSchedule}>设为定时任务</button> : null}
    </div>
    {schedulerEnabled === false ? <p className={styles.note}>定时任务功能尚未启用。</p> : null}
  </div>;
}
