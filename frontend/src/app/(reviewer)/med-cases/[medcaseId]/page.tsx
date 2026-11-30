"use client";

/**
 * 病案智能体工作区（/med-cases/{id}）。
 * 布局口径：左侧病案明细清单，中间选中明细，右侧病案问答。
 * 数据：mda_medcase_info 概览 + mda_medcase_data 明细；问答绑定本账号已读入的病历副本。
 */
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft, Bot, FileText, RefreshCw, Search, X,
} from "lucide-react";
import { toast } from "sonner";

import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { PatientRecordChat } from "@/components/chat/PatientRecordChat";
import { MedcaseReadStatus } from "@/components/medcases/MedcaseAutoRead";
import { hasUsableMedcaseVersion, isMedcaseReadActive, medcaseCode, visitTypeLabel } from "@/components/medcases/medcase-format";
import { useAuth } from "@/lib/auth-context";
import {
  getMedcaseDetail,
  getMedcaseWorkspace,
  listMedcaseDetails,
  type MedcaseDetail,
  type MedcaseDetailItem,
  type MedcaseWorkspace,
} from "@/lib/hospital-api";
import { getPatientRecordBinding, newPatientRecordChat } from "@/lib/patient-record-chat";
import styles from "./medcase-agent.module.css";

const PAGE_SIZE = 100;
/** 明细分类的左侧色条；未知分类使用中性灰。 */
const SOURCE_COLOR: Record<string, string> = {
  ADMISSION_RECORD: "#1558ce", CASE_COVER: "#6c5ce7", COURSE_RECORD: "#1f8f6b",
  LONGTERM_ORDER: "#b9770e", TEMPORARY_ORDER: "#c2410c", LABORATORY_REPORT: "#0f7b8a",
  ULTRASOUND_REPORT: "#8e44ad", DISCHARGE_RECORD: "#2a7f62", SUMMARY: "#374151",
};
const TABS = [
  { key: "overview", label: "概览" },
  { key: "fields", label: "结构化字段" },
  { key: "source", label: "来源" },
] as const;
type TabKey = typeof TABS[number]["key"];
const FIELD_LABELS: Record<string, string> = {
  age: "年龄", gender: "性别", summary: "摘要", diagnosis: "诊断", bed_number: "床号",
  department: "科室", patient_name: "姓名", visit_number: "就诊号", admission_date: "入院日期",
  discharge_date: "出院日期", height: "身高", weight: "体重", sba: "体表面积",
};
/** 分类名和类型名相同（例如病案摘要）时只显示一次。 */
const kindLabel = (item: { source_label: string; type_label: string }) =>
  item.source_label === item.type_label ? item.source_label : `${item.source_label} · ${item.type_label}`;

