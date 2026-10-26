"use client";
import { useEffect, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import { plainLatex, remarkPlainLatex } from "@/lib/plain-latex";
import remarkGfm from "remark-gfm";
import { API_BASE, getAuthToken, getKbDocumentDownloadUrl, type KnowledgeSourceMeta } from "@/lib/api";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import { KnowledgeSourcePreviewDialog } from "@/components/knowledge-sources/KnowledgeSourcePreviewDialog";
import { ANSWER_REVEAL_HOLD_MS, ANSWER_SOURCES_SETTLE_MS } from "@/components/chat/reveal-text";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";

export function isSourceQaInvocation(inv: {args?: unknown; result?: unknown}) {
  let result: any = inv.result;
  if (typeof result === "string") { try { result = JSON.parse(result); } catch { result = null; } }
  const args = inv.args && typeof inv.args === "object" ? inv.args as Record<string, unknown> : {};
  return args.mode === "source_qa" || result?.mode === "source_qa";
}

// Transform Markdown text nodes only. Never descend into links, code or HTML.
export function sourceCitationPlugin(allowed: Set<string>) {
  return () => (tree: any) => {
    const walk = (node: any) => {
      if (["link", "linkReference", "code", "inlineCode", "html"].includes(node.type)) return;
      if (!Array.isArray(node.children)) return;
      node.children = node.children.flatMap((child: any) => {
        if (child.type !== "text") { walk(child); return [child]; }
        const parts: any[] = []; let end = 0;
        for (const match of child.value.matchAll(/\[(S[1-9][0-9]*)\]/g)) {
          if (!allowed.has(match[1])) continue;
          if (match.index > end) parts.push({type: "text", value: child.value.slice(end, match.index)});
          parts.push({type: "sourceCitation", data: {hName: "button", hProperties: {"data-source-id": match[1]}, hChildren: [{type: "text", value: match[0]}]}});
          end = match.index + match[0].length;
        }
        if (!parts.length) return [child];
        if (end < child.value.length) parts.push({type: "text", value: child.value.slice(end)});
        return parts;
      });
    };
    walk(tree);
  };
}

type Source = {text: string; title?: string; page?: number; locator?: string;
  source_type?: string; match_label?: string; package_version?: string; data_license?: string};
type Loaded = {state: "loading" | "error" | "ready"; message?: string; value?: Source};

/**
 * 资料问答的来源 → 「引用文献」块需要的数据形状。
 *
 * 用户口径（2026-09-26）："那个引用板块也和以前我们优化好的那一版不一样了" ——
 * 要求资料问答复用**同一条**引用展示（AnswerSourceWorkspace），而不是自己那套
 * <details>来源（N）</details> 列表。
 *
 * 适配说明（必须知道，否则会误判成数据缺失）：
 *  - 源问答的 sources 只有 {title, page, locator}，没有 document_id / excerpt；
 *  - AnswerSourceWorkspace 按 document_id 分组（一份文档一张卡），所以这里用
 *    资料标题当分组键 —— 同一份 PDF 的 S1/S2 会正确地并成一张卡（"引用 2 处"）；
 *  - excerpt 只有在该条被点开、原文取回之后才填（此前卡片显示的是"没有可展示的
 *    原文片段，点查看原文打开原文件"，不是空白盒）。
 */
function sourceQaGrounding(sources: Record<string, any>, excerpts?: Record<string, string> | null): KnowledgeGrounding {
  return {
    status: "used",
    scope: "",
    sources: Object.entries(sources || {}).map(([id, raw]) => {
      const source = (raw || {}) as { title?: unknown; page?: unknown; locator?: unknown };
      const title = String(source.title || "").trim() || id;
      const page = typeof source.page === "number" && Number.isFinite(source.page) ? source.page : null;
      const excerpt = excerpts?.[id];
      return {
        source_ref: id,
        source_kind: "kb" as const,
        document_id: title,
        document_name: title,
        chunk_id: null,
        page_no: page,
        locator_kind: (page !== null ? "page" : "chunk") as "page" | "chunk",
        excerpt: excerpt ? excerpt : null,
        usage: "citation" as const,
        runtime_owner: "source_qa",
        origin_run_id: null,
      };
    }),
  };
}

/**
 * 「整段淡入」每轮只播一次。
 *
 * 用户口径（2026-09-26）：资料问答正文改成**整段淡入**（不做打字机）。
 * 为什么需要这个模块级集合（实测踩到过，别再删）：
 *   源问答这条消息在"正文整段到达 → onFinish 写 answerRevealStartedAt"之间会被
 *   React 重新挂载一次（实测挂载后 47ms 重挂载）。如果只按时间戳判断，第一帧会先以
 *   "无动画"状态把正文完整画出来，随后动画类被加上 → 正文从满不透明度掉到 0 再淡入，
 *   观感就是"整段闪一帧再变白"。所以按 turn_id 记一次，重挂载后不再播动画。
 */
const fadePlayedTurns = new Set<string>();

function claimFade(turnId: string): boolean {
  const key = String(turnId || "");
  if (!key || fadePlayedTurns.has(key)) return false;
  fadePlayedTurns.add(key);
  if (fadePlayedTurns.size > 200) {
    const oldest = fadePlayedTurns.values().next().value;
    if (oldest) fadePlayedTurns.delete(oldest);
  }
  return true;
}

/**
 * 原文片段缓存：跨挂载共享（键 = 会话 + 轮次 + 来源角标）。
 *
 * 为什么要跨挂载：源问答这条消息在"正文整段到达 → onFinish"之间会被 React 重挂载一次（实测），
 * 组件内 state 会丢，卡片会瞬间退回"没有可展示的原文片段"再重新填回来
 * （实测高度 1009 → 725、卡内文字 1376 → 641 字），看着就是引用块塌一下又长回来，
 * 而且会重复请求同一份片段。缓存后重挂载直接用缓存渲染：不塌、不重复请求。
 */
const excerptCache = new Map<string, {state: "ready"; text?: string; docId?: string}>();

/**
 * 每个"轮次"的正文首次到位时刻，跨重挂载保留（理由同 excerptCache：这条消息在
 * "正文到位 → onFinish"之间会被 React 重挂载一次）。
 * 用户口径（2026-09-29）："思考过程收起后，回复延时出现" —— 那一拍必须从**正文到位那一刻**
 * 起算，而且只能在首次到位时算一次。放在组件 state 里会在重挂载时丢掉，于是重新起算，
 * 实测表现为"正文先出一遍 → 消失 → 再出一遍"（先出的是重挂载前那一份）。
 */
const answerArrivedAt = new Map<string, number>();

function markAnswerArrival(turnId: unknown): number {
  const key = String(turnId || "");
  if (!key) return Date.now();
  const existing = answerArrivedAt.get(key);
  if (existing) return existing;
  const now = Date.now();
  answerArrivedAt.set(key, now);
  if (answerArrivedAt.size > 200) {
    const oldest = answerArrivedAt.keys().next().value;
    if (oldest) answerArrivedAt.delete(oldest);
  }
  return now;
}

function excerptKey(sessionId: string, turnId: unknown, id: string): string {
  return `${sessionId}::${String(turnId || "")}::${id}`;
}

export function SourceQaSources({ value, sessionId, body, revealArmed = false, autoLoadExcerpts = false, copySlot = null }: {value: any; sessionId: string; body: string; revealArmed?: boolean; autoLoadExcerpts?: boolean; copySlot?: ReactNode}) {
  const [active, setActive] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  // 每条来源的原文片段：用户口径（2026-09-26）"这是啥意思？你意思是不动后端这个地方就展示不出来？
  // 那你要不自动给他调一下后端，让他展示出来呢" —— 卡片一出现就自动按权限/版本校验取回片段，
  // 填进「引用文献」卡的浅灰盒，不再是"这条依据没有可展示的原文片段"。
  // 取回用的就是点「查看原文」那个已授权接口，结果同时被「查看原文」复用（不重复请求）。
  // 为什么缓存放到模块级（别再改回组件 state）：源问答这条消息在"正文整段到达 → onFinish"
  // 之间会被 React 重挂载一次（实测），组件 state 会丢 —— 卡片会瞬间退回
  // "没有可展示的原文片段"（实测高度 1009 → 725、正文-卡内字数 1376 → 641）再重新填回来，
  // 看着就是引用块塌一下又长回来。跨挂载缓存后重挂载直接用缓存渲染，既不塌、也不重复请求。
  const [excerpts, setExcerpts] = useState<Record<string, {state: "loading" | "ready" | "error"; text?: string; docId?: string}>>(() => {
    const seed: Record<string, {state: "loading" | "ready" | "error"; text?: string; docId?: string}> = {};
    for (const id of Object.keys(((value?.sources || {}) as Record<string, unknown>))) {
      const cached = excerptCache.get(excerptKey(sessionId, value?.turn_id, id));
      if (cached) seed[id] = cached;
    }
    return seed;
  });
  // 用户口径（2026-09-26）：点「查看原文」应该弹出 PDF 原文。复用普通问答那条的
  // KnowledgeSourcePreviewDialog（同一套翻页/下载/权限校验），这里只提供"按文档打开"的来源。
  const [previewSource, setPreviewSource] = useState<{docId: string; title: string; page: number | null} | null>(null);
  const autoLoaded = useRef(false);
  const panel = useRef<HTMLDivElement>(null);
  const serial = useRef(0);
  useEffect(() => { if (active) panel.current?.focus(); }, [active]);
  // 假流式：原来这里和助手正文卡（AssistantTurnCard）共用 useRevealedSegments 做逐段重放。
  // 用户口径（2026-09-26）：看过"分段显现 + 未显现段落占位"那版后，明确选择**整段淡入** ——
  //   "整段淡入（推荐）"：不要打字机效果，正文一次到位，只做一次 ~240ms 整块淡入。
  // 所以这里不再切段，只判断"是不是刚生成完的最新一条"（revealArmed，由 ChatView 传）：
  // 是 → 领号播一次淡入；历史消息 / 刷新重挂载 → 不播（不能翻旧账也在动）。
  // 整块渲染还有个附带好处：容器高度第一帧就是最终高度，不存在"先塌再长"的页面跳动。
  const answerText = value?.version === "source-qa/v1" ? body.replace(/^\*\*资料问答 · 未独立语义核验\*\*\s*\n\n/, "") : body;
  // 是否由本次挂载播这次整块淡入：只有"最新一条、且不是初始历史消息"才领号，领过就不再播。
  // 用 ref（不用 useState）是为了对 StrictMode 的重复渲染稳定：判定结果复用同一个 ref，
  // 不会出现"第一次渲染领了号、第二次渲染变成不播"的开发/生产差异。
  // 领号时机在下面（空档判定之后）：用户 2026-09-29 要求"思考收起后回复延时出现"，
  // 空档那一帧什么都还没画；如果在那一帧就领号，空档结束时（中间还可能重挂载一次）
  // 号已经用掉，正文会变成"硬弹出"而不是淡入。
  const fadeRef = useRef<{ key: string; entering: boolean } | null>(null);
  const sources = (value?.sources || {}) as Record<string, any>;
  const display = value?.display;
  // 注：状态/耗时/未独立模型核查已全部移到「执行过程」卡首行（见 AgentActivityCard），
  // 这里不再自己算 execution/label，避免又出现两份说法。
  // Display-only compatibility: preserve historical database body/hash verbatim.
  const answer = answerText;
  const sourceUrl = (id: string) => `${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/source-qa/${encodeURIComponent(String(value?.turn_id || ""))}/sources/${encodeURIComponent(id)}`;
  const proseClassName = "prose max-w-none break-words dark:prose-invert prose-table:text-[13px] prose-th:px-3 prose-th:py-2.5 prose-td:px-3 prose-td:py-2.5 [&_pre]:overflow-x-auto";
  const renderAnswer = (text: string) => (
    <ReactMarkdown remarkPlugins={[[remarkGfm, { singleTilde: false }], sourceCitationPlugin(new Set(Object.keys(sources)))]} components={{
      button: ({node, ...props}: any) => {
        const id = node?.properties?.["data-source-id"] || node?.properties?.dataSourceId;
        // 用户口径（2026-09-26）："他引用的，就是正文里面的那些引用啊。换成浅灰色吧，不要用蓝色"
        // —— 角标从蓝色小胶囊改成**浅灰**（两条路同步：这里与 GroundedCitationMarkdown 使用同一组类名）。
        const rawLabel = String(sources[id]?.title || "").trim() || String(id || "");
        const label = rawLabel.replace(/\.(pdf|docx?|xlsx?|pptx?|txt|md|csv)$/i, "") || `[${id}]`;
        const full = `${rawLabel}${sources[id]?.page != null ? ` · 第 ${sources[id].page} 页` : ""}`;
        return (
          <button
            type="button"
            className="mx-1 inline-block max-w-[107px] truncate rounded-[4px] border border-[#e3e8f0] bg-[#f2f4f8] px-1.5 py-px align-baseline text-[10px] leading-[15px] text-[#5b6b85] transition-colors hover:border-[#d5dce7] hover:bg-[#e9edf4] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            aria-label={`查看来源${id}`}
            title={full}
            onClick={() => void openOriginal(String(id))}
          >{label}</button>
        );
      },
    }}>{text}</ReactMarkdown>
  );
  // 自动补片段：每条串行，失败就保持空态、不打扰用户。
  // autoLoadExcerpts 由 ChatView 传入；组件单测直接渲染时不开，避免把请求计数打乱。
  // （正文整段淡入后不再有"等显现完"这一步，所以立刻开始拉。）
  useEffect(() => {
    if (!autoLoadExcerpts || autoLoaded.current) return;
    const ids = Object.keys(sources);
    if (ids.length === 0) return;
    autoLoaded.current = true;
    void (async () => {
      for (const id of ids) {
        // 已有缓存（含上一次挂载取回的）就不再请求、也不动状态，避免重挂载时重复打接口。
        const hit = excerptCache.get(excerptKey(sessionId, value?.turn_id, id));
        if (hit?.text) continue;
        setExcerpts((current) => (current[id] ? current : {...current, [id]: {state: "loading"}}));
        try {
          const response = await fetch(sourceUrl(id), {headers: {Authorization: `Bearer ${getAuthToken()}`}});
          if (!response.ok) { setExcerpts((current) => ({...current, [id]: {state: "error"}})); continue; }
          const data = await response.json();
          const ready = {state: "ready" as const, text: String(data?.text || ""), docId: String(data?.doc_id || "")};
          if (ready.text) excerptCache.set(excerptKey(sessionId, value?.turn_id, id), ready);
          setExcerpts((current) => ({...current, [id]: ready}));
        } catch { setExcerpts((current) => ({...current, [id]: {state: "error"}})); }
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLoadExcerpts, value, sessionId]);
  // 所有 hook 都调用完之后再做早退（hook 顺序必须稳定）。
  if (!value || !["source-qa/v1", "source-qa/v2"].includes(value.version)) return null;
  const location = (s: any) => s?.page != null ? `第${s.page}页` : s?.locator || "原文片段";
  async function open(id: string) {
    if (!Object.prototype.hasOwnProperty.call(sources, id)) return;
    const request = ++serial.current;
    setActive(id);
    // 已经自动补过片段就直接用缓存，不重复请求（也不重复记一次原文读取）。
    const cached = excerpts[id];
    if (cached?.state === "ready" && cached.text) {
      const meta = sources[id] || {};
      setLoaded({state: "ready", value: {text: cached.text, title: meta.title, page: meta.page, locator: meta.locator}});
      return;
    }
    setLoaded({state: "loading"});
    try {
      const response = await fetch(sourceUrl(id), {headers: {Authorization: `Bearer ${getAuthToken()}`}});
      if (request !== serial.current) return;
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        if (request !== serial.current) return;
        setLoaded({state: "error", message: response.status === 401 || response.status === 403 ? "当前没有查看此来源的权限，请确认登录与资料授权。" : response.status === 409 ? (error?.detail === "label_source_package_changed" ? "说明书库版本已变，不能按旧引用展开。" : "原文或版本已变化，不能按旧引用展开。") : response.status === 404 ? "此来源已不可用。" : "来源服务暂时不可用，请稍后重试。"});
        return;
      }
      const data = await response.json();
      // 顺手进缓存：重挂载（正文到达后会重挂一次）时这条片段不用再取一次。
      if (String(data?.text || "")) excerptCache.set(excerptKey(sessionId, value?.turn_id, id), {state: "ready", text: String(data.text), docId: String(data?.doc_id || "")});
      if (request === serial.current) setLoaded({state: "ready", value: data});
    } catch { if (request === serial.current) setLoaded({state: "error", message: "网络连接失败，请检查连接后重试。"}); }
  }
  /**
   * 「查看原文」/ 正文引用角标统一走这一条：优先弹 PDF 原文。
   *
   * 用户口径（2026-09-28）："会话详情，资料问答，回复正文中的引用，点击后不弹出 PDF" ——
   * 正文里的浅灰角标原来只调 open()（取回该条原文片段 + 高亮卡片），不弹 PDF；
   * 现在和引用卡片上的「查看原文」合并成同一条路：有 doc_id 就弹 PDF；
   * doc_id 还没拿到（自动补片段接口未回来）时，先按同一个已授权接口现取一次，
   * 仍然拿不到才退回"显示该条原文片段"的老行为（权限不足等情形也走这条兜底）。
   */
  async function openOriginal(id: string) {
    if (!Object.prototype.hasOwnProperty.call(sources, id)) return;
    const source = sources[id] || {};
    const title = String(source.title || "").trim() || "原文预览";
    const page = typeof source.page === "number" ? source.page : null;
    let docId = String(excerpts[id]?.docId || source.doc_id || "").trim();
    if (!docId) {
      const request = ++serial.current;
      setActive(id);
      setLoaded({state: "loading"});
      try {
        const response = await fetch(sourceUrl(id), {headers: {Authorization: `Bearer ${getAuthToken()}`}});
        if (request !== serial.current) return;
        if (!response.ok) {
          setLoaded({state: "error", message: response.status === 401 || response.status === 403 ? "当前没有查看此来源的权限，请确认登录与资料授权。" : response.status === 409 ? "原文或版本已变化，不能按旧引用展开。" : response.status === 404 ? "此来源已不可用。" : "来源服务暂时不可用，请稍后重试。"});
          return;
        }
        const data = await response.json();
        docId = String(data?.doc_id || "").trim();
        const ready = {state: "ready" as const, text: String(data?.text || ""), docId};
        if (ready.text) excerptCache.set(excerptKey(sessionId, value?.turn_id, id), ready);
        setExcerpts((current) => ({...current, [id]: ready}));
        if (request === serial.current) setLoaded({state: "ready", value: data});
      } catch {
        if (request === serial.current) setLoaded({state: "error", message: "网络连接失败，请检查连接后重试。"});
      }
      // 后端没给 doc_id（老数据 / 未返回）：片段已经取回来并展示，与老行为一致。
      if (!docId) return;
    }
    setPreviewSource({docId, title, page});
  }
  // 用户口径（2026-09-29）："思考过程收起后，回复延时出现"。
  // 这条路（资料问答）的正文是**整段到达**的，没有分段假流式，所以做法是：正文首次到位时记下时刻，
  // 之后 ANSWER_REVEAL_HOLD_MS 内整段（正文 + 复制行 + 引用块）都不渲染，到点再按原来的整块淡入
  // 放出来 —— 顺序成了「思考卡收起 → 停一拍 → 正文淡入」。
  // 时刻记在模块级（跨重挂载保留）：实测正文到位与思考卡收起是同一瞬间（差 ~80ms），
  // 而且这一轮中间会被重挂载一次；记在 state 里会重算，变成"先出一遍 → 消失 → 再出一遍"。
  // 历史 / 刷新（revealArmed=false）不延时：不能翻旧账也在等 + 播动画。
  const hasAnswerBody = Boolean(String(body || "").trim());
  // 正文一到就记下时刻（不论此刻 revealArmed 是否为真：这一轮消息在服务端会被拆成
  // "过程卡一条 + 正文一条"，两条各自挂载，先到的那条也要把时刻记下来）。
  const answerArrivedAt = hasAnswerBody ? markAnswerArrival(value?.turn_id) : null;
  const holdDeadline = answerArrivedAt === null ? null : answerArrivedAt + ANSWER_REVEAL_HOLD_MS;
  // 关键：可见性只用"时钟"推导，不用 state。这条消息在"正文到位 → onFinish"之间会被重挂载，
  // state 会失忆 → 实测表现为"正文先出一遍 → 消失 → 再出一遍"。时钟推导在重挂载后仍然成立。
  const holdActive = revealArmed && holdDeadline !== null && Date.now() < holdDeadline;
  // 引用文献块比正文再晚一拍（用户口径 2026-09-29："引用文件要在回复内容假流式完毕后再显示"）：
  // 正文出现（= holdDeadline）后再等 ANSWER_SOURCES_SETTLE_MS，引用块才画出来。
  // 历史 / 刷新（revealArmed=false）不延时，引用块照旧和正文一起出现。
  const sourcesVisibleAt = revealArmed && holdDeadline !== null ? holdDeadline + ANSWER_SOURCES_SETTLE_MS : null;
  const sourcesVisible = sourcesVisibleAt === null || Date.now() >= sourcesVisibleAt;
  const [, retick] = useState(0);
  useEffect(() => {
    const pending: number[] = [];
    if (holdActive && holdDeadline !== null) pending.push(holdDeadline);
    if (!sourcesVisible && sourcesVisibleAt !== null) pending.push(sourcesVisibleAt);
    if (!pending.length) return undefined;
    const next = Math.min(...pending);
    const timer = window.setTimeout(() => retick((n) => n + 1), Math.max(20, next - Date.now() + 10));
    return () => window.clearTimeout(timer);
  }, [holdActive, holdDeadline, sourcesVisible, sourcesVisibleAt]);
  if (holdActive) {
    // 空档期：整段不画（和"还没生成完"一样），到点后整块淡入。这一帧不领淡入号（见 fadeRef 说明）。
    return <section className="min-w-0 my-2" data-testid="source-qa-result" />;
  }
  if (fadeRef.current === null) {
    const key = String(value?.turn_id || "");
    fadeRef.current = { key, entering: Boolean(revealArmed) && claimFade(key) };
  }
  const entering = fadeRef.current.entering;
  // 上游（origin/main）新增：说明书库来源的元信息。本地把它渲染在下面的 active 面板里
  // （上游那版是放在 `<details>` 来源列表里，那份列表本地已按 UI 口径换成 AnswerSourceWorkspace）。
  const metadata = (s: Partial<Source>) => s.source_type === "label_package"
    ? <span className="text-xs text-muted-foreground">{s.match_label} · 数据包 {s.package_version} · 授权状态：{s.data_license}</span> : null;
  return <section className="min-w-0 my-2" data-testid="source-qa-result">
    {/* 原来这里有一行「资料问答 · 已生成 · 未独立模型核查」，与上面「执行过程」卡的首行重复。
        用户口径（2026-09-26）："这个重复了，最好合并到思考开始的第一句" ——
        已合并进 AgentActivityCard 的首行（资料问答 · 状态 · 耗时 · 未独立模型核查），这里删掉。 */}
    {/* 用户口径（2026-09-26）：正文**整段淡入**（不做打字机），引用块随其后一起出现。
        之前那版"分段显现 + 未显现段落 opacity-0 占位"已删：它虽然把高度占住了，
        但观感仍是打字机，用户明确否掉。整块渲染天然没有高度伸缩问题。 */}
    <div className={[proseClassName, entering ? "animate-reveal-line" : ""].filter(Boolean).join(" ")}>{renderAnswer(answer)}</div>
    {/* 上游新增（2026-10 合并）：失败时把技术详情（error_code）折叠展示，排障用。 */}
    {value.technical_details?.error_code && <details className="mt-3 text-xs text-muted-foreground">
      <summary className="cursor-pointer">技术详情</summary>
      <pre className="mt-2 whitespace-pre-wrap break-words">{value.technical_details.error_code}</pre>
    </details>}
    {display?.operation_notice?.origin === "host" && display.operation_notice.turn_id === value.turn_id &&
      <aside className="mt-3 border-l-2 pl-3 text-xs text-muted-foreground" aria-label="本次操作状态">
        <span className="font-medium">操作状态 · </span>{display.operation_notice.text}
      </aside>}
    {display?.retrieval_notice?.origin === "host" && display.retrieval_notice.kind === "ranking_degraded" &&
      <aside className="mt-3 text-xs text-muted-foreground" aria-label="检索状态">{display.retrieval_notice.text}</aside>}
    {value.completeness === "partial" && <p className="mt-3 text-sm text-muted-foreground">这是部分回答；尚不能确认的内容见正文说明。</p>}
    {value.completeness === "insufficient" && <p className="mt-3 text-sm text-muted-foreground">当前依据不足；请结合正文中的缺口补充资料。</p>}
    {(display?.answer_scope?.host_gaps || []).map((gap: any, i: number) => <p key={i} className="mt-2 text-sm text-muted-foreground">本回答引用的表格尚未读全{gap.expected_rows != null ? `（已读取${gap.delivered_rows ?? 0}/${gap.expected_rows}行，含表头）` : "（结构成员无法确认完整）"}，相关条目不能视为完整名单。</p>)}
    {/* 用户口径（2026-09-26）："那个复制那一行啊，放在引用的上面，就是正文回复的下面" ——
        资料问答这条的复制按钮由 ChatView 通过 copySlot 传进来，落在正文之后、引用块之前。
        正文改成整段淡入后，这一块也不再被藏起来（原先假流式期间要"占位不可见"以免高度回缩），
        和正文一起出现：页面高度一次到位，不存在"撤掉再长回来"的伸缩。
        2026-09-26 又："这句话（不满意？换增强模式重试）放在复制图标的后面" ——
        增强按钮从引用块下面挪进这一行，紧跟复制图标之后（同一个 flex 行）。 */}
    <div className={entering ? "animate-reveal-line" : undefined}>
      {(copySlot || (value.question && value.scope)) ? (
        <div className="mt-3 flex items-center gap-2">
          {copySlot}
          {/* 用户口径（2026-09-26）："用增强核验重新回答 字体改成灰色吧" —— 用 `text-muted-foreground`
              （本主题解析为 #5A6B82），与复制按钮、次要提示文字同一个灰；边框不动（1px 浅灰描边）。
              文案沿革："用增强核验重新回答 → 不满意？用增强模式重试 → 不满意？换增强模式重试"。
              事件名/载荷不变（source-qa-enhance + 原问题 + 原资料范围），ChatView 收到后直接发起，
              不预填、也不显示"已预填…请确认后发送"那句提示。
              `text-sm` 必须留着：这个按钮原来在 `mt-4 text-sm` 容器里，字号 12.25px / 行高 17.5px、
              高 30px；不写就继承正文那套（14px / 24.5px），会变成 158×37，比复制图标（28px）高一截。 */}
          {value.question && value.scope ? (
            <button type="button" className="rounded border px-3 py-1.5 text-sm text-muted-foreground focus-visible:outline focus-visible:outline-2" onClick={() => window.dispatchEvent(new CustomEvent("source-qa-enhance", {detail: {sessionId, question: value.question, scope: value.scope}}))}>不满意？换增强模式重试</button>
          ) : null}
        </div>
      ) : null}
      {/* 引用块：复用增强核验那条的 AnswerSourceWorkspace（用户口径"和以前优化好的那一版不一样了"）。
          数据适配见文件顶部 sourceQaGrounding：源问答的 sources 只有 title/page/locator。
          取原文期间/失败时的提示仍在这里（打开原文是要按权限和版本校验的，不能省）。
          2026-09-29：整块要等正文显现完再出（见 sourcesVisible 的说明），空档期这块不画。 */}
      {sourcesVisible && Object.keys(sources).length > 0 && (
      <AnswerSourceWorkspace
        grounding={sourceQaGrounding(
          sources,
          // 优先用自动补回来的片段；点开的那条若刚取回也一并算上。
          (() => {
            const map: Record<string, string> = {};
            for (const [id, item] of Object.entries(excerpts)) {
              if (item.state === "ready" && item.text) map[id] = item.text;
            }
            if (active && loaded?.state === "ready" && loaded.value?.text) map[active] = String(loaded.value.text);
            return map;
          })(),
        )}
        selectedRef={active}
        onSelectRef={() => { /* 选中态由点引用角标驱动；卡片本身不需要回调 */ }}
        // 用户口径："查看原文 = 打开 PDF 原文"：打开现成的预览弹窗（按 doc_id 取原文件）。
        // 拿不到 doc_id（老数据 / 后端未返回）时退回原来的行为：取回该条原文片段显示。
        // 与正文引用角标共用同一条 openOriginal（2026-09-28 起正文角标也弹 PDF）。
        onOpenOriginal={(sourceRef) => void openOriginal(sourceRef)}
      />
      )}
    </div>
    {active && (
      <div ref={panel} tabIndex={-1} className="mt-3 text-sm focus-visible:outline focus-visible:outline-2" aria-label={`来源${active}`}>
        {/* 上游 PR #575 新增：程序识别说明（本机口径：展开来源时显示，位置与上游一致）。
            我们这版把旧的内联来源面板换成了 AnswerSourceWorkspace，所以这一行合到自己的 active 面板里。
            上游那版的 `<details>` 来源列表 + 内联面板本地不采纳（引用块已是 AnswerSourceWorkspace）。 */}
        {/* 上游新增：说明书库来源显示数据包版本与授权状态。 */}
        {metadata(loaded?.value || sources[active])}
        {sources[active]?.recognition_notice && <p className="mb-2 text-xs text-muted-foreground">{sources[active].recognition_notice}</p>}
        <div aria-live="polite" className="text-muted-foreground">
          {loaded?.state === "loading" ? "正在读取并核对来源…" : loaded?.state === "error" ? <><p>{loaded.message}</p><button type="button" className="mt-2 underline" onClick={() => open(active)}>重试加载来源</button></> : null}
        </div>
      </div>
    )}
    {/* 「查看原文」的 PDF 预览：复用普通问答那条的弹窗组件（翻页 / 跳页 / 下载 / 权限校验都在里面）。 */}
    {previewSource ? (
      <KnowledgeSourcePreviewDialog
        open
        onOpenChange={(next) => { if (!next) setPreviewSource(null); }}
        owner={null}
        sourceRef={null}
        initialPage={previewSource.page}
        docTitle={previewSource.title}
        documentSource={{
          url: getKbDocumentDownloadUrl(previewSource.docId),
          meta: {
            source_kind: "kb_document",
            source_id: previewSource.docId,
            original_name: previewSource.title,
            content_type: "application/pdf",
            preview_supported: "pdf",
            etag: "",
            content_length: null,
          } satisfies KnowledgeSourceMeta,
        }}
      />
    ) : null}
  </section>;
}
