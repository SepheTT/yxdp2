"use client";

import { useEffect, useRef, useState } from "react";

/**
 * 假流式（纯展示层分块显现）。
 *
 * 现状：默认 Agent 的正文在 Python 侧过闸后整段到达（见
 * `backend/app/api/v1/chat.py:3981-3983`，只发一帧 `0:`），前端因此是"咔一下
 * 出现一大段"。这里不改后端、不改消息内容，只让浏览器把已经到手的完整正文
 * 一块一块显示出来，观感接近流式。
 *
 * 上游口径（不是我们自创）：`tasks/pi-chat-semantic-execution-and-evidence-experience-plan-2026-08-19.md`
 * 第 19 行「最终答案只在 Python-qualified Completion 后投影，这是正确的安全边界，
 * 不能为了逐 token 动画绕过」；同文件第 55 行 Later「Completion 通过后把完整答案做
 * 纯展示层分块动画」；第 61 行 Not needed「不暴露原始模型 token」。
 *
 * 用户口径（2026-09-25）："不丝滑……能不能是那种渐隐式的，一行一行出来"。
 * 所以这里按 **markdown 安全边界**切块（空行分段 → 段内按行 → 长行按句），
 * 每块独立挂载并做淡入，前面已经显示的内容不再重排 —— 这是"丝滑"的关键：
 * 逐字符截断会让整段 markdown 每帧重新解析、整块回流，看起来就是一跳一跳的。
 */

/** 显现总时长上限：ChatView 用它判断"假流式结束"（引用文献/角标此时才出）。 */
export const REVEAL_DURATION_MS = 1400;
/**
 * 「思考过程收起后，回复延时出现」的那一拍空档（用户口径 2026-09-29）。
 * 资料问答那条路的正文是整段到达的，所以在"正文首次到位"之后先整段不渲染，到点再淡入；
 * pi 正文卡那条路则把它当成"起播时刻 = 到位时刻 + 这个值"。
 * 实测：正文到位与思考卡收起是同一瞬间（差 ~80ms），所以这一拍是加在收起之后的。
 */
export const ANSWER_REVEAL_HOLD_MS = 1000;
/**
 * 正文出现之后、**引用文献块**出现之前还要再等多久（用户口径 2026-09-29：
 * "引用文件要在回复内容假流式完毕后再显示"）。资料问答这条路的正文是整块淡入
 * （animate-reveal-line ≈ 240ms），所以正文画出来后再等这一拍，引用块才跟着出。
 */
export const ANSWER_SOURCES_SETTLE_MS = 400;
const REVEAL_TARGET_MS = 1200;
const SEGMENT_INTERVAL_MIN_MS = 40;
const SEGMENT_INTERVAL_MAX_MS = 220;
const FRAME_MS = 24;
/**
 * 单块最长字符数。取 40：正文栏一行大约 45~60 个汉字，所以一块基本就是**一行**，
 * 这才是用户要的"一行一行出来"；超过就在句末切开（再长才退到逗号，且要过 markdown 平衡检查）。
 */
const MAX_SEGMENT_CHARS = 40;
/** 硬上限：连句末切点都找不到时才允许在逗号处切。 */
const HARD_BREAK_CHARS = MAX_SEGMENT_CHARS * 2;

