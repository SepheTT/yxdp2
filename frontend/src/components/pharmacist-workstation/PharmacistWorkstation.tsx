"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, RefreshCw, Search, UserRound, FileText, Clock3 } from "lucide-react";
import {
  BATCH_OBJECT_MAX, getFeatureFlagsResult, getSkillRunConfigV2, listRunnableEncounters,
  listScheduledTasks, listSkillRuns, listSkills,
  type PatientRecordEncounter, type ReviewListItem, type ScheduledTask, type SkillItem, type SkillRunConfigV2,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { canWritePatientRecords, patientRecordDisplay, patientRecordError } from "@/lib/patient-records";
import {
  EMPTY_PATIENT_SCOPE, isAgentGroup, patientIsReady, patientMatchesScope,
  scopeTaskInput, type PatientScope,
} from "@/lib/pharmacist-workstation";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { getSkillRunDisplayTitle } from "@/lib/skill-run-display";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";
import { workflowV2RunFields } from "@/components/skill-run/workflow-v2-run-form";
import { ClinicalPatientPane } from "./ClinicalPatientPane";
import styles from "./workstation.module.css";

const PAGE_SIZE = 10;
const admissionLabels: Record<string, string> = { inpatient: "在院", discharged: "已出院", outpatient: "门诊" };
const dateTime = (value: string | null) => value ? new Date(value).toLocaleString("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
}) : "等待调度";

type PatientState = { owner: string; items: PatientRecordEncounter[]; loading: boolean; error: string };

