"use client";

import Link from "next/link";
import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { listMedcaseReports, type MedcaseReportRecord } from "@/lib/hospital-api";
import { patientRecordError } from "@/lib/patient-records";
import { shortLocalTime } from "@/lib/local-time";
import styles from "./workstation.module.css";

const PAGE_SIZE = 20;

type ReportState = { key: string; items: MedcaseReportRecord[]; total: number; loading: boolean; error: string };

/**
 * 当前病案在智能体报告页中已保存的单项与综合报告。
 * Ordered newest first; each entry opens the full report.
 */
export function PatientReports({ patient, refreshKey }: { patient: PatientRecordEncounter; refreshKey: number }) {
  const medcaseId = (patient as PatientRecordEncounter & { medcase_id?: string }).medcase_id || "";
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const key = `${medcaseId}:${offset}:${refreshKey}:${reload}`;
  const [state, setState] = useState<ReportState>({ key: "", items: [], total: 0, loading: true, error: "" });

  useEffect(() => { setOffset(0); }, [medcaseId]);

  useEffect(() => {
    let live = true;
    setState((previous) => previous.key === key
      ? { ...previous, loading: true, error: "" }
      : { key, items: [], total: 0, loading: true, error: "" });
    void (medcaseId ? listMedcaseReports({ medcase_id: medcaseId, page_size: PAGE_SIZE, page: Math.floor(offset / PAGE_SIZE) + 1 })
      : Promise.resolve({ items: [], total: 0 })).then((result) => {
      if (live) setState({ key, items: result.items, total: result.total, loading: false, error: "" });
    }).catch((reason) => {
      if (live) setState({ key, items: [], total: 0, loading: false, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [key, medcaseId, offset]);

  const ready = state.key === key;
  const items = ready ? state.items : [];
  const total = ready ? state.total : 0;

  return <section className={styles.reportsPanel} aria-label="对话报告">
    <div className={styles.reportsHead}>
      <div>
        <h2>对话报告</h2>
        <span>{items.length ? `共 ${total} 份` : "仅显示当前病案已保存的报告"}</span>
      </div>
      <button type="button" className={styles.ghostBtn} aria-label="刷新对话报告" onClick={() => setReload((value) => value + 1)}>
        <RefreshCw size={14} aria-hidden="true" />刷新
      </button>
    </div>
    {!ready || state.loading ? <p role="status" className={styles.message}>正在读取对话报告…</p>
      : state.error ? <div role="alert" className={styles.message}>{state.error}<button type="button" className={styles.ghostBtn} onClick={() => setReload((value) => value + 1)}>重试</button></div>
        : !items.length ? <div className={styles.emptyState}>
          <strong>还没有对话报告</strong>
          <p>在对话中保存报告后，会与智能体报告页同步显示在这里。</p>
        </div>
          : <>
            <div className={styles.reportList}>{items.map((run) => <ReportCard key={run.id} run={run} />)}</div>
            {total > PAGE_SIZE ? <div className={styles.pager}>
              <span>第 {Math.floor(offset / PAGE_SIZE) + 1} / {Math.max(1, Math.ceil(total / PAGE_SIZE))} 页</span>
              <button type="button" aria-label="上一页报告" disabled={offset <= 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</button>
              <button type="button" aria-label="下一页报告" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</button>
            </div> : null}
          </>}
  </section>;
}

function ReportCard({ run }: { run: MedcaseReportRecord }) {
  return <article className={styles.reportCard}>
    <div className={styles.reportTop}>
      <strong>{run.title || run.agent_name || "智能体报告"}</strong>
      <span className={styles.tagNeutral}>{run.report_kind === "summary" ? "综合报告" : "单项报告"}</span>
      <span className={run.status === 1 ? styles.tagOk : styles.tagNeutral}>{run.status === 1 ? "已审核" : "草稿"}</span>
      {run.created_at ? <time dateTime={run.created_at}>{shortLocalTime(run.created_at)}</time> : null}
    </div>
    {run.agent_name ? <div className={styles.reportMeta}>{run.agent_name}</div> : null}
    <div className={styles.reportFoot}>
      <Link href={`/med-cases/reports?report_id=${encodeURIComponent(run.id)}&report_kind=${run.report_kind}`}>查看报告</Link>
    </div>
  </article>;
}