/** 整体块：表格、代码块、引用块、列表 —— 拆开会改变 markdown 语义或排版，一律整块淡入。 */
function isAtomicBlock(block: string): boolean {
  const lines = block.split("\n");
  if (/^(```|~~~)/.test(block.trim())) return true;
  if (lines.some((line) => /^\s*\|/.test(line))) return true;
  if (lines.some((line) => /^\s*>/.test(line))) return true;
  if (lines.some((line) => /^\s*(?:[-*+]|\d+[.)])\s+/.test(line))) return true;
  return false;
}

/**
 * 切点必须在行内 markdown 之外：**加粗**、`代码`、[链接]、~~删除~~ 被切成两半会
 * 永久渲染成裸符号（我们每块各渲染一次，最终态也是分块的），所以失衡就不切。
 */
function markdownBalanced(prefix: string): boolean {
  const count = (pattern: RegExp) => (prefix.match(pattern) ?? []).length;
  return count(/\*\*/g) % 2 === 0
    && count(/`/g) % 2 === 0
    && count(/~~/g) % 2 === 0
    && count(/\[/g) === count(/\]/g);
}

function splitLongLine(line: string): string[] {
  if (line.length <= MAX_SEGMENT_CHARS) return [line];
  const candidates: { index: number; strong: boolean }[] = [];
  const boundary = /[。！？；，、,]/g;
  let match: RegExpExecArray | null;
  while ((match = boundary.exec(line)) !== null) {
    candidates.push({ index: match.index + match[0].length, strong: "。！？；".includes(match[0]) });
  }
  candidates.push({ index: line.length, strong: true });
  for (const candidate of candidates) {
    const length = candidate.index;
    const hard = length >= HARD_BREAK_CHARS;
    if (!hard && !(length >= MAX_SEGMENT_CHARS && candidate.strong)) continue;
    if (!markdownBalanced(line.slice(0, candidate.index))) continue;
    return [
      line.slice(0, candidate.index).trim(),
      ...splitLongLine(line.slice(candidate.index).trim()),
    ].filter(Boolean);
  }
  return [line];
}

/**
 * 把正文切成"显现单位"，顺序拼接即原文（只做 trim，不增删语义）。
 * 切点：① 空行分段 ② 段内按单行 ③ 过长的一行按句/逗号。
 */
export function splitRevealSegments(text: string): string[] {
  const source = String(text ?? "");
  if (!source.trim()) return [];
  const blocks: string[] = [];
  let current: string[] = [];
  let fence = false;
  const flush = () => {
    const block = current.join("\n").trim();
    if (block) blocks.push(block);
    current = [];
  };
  for (const line of source.split("\n")) {
    const trimmed = line.trim();
    if (/^(```|~~~)/.test(trimmed)) {
      fence = !fence;
      current.push(line);
      continue;
    }
    if (fence) {
      current.push(line);
      continue;
    }
    if (!trimmed) {
      flush();
      continue;
    }
    current.push(line);
  }
  flush();

  const segments: string[] = [];
  for (const block of blocks) {
    if (isAtomicBlock(block)) {
      segments.push(block);
      continue;
    }
    const lines = block.split("\n").map((line) => line.trim()).filter(Boolean);
    if (lines.length > 1) {
      segments.push(...lines);
      continue;
    }
    segments.push(...splitLongLine(lines[0] ?? block));
  }
  return segments.length ? segments : [source];
}

export function segmentIntervalMs(count: number): number {
  if (count <= 1) return REVEAL_TARGET_MS;
  return Math.min(
    SEGMENT_INTERVAL_MAX_MS,
    Math.max(SEGMENT_INTERVAL_MIN_MS, Math.round(REVEAL_TARGET_MS / count)),
  );
}

/** 某段数下的实际总时长（给"显现结束"判定用的就是它，保证不会早于动画结束）。 */
export function revealDurationMsFor(count: number): number {
  if (count <= 1) return REVEAL_TARGET_MS;
  return (count - 1) * segmentIntervalMs(count);
}

/** 纯函数，便于直接断言；`elapsedMs` 为 null 表示不播放（刷新、历史、失败）。 */
export function revealedSegments(
  text: string,
  elapsedMs: number | null,
): { segments: string[]; revealing: boolean; newestIndex: number } {
  const full = String(text ?? "");
  const all = splitRevealSegments(full);
  // 用户口径（2026-09-29）："思考过程收起后，回复延时出现" —— 起播时刻被推到未来时
  // （elapsedMs < 0）**一个字都不出**，让「思考收起」和「正文出现」之间留一拍空档。
  // 这里不能退回"显示全部"：那会先闪一次全文、下一帧再回退成第一块。
  if (elapsedMs !== null && elapsedMs < 0) {
    return { segments: [], revealing: true, newestIndex: -1 };
  }
  if (elapsedMs === null || all.length <= 1) {
    return { segments: all.length ? all : [full], revealing: false, newestIndex: -1 };
  }
  const interval = segmentIntervalMs(all.length);
  const shown = Math.min(all.length, 1 + Math.floor(Math.max(0, elapsedMs) / interval));
  return {
    segments: all.slice(0, shown),
    revealing: shown < all.length,
    newestIndex: shown - 1,
  };
}

function scheduleFrame(callback: () => void): number {
  if (typeof window === "undefined") return 0;
  if (typeof window.requestAnimationFrame === "function") {
    return window.requestAnimationFrame(callback);
  }
  return window.setTimeout(callback, FRAME_MS) as unknown as number;
}

function cancelFrame(handle: number): void {
  if (typeof window === "undefined") return;
  if (typeof window.cancelAnimationFrame === "function") {
    window.cancelAnimationFrame(handle);
    return;
  }
  window.clearTimeout(handle);
}

/**
 * `startedAt` 由 ChatView 统一持有（不是每条消息自己记时间），这样流式消息
 * 被落库消息替换、组件重挂载时，动画按同一个起点继续，不会从头重播一遍。
 */
export function useRevealedSegments(
  text: string,
  startedAt: number | null,
): { segments: string[]; revealing: boolean; newestIndex: number } {
  // 注意两处都**不夹到 0**：startedAt 允许是未来时刻（"思考收起后回复延时出现"的那一拍空档），
  // 负的 elapsedMs 会在 revealedSegments 里被判成"一段都不显示"；夹成 0 就等于第一段立刻出，
  // 空档会被吃掉（2026-09-29 实测：夹取在时，第一块与思考卡收起同一瞬间出现）。
  const [elapsedMs, setElapsedMs] = useState<number | null>(
    () => (startedAt === null ? null : Date.now() - startedAt),
  );
  const lastTickRef = useRef(0);

  useEffect(() => {
    if (startedAt === null) {
      setElapsedMs(null);
      return;
    }
    lastTickRef.current = 0;
    setElapsedMs(Date.now() - startedAt);
    const total = revealDurationMsFor(splitRevealSegments(text).length) + FRAME_MS * 2;
    let handle = 0;
    let cancelled = false;
    const tick = () => {
      if (cancelled) return;
      const elapsed = Date.now() - startedAt;
      if (elapsed >= total) {
        setElapsedMs(elapsed);
        return;
      }
      if (elapsed - lastTickRef.current >= FRAME_MS) {
        lastTickRef.current = elapsed;
        setElapsedMs(elapsed);
      }
      handle = scheduleFrame(tick);
    };
    handle = scheduleFrame(tick);
    return () => {
      cancelled = true;
      cancelFrame(handle);
    };
  }, [startedAt, text]);

  return revealedSegments(text, elapsedMs);
}
