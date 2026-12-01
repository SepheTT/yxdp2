"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { BATCH_OBJECT_MAX, getSkillRunConfigV2, listSkillRuns, type SkillItem, type SkillRunConfigV2 } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { patientRecordError } from "@/lib/patient-records";
import {
  EMPTY_PATIENT_SCOPE, isAgentGroup, patientIsReady, scopeFilters, scopeTaskInput,
  parseWorkstationQuery, workstationPatientHref, workstationPatientKey, listWorkstationPatients,
  workstationListHref, WORKSTATION_LIST_PATH,
  WORKSTATION_PAGE_SIZE,
  type PatientScope, type PatientSelection,
} from "@/lib/pharmacist-workstation";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";
import { useSelectableScheduledSkills } from "@/components/scheduled-tasks/selectable";
import { workflowV2RunFields } from "@/components/skill-run/workflow-v2-run-form";
import { PatientListView, type StatValues } from "./PatientListView";
import type { RunKind } from "./RunControls";
import { useSkillLaunch, useWorkstationAccess, useWorkstationSkills } from "./use-workstation";
import { departmentsKey, recallList, rememberList } from "./workstation-memory";
import styles from "./workstation.module.css";

const PAGE_SIZE = WORKSTATION_PAGE_SIZE;

/** One server page of the current scope; age/selection never depend on other pages. */
type PageState = { owner: string; items: PatientRecordEncounter[]; total: number; loading: boolean; error: string };
type RunCounts = { owner: string; today: number | null; week: number | null; month: number | null };

/** Shanghai calendar windows used by the workload strip. */
function statisticsWindows() {
  const day = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(new Date());
  const base = new Date(`${day}T00:00:00Z`);
  const monday = new Date(base);
  monday.setUTCDate(base.getUTCDate() - ((base.getUTCDay() + 6) % 7));
  const month = new Date(Date.UTC(base.getUTCFullYear(), base.getUTCMonth(), 1));
  const iso = (date: Date) => date.toISOString().slice(0, 10);
  return { today: day, week: iso(monday), month: iso(month) };
}

/**
 * 药师工作站的病历列表页（/pharmacist-workstation）。
 * 选中患者后离开本页，患者工作台是自己的一级路由；筛选与页码写回地址栏，
 * 这样从工作台返回时仍是同一份范围。
 */
