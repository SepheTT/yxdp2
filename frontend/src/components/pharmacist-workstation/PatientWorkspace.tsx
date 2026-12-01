"use client";

import Link from "next/link";
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { type SkillItem } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { getAgentGroup, type AgentGroup } from "@/lib/hospital-api";
import { patientReadBadge } from "@/components/medcases/medcase-format";
import { workstationPatientKey } from "@/lib/pharmacist-workstation";
import { loadEnabledGroups } from "@/components/medcases/my-skills";
import {
  FIELD_LABEL, patientRecordDisplay, uniqueIdentifiers,
  type IdentityField,
} from "@/lib/patient-records";
import {
  EMPTY_PATIENT_SUMMARY, formatPatientAge, loadWardPatientSummary, shanghaiDate,
  type WardPatientSummary,
} from "@/lib/pharmacist-workstation-summary";
import { AgentRail } from "./AgentRail";
import { groupKey, pickRemembered, recall, remember } from "./workstation-memory";
import { PatientReports } from "./PatientReports";
import { RecordContent } from "./RecordContent";
import styles from "./workstation.module.css";

const MODULES: { key: string; label: string; l2: string[] }[] = [
  { key: "care", label: "药学监护", l2: [] },
  { key: "orders", label: "医嘱", l2: ["全部", "长期医嘱", "临时医嘱"] },
  { key: "diagnosis", label: "诊断", l2: ["全部", "主要诊断", "其他诊断"] },
  { key: "labs", label: "检验", l2: ["全部", "仅异常"] },
  { key: "course", label: "病程", l2: ["全部", "病程记录", "入院记录"] },
  { key: "documents", label: "病历原文", l2: ["文书目录"] },
];

const ADMISSION_LABEL: Record<string, string> = { inpatient: "在院", discharged: "已出院", outpatient: "门诊" };
const RAIL_PAGE_SIZE = 20;
const dateTime = (value: string | null | undefined) => value ? new Date(value).toLocaleString("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
}) : "未记录";
const errorText = (reason: unknown, fallback: string) => reason instanceof Error && reason.message ? reason.message : fallback;

type GroupListState = { owner: string; items: AgentGroup[]; loading: boolean; error: string };
type GroupDetailState = { id: string; group: AgentGroup | null; loading: boolean; error: string };
type ColumnSide = "left" | "right";
type ColumnWidths = { left: number; right: number };
const MIN_COLUMN_WIDTH = { left: 190, right: 250 };
const MIN_MAIN_WIDTH = 360;