export function PharmacistWorkstation() {
  const router = useRouter();
  const { user } = useAuth();
  const userKey = user ? `${user.user_id}:${user.role}:${user.access_profile}` : "";
  const canWrite = canWritePatientRecords(user);
  const [revision, setRevision] = useState(0);
  const [flags, setFlags] = useState({ scheduler: false, chat: false });
  const [patientState, setPatientState] = useState<PatientState>({ owner: "", items: [], loading: true, error: "" });
  const [skillsState, setSkillsState] = useState<{ owner: string; items: SkillItem[]; loading: boolean; error: string }>({ owner: "", items: [], loading: true, error: "" });
  const [activity, setActivity] = useState<{ owner: string; runs: ReviewListItem[]; tasks: ScheduledTask[]; runError: string; taskError: string; loading: boolean }>({ owner: "", runs: [], tasks: [], runError: "", taskError: "", loading: true });
  const [scope, setScope] = useState<PatientScope>(EMPTY_PATIENT_SCOPE);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(1);
  const [focusedId, setFocusedId] = useState("");
  const [agentKind, setAgentKind] = useState<"agent" | "group">("agent");
  const [skillId, setSkillId] = useState("");
  const [actionError, setActionError] = useState("");
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [workflowState, setWorkflowState] = useState<{ owner: string; skillId: string; config: SkillRunConfigV2 | null; error: string }>({ owner: "", skillId: "", config: null, error: "" });

  useEffect(() => { setScope(EMPTY_PATIENT_SCOPE); setPage(1); }, [userKey]);

  useEffect(() => {
    let live = true;
    setFlags({ scheduler: false, chat: false });
    void getFeatureFlagsResult().then((result) => {
      if (live && !result.statusUnknown) setFlags({ scheduler: result.flags.scheduler, chat: result.flags.chat });
    }).catch(() => {});
    return () => { live = false; };
  }, [userKey]);

  useEffect(() => {
    let live = true;
    setSelected(new Set()); setSkillId(""); setScheduleOpen(false); setActionError("");
    if (!userKey) return;
    setPatientState({ owner: userKey, items: [], loading: true, error: "" });
    void (async () => {
      const byId = new Map<string, PatientRecordEncounter>();
      for (let offset = 0; live; offset += 200) {
        const result = await listRunnableEncounters({}, { limit: 200, offset });
        result.items.forEach((item) => byId.set(item.encounter_id, item));
        if (!result.items.length || offset + result.items.length >= result.total) break;
      }
      if (live) setPatientState({ owner: userKey, items: [...byId.values()], loading: false, error: "" });
    })().catch((reason) => {
      if (live) setPatientState({ owner: userKey, items: [], loading: false, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [userKey, revision]);

  useEffect(() => {
    let live = true;
    if (!userKey || !canWrite) return;
    setSkillsState({ owner: userKey, items: [], loading: true, error: "" });
    void Promise.all([
      listSkills({ status: "published", encounter_input: true, include_run_summary: true }),
      listSkills({ status: "published", include_run_summary: true }),
    ]).then(([recordSkills, allSkills]) => {
      const items = new Map(recordSkills.filter((item) => Boolean(item.runnable_version_id) && !isAgentGroup(item) && item.can_run !== false).map((item) => [item.skill_id, item]));
      allSkills.filter((item) => isAgentGroup(item) && item.can_run === true).forEach((item) => items.set(item.skill_id, item));
      if (live) setSkillsState({ owner: userKey, items: [...items.values()], loading: false, error: "" });
    }).catch(() => {
      if (live) setSkillsState({ owner: userKey, items: [], loading: false, error: "智能体加载失败，请刷新重试。" });
    });
    return () => { live = false; };
  }, [userKey, canWrite, revision]);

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
    setActivity({ owner: userKey, runs: [], tasks: [], runError: "", taskError: "", loading: true });
    void Promise.allSettled([
      listSkillRuns({ page: 1, page_size: 4 }),
      flags.scheduler && canWrite ? listScheduledTasks({ limit: 4, offset: 0 }) : Promise.resolve({ items: [] as ScheduledTask[] }),
    ]).then(([runs, tasks]) => {
      if (live) setActivity({ owner: userKey,
        runs: runs.status === "fulfilled" ? runs.value.items : [],
        tasks: tasks.status === "fulfilled" ? tasks.value.items : [],
        runError: runs.status === "rejected" ? "运行记录暂时无法读取。" : "",
        taskError: tasks.status === "rejected" ? "定时任务暂时无法读取。" : "", loading: false,
      });
    });
    return () => { live = false; };
  }, [userKey, canWrite, flags.scheduler, revision]);

  const patients = patientState.owner === userKey ? patientState.items : [];
  const loading = patientState.owner !== userKey || patientState.loading;
  const patientError = patientState.owner === userKey ? patientState.error : "";
  const skills = skillsState.owner === userKey && canWrite ? skillsState.items : [];
  const runs = activity.owner === userKey ? activity.runs : [];
  const tasks = activity.owner === userKey ? activity.tasks : [];
  const departments = useMemo(() => [...new Set(patients.map((item) => item.clinical_context?.department?.trim()).filter((value): value is string => Boolean(value)))].sort(), [patients]);
  const diseases = useMemo(() => [...new Set(patients.filter((item) => !scope.department || item.clinical_context?.department?.trim() === scope.department).flatMap((item) => item.clinical_context?.diagnoses ?? []).map((value) => value.trim()).filter(Boolean))].sort(), [patients, scope.department]);
  const visible = patients.filter((item) => patientMatchesScope(item, scope));
  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const currentPage = Math.min(page, pageCount);
  const current = visible.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);
  const readyOnPage = current.filter(patientIsReady);
  const selection = visible.filter((item) => selected.has(item.encounter_id) && patientIsReady(item));
  const availableSkills = skills.filter((item) => isAgentGroup(item) === (agentKind === "group"));
  const skill = availableSkills.find((item) => item.skill_id === skillId);
  const workflowConfig = workflowState.owner === userKey && workflowState.skillId === skillId ? workflowState.config : null;
  const workflowInput = workflowV2RunFields(workflowConfig).find((field) => field.type === "encounter" || field.type === "list<encounter>");
  const versionId = agentKind === "group" ? workflowConfig?.selected_version_id : skill?.runnable_version_id;
  const workflowError = agentKind !== "group" || !skill ? "" : workflowState.owner === userKey && workflowState.skillId === skillId && workflowState.error ? workflowState.error
    : !workflowConfig ? "正在读取智能体组配置…" : workflowConfig.can_run === false ? "当前智能体组不可运行，请到智能体中心核对。"
    : !workflowInput ? "这个工作流不接收患者病历，请选择包含病历输入的智能体组。"
    : workflowInput.type === "encounter" && selection.length > 1 ? "这个智能体组每次只接收一位患者，请只选择一位，或改用接收患者列表的智能体组。" : "";
  const focused = visible.find((item) => item.encounter_id === focusedId) || current[0];
  const allPageSelected = readyOnPage.length > 0 && readyOnPage.every((item) => selected.has(item.encounter_id));
  const activeFilters = [scope.department, scope.disease, scope.query, scope.admission, scope.readiness !== "all"].filter(Boolean).length;

  function changeScope(patch: Partial<PatientScope>) {
    setScope((value) => ({ ...value, ...patch })); setPage(1); setFocusedId(""); setSelected(new Set()); setActionError("");
  }
  function togglePatients(items: PatientRecordEncounter[], checked: boolean) {
    const next = new Set(selected);
    const ready = items.filter(patientIsReady);
    if (checked && new Set([...next, ...ready.map((item) => item.encounter_id)]).size > BATCH_OBJECT_MAX) {
      setActionError(`一次最多选择 ${BATCH_OBJECT_MAX} 位患者，请分批运行。`); return;
    }
    ready.forEach((item) => checked ? next.add(item.encounter_id) : next.delete(item.encounter_id));
    setSelected(next); setActionError("");
  }
  function launch() {
    if (!canWrite || loading || !skill || !versionId || workflowError || !selection.length || selection.length > BATCH_OBJECT_MAX) return;
    const key = crypto.randomUUID();
    try {
      sessionStorage.setItem(`batch-check-selection:${key}`, JSON.stringify(selection.map((item) => ({ encounter_id: item.encounter_id, version_id: item.default_readable_version_id }))));
      router.push(`/skills/${encodeURIComponent(skill.skill_id)}/run?skill_version_id=${encodeURIComponent(versionId)}&batch_selection=${key}`);
    } catch { setActionError("患者选择无法保存，请重试或从病历中心进入运行页。"); }
  }

  return <div className={styles.root}>

    <form className={styles.filters} aria-label="患者筛选" onSubmit={(event) => { event.preventDefault(); setRevision((value) => value + 1); }}>
      <label>科室<select aria-label="按科室筛选" value={scope.department} onChange={(event) => changeScope({ department: event.target.value, disease: "" })}><option value="">全部科室</option>{departments.map((value) => <option key={value}>{value}</option>)}</select></label>
      <label>疾病<select aria-label="按疾病筛选" value={scope.disease} onChange={(event) => changeScope({ disease: event.target.value })}><option value="">全部疾病</option>{diseases.map((value) => <option key={value}>{value}</option>)}</select></label>
      <select aria-label="就诊状态" value={scope.admission} onChange={(event) => changeScope({ admission: event.target.value })}><option value="">全部就诊状态</option>{Object.entries(admissionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
      <select aria-label="病历就绪情况" value={scope.readiness} onChange={(event) => changeScope({ readiness: event.target.value as PatientScope["readiness"] })}><option value="all">全部病历</option><option value="ready">可运行</option><option value="pending">待就绪</option></select>
      <label className={styles.search}><Search size={16} aria-hidden="true" /><input aria-label="搜索患者" type="search" placeholder="姓名 / 住院号 / 诊断" value={scope.query} onChange={(event) => changeScope({ query: event.target.value })} /></label>
      <button className={styles.primary} disabled={loading} type="submit">查询</button>
      <button type="button" onClick={() => changeScope(EMPTY_PATIENT_SCOPE)}>重置</button>
      <button type="button" aria-label="刷新数据" title="刷新数据" disabled={loading} onClick={() => setRevision((value) => value + 1)}><RefreshCw size={16} /></button>
    </form>

    <main className={styles.columns}>
      <section className={styles.queue} aria-label="患者工作区">
        <div className={styles.panelHeading}><h2>患者清单 <span>{loading || patientError ? "—" : visible.length}</span></h2>{canWrite ? <span>已选 <strong>{selection.length}</strong></span> : <span>只读</span>}</div>
        {canWrite ? <div className={styles.queueTools}>
          <label><input type="checkbox" aria-label="选择本页患者" checked={allPageSelected} disabled={loading || !readyOnPage.length} onChange={(event) => togglePatients(readyOnPage, event.target.checked)} />本页</label>
          <button type="button" disabled={loading || !visible.some(patientIsReady)} onClick={() => togglePatients(visible, true)}>选择筛选结果</button>
          {selection.length ? <button type="button" onClick={() => setSelected(new Set())}>清空</button> : null}
        </div> : null}
        <div className={styles.queueRows} aria-busy={loading}>
          <div className={styles.queueLabels}><span>床号 / 姓名</span><span>性别 / 年龄</span><span>主要诊断</span><span>最近运行</span></div>
          {loading ? <p role="status" className={styles.message}>正在加载患者…</p> : patientError ? <div role="alert" className={styles.message}>{patientError}<button type="button" onClick={() => setRevision((value) => value + 1)}>重试加载患者</button></div> : !current.length ? <div className={styles.empty}><FileText size={26} aria-hidden="true" /><strong>{patients.length ? "没有符合条件的患者" : "暂无可见患者"}</strong><p>{patients.length ? "请调整科室、疾病或检索词。" : "院内患者接入后，将在这里展示。"}</p><Link href="/patient-records">前往病历中心</Link></div> : current.map((patient) => {
            const context = patient.clinical_context;
            const display = patientRecordDisplay(patient);
            const latest = patient.latest_skill_run;
            return <div key={patient.encounter_id} className={`${styles.patientRow} ${selected.has(patient.encounter_id) ? styles.selectedRow : ""} ${focused?.encounter_id === patient.encounter_id ? styles.focusedRow : ""}`}>
              {canWrite ? <input type="checkbox" aria-label={`选择患者 ${display.title}`} title={patientIsReady(patient) ? "选择患者" : "病历尚未就绪"} disabled={!patientIsReady(patient)} checked={selected.has(patient.encounter_id)} onChange={(event) => togglePatients([patient], event.target.checked)} /> : <span />}
              <button type="button" className={styles.patientFocus} aria-label={`查看患者 ${display.title}`} aria-pressed={focused?.encounter_id === patient.encounter_id} onClick={() => setFocusedId(patient.encounter_id)}>
                <span className={styles.patientName}>{context?.bed_no ? `${context.bed_no}床 ` : ""}{display.title}<small>{patientIsReady(patient) ? "" : "待就绪"}</small></span>
                <span>{[context?.sex, context?.age != null ? `${context.age}岁` : ""].filter(Boolean).join(" ") || "未提供"}</span>
                <span title={context?.diagnoses?.join("、")}>{context?.diagnoses?.join("、") || "未提供"}</span>
                <span className={latest?.status === "failed" ? styles.warning : latest ? styles.neutral : styles.blueText}>{latest ? getSkillRunStatusMeta(latest.status).label : "未运行"}</span>
              </button>
            </div>;
          })}
        </div>
        <div className={styles.pagination}><span>{currentPage} / {pageCount} 页</span><button aria-label="上一页患者" type="button" disabled={loading || currentPage <= 1} onClick={() => setPage(currentPage - 1)}><ChevronLeft size={14} /></button><button aria-label="下一页患者" type="button" disabled={loading || currentPage >= pageCount} onClick={() => setPage(currentPage + 1)}><ChevronRight size={14} /></button></div>
        <p className={styles.note}>{activeFilters ? "修改筛选条件会清空当前勾选名单。" : `仅病历就绪的患者可选择，一次最多 ${BATCH_OBJECT_MAX} 位。`}</p>
        {!loading && !patientError && patients.length > 0 && !departments.length && !diseases.length ? <p className={styles.note}>当前患者未提供科室和疾病信息，补齐后可按这些条件筛选。</p> : null}
        <Link className={styles.queueRecordLink} href="/patient-records">病历中心与院内病案</Link>
      </section>

      <div className={styles.middle}>
        <ClinicalPatientPane key={userKey} owner={userKey} patient={focused} />
        <section className={styles.recent} aria-label="最近运行记录">
          <h2>最近运行记录 <span>当前账号</span></h2>
          {activity.owner !== userKey || activity.loading ? <p role="status" className={styles.message}>正在加载运行记录…</p> : activity.runError ? <p role="alert" className={styles.message}>{activity.runError}</p> : !runs.length ? <p className={styles.message}>还没有最近任务</p> : <div className={styles.recentTable}><table><thead><tr><th>检查任务</th><th>检查时间</th><th>运行状态</th><th>操作</th></tr></thead><tbody>{runs.map((run) => <tr key={run.run_id}><td>{getSkillRunDisplayTitle(run)}</td><td>{dateTime(run.created_at)}</td><td>{getSkillRunStatusMeta(run.status).label}</td><td><Link href={skillRunDetailHref(run.run_id, "/")}>查看报告</Link></td></tr>)}</tbody></table></div>}
        </section>
      </div>

      <aside className={styles.execution} aria-label="智能体运行">
        <div className={styles.panelHeading}><h2>药学检查</h2></div>
        <div className={styles.executionBody}>
          {!canWrite ? <p className={styles.note}>当前账号可查看患者与运行结果。运行智能体和设置任务需要成员权限。</p> : <>
            <p className={styles.selectedCount}>检查对象：已选 <strong>{selection.length}</strong> 位患者</p>
            <div role="group" aria-label="运行类型" className={styles.kindTabs}>{([ ["agent", "智能体"], ["group", "智能体组"] ] as const).map(([value, label]) => <button type="button" className="clinical-tab-trigger" key={value} aria-pressed={agentKind === value} onClick={() => { setAgentKind(value); setSkillId(""); setActionError(""); }}>{label}</button>)}</div>
            <label htmlFor="workstation-skill" className={styles.srOnly}>{agentKind === "group" ? "选择智能体组" : "选择智能体"}</label>
            <select id="workstation-skill" className={styles.skillSelect} value={skillId} onChange={(event) => { setSkillId(event.target.value); setActionError(""); }}><option value="">{skillsState.loading && skillsState.owner === userKey ? "正在加载…" : `选择${agentKind === "group" ? "智能体组" : "智能体"}`}</option>{availableSkills.map((item) => <option key={item.skill_id} value={item.skill_id}>{item.skill_name}</option>)}</select>
            {skillsState.owner === userKey && skillsState.error ? <p role="alert" className={styles.error}>{skillsState.error}</p> : !skillsState.loading && !availableSkills.length ? <p className={styles.note}>暂无可运行的{agentKind === "group" ? "病历工作流" : "病历智能体"}。<Link href="/my-skills">前往智能体中心</Link></p> : null}
            <div className={styles.runSummary}><p>检查范围</p><strong>{scope.department || "全部科室"} · {scope.disease || "全部疾病"}</strong><p>{agentKind === "group" ? "使用已发布工作流，按其真实配置执行。" : "使用所选智能体的已发布版本。"}</p><p>进入运行页核对所选患者与参数后开始执行。</p></div>
            {actionError ? <p role="alert" className={styles.error}>{actionError}</p> : null}
            {workflowError ? <p role="status" className={styles.note}>{workflowError}</p> : null}
            <button className={styles.primaryAction} type="button" aria-label={`运行${agentKind === "group" ? "智能体组" : "智能体"}${selection.length ? `（${selection.length}）` : ""}`} disabled={loading || !versionId || Boolean(workflowError) || !selection.length} onClick={launch}>进入运行确认{selection.length ? `（${selection.length}）` : ""}</button>
            {flags.scheduler ? <><button type="button" className={styles.secondaryAction} disabled={!versionId || Boolean(workflowError)} onClick={() => setScheduleOpen(true)}>设为定时任务</button><p className={styles.note}>定时任务以筛选范围作为输入，需智能体支持查询院内患者；不固定当前勾选名单。</p></> : <p className={styles.note}>定时任务功能尚未启用。</p>}
          </>}
          <p className={styles.reviewNote}>检查结果由药师复核</p>
          {canWrite && flags.scheduler ? <section className={styles.scheduleSection} aria-label="近期定时任务"><h2>定时计划</h2>{activity.owner !== userKey || activity.loading ? <p className={styles.note}>正在加载计划…</p> : activity.taskError ? <p role="alert" className={styles.error}>{activity.taskError}</p> : !tasks.length ? <p className={styles.note}>还没有定时任务</p> : tasks.map((task) => <Link key={task.task_id} href={`/scheduled-tasks/${encodeURIComponent(task.task_id)}`} className={styles.taskRow}><Clock3 size={14} /><span><strong>{task.task_name}</strong><small>{!task.is_active ? "已暂停" : task.config_error_reason ? "配置异常" : `下次 ${dateTime(task.next_run_at)}`}</small></span></Link>)}<Link href="/scheduled-tasks">管理计划</Link></section> : null}
          <div className={styles.utilityLinks}><Link href="/my-skills">智能体中心</Link>{canWrite && flags.chat ? <Link href="/chat">药学助手</Link> : null}{user?.role === "admin" ? <><Link href="/skill-assets">内容发布</Link><Link href="/platform-config">管理中心</Link></> : null}</div>
        </div>
      </aside>
    </main>
    {canWrite && flags.scheduler ? <TaskDialog open={scheduleOpen} onOpenChange={setScheduleOpen} task={null} presetSkillId={skill?.skill_id} presetSkillVersionId={versionId} presetTaskName={skill ? `${scope.department || "药学"} · ${skill.skill_name}` : ""} presetInputText={scopeTaskInput(scope)} onSuccess={() => { setScheduleOpen(false); setRevision((value) => value + 1); }} /> : null}
  </div>;
}