export function PharmacistWorkstation() {
  const router = useRouter();
  const search = useSearchParams().toString();
  const { user, userKey, canWrite, flags } = useWorkstationAccess();
  const [revision, setRevision] = useState(0);
  const skills = useWorkstationSkills(userKey, canWrite, revision);
  const { actionError, setActionError, launchSkill } = useSkillLaunch(canWrite);
  const [initialQuery] = useState(() => parseWorkstationQuery(search));
  const [scope, setScope] = useState<PatientScope>(initialQuery.scope);
  const [page, setPage] = useState(initialQuery.page);
  const [pageState, setPageState] = useState<PageState>({ owner: "", items: [], total: 0, loading: true, error: "" });
  const [runCounts, setRunCounts] = useState<RunCounts>({ owner: "", today: null, week: null, month: null });
  const filters = useMemo(() => scopeFilters(scope), [scope]);
  /** 病案 id → 精确副本；同一次就诊的不同病案也不会相互覆盖。 */
  const [selected, setSelected] = useState<Map<string, PatientSelection>>(new Map());
  const [selectingFiltered, setSelectingFiltered] = useState(false);
  const [batchMode, setBatchMode] = useState(false);
  const [agentKind, setAgentKind] = useState<RunKind>("agent");
  const [skillId, setSkillId] = useState("");
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [workflowState, setWorkflowState] = useState<{ owner: string; skillId: string; config: SkillRunConfigV2 | null; error: string }>({ owner: "", skillId: "", config: null, error: "" });

  // 筛选和页码落回地址栏：刷新列表、从患者工作台返回都回到同一份范围。
  useEffect(() => {
    const target = workstationListHref({ scope, page });
    if (target === `${WORKSTATION_LIST_PATH}${search ? `?${search}` : ""}`) return;
    const timer = window.setTimeout(() => router.replace(target, { scroll: false }), 250);
    return () => window.clearTimeout(timer);
  }, [scope, page, search, router]);

  // 账号切换才丢弃范围；首次拿到用户时不覆盖地址里带来的筛选。
  const accountKey = useRef("");
  useEffect(() => {
    if (!userKey || accountKey.current === userKey) return;
    if (accountKey.current) { setScope(EMPTY_PATIENT_SCOPE); setPage(1); setBatchMode(false); }
    accountKey.current = userKey;
  }, [userKey]);

  useEffect(() => {
    let live = true;
    if (!userKey) return;
    setPageState((previous) => previous.owner === userKey
      ? { ...previous, loading: true, error: "" }
      : { owner: userKey, items: [], total: 0, loading: true, error: "" });
    void listWorkstationPatients(filters, page, PAGE_SIZE).then((result) => {
      if (!live) return;
      setPageState({ owner: userKey, items: result.items, total: result.total, loading: false, error: "" });
    }).catch((reason) => {
      if (!live) return;
      setPageState((previous) => previous.owner === userKey
        ? { ...previous, loading: false, error: patientRecordError(reason) }
        : { owner: userKey, items: [], total: 0, loading: false, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [userKey, revision, page, filters]);

  // Reload and account changes discard the previous selection; paging keeps it.
  useEffect(() => {
    setSelected(new Map()); setSkillId(""); setScheduleOpen(false); setActionError("");
  }, [userKey, revision, setActionError]);

  useEffect(() => {
    let live = true;
    if (!userKey || !canWrite || agentKind !== "group" || !skillId) return;
    setWorkflowState({ owner: userKey, skillId, config: null, error: "" });
    void getSkillRunConfigV2(skillId).then((config) => {
      if (live) setWorkflowState({ owner: userKey, skillId, config, error: "" });
    }).catch(() => {
      if (live) setWorkflowState({ owner: userKey, skillId, config: null, error: "无法读取智能体组的运行配置，请重新选择或刷新。" });
    });
    return () => { live = false; };
  }, [userKey, canWrite, agentKind, skillId, revision]);

  useEffect(() => {
    let live = true;
    if (!userKey) return;
    setRunCounts({ owner: userKey, today: null, week: null, month: null });
    const windows = statisticsWindows();
    void Promise.allSettled([
      listSkillRuns({ page: 1, page_size: 1, date_from: windows.today }),
      listSkillRuns({ page: 1, page_size: 1, date_from: windows.week }),
      listSkillRuns({ page: 1, page_size: 1, date_from: windows.month }),
    ]).then(([today, week, month]) => {
      if (!live) return;
      setRunCounts({
        owner: userKey,
        today: today.status === "fulfilled" ? today.value.total : null,
        week: week.status === "fulfilled" ? week.value.total : null,
        month: month.status === "fulfilled" ? month.value.total : null,
      });
    });
    return () => { live = false; };
  }, [userKey, revision]);

  const patients = pageState.owner === userKey ? pageState.items : [];
  const total = pageState.owner === userKey ? pageState.total : 0;
  const loading = pageState.owner !== userKey || pageState.loading;
  const patientError = pageState.owner === userKey ? pageState.error : "";
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  useEffect(() => { if (page > pageCount) setPage(pageCount); }, [page, pageCount]);
  // Options come from rows loaded so far (clinical metadata is only served for loaded rows).
  // Keep every department seen for this account, so a search or a department filter that
  // narrows the page does not make the department box disappear.
  const owner = userKey || "";
  const [seenDepartments, setSeenDepartments] = useState<{ owner: string; values: string[] }>({ owner: "", values: [] });
  const pageDepartments = [...new Set(patients.map((item) => item.clinical_context?.department?.trim()).filter((value): value is string => Boolean(value)))].sort().join("\n");
  useEffect(() => {
    const pageValues = pageDepartments ? pageDepartments.split("\n") : [];
    setSeenDepartments((previous) => {
      const base = previous.owner === owner ? previous.values : (owner ? recallList(departmentsKey(owner)) : []);
      const merged = [...new Set([...base, ...pageValues])].sort();
      if (previous.owner === owner && merged.length === base.length) return previous;
      if (owner && merged.length !== base.length) rememberList(departmentsKey(owner), merged);
      return { owner, values: merged };
    });
  }, [pageDepartments, owner]);
  const departments = useMemo(() => {
    const known = seenDepartments.owner === owner ? seenDepartments.values : [];
    return scope.department && !known.includes(scope.department) ? [...known, scope.department].sort() : known;
  }, [seenDepartments, owner, scope.department]);
  const diseases = useMemo(() => [...new Set(patients.filter((item) => !scope.department || item.clinical_context?.department?.trim() === scope.department).flatMap((item) => item.clinical_context?.diagnoses ?? []).map((value) => value.trim()).filter(Boolean))].sort(), [patients, scope.department]);
  const readyOnPage = patients.filter(patientIsReady);
  const selection = useMemo<PatientSelection[]>(() => [...selected.values()], [selected]);
  const availableSkills = skills.skills.filter((item) => isAgentGroup(item) === (agentKind === "group"));
  const skill = availableSkills.find((item) => item.skill_id === skillId);
  const workflowConfig = workflowState.owner === userKey && workflowState.skillId === skillId ? workflowState.config : null;
  const workflowInput = workflowV2RunFields(workflowConfig).find((field) => field.type === "encounter" || field.type === "list<encounter>");
  const versionId = agentKind === "group" ? workflowConfig?.selected_version_id : skill?.runnable_version_id;
  const allPageSelected = readyOnPage.length > 0 && readyOnPage.every((item) => selected.has(workstationPatientKey(item)));
  const stats: StatValues = {
    total,
    ready: readyOnPage.length,
    pending: patients.length - readyOnPage.length,
    today: runCounts.owner === userKey ? runCounts.today : null,
    week: runCounts.owner === userKey ? runCounts.week : null,
    month: runCounts.owner === userKey ? runCounts.month : null,
  };

  function workflowIssue(items: PatientSelection[]): string {
    if (agentKind !== "group" || !skill) return "";
    if (workflowState.owner === userKey && workflowState.skillId === skillId && workflowState.error) return workflowState.error;
    if (!workflowConfig) return "正在读取智能体组配置…";
    if (workflowConfig.can_run === false) return "当前智能体组不可运行，请到智能体中心核对。";
    if (!workflowInput) return "这个工作流不接收患者病历，请选择包含病历输入的智能体组。";
    if (workflowInput.type === "encounter" && items.length > 1) return "这个智能体组每次只接收一位患者，请只选择一位，或改用接收患者列表的智能体组。";
    return "";
  }

  function changeScope(patch: Partial<PatientScope>) {
    setScope((value) => ({ ...value, ...patch })); setPage(1); setSelected(new Map()); setActionError("");
  }
  function togglePatients(items: PatientRecordEncounter[], checked: boolean) {
    const next = new Map(selected);
    const ready = items.filter(patientIsReady);
    if (checked && new Set([...next.keys(), ...ready.map(workstationPatientKey)]).size > BATCH_OBJECT_MAX) {
      setActionError(`一次最多选择 ${BATCH_OBJECT_MAX} 位患者，请分批运行。`); return;
    }
    ready.forEach((item) => checked
      ? next.set(workstationPatientKey(item), { encounter_id: item.encounter_id, version_id: item.default_readable_version_id! })
      : next.delete(workstationPatientKey(item)));
    setSelected(next); setActionError("");
  }
  /** Selects the whole filtered scope, not only the rows currently paged in. */
  function selectFiltered() {
    if (!canWrite || loading || selectingFiltered) return;
    if (filters.read_status === "unread") { setSelected(new Map()); setActionError(""); return; }
    setSelectingFiltered(true);
    void (async () => {
      const readyFilters = { ...filters, read_status: "read" };
      const result = await listWorkstationPatients(readyFilters, 1, 100);
      if (result.total > BATCH_OBJECT_MAX) {
        setActionError(`可运行 ${result.total} 位，一次最多选择 ${BATCH_OBJECT_MAX} 位患者，请缩小筛选范围后分批运行。`);
        return;
      }
      const items = [...result.items];
      for (let nextPage = 2; items.length < result.total; nextPage += 1) {
        const next = await listWorkstationPatients(readyFilters, nextPage, 100);
        if (!next.items.length || next.total !== result.total) throw new Error("病案范围已变化，请刷新后重新选择。");
        items.push(...next.items);
      }
      if (items.length !== result.total || new Set(items.map(workstationPatientKey)).size !== result.total
          || items.some((item) => !patientIsReady(item))) throw new Error("病案读入状态已变化，请刷新后重新选择。");
      setSelected(new Map(items.map((item) => [workstationPatientKey(item), {
        encounter_id: item.encounter_id, version_id: item.default_readable_version_id!,
      }])));
      setActionError("");
    })().catch((reason) => {
      setActionError(patientRecordError(reason));
    }).finally(() => setSelectingFiltered(false));
  }
  function launch(items: PatientSelection[]) {
    if (!canWrite || loading || !skill || !versionId || workflowIssue(items) || !items.length || items.length > BATCH_OBJECT_MAX) return;
    launchSkill({ ...skill, runnable_version_id: versionId }, items);
  }
  function openPatient(patient: PatientRecordEncounter) {
    router.push(workstationPatientHref(patient, { scope, page }));
  }

  const batchWorkflowError = workflowIssue(selection);
  const runBase = {
    agentKind,
    onAgentKind: (value: RunKind) => { setAgentKind(value); setSkillId(""); setActionError(""); },
    skills: availableSkills,
    skillsLoading: skills.loading,
    skillsError: skills.error,
    skillId,
    onSkillId: (value: string) => { setSkillId(value); setActionError(""); },
    canWrite,
    schedulerEnabled: flags.scheduler,
    onSchedule: () => setScheduleOpen(true),
  };
  // 主线定时任务对话框用 catalog + handoff（精确已发布版本）替代旧的 presetSkillId/presetSkillVersionId。
  const scheduleCatalog = useSelectableScheduledSkills(user?.user_id, scheduleOpen);
  const scheduleExact = useSelectableScheduledSkills(user?.user_id, scheduleOpen && Boolean(skill && versionId), skill?.skill_id, versionId || undefined);
  const scheduleHandoff = skill && versionId ? scheduleExact.items[0] ?? null : null;
  // 带预选技能时等精确版本查询结束再打开表单，避免结果晚到触发 TaskDialog 重新初始化、覆盖已填内容。
  const scheduleDialogOpen = scheduleOpen && (!(skill && versionId) || scheduleExact.status !== "loading");
  const batchRun = { ...runBase, versionId: versionId || "", workflowError: batchWorkflowError, onLaunch: () => launch(selection) };

  return <div className={styles.root}>
    <PatientListView
      patients={patients} total={total} loading={loading} error={patientError} canWrite={canWrite}
      scope={scope} departments={departments} diseases={diseases}
      onScope={changeScope} onReset={() => changeScope(EMPTY_PATIENT_SCOPE)} onReload={() => setRevision((value) => value + 1)}
      page={page} pageCount={pageCount} onPage={setPage}
      batchMode={batchMode && canWrite} onBatchMode={setBatchMode}
      selected={selected} selectionCount={selection.length} readyOnPage={readyOnPage} allPageSelected={allPageSelected}
      onSelectOne={(patient, checked) => togglePatients([patient], checked)}
      onSelectMany={(items, checked) => togglePatients(items, checked)}
      onSelectFiltered={selectFiltered} selectingFiltered={selectingFiltered}
      onClearSelection={() => { setSelected(new Map()); setActionError(""); }}
      onOpen={openPatient} stats={stats} run={batchRun}
      actionError={actionError} onLaunch={() => launch(selection)}
      onSchedule={() => setScheduleOpen(true)} isAdmin={user?.role === "admin"} chatEnabled={flags.chat} />
    {canWrite && flags.scheduler ? <TaskDialog open={scheduleDialogOpen} onOpenChange={setScheduleOpen} task={null}
      catalog={scheduleCatalog} handoff={scheduleHandoff}
      presetTaskName={skill ? `${scope.department || "药学"} · ${skill.skill_name}` : ""}
      presetInputText={scopeTaskInput(scope)} onSuccess={() => { setScheduleOpen(false); setRevision((value) => value + 1); }} /> : null}
  </div>;
}
