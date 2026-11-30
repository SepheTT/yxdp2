"use client";

import Link from "next/link";
import { ChevronLeft, ChevronRight, FileText, RefreshCw, Search } from "lucide-react";
import { useEffect, useState } from "react";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { BATCH_OBJECT_MAX } from "@/lib/api";
import { patientReadBadge } from "@/components/medcases/medcase-format";
import { patientRecordDisplay } from "@/lib/patient-records";
import { patientIsReady, workstationPatientKey, type PatientScope, type PatientSelection } from "@/lib/pharmacist-workstation";
import { EMPTY_PATIENT_SUMMARY, formatPatientAge, loadWardPatientSummary, shanghaiDate, type WardPatientSummary } from "@/lib/pharmacist-workstation-summary";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { RunControls, type RunControlsProps, type RunKind } from "./RunControls";
import styles from "./workstation.module.css";

const ADMISSION_LABEL: Record<string, string> = { inpatient: "在院", discharged: "已出院", outpatient: "门诊" };

export type StatValues = { total: number; ready: number; pending: number; today: number | null; week: number | null; month: number | null };

export type ListRunProps = {
  agentKind: RunKind;
  onAgentKind: (value: RunKind) => void;
  skills: RunControlsProps["skills"];
  skillsLoading: boolean;
  skillsError: string;
  skillId: string;
  onSkillId: (value: string) => void;
  versionId: string;
  workflowError: string;
  canWrite: boolean;
  schedulerEnabled: boolean;
};

type Props = {
  patients: PatientRecordEncounter[];
  /** Total rows matching the current server-side scope (all pages). */
  total: number;
  loading: boolean;
  error: string;
  canWrite: boolean;
  scope: PatientScope;
  departments: string[];
  diseases: string[];
  onScope: (patch: Partial<PatientScope>) => void;
  onReset: () => void;
  onReload: () => void;
  page: number;
  pageCount: number;
  onPage: (page: number) => void;
  batchMode: boolean;
  onBatchMode: (value: boolean) => void;
  isAdmin: boolean;
  chatEnabled: boolean;
  selected: Map<string, PatientSelection>;
  selectionCount: number;
  readyOnPage: PatientRecordEncounter[];
  allPageSelected: boolean;
  onSelectOne: (patient: PatientRecordEncounter, checked: boolean) => void;
  onSelectMany: (items: PatientRecordEncounter[], checked: boolean) => void;
  onSelectFiltered: () => void;
  selectingFiltered: boolean;
  onClearSelection: () => void;
  onOpen: (patient: PatientRecordEncounter) => void;
  stats: StatValues;
  run: ListRunProps;
  actionError: string;
  onLaunch: () => void;
  onSchedule: () => void;
};

