"use client";

import { useEffect, useRef, useState } from "react";
import { ApiRequestError, analyzeAuthoringFormTarget, beginAuthoringFormAnalysis, cancelAuthoringFormAnalysis, getAuthoringFormAnalysis,
  type AuthoringFormAnalysis, type AuthoringFormDraft, type AuthoringFormInput } from "@/lib/api";
import { sections } from "./form-content";

function analysisError(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.error_code === "analysis_expired" || error.status === 404 || error.status === 410)
      return "分析已过期，请重新分析。已保存的原文仍保留。";
    if (error.status === 409) return "填写内容或分析状态已变化，请重新分析。";
    if (error.status === 403) return "当前无法读取这份分析，请确认权限后重试。";
  }
  return "分析暂未完成，请重试。原文没有改动。";
}

export function useAuthoringAnalysis(form: AuthoringFormInput, draft: AuthoringFormDraft | null, dirty: boolean) {
  const [analysis, setAnalysis] = useState<AuthoringFormAnalysis | null>(null);
  const [running, setRunning] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [failures, setFailures] = useState<Partial<Record<string, string>>>({});
  const [invalid, setInvalid] = useState(false);
  const [ignored, setIgnored] = useState<Set<string>>(new Set());
  const serial = useRef(0);
  const working = useRef(false);
  const mounted = useRef(true);
  const session = useRef<AuthoringFormAnalysis | null>(null);
  const source = useRef<string | null>(null);
  const latest = useRef({ form, draft, dirty }); latest.current = { form, draft, dirty };
  const key = JSON.stringify([draft?.form_draft_id, draft?.revision, form]);
  const latestKey = useRef(key); latestKey.current = key;
  const stale = invalid || analysis?.status === "stale" || (!!analysis && (dirty || source.current !== key));
  const current = !!analysis && !stale && analysis.form_draft_id === draft?.form_draft_id;

  function stopRemote(value: AuthoringFormAnalysis) {
    return cancelAuthoringFormAnalysis(value.form_draft_id, value.analysis_id);
  }
  function invalidate() {
    serial.current += 1;
    working.current = false;
    setRunning(false); setActive(null); setInvalid(true);
    if (session.current) void stopRemote(session.current).catch(() => undefined);
  }
  useEffect(() => {
    if (source.current !== null && source.current !== key) invalidate();
    // Every saved revision or local edit invalidates the whole frozen snapshot.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    if (session.current && (session.current.form_draft_id !== draft?.form_draft_id || session.current.mode !== form.mode)) {
      session.current = null; source.current = null; setAnalysis(null); setFailures({}); setError(null); setIgnored(new Set()); setInvalid(false);
    }
  }, [draft?.form_draft_id, form.mode]);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; serial.current += 1;
      if (session.current) void stopRemote(session.current).catch(() => undefined); };
  }, []);

  async function refresh() {
    const value = session.current;
    if (!value || running || stale) return;
    const token = serial.current;
    try {
      const next = await getAuthoringFormAnalysis(value.form_draft_id, value.analysis_id);
      if (mounted.current && token === serial.current) { session.current = next; setAnalysis(next); setError(null); }
    } catch (err) {
      if (mounted.current && token === serial.current) { setInvalid(true); setError(analysisError(err)); }
    }
  }
  useEffect(() => {
    if (!current || running) return;
    const timer = setInterval(() => void refresh(), 10000);
    const focus = () => void refresh();
    window.addEventListener("focus", focus);
    return () => { clearInterval(timer); window.removeEventListener("focus", focus); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analysis, current, running]);

  async function drive(retry?: string) {
    const saved = latest.current.draft;
    if (working.current || !saved || latest.current.dirty) return;
    working.current = true;
    const token = ++serial.current;
    const frozenKey = latestKey.current;
    const alive = () => mounted.current && serial.current === token && latestKey.current === frozenKey && !latest.current.dirty;
    setRunning(true); setError(null);
    try {
      let value: AuthoringFormAnalysis;
      let only: string | undefined;
      if (retry && current && session.current && !["cancelled", "failed"].includes(session.current.status)) {
        value = await getAuthoringFormAnalysis(saved.form_draft_id, session.current.analysis_id);
        only = retry;
      } else {
        setAnalysis(null); setFailures({}); setIgnored(new Set()); setInvalid(false);
        session.current = null;
        source.current = frozenKey;
        value = await beginAuthoringFormAnalysis(saved.form_draft_id, { expected_revision: saved.revision, request_id: crypto.randomUUID(), mode: latest.current.form.mode });
      }
      if (!alive()) { void stopRemote(value).catch(() => undefined); return; }
      session.current = value; setAnalysis(value);
      for (const section of targets) {
        if (!alive() || ["stale", "cancelled", "failed"].includes(value.status)) break;
        const target = value.targets.find(item => item.target_id === section.key);
        if (!target || target.status === "completed" || (only && section.key !== only)) continue;
        setActive(section.key);
        try {
          value = await analyzeAuthoringFormTarget(saved.form_draft_id, value.analysis_id, { target_id: section.key, attempt_id: crypto.randomUUID() });
          if (!alive()) return;
          session.current = value; setAnalysis(value);
          setFailures(previous => { const next = { ...previous }; delete next[section.key]; return next; });
        } catch (err) {
          if (!alive()) return;
          if (err instanceof ApiRequestError && [403, 404, 409, 410].includes(err.status)) throw err;
          setFailures(previous => ({ ...previous, [section.key]: analysisError(err) }));
        }
      }
    } catch (err) {
      if (alive()) { setError(analysisError(err)); setInvalid(true); }
    } finally {
      if (mounted.current && token === serial.current) { working.current = false; setRunning(false); setActive(null); }
    }
  }
  function cancel() {
    serial.current += 1; working.current = false; setRunning(false); setActive(null);
    const value = session.current;
    if (!value) { setError("已取消分析，原文没有改动。"); return; }
    const cancelled = { ...value, status: "cancelled" as const };
    session.current = cancelled; setAnalysis(cancelled);
    void stopRemote(value).catch(() => { if (mounted.current && session.current?.analysis_id === value.analysis_id)
      setError("已停止后续分析，取消通知暂未送达。已发出的分析可能仍在处理，原文没有改动。"); });
  }
  const targets = form.mode === "workflow"
    ? [...sections.filter(section => section.key !== "steps"), ...form.cards.steps.map((step, index) => ({ key: `step:${step.step_id}`, title: `步骤 ${index + 1}` }))]
    : sections;
  const annotations = analysis?.targets.flatMap(target => target.envelope.projection.annotations) || [];
  const mustFix = current && (!!analysis?.platform_issues.length || annotations.some(item => item.kind === "must_fix" && item.source === "platform" && item.rule_evidence));
  return { targets, analysis, running, active, error, failures, stale, current, annotations, ignored, mustFix,
    start: () => drive(), retry: (field: string) => drive(field), cancel, refresh, invalidate,
    ignore: (id: string) => setIgnored(previous => { const next = new Set(previous); next.has(id) ? next.delete(id) : next.add(id); return next; }) };
}
export type AuthoringAnalysisState = ReturnType<typeof useAuthoringAnalysis>;