export function PatientWorkspace({ patient, patients, owner, onSelect, onBack, onRefresh, refresh, canWrite,
  skillById, encounterSkillIds, onRunAgent, actionError }: {
  patient: PatientRecordEncounter;
  patients: PatientRecordEncounter[];
  owner: string;
  onSelect: (patient: PatientRecordEncounter) => void;
  onBack: () => void;
  onRefresh: () => void;
  refresh: number;
  canWrite: boolean;
  skillById: Map<string, SkillItem>;
  encounterSkillIds: Set<string>;
  onRunAgent: (skill: SkillItem) => void;
  actionError: string;
}) {
  const workspaceRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ side: ColumnSide; pointerId: number; startX: number; startWidth: number } | null>(null);
  const [dragging, setDragging] = useState<ColumnSide | null>(null);
  const [columnWidths, setColumnWidths] = useState<ColumnWidths | null>(null);
  const [layout, setLayout] = useState({ left: 190, right: 250, width: 800 });
  const [l1, setL1] = useState("care");
  const [l2, setL2] = useState("");
  const [reportsRevision, setReportsRevision] = useState(0);
  const [railQuery, setRailQuery] = useState("");
  const [railPage, setRailPage] = useState(1);
  const [summary, setSummary] = useState<WardPatientSummary | null>(null);
  const [groups, setGroups] = useState<GroupListState>({ owner: "", items: [], loading: true, error: "" });
  const [selectedGroupId, setSelectedGroupId] = useState("");
  const [groupDetail, setGroupDetail] = useState<GroupDetailState>({ id: "", group: null, loading: false, error: "" });
  const versionId = patient.default_readable_version_id;
  const ready = patient.default_readable_version_id != null && !patient.voided && patient.default_run_ready === true;
  // 状态徽标与病历管理同口径：本账号对这个病案的读入是否完成，
  // 而不是「病历里有没有一个能跑的版本」。非院内病案来源没有读入状态，退回原来的就绪判断。
  const badge = patientReadBadge(patient.read_state, ready);
  const display = patientRecordDisplay(patient);
  const recordHref = `/patient-records/${encodeURIComponent(patient.encounter_id)}${versionId ? `?version=${encodeURIComponent(versionId)}` : ""}`;
  const context = patient.clinical_context;

  function readLayout() {
    const workspace = workspaceRef.current;
    if (!workspace || getComputedStyle(workspace).flexDirection === "column") return null;
    const width = workspace.getBoundingClientRect().width;
    if (!width) return null;
    return {
      width,
      left: workspace.firstElementChild!.getBoundingClientRect().width,
      right: workspace.lastElementChild!.getBoundingClientRect().width,
    };
  }

  useEffect(() => {
    const workspace = workspaceRef.current;
    if (!workspace) return;
    const measure = () => {
      const next = readLayout();
      if (next) setLayout((previous) => previous.width === next.width && previous.left === next.left && previous.right === next.right ? previous : next);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(workspace);
    observer.observe(workspace.firstElementChild!);
    observer.observe(workspace.lastElementChild!);
    return () => observer.disconnect();
  }, []);

  function resizeColumn(side: ColumnSide, requested: number) {
    const current = readLayout();
    if (!current) return;
    const other = side === "left" ? "right" : "left";
    const max = current.width - MIN_MAIN_WIDTH - current[other];
    const width = Math.max(MIN_COLUMN_WIDTH[side], Math.min(requested, max));
    const next = { left: current.left, right: current.right, [side]: width };
    // Freeze the other rail at its rendered width so only the adjacent panes move.
    setColumnWidths(next);
    setLayout({ ...next, width: current.width });
  }

  function startResize(side: ColumnSide, event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    const current = readLayout();
    if (!current) return;
    event.preventDefault();
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { side, pointerId: event.pointerId, startX: event.clientX, startWidth: current[side] };
    setDragging(side);
  }

  function moveResize(event: PointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const delta = (event.clientX - drag.startX) * (drag.side === "left" ? 1 : -1);
    resizeColumn(drag.side, drag.startWidth + delta);
  }

  function endResize(event: PointerEvent<HTMLDivElement>) {
    if (dragRef.current?.pointerId !== event.pointerId) return;
    dragRef.current = null;
    setDragging(null);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  }

  function resizeByKey(side: ColumnSide, event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    const current = readLayout();
    if (!current) return;
    event.preventDefault();
    const delta = (event.key === "ArrowRight" ? 16 : -16) * (side === "left" ? 1 : -1);
    resizeColumn(side, current[side] + delta);
  }

  function divider(side: ColumnSide) {
    const other = side === "left" ? "right" : "left";
    return <div role="separator" aria-orientation="vertical" tabIndex={0}
      aria-label={side === "left" ? "调整患者列表宽度" : "调整助手宽度"}
      aria-valuemin={MIN_COLUMN_WIDTH[side]} aria-valuemax={Math.max(MIN_COLUMN_WIDTH[side], Math.round(layout.width - MIN_MAIN_WIDTH - layout[other]))}
      aria-valuenow={Math.round(layout[side])} aria-valuetext={`${Math.round(layout[side])} 像素`}
      title="拖动或使用左右方向键调整宽度"
      className={styles.columnDivider} data-dragging={dragging === side || undefined}
      onPointerDown={(event) => startResize(side, event)} onPointerMove={moveResize}
      onPointerUp={endResize} onPointerCancel={endResize} onLostPointerCapture={endResize}
      onKeyDown={(event) => resizeByKey(side, event)} />;
  }

  useEffect(() => {
    let live = true;
    setSummary(null);
    void loadWardPatientSummary(patient).then((value) => { if (live) setSummary(value); })
      .catch(() => { if (live) setSummary(EMPTY_PATIENT_SUMMARY); });
    return () => { live = false; };
  }, [patient, refresh]);

  useEffect(() => {
    if (!owner) return;
    let live = true;
    setGroups((previous) => previous.owner === owner
      ? { ...previous, loading: true, error: "" }
      : { owner, items: [], loading: true, error: "" });
    void loadEnabledGroups().then((items) => {
      if (!live) return;
      setGroups({ owner, items, loading: false, error: "" });
      setSelectedGroupId((previous) => items.some((group) => group.id === previous)
        ? previous : pickRemembered(items, (group) => group.id, recall(groupKey())));
    }).catch((reason) => {
      if (!live) return;
      setGroups({ owner, items: [], loading: false, error: errorText(reason, "加载智能体组失败，请刷新重试。") });
    });
    return () => { live = false; };
  }, [owner, refresh]);

  useEffect(() => {
    if (!selectedGroupId) {
      setGroupDetail({ id: "", group: null, loading: false, error: "" });
      return;
    }
    let live = true;
    setGroupDetail({ id: selectedGroupId, group: null, loading: true, error: "" });
    void getAgentGroup(selectedGroupId).then((group) => {
      if (live) setGroupDetail({ id: selectedGroupId, group, loading: false, error: "" });
    }).catch((reason) => {
      if (live) setGroupDetail({ id: selectedGroupId, group: null, loading: false, error: errorText(reason, "加载智能体组失败，请刷新重试。") });
    });
    return () => { live = false; };
  }, [selectedGroupId, refresh]);

  const identifiers = uniqueIdentifiers(patient.identifier_summary)
    .filter((item) => ["medical_record_no", "inpatient_no", "outpatient_no"].includes(item.identifier_type))
    .slice(0, 3);
  const railPatients = railQuery.trim()
    ? patients.filter((item) => {
      const query = railQuery.trim().toLowerCase();
      const title = patientRecordDisplay(item).title.toLowerCase();
      return title.includes(query) || item.identifier_summary.some((entry) => entry.raw_value.toLowerCase().includes(query));
    })
    : patients;
  const railPageCount = Math.max(1, Math.ceil(railPatients.length / RAIL_PAGE_SIZE));
  const railCurrent = Math.min(railPage, railPageCount);
  const railVisible = railPatients.slice((railCurrent - 1) * RAIL_PAGE_SIZE, railCurrent * RAIL_PAGE_SIZE);

  useEffect(() => {
    const index = patients.findIndex((item) => item.encounter_id === patient.encounter_id);
    if (index >= 0) setRailPage(Math.floor(index / RAIL_PAGE_SIZE) + 1);
    // Only jump when the focused patient changes; paging away must stay put.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [patient.encounter_id]);

  useEffect(() => { setRailPage(1); }, [railQuery]);
  const module = MODULES.find((item) => item.key === l1) ?? MODULES[0];
  const activeGroup = groupDetail.id === selectedGroupId ? groupDetail : { id: selectedGroupId, group: null, loading: Boolean(selectedGroupId), error: "" };
  const groupMembers = activeGroup.group?.members ?? [];

  function selectModule(item: (typeof MODULES)[number]) {
    setL1(item.key);
    if (item.key !== "care") setL2(item.l2[0]);
  }

  return <div ref={workspaceRef} className={`${styles.workspace}${dragging ? ` ${styles.workspaceResizing}` : ""}`}
    style={columnWidths ? { "--patient-col-width": `${columnWidths.left}px`, "--assistant-col-width": `${columnWidths.right}px` } as CSSProperties : undefined}>
    <aside className={styles.patientCol} aria-label="患者列表与资料">
      <div className={styles.patientColHead}>
        <button type="button" className={styles.backBtn} onClick={onBack}><ChevronLeft size={14} aria-hidden="true" />返回列表</button>
        <span className={styles.patientListTitle}>患者 · {railPatients.length} 例</span>
      </div>
      <input className={styles.railSearch} type="search" aria-label="筛选患者列表" placeholder="筛选姓名 / 病案号"
        value={railQuery} onChange={(event) => setRailQuery(event.target.value)} />
      <div className={styles.railPager}>
        <span>第 {railCurrent} / {railPageCount} 页</span>
        <button type="button" aria-label="上一页患者列表" disabled={railCurrent <= 1} onClick={() => setRailPage(railCurrent - 1)}><ChevronLeft size={13} /></button>
        <button type="button" aria-label="下一页患者列表" disabled={railCurrent >= railPageCount} onClick={() => setRailPage(railCurrent + 1)}><ChevronRight size={13} /></button>
      </div>
      <div className={styles.patientList}>
        {railVisible.map((item) => {
          const itemDisplay = patientRecordDisplay(item);
          const number = item.identifier_summary.find((entry) => entry.identifier_type === "medical_record_no")?.raw_value;
          const active = "medcase_id" in patient
            ? workstationPatientKey(item) === workstationPatientKey(patient)
            : item.encounter_id === patient.encounter_id;
          return <button key={workstationPatientKey(item)} type="button" aria-current={active ? "true" : undefined}
            aria-label={`切换到患者 ${itemDisplay.title}`}
            className={active ? `${styles.pItem} ${styles.pItemActive}` : styles.pItem} onClick={() => onSelect(item)}>
            <span className={styles.pName}>{itemDisplay.title}
              {patient.default_run_ready === true && item.default_readable_version_id && !item.voided ? null : <span className={styles.tagWarn}>待就绪</span>}
            </span>
            <span className={styles.pMeta}>{number ? `病案号 ${number}` : "号码未记录"}{item.encounter_time ? ` · ${shanghaiDate(item.encounter_time)}` : ""}</span>
          </button>;
        })}
      </div>
      <div className={styles.profile}>
        <div className={styles.profileHead}>
          <span className={styles.profileAvatar} aria-hidden="true">{display.title.slice(-2)}</span>
          <div>
            <h3>{display.title}</h3>
            <div className={styles.profileBed}>
              {[context?.bed_no ? `${context.bed_no} 床` : "", summary?.sex, summary?.age ? formatPatientAge(summary.age) : ""].filter(Boolean).join(" · ") || "基础信息待整理"}
            </div>
          </div>
        </div>
        <dl className={styles.kv}>
          {identifiers.map((item) => <div key={`${item.identifier_type}:${item.raw_value}`} className={styles.kvRow}>
            <dt>{FIELD_LABEL[item.identifier_type as IdentityField] ?? "号码"}</dt>
            <dd className={styles.mono}>{item.raw_value}</dd>
          </div>)}
          <div className={styles.kvRow}><dt>来源</dt><dd>{patient.source || patient.hospital || "未记录"}</dd></div>
          <div className={styles.kvRow}><dt>{patient.encounter_time ? "入院日期" : "上传日期"}</dt><dd>{shanghaiDate(patient.encounter_time || patient.created_at)}</dd></div>
          <div className={styles.kvRow}><dt>病历版本</dt><dd>{patient.version_count} 个版本</dd></div>
          {context?.department ? <div className={styles.kvRow}><dt>科室</dt><dd>{context.department}{context.ward ? ` · ${context.ward}` : ""}</dd></div> : null}
          <div className={styles.kvRow}><dt>药物过敏</dt><dd>{summary?.allergy || "未记录"}</dd></div>
        </dl>
        <div className={styles.profileSection}>
          <h4>诊断</h4>
          <div className={styles.diagBox}>
            {summary?.diagnosis[0] || "诊断信息待整理"}
            {summary && summary.diagnosis.length > 1 ? <div className={styles.diagSub}>另外 {summary.diagnosis.length - 1} 项诊断，详见中部「诊断」。</div> : null}
          </div>
        </div>
        {summary?.metrics.length ? <div className={styles.metricRow}>{summary.metrics.map((metric) => (
          <div key={metric.name} className={styles.metric}>
            <div className={styles.metricV}>{metric.value}{metric.unit ? ` ${metric.unit}` : ""}</div>
            <div className={styles.metricK}>{metric.name}{metric.flag === "high" ? " ↑" : metric.flag === "low" ? " ↓" : ""}</div>
          </div>
        ))}</div> : null}
        <Link className={styles.profileLink} href={recordHref}>打开完整病历与原文</Link>
      </div>
    </aside>

    {divider("left")}
    <section className={styles.main} aria-label="患者详情">
      <div role="tablist" aria-label="临床模块" className={styles.tabsL1}>
        {MODULES.map((item) => <button key={item.key} type="button" role="tab" aria-selected={l1 === item.key}
          className={`parsed-view-tab ${l1 === item.key ? `${styles.tabL1} ${styles.tabL1Active}` : styles.tabL1}`}
          onClick={() => selectModule(item)}>{item.label}</button>)}
      </div>
      <div role="tablist" aria-label={l1 === "care" ? "智能体组" : `${module.label}子模块`} className={styles.tabsL2}>
        {l1 === "care" ? (
          groups.owner !== owner || groups.loading ? <span className={styles.tabsNote}>正在加载智能体组…</span>
            : groups.error ? <span role="alert" className={styles.tabsError}>{groups.error}</span>
            : !groups.items.length ? <span className={styles.tabsNote}>还没有智能体组</span>
            : groups.items.map((group) => <button key={group.id} type="button" role="tab" aria-selected={group.id === selectedGroupId}
              className={`parsed-view-tab ${group.id === selectedGroupId ? `${styles.tabL2} ${styles.tabL2Active}` : styles.tabL2}`}
              title={group.description || group.name}
              onClick={() => { setSelectedGroupId(group.id); remember(groupKey(), group.id); }}>{group.name}</button>)
        ) : module.l2.map((item) => <button key={item} type="button" role="tab" aria-selected={l2 === item}
          className={`parsed-view-tab ${l2 === item ? `${styles.tabL2} ${styles.tabL2Active}` : styles.tabL2}`}
          onClick={() => setL2(item)}>{item}</button>)}
      </div>
      <div className={styles.content}>
        {l1 === "care"
          ? <PatientReports patient={patient} refreshKey={refresh + reportsRevision} />
          : <RecordContent key={`${patient.encounter_id}:${versionId}`} patient={patient} l1={l1} l2={l2}
            refresh={refresh} recordHref={recordHref} />}
      </div>
    </section>

    {divider("right")}
    <AgentRail patient={patient} group={activeGroup.group} groupLoading={groups.owner !== owner || groups.loading || activeGroup.loading}
      groupError={groups.owner === owner ? (groups.error || activeGroup.error) : ""}
      groupsEmpty={groups.owner === owner && !groups.loading && !groups.error && !groups.items.length}
      members={groupMembers} skillById={skillById} encounterSkillIds={encounterSkillIds}
      canWrite={canWrite} patientReady={ready} onRunAgent={onRunAgent}
      onRunFinished={() => setReportsRevision((value) => value + 1)} actionError={actionError} />
  </div>;
}
