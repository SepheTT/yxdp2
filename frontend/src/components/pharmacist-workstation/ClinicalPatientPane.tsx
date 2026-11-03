"use client";

import Link from "next/link";
import { FileText } from "lucide-react";
import { useEffect, useState } from "react";
import { getPatientRecordDirectory, listPatientRecordFacts, type PatientRecordDirectory, type PatientRecordEncounter, type PatientRecordFact, type PatientRecordDimension } from "@/lib/api";
import { patientRecordDisplay, patientRecordError } from "@/lib/patient-records";
import styles from "./workstation.module.css";

const TABS = ["临床摘要", "医嘱用药", "检验检查", "病历原文"] as const;
type Tab = typeof TABS[number];
const SIZE = 20;
const field = (row: PatientRecordFact, ...keys: string[]) => keys.map((key) => row.fields[key]).find(Boolean) || "未提供";

export function ClinicalPatientPane({ patient, owner }: { patient?: PatientRecordEncounter; owner: string }) {
  const [tab, setTab] = useState<Tab>("医嘱用药");
  const [page, setPage] = useState(1);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState<{ key: string; facts: PatientRecordFact[]; total: number; directory: PatientRecordDirectory | null; error: string }>({ key: "", facts: [], total: 0, directory: null, error: "" });
  const version = patient?.default_readable_version_id;
  const key = `${owner}:${patient?.encounter_id}:${version}:${tab}:${page}:${retry}`;
  useEffect(() => { setPage(1); }, [owner, patient?.encounter_id, version, tab]);
  useEffect(() => {
    if (!patient || !version) return;
    let live = true;
    const dimension: PatientRecordDimension = tab === "医嘱用药" ? "medication_order" : tab === "检验检查" ? "lab_result" : "diagnosis";
    void (async () => {
      if (tab === "病历原文") {
        const directory = await getPatientRecordDirectory(version);
        if (live) setData({ key, facts: [], total: 0, directory, error: "" });
      } else {
        const result = await listPatientRecordFacts(version, dimension, page, SIZE);
        if (live) setData({ key, facts: result.items, total: result.total, directory: null, error: "" });
      }
    })().catch((reason) => { if (live) setData({ key, facts: [], total: 0, directory: null, error: patientRecordError(reason) }); });
    return () => { live = false; };
  }, [key, version, patient?.encounter_id, tab, page]);
  const ready = data.key === key;
  const recordHref = patient ? `/patient-records/${encodeURIComponent(patient.encounter_id)}${version ? `?version=${encodeURIComponent(version)}` : ""}` : "/patient-records";
  const context = patient?.clinical_context;
  const number = patient?.identifier_summary.find((item) => item.identifier_type === "inpatient_no")?.raw_value || patient?.identifier_summary.find((item) => item.identifier_type === "medical_record_no")?.raw_value;
  function switchTab(next: Tab) { setPage(1); setTab(next); }

  return <section className={styles.clinical} aria-label="患者临床信息">
    <div className={styles.identity}>
      <div className={styles.identityLine}>
        <h1>{patient ? patientRecordDisplay(patient).title : "患者临床信息"}</h1>
        {patient ? <><span>{context?.sex || "性别未提供"}</span><span>{context?.age != null ? `${context.age} 岁` : "年龄未提供"}</span><span>{context?.bed_no ? `${context.bed_no} 床` : "床号未提供"}</span></> : null}
      </div>
      <p>{patient ? [number ? `住院/病案号：${number}` : "住院号未提供", context?.department, context?.ward].filter(Boolean).join(" · ") : "从左侧患者清单选择患者，查看其诊疗资料"}</p>
      {patient ? <p>主要诊断：{context?.diagnoses?.join("、") || "未提供"}<span className={styles.identityDate}>入院日期：{patient.encounter_time?.slice(0, 10) || "未提供"}</span></p> : null}
    </div>
    <div role="tablist" aria-label="临床资料类型" className={styles.clinicalTabs}>
      {TABS.map((value) => <button key={value} type="button" role="tab" id={`clinical-tab-${value}`} aria-selected={tab === value} aria-controls="clinical-content" tabIndex={tab === value ? 0 : -1} onKeyDown={(event) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const index = TABS.indexOf(tab);
        const next = event.key === "Home" ? 0 : event.key === "End" ? TABS.length - 1 : (index + (event.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length;
        switchTab(TABS[next]); document.getElementById(`clinical-tab-${TABS[next]}`)?.focus();
      }} onClick={() => switchTab(value)}>{value}</button>)}
    </div>
    <div id="clinical-content" role="tabpanel" aria-labelledby={`clinical-tab-${tab}`} className={styles.clinicalContent}>
      {!patient ? <div className={styles.empty}><strong>尚未选择患者</strong><p>患者资料接入后，可在这里同屏查看病历与检查信息。</p></div>
        : !version ? <div className={styles.empty}>这位患者的病历尚未就绪。<Link href={recordHref}>查看病历处理情况</Link></div>
        : !ready ? <p role="status" className={styles.message}>正在加载{tab}…</p>
        : data.error ? <div role="alert" className={styles.message}>{data.error}<button className={styles.textButton} onClick={() => setRetry((value) => value + 1)}>重试读取资料</button></div>
        : <>
          {tab === "临床摘要" ? <dl className={styles.summaryFields}>
            <div><dt>主要诊断</dt><dd>{context?.diagnoses?.join("、") || "未提供"}</dd></div>
            <div><dt>科室 / 病区</dt><dd>{[context?.department, context?.ward].filter(Boolean).join(" / ") || "未提供"}</dd></div>
            <div><dt>入院日期</dt><dd>{patient.encounter_time?.slice(0, 10) || "未提供"}</dd></div>
            <div><dt>病历版本</dt><dd>{patient.version_count} 个版本</dd></div>
          </dl> : null}
          {tab === "病历原文" ? <div className={styles.documentList}>
            {data.directory?.items.length ? data.directory.items.map((document) => <Link key={document.document_id} href={recordHref}><strong>{document.document_type}</strong><span>{document.source_kind !== "mda_medcase" ? `第 ${document.start_page}—${document.end_page} 页` : "院内病历文书"}</span><span>打开原文</span></Link>) : <p className={styles.message}>暂无可用文书目录，请进入完整病历查看处理情况。</p>}
          </div> : <div className={styles.factTable} tabIndex={0} role="region" aria-label={`${tab}资料表格`}>
            <table><thead><tr>{(tab === "医嘱用药" ? ["药品名称", "剂量 / 单位", "用法频次", "起始时间", "资料核对"] : tab === "检验检查" ? ["检验项目", "结果原值", "参考范围", "报告时间", "资料核对"] : ["诊断原文", "编码", "类别", "出处", "资料核对"]).map((label) => <th key={label}>{label}</th>)}</tr></thead>
              <tbody>{data.facts.map((item) => <tr key={item.fact_id}>
                <td>{field(item, "name", "drug_name")}</td>
                <td>{tab === "医嘱用药" ? [item.fields.dose, item.fields.unit].filter(Boolean).join(" ") || "未提供" : tab === "检验检查" ? [item.fields.value, item.fields.unit].filter(Boolean).join(" ") || "未提供" : field(item, "code")}</td>
                <td>{tab === "医嘱用药" ? [item.fields.route, item.fields.frequency].filter(Boolean).join(" · ") || "未提供" : tab === "检验检查" ? field(item, "reference_range") : field(item, "category")}</td>
                <td>{tab === "医嘱用药" ? field(item, "start_time", "order_start_date") : tab === "检验检查" ? field(item, "report_time", "sampling_time", "time") : <Link href={recordHref}>查看原文</Link>}</td>
                <td><span className={item.quality === "needs_review" ? styles.warning : styles.neutral}>{item.quality === "needs_review" ? "待核对" : "已整理"}</span><Link className={styles.sourceLink} aria-label={`查看${field(item, "name", "drug_name")}病历原文`} title="查看病历原文" href={recordHref}><FileText size={14} aria-hidden="true" /></Link></td>
              </tr>)}</tbody></table>
              {!data.facts.length ? <p className={styles.message}>暂无{tab === "医嘱用药" ? "医嘱用药" : tab === "检验检查" ? "检验" : "诊断"}资料。请以病历原文为准。</p> : null}
              {data.total > SIZE ? <div className={styles.pagination}><span>共 {data.total} 条 · 第 {page} 页</span><button disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button><button disabled={page * SIZE >= data.total} onClick={() => setPage(page + 1)}>下一页</button></div> : null}
          </div>}
          {tab === "检验检查" ? <p className={styles.note}>当前展示检验结果；影像及其他检查报告请在完整病历中查阅。</p> : null}
        </>}
      {patient ? <div className={styles.recordLink}><Link href={recordHref}>打开完整病历与原文</Link></div> : null}
    </div>
  </section>;
}