const dayLabel = (value: string | null | undefined) => {
  if (!value) return "日期未记录";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${String(date.getMonth() + 1).padStart(2, "0")}月${String(date.getDate()).padStart(2, "0")}日`;
};
const fullDay = (value: string | null | undefined) => {
  if (!value) return "未记录";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};
const strippedPreview = (value: string) =>
  value.replace(/^#+\s*/, "").replace(/\s+/g, " ").trim();
const errorMessage = (error: unknown, fallback: string) =>
  (error instanceof Error && error.message) || fallback;

export default function MedcaseAgentPage() {
  const { medcaseId } = useParams<{ medcaseId: string }>();
  const { user } = useAuth();
  const userId = user?.user_id;
  const workspaceKey = `${userId}:${medcaseId}`;
  const [loadedWorkspace, setLoadedWorkspace] = useState<{ key: string; value: MedcaseWorkspace } | null>(null);
  const workspace = loadedWorkspace?.key === workspaceKey ? loadedWorkspace.value : null;
  const usable = Boolean(workspace && hasUsableMedcaseVersion(workspace.medcase));
  const [workspaceError, setWorkspaceError] = useState("");
  const [revision, setRevision] = useState(0);

  const [category, setCategory] = useState("");
  const [keywordDraft, setKeywordDraft] = useState("");
  const [keyword, setKeyword] = useState("");
  const [visitDate, setVisitDate] = useState("");
  const [items, setItems] = useState<MedcaseDetailItem[]>([]);
  const [total, setTotal] = useState(0);
  const [listError, setListError] = useState("");
  const [listLoading, setListLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const listTicket = useRef(0);

  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<MedcaseDetail | null>(null);
  const [detailError, setDetailError] = useState("");
  const [detailLoading, setDetailLoading] = useState(false);
  const detailTicket = useRef(0);
  const [tab, setTab] = useState<TabKey>("overview");

  const [chatSession, setChatSession] = useState({ key: "", id: "" });
  const [chatState, setChatState] = useState<"idle" | "checking" | "ready" | "missing">("idle");
  const [startingChat, setStartingChat] = useState(false);

  useEffect(() => {
    let live = true;
    setWorkspaceError("");
    if (!userId) return;
    void getMedcaseWorkspace(medcaseId)
      .then((value) => { if (live) setLoadedWorkspace({ key: workspaceKey, value }); })
      .catch((error) => {
        if (live) setWorkspaceError(errorMessage(error, "病案读取失败"));
      });
    return () => { live = false; };
  }, [medcaseId, revision, userId, workspaceKey]);

  const activeRead = Boolean(workspace && isMedcaseReadActive(workspace.medcase));
  useEffect(() => {
    if (!activeRead) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const value = await getMedcaseWorkspace(medcaseId);
        if (live) setLoadedWorkspace({ key: workspaceKey, value });
      } catch { /* 保留可用版本，下一轮继续核对状态。 */ }
      if (live) timer = setTimeout(() => void poll(), 5000);
    };
    timer = setTimeout(() => void poll(), 5000);
    return () => { live = false; clearTimeout(timer); };
  }, [activeRead, medcaseId, workspaceKey]);

  const recordVersion = usable ? workspace?.record.version_id || "" : "";
  const recordEncounter = usable ? workspace?.record.encounter_id || "" : "";
  const chatStorageKey = `medcase-agent-chat:${userId}:${medcaseId}:${recordVersion}`;
  const chatSessionId = chatSession.key === chatStorageKey ? chatSession.id : "";

  useEffect(() => {
    if (!recordVersion) { setChatSession({ key: chatStorageKey, id: "" }); return; }
    try {
      const saved = window.sessionStorage.getItem(chatStorageKey);
      setChatSession({ key: chatStorageKey, id: saved || "" });
    } catch {
      setChatSession({ key: chatStorageKey, id: "" });
    }
  }, [chatStorageKey, recordVersion]);

  // 先确认会话仍绑定这份病案，避免打开时闪出“选择病历”而把范围换成别的记录。
  useEffect(() => {
    if (!chatSessionId) { setChatState("idle"); return; }
    let live = true;
    setChatState("checking");
    void getPatientRecordBinding(chatSessionId).then((binding) => {
      if (!live) return;
      if (binding.unbound || binding.medcase_id !== medcaseId || binding.version_id !== recordVersion || binding.encounter_id !== recordEncounter) {
        try { window.sessionStorage.removeItem(chatStorageKey); } catch { /* ignore */ }
        setChatSession({ key: chatStorageKey, id: "" });
        setChatState("missing");
      } else {
        setChatState("ready");
      }
    }).catch(() => {
      if (live) setChatState("missing");
    });
    return () => { live = false; };
  }, [chatSessionId, chatStorageKey, medcaseId, recordEncounter, recordVersion]);

  const replaceItems = useCallback((next: MedcaseDetailItem[], reset: boolean) => {
    setItems((previous) => (reset ? next : [...previous, ...next]));
  }, []);

  const loadPage = useCallback(async (offset: number, replace: boolean) => {
    const ticket = ++listTicket.current;
    if (replace) { setListLoading(true); setListError(""); } else { setLoadingMore(true); }
    try {
      const result = await listMedcaseDetails(medcaseId, {
        category, keyword, visit_date: visitDate, offset, limit: PAGE_SIZE,
      });
      if (ticket !== listTicket.current) return;
      replaceItems(result.items || [], replace);
      setTotal(Number(result.total || 0));
      if (replace) setSelectedId((current) => {
        if (current && result.items.some((item) => item.id === current)) return current;
        return result.items[0]?.id || "";
      });
    } catch (error) {
      if (ticket !== listTicket.current) return;
      if (replace) { setItems([]); setTotal(0); }
      setListError(errorMessage(error, "明细加载失败"));
    } finally {
      if (ticket === listTicket.current) { setListLoading(false); setLoadingMore(false); }
    }
  }, [category, keyword, medcaseId, replaceItems, visitDate]);

  useEffect(() => {
    setSelectedId("");
    setDetail(null);
    if (!usable) { setItems([]); setTotal(0); setListLoading(false); return; }
    void loadPage(0, true);
    return () => { listTicket.current += 1; };
  }, [loadPage, revision, usable]);

  useEffect(() => {
    if (!selectedId) { setDetail(null); setDetailError(""); setDetailLoading(false); return; }
    const ticket = ++detailTicket.current;
    setDetailLoading(true);
    setDetailError("");
    void getMedcaseDetail(medcaseId, selectedId).then((value) => {
      if (ticket === detailTicket.current) setDetail(value);
    }).catch((error) => {
      if (ticket === detailTicket.current) {
        setDetail(null);
        setDetailError(errorMessage(error, "明细读取失败"));
      }
    }).finally(() => {
      if (ticket === detailTicket.current) setDetailLoading(false);
    });
    return () => { detailTicket.current += 1; };
  }, [medcaseId, selectedId]);

  async function startChat() {
    if (!recordEncounter || !recordVersion || startingChat) return;
    setStartingChat(true);
    try {
      const sessionId = await newPatientRecordChat(recordEncounter, recordVersion, medcaseId);
      try { window.sessionStorage.setItem(chatStorageKey, sessionId); } catch { /* session 仍可使用 */ }
      setChatSession({ key: chatStorageKey, id: sessionId });
    } catch (error) {
      toast.error(errorMessage(error, "无法打开病案对话"));
    } finally {
      setStartingChat(false);
    }
  }

  function resetChat() {
    try { window.sessionStorage.removeItem(chatStorageKey); } catch { /* ignore */ }
    setChatSession({ key: chatStorageKey, id: "" });
  }

  const medcase = workspace?.medcase;
  const summary = workspace?.summary;
  const categories = workspace?.categories || [];
  const allCount = categories.reduce((sum, item) => sum + item.count, 0);
  const activeCategory = categories.find((item) => item.key === category);
  const patientName = summary?.patient_name || medcase?.patient_name || "未记录姓名";
  const visitType = medcase ? visitTypeLabel(medcase.visit_type) : "-";
  const diagnosis = summary?.diagnosis || medcase?.note || "";
  const admission = summary?.admission_date || medcase?.visit_date || null;
  const code = medcase ? medcaseCode(medcase) : "";
  const basicFields = detail?.data_json && typeof detail.data_json === "object"
    ? Object.entries(detail.data_json)
      .filter(([key, value]) => key !== "summary" && value !== null && value !== "" && typeof value !== "object")
      .map(([key, value]) => ({ key, label: FIELD_LABELS[key] || key, value: String(value) }))
    : [];

  return (
    <div className={styles.root}>
      <header className={styles.header}>
        <Link href="/med-cases" className={styles.back} aria-label="返回病历管理">
          <ArrowLeft size={16} />
        </Link>
        <div className={styles.identity}>
          <h1>
            {patientName}
            <span>{[summary?.gender, summary?.age != null ? `${summary.age}岁` : ""].filter(Boolean).join(" · ") || "信息未记录"}</span>
            <em>{visitType}</em>
            {summary?.department ? <span>{summary.department}</span> : null}
          </h1>
          <p>
            {`病案编码 ${code || "-"} · 就诊号 ${medcase?.visit_number || "-"}`}
            {` · 入院 ${fullDay(admission)}`}
            {diagnosis ? ` · 主要诊断：${diagnosis}` : ""}
          </p>
        </div>
        <div className={styles.headerActions}>
          <button type="button" onClick={() => setRevision((value) => value + 1)} disabled={listLoading}>
            <RefreshCw size={14} />
            重载数据
          </button>
        </div>
      </header>

      {workspaceError ? (
        <div className={styles.emptyState} role="alert">
          <strong>无法打开这份病案</strong>
          <p>{workspaceError}</p>
          <button type="button" onClick={() => setRevision((value) => value + 1)}>重试</button>
        </div>
      ) : !workspace ? (
        <div className={styles.emptyState} role="status">正在读取病案状态…</div>
      ) : !usable ? (
        <div className={styles.emptyState}>
          <strong>请先完成病案读入</strong>
          <MedcaseReadStatus state={workspace.medcase.read_state} />
          <p>返回病历管理，在这份病案的更多操作中选择“读入”，整理完成后即可使用智能问答。</p>
          <Link href="/med-cases">返回病历管理 →</Link>
        </div>
      ) : (
        <main className={styles.columns}>
          <section className={styles.queue} aria-label="病案明细">
            <div className={styles.queueTools}>
              <form
                className={styles.search}
                onSubmit={(event) => { event.preventDefault(); setKeyword(keywordDraft.trim()); }}
              >
                <Search size={15} aria-hidden="true" />
                <input
                  aria-label="搜索病案明细"
                  type="search"
                  placeholder="搜索明细内容…"
                  value={keywordDraft}
                  onChange={(event) => setKeywordDraft(event.target.value)}
                />
                {keywordDraft ? (
                  <button type="button" aria-label="清空搜索" onClick={() => { setKeywordDraft(""); setKeyword(""); }}>
                    <X size={13} />
                  </button>
                ) : null}
              </form>
              <div className={styles.filters}>
                <input
                  type="date" aria-label="按记录日期筛选" value={visitDate}
                  onChange={(event) => setVisitDate(event.target.value)}
                />
                {visitDate ? <button type="button" className={styles.clear} onClick={() => setVisitDate("")}>清除日期</button> : null}
              </div>
            </div>

            <div className={styles.chips} role="group" aria-label="明细分类">
              <button type="button" aria-pressed={category === ""} onClick={() => setCategory("")}>
                全部 <span>{allCount}</span>
              </button>
              {categories.map((entry) => (
                <button
                  key={entry.key} type="button" aria-pressed={category === entry.key}
                  onClick={() => setCategory(entry.key)}
                >
                  {entry.label} <span>{entry.count}</span>
                </button>
              ))}
            </div>

            <div className={styles.queueRows} aria-busy={listLoading}>
              {listLoading && !items.length ? (
                <p className={styles.message} role="status">正在读取明细…</p>
              ) : listError ? (
                <div className={styles.message} role="alert">
                  {listError}
                  <button type="button" onClick={() => void loadPage(0, true)}>重试加载明细</button>
                </div>
              ) : !items.length ? (
                <div className={styles.emptyState}>
                  <FileText size={24} aria-hidden="true" />
                  <strong>没有符合条件的明细</strong>
                  <p>可调整分类、日期或搜索词。</p>
                </div>
              ) : items.map((item) => (
                <button
                  key={item.id} type="button" className={styles.recordRow}
                  aria-current={selectedId === item.id}
                  style={{ borderLeftColor: selectedId === item.id ? undefined : SOURCE_COLOR[item.data_source] || "#c7ced8" }}
                  onClick={() => { setSelectedId(item.id); setTab("overview"); }}
                >
                  <span className={styles.recordHead}>
                    <span className={styles.recordKind}>{kindLabel(item)}</span>
                    <span className={styles.recordDate}>{dayLabel(item.visit_date)}</span>
                  </span>
                  <span className={styles.recordPreview}>{strippedPreview(item.preview) || "（无正文）"}</span>
                </button>
              ))}
            </div>

            <div className={styles.listFoot}>
              <span>已显示 {items.length} / {total} 条</span>
              {items.length < total ? (
                <button type="button" disabled={loadingMore}
                  onClick={() => void loadPage(items.length, false)}>
                  {loadingMore ? "加载中…" : "加载更多"}
                </button>
              ) : null}
            </div>
          </section>

          <section className={styles.middle} aria-label="明细内容">
            <div className={styles.middleBar}>
              <span className={styles.crumb}>
                {activeCategory?.label || "全部明细"}
                {detail && detail.type_label !== activeCategory?.label ? <><i>/</i><b>{detail.type_label}</b></> : null}
              </span>
              <div className={styles.tabs} role="tablist" aria-label="明细视图">
                {TABS.map((entry) => (
                  <button key={entry.key} type="button" role="tab"
                    aria-selected={tab === entry.key} disabled={!detail}
                    onClick={() => setTab(entry.key)}>
                    {entry.label}
                  </button>
                ))}
              </div>
            </div>
            <div className={styles.middleBody}>
              {detailLoading ? (
                <p className={styles.message} role="status">正在读取明细…</p>
              ) : detailError ? (
                <p className={styles.message} role="alert">{detailError}</p>
              ) : !detail ? (
                <div className={styles.emptyState}>
                  <FileText size={26} aria-hidden="true" />
                  <strong>从左侧选择一条明细</strong>
                  <p>这里会显示病历文书、病程记录、医嘱与检验的原文和结构化字段。</p>
                </div>
              ) : (
                <>
                  <div className={styles.detailMeta}>
                    <span className={styles.badge}>{detail.source_label}</span>
                    {detail.type_label !== detail.source_label ? <span>{detail.type_label}</span> : null}
                    <span>记录日期：{detail.visit_date || "未记录"}</span>
                    {detail.reference_source ? <span>来源：{detail.reference_source}</span> : null}
                  </div>

                  {tab === "overview" ? (
                    <>
                      {basicFields.length ? (
                        <dl className={styles.fields}>
                          {basicFields.map((field) => (
                            <div key={field.key}>
                              <dt>{field.label}</dt>
                              <dd>{field.value}</dd>
                            </div>
                          ))}
                        </dl>
                      ) : null}
                      <h2 className={styles.sectionTitle}>记录内容</h2>
                      <MarkdownRenderer content={detail.data_content || "（无正文）"} className={styles.content} />
                    </>
                  ) : tab === "fields" ? (
                    basicFields.length ? (
                      <dl className={styles.fields}>
                        {basicFields.map((field) => (
                          <div key={field.key}>
                            <dt>{field.label}</dt>
                            <dd>{field.value}</dd>
                          </div>
                        ))}
                      </dl>
                    ) : (
                      <p className={styles.message}>这条明细没有可用的结构化字段。</p>
                    )
                  ) : (
                    <>
                      {detail.keywords?.length ? (
                        <div className={styles.keywords}>
                          {detail.keywords.map((word) => <span key={word}>{word}</span>)}
                        </div>
                      ) : null}
                      {detail.header_content ? (
                        <>
                          <h2 className={styles.sectionTitle}>基础数据信息</h2>
                          <MarkdownRenderer content={detail.header_content} className={styles.content} />
                        </>
                      ) : (
                        <p className={styles.message}>没有额外的来源说明。</p>
                      )}
                    </>
                  )}
                </>
              )}
            </div>
          </section>

          <aside className={styles.chat} aria-label="病案智能体">
            <div className={styles.chatHeader}>
              <Bot size={16} aria-hidden="true" />
              <h2>病案智能体</h2>
              {recordVersion && chatSessionId ? (
                <button type="button" onClick={resetChat} style={{ border: 0, background: "none", color: "#68707c", fontSize: 11 }}>
                  新建对话
                </button>
              ) : null}
            </div>
            {workspace.medcase.read_state?.using_previous ? <MedcaseReadStatus state={workspace.medcase.read_state} /> : null}
            {!recordVersion ? (
              <div className={styles.chatIntro}>
                <h3>还没有可提问的病案副本</h3>
                <p>请返回病历管理，在更多操作中选择“读入”，整理完成后再开始提问。</p>
                <Link href="/med-cases">返回病历管理 →</Link>
              </div>
            ) : chatSessionId && chatState === "checking" ? (
              <div className={styles.chatIntro}>
                <p role="status">正在载入病案对话…</p>
              </div>
            ) : chatSessionId && chatState === "ready" ? (
              <div className={styles.chatBody}>
                <PatientRecordChat key={chatSessionId} sessionId={chatSessionId} />
              </div>
            ) : (
              <div className={styles.chatIntro}>
                <h3>就这份病案提问</h3>
                {chatState === "missing" ? (
                  <p role="alert">上次对话已不能继续使用，请重新开始。</p>
                ) : null}
                <p>回答只依据本账号读入的病案内容，会逐条标注原文位置；不判断用药是否合理。</p>
                <ul>
                  <li>可以直接问：本次入院的诊断是什么？</li>
                  <li>也可以问：长期医嘱里有哪些药品？</li>
                  <li>追问和引用都固定在这一版病案。</li>
                </ul>
                <button type="button" disabled={startingChat} onClick={() => void startChat()}>
                  {startingChat ? "正在打开对话…" : "开始提问"}
                </button>
                <div>
                  <Link href={`/patient-records/${encodeURIComponent(recordEncounter)}`}>在病历中心查看这份病案 →</Link>
                </div>
              </div>
            )}
          </aside>
        </main>
      )}
    </div>
  );
}
