"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import {
  BATCH_OBJECT_MAX, getFeatureFlagsResult, listSkills,
  type SkillItem,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { canWritePatientRecords } from "@/lib/patient-records";
import { isAgentGroup, type PatientSelection } from "@/lib/pharmacist-workstation";

/**
 * 列表页与患者工作台共用的横切状态：当前账号、写权限、功能开关。
 * 两个路由各有自己的组件树，所以这里只做取数，不做跨页缓存。
 */
export function useWorkstationAccess() {
  const { user } = useAuth();
  const userKey = user ? `${user.user_id}:${user.role}:${user.access_profile}` : "";
  const canWrite = canWritePatientRecords(user);
  const [flags, setFlags] = useState({ scheduler: false, chat: false });

  useEffect(() => {
    let live = true;
    setFlags({ scheduler: false, chat: false });
    void getFeatureFlagsResult().then((result) => {
      if (live && !result.statusUnknown) setFlags({ scheduler: result.flags.scheduler, chat: result.flags.chat });
    }).catch(() => {});
    return () => { live = false; };
  }, [userKey]);

  return { user, userKey, canWrite, flags };
}

type SkillsState = { owner: string; items: SkillItem[]; all: SkillItem[]; encounterIds: string[]; loading: boolean; error: string };

/** 可运行智能体：能接收患者病历的智能体 + 接收病历的智能体组。 */
export function useWorkstationSkills(userKey: string, canWrite: boolean, revision: number) {
  const [state, setState] = useState<SkillsState>({ owner: "", items: [], all: [], encounterIds: [], loading: true, error: "" });

  useEffect(() => {
    let live = true;
    if (!userKey || !canWrite) return;
    setState((previous) => ({
      owner: userKey,
      items: previous.owner === userKey ? previous.items : [],
      all: previous.owner === userKey ? previous.all : [],
      encounterIds: previous.owner === userKey ? previous.encounterIds : [],
      loading: true, error: "",
    }));
    void Promise.all([
      listSkills({ status: "published", encounter_input: true, include_run_summary: true }),
      listSkills({ status: "published", include_run_summary: true }),
    ]).then(([recordSkills, allSkills]) => {
      const items = new Map<string, SkillItem>(recordSkills.filter((item) => Boolean(item.runnable_version_id) && !isAgentGroup(item) && item.can_run !== false).map((item) => [item.skill_id, item]));
      allSkills.filter((item) => isAgentGroup(item) && item.can_run === true).forEach((item) => items.set(item.skill_id, item));
      if (live) setState({
        owner: userKey, items: [...items.values()], all: allSkills,
        encounterIds: recordSkills.map((item) => item.skill_id), loading: false, error: "",
      });
    }).catch(() => {
      if (live) setState({ owner: userKey, items: [], all: [], encounterIds: [], loading: false, error: "智能体加载失败，请刷新重试。" });
    });
    return () => { live = false; };
  }, [userKey, canWrite, revision]);

  const owned = state.owner === userKey;
  const skills = owned && canWrite ? state.items : [];
  const skillById = useMemo(() => {
    const byId = new Map<string, SkillItem>();
    if (!owned) return byId;
    state.all.forEach((item) => byId.set(item.skill_id, item));
    // Record-capable skills carry runnable_version_id; the plain list does not.
    state.items.forEach((item) => byId.set(item.skill_id, item));
    return byId;
  }, [owned, state.all, state.items]);
  const encounterSkillIds = useMemo(() => new Set(owned ? state.encounterIds : []), [owned, state.encounterIds]);

  return {
    skills, skillById, encounterSkillIds,
    loading: owned ? state.loading : true,
    error: owned ? state.error : "",
  };
}

/** 患者选择交给运行页：快照存 sessionStorage，地址里只放一次性 key。 */
export function useSkillLaunch(canWrite: boolean) {
  const router = useRouter();
  const [actionError, setActionError] = useState("");

  function launchSkill(item: SkillItem, items: PatientSelection[]) {
    if (!canWrite || !item.runnable_version_id || !items.length || items.length > BATCH_OBJECT_MAX) return;
    const key = crypto.randomUUID();
    try {
      sessionStorage.setItem(`batch-check-selection:${key}`, JSON.stringify(items));
      router.push(`/skills/${encodeURIComponent(item.skill_id)}/run?skill_version_id=${encodeURIComponent(item.runnable_version_id)}&batch_selection=${key}`);
    } catch { setActionError("患者选择无法保存，请重试或从病历中心进入运行页。"); }
  }

  return { actionError, setActionError, launchSkill };
}
