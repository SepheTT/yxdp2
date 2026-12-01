"use client";

import Link from "next/link";
import { FileText } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { getPatientRecordDirectory, listPatientRecordFacts, type PatientRecordDimension, type PatientRecordDirectory, type PatientRecordFact } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { patientRecordError } from "@/lib/patient-records";
import { factText } from "@/lib/pharmacist-workstation-summary";
import { recordFieldValue } from "@/lib/record-field-labels";
import { groupOrdersByStartDate, ORDER_GROUP_PAGE_SIZE, orderTimeText } from "@/lib/medication-order-groups";
import styles from "./workstation.module.css";

const PAGE_SIZE = 20;

type FactsState = { key: string; items: PatientRecordFact[]; total: number; loading: boolean; error: string };

/** Read a whole dimension once; filters and paging stay in the browser. */
function useAllFacts(version: string | null | undefined, dimension: PatientRecordDimension, enabled: boolean, refresh: number) {
  const key = `${version}:${dimension}:${refresh}`;
  const [state, setState] = useState<FactsState>({ key: "", items: [], total: 0, loading: false, error: "" });
  const loaded = useRef(new Set<string>());
  useEffect(() => {
    if (!version || !enabled || loaded.current.has(key)) return;
    let live = true;
    setState({ key, items: [], total: 0, loading: true, error: "" });
    void (async () => {
      const items: PatientRecordFact[] = [];
      let total = 0;
      for (let page = 1; dimension === "medication_order" || page <= 10; page += 1) {
        const result = await listPatientRecordFacts(version, dimension, page, 200);
        if (!live) return;
        items.push(...result.items);
        // 同步上游后 total 可空（null = 服务端未给出确定总数），此时按已取到的条数计。
        total = result.total ?? items.length;
        if (dimension === "medication_order") {
          if (!result.items.length || (result.total !== null && items.length >= result.total)
            || (result.total == null && result.items.length < (result.page_size || 200))) break;
        } else if (items.length >= total || !result.items.length) break;
      }
      loaded.current.add(key);
      if (live) setState({ key, items, total, loading: false, error: "" });
    })().catch((reason) => {
      if (live) setState({ key, items: [], total: 0, loading: false, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [key, version, dimension, enabled]);
  return state;
}

type Props = {
  patient: PatientRecordEncounter;
  l1: string;
  l2: string;
  refresh: number;
  recordHref: string;
};

const abnormalLabel: Record<string, string> = { high: "偏高", low: "偏低", abnormal: "异常" };
const normalFlags = new Set(["", "negative", "normal", "none", "null"]);
const sectionLabels: Record<string, string> = {
  COURSE_INFO: "病程记录", PRESENT_ILLNESS_HISTORY: "现病史", CHIEF_COMPLAINT: "主诉",
  PRELIMINARY_DIAGNOSIS: "初步诊断", PERSONAL_HISTORY: "个人史", AUXILIARY_EXAMINATION: "辅助检查",
  MARITAL_OBSTETRIC_HISTORY: "婚育史", FAMILY_HISTORY: "家族史", PHYSICAL_EXAMINATION: "体格检查",
  BASIC_INFO: "基本信息", PAST_MEDICAL_HISTORY: "既往史",
};

/** 病历分类资料用“缺”“未记录”标出缺失字段，显示时按空值处理（与主线病历页一致）。 */
function labValue(fact: PatientRecordFact, ...keys: string[]): string {
  for (const key of keys) {
    const value = recordFieldValue(fact.fields[key]);
    if (value) return value;
  }
  return "";
}

/** 项目、结果都整理不出来的检验事实：不进主表，放在表格下方的折叠分组里看原文。 */
function labUnresolved(fact: PatientRecordFact): boolean {
  return !labValue(fact, "name", "item_name") && !labValue(fact, "result", "value");
}

/** 该事实在病历里的原文片段（有几处取第一处）。 */
function factExcerpt(fact: PatientRecordFact): string {
  for (const source of fact.sources || []) {
    const text = (source.excerpt || source.raw_value || "").trim();
    if (text) return text;
  }
  return "";
}

function doseText(fact: PatientRecordFact): string {
  const dose = factText(fact, "dose");
  const unit = factText(fact, "unit");
  if (!dose) return unit || "未提供";
  if (!unit || dose.toLowerCase().endsWith(unit.toLowerCase())) return dose;
  return `${dose} ${unit}`;
}

export function RecordContent({ patient, l1, l2, refresh, recordHref }: Props) {
  const versionId = patient.default_readable_version_id;
  const meds = useAllFacts(versionId, "medication_order", l1 === "orders", refresh);
  const diagnoses = useAllFacts(versionId, "diagnosis", l1 === "diagnosis", refresh);
  const labs = useAllFacts(versionId, "lab_result", l1 === "labs", refresh);
  const basic = useAllFacts(versionId, "basic_info", l1 === "course", refresh);
  const [directory, setDirectory] = useState<{ key: string; data: PatientRecordDirectory | null; error: string }>({ key: "", data: null, error: "" });
  const [page, setPage] = useState(1);
  const orderRows = useMemo(() => meds.items.filter((item) => l2 === "全部"
    || (l2 === "长期医嘱" ? factText(item, "order_type", "frequency").includes("长期") : factText(item, "order_type", "frequency").includes("临时"))), [meds.items, l2]);
  const orderGroups = useMemo(() => groupOrdersByStartDate(orderRows, (item) => item.fields), [orderRows]);
  const directoryKey = `${versionId}:${refresh}`;

  useEffect(() => { setPage(1); }, [l1, l2, versionId, patient.encounter_id]);

  useEffect(() => {
    if (l1 !== "documents" || !versionId || directory.key === directoryKey) return;
    let live = true;
    void getPatientRecordDirectory(versionId).then((data) => {
      if (live) setDirectory({ key: directoryKey, data, error: "" });
    }).catch((reason) => {
      if (live) setDirectory({ key: directoryKey, data: null, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [l1, versionId, directoryKey, directory.key]);

  if (!versionId) {
    return <div className={styles.emptyState}>
      <strong>这位患者的病历尚未就绪</strong>
      <p>处理完成后可在这里查看医嘱、诊断、检验与病程资料。</p>
      <Link href={recordHref}>查看病历处理情况</Link>
    </div>;
  }

  if (l1 === "orders") {
    return <FactsPanel title="医嘱用药" subtitle="按病历整理结果展示，逐条请核对原文"
      state={meds} total={orderRows.length} totalGroups={orderGroups.length} page={page} setPage={setPage} recordHref={recordHref}
      empty="暂无医嘱用药资料。请以病历原文为准。">
      <div className={styles.courseList}>{orderGroups.slice((page - 1) * ORDER_GROUP_PAGE_SIZE, page * ORDER_GROUP_PAGE_SIZE).map((group) =>
        <section key={group.key} aria-label={group.label}>
          <h3 className="mb-2 text-sm font-semibold">{group.label}</h3>
          <table className={styles.miniTable}>
        <colgroup><col style={{ width: "27%" }} /><col style={{ width: "12%" }} /><col style={{ width: "13%" }} /><col style={{ width: "10%" }} /><col style={{ width: "9%" }} /><col style={{ width: "29%" }} /></colgroup>
        <thead><tr><th>药品名称</th><th>剂量</th><th>用法</th><th>频次</th><th>类型</th><th>起始 / 执行时间</th></tr></thead>
        <tbody>{group.items.map((item) => <tr key={item.fact_id}>
          <td>{factText(item, "name", "drug_name") || "未提供"}</td>
          <td>{doseText(item)}</td>
          <td>{factText(item, "route") || "未提供"}</td>
          <td>{factText(item, "frequency") || "未提供"}</td>
          <td>{factText(item, "order_type") || "未提供"}</td>
          <td>{orderTimeText(item.fields)}</td>
        </tr>)}</tbody>
      </table></section>)}</div>
    </FactsPanel>;
  }

  if (l1 === "diagnosis") {
    const rows = diagnoses.items.filter((item) => l2 === "全部"
      || (l2 === "主要诊断" ? factText(item, "category").includes("主要") : factText(item, "category").includes("其他")));
    return <FactsPanel title="诊断" subtitle="入院、主要与其他诊断均来自病历整理结果"
      state={diagnoses} total={rows.length} page={page} setPage={setPage} recordHref={recordHref}
      empty="暂无诊断资料。请以病历原文为准。">
      <table className={styles.miniTable}>
        <colgroup><col style={{ width: "65%" }} /><col style={{ width: "20%" }} /><col style={{ width: "15%" }} /></colgroup>
        <thead><tr><th>诊断</th><th>类别</th><th>编码</th></tr></thead>
        <tbody>{rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map((item) => <tr key={item.fact_id}>
          <td>{factText(item, "name") || "未提供"}</td>
          <td>{factText(item, "category") || "未提供"}</td>
          <td>{factText(item, "code") || "—"}</td>
        </tr>)}</tbody>
      </table>
    </FactsPanel>;
  }

  if (l1 === "labs") {
    const abnormalOnly = l2 === "仅异常";
    // 所有行都保留：整理不出项目和结果的行不进主表，放在表格下方默认折叠的分组里，逐条可看原文；
    // “仅异常”与“未记录异常”只看主表里的行。
    const unresolved = labs.items.filter(labUnresolved);
    const rows = labs.items.filter((item) => !labUnresolved(item)
      && (!abnormalOnly || !normalFlags.has(labValue(item, "abnormal_flag").toLowerCase())));
    const subtitle = abnormalOnly ? "仅展示偏高、偏低或异常标记的结果" : "检验结果与参考范围，逐条请核对原文";
    // 只载入了前若干页时（检验条数很多），不能据已载入部分说“未记录异常”。
    const notLoaded = Math.max(0, labs.total - labs.items.length);
    const empty = notLoaded ? `检验共 ${labs.total} 条，本页只载入前 ${labs.items.length} 条，其余请看原文。`
      : unresolved.length ? `另有 ${unresolved.length} 条未整理出结果，请看原文。`
      : abnormalOnly ? "本版病历未记录异常检验结果。" : "暂无检验资料。请以病历原文为准。";
    const loadNote = notLoaded ? <p className={styles.note}>检验共 {labs.total} 条，本页只载入前 {labs.items.length} 条，其余 {notLoaded} 条请打开病历原文查看。</p> : null;
    return <FactsPanel title="检验" subtitle={subtitle}
      state={labs} total={rows.length} page={page} setPage={setPage} recordHref={recordHref} empty={empty}
      extra={<>{loadNote}{unresolved.length ? <details className={`${styles.courseDetail} ${styles.unresolvedGroup}`}>
        <summary>另有 {unresolved.length} 条未整理出项目和结果（点开看原文）</summary>
        <ul className={styles.unresolvedList}>{unresolved.map((item) => <li key={item.fact_id}>
            <span className={styles.mono}>{factText(item, "report_time", "sampling_time", "time").slice(0, 10) || "时间未提供"}</span>
            <span className={styles.unresolvedText}>{factExcerpt(item) || "该条没有可显示的原文片段，请打开病历原文核对"}</span>
            <Quality item={{ ...item, quality: "needs_review" }} recordHref={recordHref} />
          </li>)}</ul>
      </details> : null}</>}>
      <table className={styles.miniTable}>
        <colgroup><col style={{ width: "34%" }} /><col style={{ width: "18%" }} /><col style={{ width: "20%" }} /><col style={{ width: "12%" }} /><col style={{ width: "16%" }} /></colgroup>
        <thead><tr><th>检验项目</th><th>结果</th><th>参考范围</th><th>异常</th><th>报告时间</th></tr></thead>
        <tbody>{rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map((item) => {
          const flag = labValue(item, "abnormal_flag").toLowerCase();
          return <tr key={item.fact_id}>
            <td>{labValue(item, "name", "item_name") || "未提供"}</td>
            <td><strong>{labValue(item, "result", "value") || "未提供"}</strong>{factText(item, "unit") ? ` ${factText(item, "unit")}` : ""}</td>
            <td>{factText(item, "reference_range") || "—"}</td>
            <td>{abnormalLabel[flag] ? <span className={styles.tagHigh}>{abnormalLabel[flag]}</span> : "—"}</td>
            <td className={styles.mono}>{factText(item, "report_time", "sampling_time", "time").slice(0, 10) || "未提供"}</td>
          </tr>;
        })}</tbody>
      </table>
    </FactsPanel>;
  }

  if (l1 === "course") {
    const groups = basic.items.filter((item) => {
      const name = factText(item, "name");
      if (!name.includes(" · ")) return false;
      if (l2 === "病程记录") return name.startsWith("病程记录");
      if (l2 === "入院记录") return name.startsWith("入院记录");
      return true;
    });
    const rows = groups.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
    return <section className={styles.factsCard}>
      <div className={styles.cardHead}>
        <h2>病程资料</h2>
        <span className={styles.chipBlue}>{l2}</span>
      </div>
      <div className={styles.cardBody}>
        {basic.loading ? <p role="status" className={styles.message}>正在加载病程资料…</p>
          : basic.error ? <p role="alert" className={styles.message}>{basic.error}</p>
          : !rows.length ? <p className={styles.message}>暂无{l2 === "全部" ? "病程" : l2}资料。请以病历原文为准。</p>
          : <div className={styles.courseList}>{rows.map((item) => {
            const name = factText(item, "name");
            const [docType, section] = name.split(" · ");
            const sectionLabel = section ? sectionLabels[section] ?? "" : "";
            const body = factText(item, "value", "content", "text");
            return <article key={item.fact_id} className={styles.courseItem}>
              <div className={styles.courseHead}>
                <strong>{docType || name || "病程记录"}</strong>
                {sectionLabel && sectionLabel !== docType ? <span className={styles.courseTag}>{sectionLabel}</span> : null}
                <Quality item={item} recordHref={recordHref} />
              </div>
              <details className={styles.courseDetail}>
                <summary>{body.length > 110 ? `${body.slice(0, 110)}…` : body}</summary>
                <p className={styles.courseText}>{body}</p>
              </details>
            </article>;
          })}</div>}
        <Pager total={groups.length} page={page} setPage={setPage} />
        <div className={styles.panelFoot}><Link href={recordHref}>打开完整病历与原文</Link></div>
      </div>
    </section>;
  }

  return <section className={styles.factsCard}>
    <div className={styles.cardHead}><h2>病历原文</h2><span className={styles.chipBlue}>按文书目录</span></div>
    <div className={styles.cardBody}>
      {directory.key !== directoryKey ? <p role="status" className={styles.message}>正在加载文书目录…</p>
        : directory.error ? <p role="alert" className={styles.message}>{directory.error}</p>
        : !directory.data?.items.length ? <p className={styles.message}>暂无可用文书目录，请进入完整病历查看处理情况。</p>
        : <div className={styles.documentList}>{directory.data.items.map((document) => <Link key={document.document_id} href={recordHref}>
          <strong>{document.document_type}</strong>
          <span>{document.source_kind !== "mda_medcase" ? `第 ${document.start_page}—${document.end_page} 页` : "院内病历文书"}</span>
          <span>打开原文</span>
        </Link>)}</div>}
      <div className={styles.panelFoot}><Link href={recordHref}>打开完整病历与原文</Link></div>
    </div>
  </section>;
}

function FactsPanel({ title, subtitle, state, total, totalGroups, page, setPage, recordHref, empty, extra, children }: {
  title: string; subtitle: string; state: FactsState; total: number; page: number;
  totalGroups?: number; extra?: ReactNode;
  setPage: (value: number) => void; recordHref: string; empty: string; children: ReactNode;
}) {
  return <section className={styles.factsCard}>
    <div className={styles.cardHead}><h2>{title}</h2><span className={styles.cardSub}>{subtitle}</span></div>
    <div className={styles.cardBody}>
      {state.loading ? <p role="status" className={styles.message}>正在加载{title}…</p>
        : state.error ? <p role="alert" className={styles.message}>{state.error}</p>
        : !total ? <p className={styles.message}>{empty}</p>
        : <div className={styles.tableWrap}>{children}</div>}
      {!state.loading && !state.error && extra}
      <Pager total={totalGroups ?? total} pageSize={totalGroups === undefined ? PAGE_SIZE : ORDER_GROUP_PAGE_SIZE} page={page} setPage={setPage} />
      <p className={styles.note}>以上为病历整理结果，{state.total > total ? `当前筛选 ${total} / 共 ${state.total} 条。` : `共 ${total} 条。`}逐条请核对原文。</p>
      <div className={styles.panelFoot}><Link href={recordHref}>打开完整病历与原文</Link></div>
    </div>
  </section>;
}

function Pager({ total, pageSize = PAGE_SIZE, page, setPage }: { total: number; pageSize?: number; page: number; setPage: (value: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (pages <= 1) return null;
  return <div className={styles.pager}>
    <span>第 {Math.min(page, pages)} / {pages} 页</span>
    <button type="button" aria-label="上一页资料" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
    <button type="button" aria-label="下一页资料" disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</button>
  </div>;
}

function Quality({ item, recordHref }: { item: PatientRecordFact; recordHref: string }) {
  const name = factText(item, "name", "drug_name", "item_name");
  return <span className={styles.quality}>
    <span className={item.quality === "needs_review" ? styles.tagWarn : styles.tagNeutral}>
      {item.quality === "needs_review" ? "待核对" : "已整理"}
    </span>
    <Link className={styles.sourceLink} aria-label={name ? `查看${name}的病历原文` : "查看病历原文"} title="查看病历原文" href={recordHref}><FileText size={13} aria-hidden="true" /></Link>
  </span>;
}