export function PatientListView(props: Props) {
  const {
    patients, total, loading, error, canWrite, scope, departments, diseases,
    onScope, onReset, onReload, page, pageCount, onPage, batchMode, onBatchMode,
    selected, selectionCount, readyOnPage, allPageSelected, onSelectOne, onSelectMany,
    onSelectFiltered, selectingFiltered, onClearSelection, onOpen, stats, run,
    actionError, onLaunch, onSchedule, isAdmin, chatEnabled,
  } = props;
  const summaries = useCardSummaries(patients);
  const activeFilters = [scope.department, scope.disease, scope.query, scope.admission, scope.readiness !== "all"].filter(Boolean).length;

  return <div className={styles.listView} aria-label="患者工作区">

    <div className={styles.statGrid} aria-label="工作量概览">
      <StatCard num={stats.total} unit="例" label="病历" />
      <StatCard num={stats.ready} unit="例" label="本页可运行" />
      <StatCard num={stats.pending} unit="例" label="本页待就绪" />
      <StatCard num={stats.today} unit="次" label="今日检查" />
      <StatCard num={stats.week} unit="次" label="本周检查" />
      <StatCard num={stats.month} unit="次" label="本月检查" />
    </div>

    <form className={styles.filterBar} aria-label="患者筛选" onSubmit={(event) => { event.preventDefault(); onReload(); }}>
      <label className={styles.field}>就诊状态
        <select aria-label="就诊状态" value={scope.admission} onChange={(event) => onScope({ admission: event.target.value })}>
          <option value="">全部</option>
          {Object.entries(ADMISSION_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {departments.length ? <label className={styles.field}>科室
        <select aria-label="按科室筛选" value={scope.department} onChange={(event) => onScope({ department: event.target.value, disease: "" })}>
          <option value="">全部科室</option>{departments.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label> : null}
      {diseases.length ? <label className={styles.field}>疾病
        <select aria-label="按疾病筛选" value={scope.disease} onChange={(event) => onScope({ disease: event.target.value })}>
          <option value="">全部疾病</option>{diseases.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label> : null}
      <label className={styles.field}>病历
        <select aria-label="病历就绪情况" value={scope.readiness} onChange={(event) => onScope({ readiness: event.target.value as PatientScope["readiness"] })}>
          <option value="all">全部病历</option><option value="ready">可运行</option><option value="pending">待就绪</option>
        </select>
      </label>
      <label className={`${styles.field} ${styles.searchField}`}><Search size={15} aria-hidden="true" />
        <input aria-label="搜索患者" type="search" placeholder="姓名 / 住院号 / 病案号" value={scope.query}
          onChange={(event) => onScope({ query: event.target.value })} />
      </label>
      <div className={styles.filterActions}>
        <button className={styles.primaryBtn} disabled={loading} type="submit">查询</button>
        <button className={styles.ghostBtn} type="button" onClick={onReset}>重置</button>
        <button className={styles.iconBtn} type="button" aria-label="刷新数据" title="刷新数据" disabled={loading} onClick={onReload}><RefreshCw size={15} /></button>
        {canWrite ? <button className={batchMode ? styles.toggleActive : styles.ghostBtn} type="button" aria-pressed={batchMode}
          onClick={() => { onBatchMode(!batchMode); if (batchMode) onClearSelection(); }}>{batchMode ? "退出批量" : "批量选择"}</button> : null}
      </div>
    </form>

    {batchMode && canWrite ? <section className={styles.batchBar} aria-label="批量运行">
      <div className={styles.batchSummary}>
        <span>已选 <strong>{selectionCount}</strong> 位可运行患者</span>
        <label><input type="checkbox" aria-label="选择本页患者" checked={allPageSelected} disabled={loading || !readyOnPage.length}
          onChange={(event) => onSelectMany(readyOnPage, event.target.checked)} />本页</label>
        <button type="button" className={styles.textBtn} disabled={loading || selectingFiltered || total === 0} onClick={onSelectFiltered}>选择筛选结果</button>
        {selectionCount ? <button type="button" className={styles.textBtn} onClick={onClearSelection}>清空</button> : null}
      </div>
      <RunControls {...run} selectionCount={selectionCount} onLaunch={onLaunch} onSchedule={onSchedule} compact />
      {actionError ? <p role="alert" className={styles.error}>{actionError}</p> : null}
    </section> : null}

    <div className={styles.resultLine}>
      <span>筛选结果 {loading || error ? "—" : total} 例</span>
    </div>

    {loading && !patients.length ? <p role="status" className={styles.message}>正在加载患者…</p>
      : error && !patients.length ? <div role="alert" className={styles.message}>{error}<button type="button" className={styles.ghostBtn} onClick={onReload}>重试加载患者</button></div>
      : !patients.length ? <div className={styles.empty}>
        <FileText size={26} aria-hidden="true" />
        <strong>{activeFilters ? "没有符合条件的患者" : "暂无可见患者"}</strong>
        <p>{activeFilters ? "请调整就诊状态、病历状态或检索词。" : "院内患者接入后，将在这里展示。"}</p>
        <Link href="/med-cases">前往病历管理</Link>
      </div>
      : <>
        {loading ? <p role="status" className={styles.listStatus}>正在刷新患者…下方为上一次结果。</p> : null}
        {error ? <div role="alert" className={styles.listStatus}>{error}<button type="button" className={styles.textBtn} onClick={onReload}>重试</button></div> : null}
        <div className={styles.cardGrid}>
          {patients.map((patient) => <PatientCard key={workstationPatientKey(patient)} patient={patient}
            summary={summaries[patient.encounter_id]} batchMode={batchMode} canWrite={canWrite}
            selected={selected.has(workstationPatientKey(patient))} onSelect={onSelectOne} onOpen={onOpen} />)}
        </div>
        <div className={styles.pager}>
          <span>第 {page} / {pageCount} 页</span>
          <button type="button" aria-label="上一页患者" disabled={loading || page <= 1} onClick={() => onPage(page - 1)}><ChevronLeft size={15} /></button>
          <button type="button" aria-label="下一页患者" disabled={loading || page >= pageCount} onClick={() => onPage(page + 1)}><ChevronRight size={15} /></button>
        </div>
      </>}

    <p className={styles.note}>
      {activeFilters ? "修改筛选条件会清空当前勾选名单。" : `仅病历就绪的患者可运行，一次最多 ${BATCH_OBJECT_MAX} 位。`}
      {" "}<Link href="/med-cases">病历管理与病案读入</Link>
    </p>
    <div className={styles.utilityLinks}>
      <Link href="/my-skills">智能体中心</Link>
      {chatEnabled ? <Link href="/chat">药学助手</Link> : null}
      {isAdmin ? <><Link href="/skill-assets">内容发布</Link><Link href="/platform-config">管理中心</Link></> : null}
    </div>
  </div>;
}

function StatCard({ num, unit, label }: { num: number | null; unit: string; label: string }) {
  return <div className={styles.statCard}>
    <div className={styles.statNum}>{num == null ? "—" : num}<span>{num == null ? "" : unit}</span></div>
    <div className={styles.statK}>{label}</div>
  </div>;
}

function PatientCard({ patient, summary, batchMode, canWrite, selected, onSelect, onOpen }: {
  patient: PatientRecordEncounter;
  summary?: WardPatientSummary;
  batchMode: boolean;
  canWrite: boolean;
  selected: boolean;
  onSelect: (patient: PatientRecordEncounter, checked: boolean) => void;
  onOpen: (patient: PatientRecordEncounter) => void;
}) {
  const display = patientRecordDisplay(patient);
  const context = patient.clinical_context;
  const ready = patientIsReady(patient);
  // 状态徽标和病历管理、患者工作台同一套读入说法；能不能跑仍看 ready。
  const badge = patientReadBadge(patient.read_state, ready);
  const status = context?.admission_status ? ADMISSION_LABEL[context.admission_status] : "";
  const number = patient.identifier_summary.find((item) => item.identifier_type === "medical_record_no")?.raw_value;
  const meta = [summary?.sex, summary?.age ? formatPatientAge(summary.age) : "", context?.bed_no ? `${context.bed_no} 床` : "",
    number ? `病案号 ${number}` : ""].filter(Boolean).join(" · ");
  const when = shanghaiDate(patient.encounter_time || patient.created_at);
  const location = [when ? `${patient.encounter_time ? "入院" : "上传"} ${when}` : "", context?.department || context?.ward || ""].filter(Boolean).join(" · ");
  const diagnosis = summary?.diagnosis.length ? summary.diagnosis : context?.diagnoses ?? [];
  const latest = patient.latest_skill_run;
  return <article className={`${styles.pCard} ${ready ? "" : styles.dim}`}>
    {batchMode && canWrite ? <label className={styles.pCardCheck}>
      <input type="checkbox" aria-label={`选择患者 ${display.title}`} title={ready ? "选择患者" : "病历尚未就绪"}
        disabled={!ready} checked={selected} onChange={(event) => onSelect(patient, event.target.checked)} />
    </label> : null}
    <button type="button" className={styles.pCardBody} aria-label={`查看患者 ${display.title}`} onClick={() => onOpen(patient)}>
      <div className={styles.pcTop}>
        <span className={styles.pcName}>{display.title}</span>
        {status ? <span className={styles.tagNeutral}>{status}</span> : null}
        <span className={badge.ok ? styles.tagOk : styles.tagWarn}
          title={badge.usingPrevious ? "当前使用上次成功读入的版本" : undefined}>{badge.label}</span>
      </div>
      <div className={styles.pcMeta}>{meta || "基础信息待整理"}</div>
      <div className={styles.pcMeta}>{location || display.subtitle || "来源与日期未记录"}</div>
      <div className={styles.pcDiag}>
        {diagnosis.length
          ? <>{diagnosis[0]}{diagnosis.length > 1 ? <span className={styles.diagMore}> 等 {diagnosis.length} 项</span> : null}</>
          : !summary && ready ? "正在读取诊断…" : "诊断信息待整理"}
      </div>
      {summary?.metrics.length ? <div className={styles.pcMetrics}>{summary.metrics.map((metric) => (
        <span key={metric.name} className={styles.pcMetric}>{metric.name} <strong>{metric.value}{metric.unit ? ` ${metric.unit}` : ""}</strong></span>
      ))}</div> : null}
      <div className={styles.pcFoot}>
        <span className={styles.pcLevel}>{summary?.allergy ? `药物过敏：${summary.allergy}` : "过敏史未记录"}</span>
        <span className={styles.pcArrow}>{!ready ? "查看病历 →" : latest ? `${getSkillRunStatusMeta(latest.status).label} · 进入监护 →` : "进入监护 →"}</span>
      </div>
    </button>
  </article>;
}

function useCardSummaries(patients: PatientRecordEncounter[]) {
  const [summaries, setSummaries] = useState<Record<string, WardPatientSummary>>({});
  const key = patients.map((patient) => `${patient.encounter_id}:${patient.default_readable_version_id || ""}`).join("|");
  useEffect(() => {
    let live = true;
    const pending = patients;
    void Promise.allSettled(pending.map(async (patient) => {
      const value = await loadWardPatientSummary(patient);
      if (live) setSummaries((previous) => ({ ...previous, [patient.encounter_id]: value }));
    })).then((results) => {
      if (!live) return;
      setSummaries((previous) => {
        const next = { ...previous };
        results.forEach((result, index) => {
          if (result.status === "fulfilled") return;
          // Keep the card readable; the diagnosis line falls back to 待整理.
          next[pending[index].encounter_id] = EMPTY_PATIENT_SUMMARY;
        });
        return next;
      });
    });
    return () => { live = false; };
    // patients identity changes on every render; the version key is the real input.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return summaries;
}
