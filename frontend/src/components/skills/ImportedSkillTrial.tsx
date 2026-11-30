"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { SkillRunMaterialForm } from "@/components/skill-run/SkillRunMaterialForm";
import { MaterialPreparationError, materialFields, newSkillMaterialDraft, prepareSkillLaunch, validateSkillMaterials } from "@/components/skill-run/skill-run-launch";
import { isPartialWritingCompletion } from "@/lib/check-result-completion";
import {
  ApiRequestError, getDecisionPublishGate, getPublishGateReadinessFromError, getSavedVersionPreview, listSavedVersionPreviews,
  publishSkillVersion, requestSavedVersionPreviewStream, type SavedVersionPreviewDetail, type SkillRunConfigV2,
} from "@/lib/api";
import { EncounterTrialReview } from "./EncounterTrialReview";
import { IMPORT_TRIAL_SECTION } from "@/lib/skill-studio-navigation";

type Gate = Awaited<ReturnType<typeof getDecisionPublishGate>>;
const running = (status: string) => status === "queued" || status === "running";
const gateReady = (gate?: Gate) => gate?.ready && !gate.items.some(item => !item.passed && item.blocking !== false);
const trialReady = (trial?: SavedVersionPreviewDetail) => trial?.status === "success" && !trial.error_text
  && !trial.cancel_requested_at && !trial.archived_at && !isPartialWritingCompletion(trial.result_view?.result_completion)
  && Boolean(trial.output?.trim() || trial.output_object || trial.artifacts.length);

function matches(trial: SavedVersionPreviewDetail, skillId: string, versionId: string, runId: string) {
  return trial.run_id === runId && trial.skill_id === skillId && trial.skill_version_id === versionId
    && trial.run_purpose === "studio_eval";
}

export function ImportedSkillTrial({ config, reportHref, onPublished }: {
  config: SkillRunConfigV2 & { selected_version_id: string };
  reportHref: (runId: string) => string; onPublished: (notice: string) => void;
}) {
  const { skill_id: skillId, selected_version_id: versionId } = config;
  const [materials, setMaterials] = useState(() => newSkillMaterialDraft(config));
  const [runId, setRunId] = useState<string>();
  const [trial, setTrial] = useState<SavedVersionPreviewDetail>();
  const [gate, setGate] = useState<Gate>();
  const [restoring, setRestoring] = useState(true);
  const [busy, setBusy] = useState(false);
  const [published, setPublished] = useState(false);
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const [gateError, setGateError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [approved, setApproved] = useState(false);
  const lifecycle = useRef<AbortController>();
  const activeTrial = Boolean(runId && (!trial || running(trial.status)));
  const hasEncounter = materialFields(config).some(field => field.type === "encounter");
  const validation = validateSkillMaterials(config, materials);

  useEffect(() => {
    const abort = new AbortController();
    lifecycle.current = abort;
    void listSavedVersionPreviews(skillId, versionId, 1, abort.signal).then(history => {
      if (!abort.signal.aborted) setRunId(history.items[0]?.run_id);
    }).catch(() => {
      if (!abort.signal.aborted) setError("暂时无法读取上次试跑。");
    }).finally(() => { if (!abort.signal.aborted) setRestoring(false); });
    return () => abort.abort();
  }, [skillId, versionId]);

  useEffect(() => {
    if (!runId) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read(id: string) {
      try {
        const value = await getSavedVersionPreview(id, abort.signal);
        if (abort.signal.aborted) return;
        if (!matches(value, skillId, versionId, id)) {
          setReadError("试跑结果与所选版本不一致，请重新试跑。");
          setTrial(undefined);
          setRunId(undefined);
          return;
        }
        setTrial(value);
        setReadError("");
        if (running(value.status)) timer = setTimeout(() => void read(id), 1000);
      } catch (reason) {
        if (abort.signal.aborted) return;
        if (reason instanceof ApiRequestError && (reason.status === 403 || reason.status === 404)) {
          setTrial(undefined);
          setRunId(undefined);
          setReadError("这次试跑已无法查看，请重新试跑。");
          return;
        }
        setReadError("暂时无法读取试跑结果，请重新查询。");
      }
    }
    void read(runId);
    return () => { abort.abort(); clearTimeout(timer); };
  }, [runId, refresh, skillId, versionId]);

  useEffect(() => {
    let live = true;
    setGate(undefined);
    setGateError("");
    void getDecisionPublishGate(skillId, versionId).then(value => { if (live) setGate(value); })
      .catch(reason => {
        if (!live) return;
        setGateError(reason instanceof ApiRequestError && reason.status === 422
          ? reason.message : "暂时无法核对发布条件，请重试。");
      });
    return () => { live = false; };
  }, [skillId, versionId, trial?.run_id, trial?.status, approved, refresh]);

  async function start() {
    if (!validation.ready || busy || activeTrial) return;
    const signal = lifecycle.current?.signal;
    setBusy(true);
    setError("");
    try {
      const prepared = await prepareSkillLaunch(config, materials);
      if (signal?.aborted) return;
      if (prepared.kind !== "general") throw new Error("请为试跑选择单份材料。");
      setMaterials(previous => ({ ...previous, refreshResults: prepared.refreshResults }));
      const { general_input, input_text, input_files, supplementary_files } = prepared.payload;
      const response = await requestSavedVersionPreviewStream(skillId, versionId, {
        inputs: general_input ?? (input_text ? { input: input_text } : {}),
        input_files, supplementary_files,
      }, signal);
      if (signal?.aborted) return;
      const id = response.headers.get("X-Run-Id");
      if (!response.ok || !id) throw new Error("试跑未能启动。请核对所选材料，或在运行记录中查看是否已启动。");
      // Drain the stream while the saved preview supplies status and results.
      void response.body?.pipeTo(new WritableStream()).catch(() => undefined);
      setReadError("");
      setTrial(undefined);
      setApproved(false);
      setRunId(id);
    } catch (reason) {
      if (!signal?.aborted) {
        if (reason instanceof MaterialPreparationError) {
          setMaterials(previous => ({ ...(reason.materialDraft || previous), refreshResults: reason.refreshResults }));
        }
        setError(reason instanceof Error ? reason.message : "试跑未能启动，请重试。");
      }
    } finally { if (!signal?.aborted) setBusy(false); }
  }

  async function publish() {
    if (!runId || !trialReady(trial) || !gateReady(gate) || readError || busy || published) return;
    const signal = lifecycle.current?.signal;
    setBusy(true);
    setError("");
    try {
      const [latest, result] = await Promise.all([getSavedVersionPreview(runId, signal), getDecisionPublishGate(skillId, versionId)]);
      if (signal?.aborted) return;
      setGate(result);
      if (!matches(latest, skillId, versionId, runId) || !trialReady(latest)) {
        setTrial(undefined);
        setRunId(undefined);
        setError("这次试跑已无法用于发布，请重新试跑。");
        return;
      }
      if (!gateReady(result)) return;
      const publication = await publishSkillVersion(skillId, versionId);
      if (!signal?.aborted) {
        setPublished(true);
        onPublished(["这一版已发布", ...(publication.warnings || []), publication.record_batch_message].filter(Boolean).join("。"));
      }
    } catch (reason) {
      if (!signal?.aborted) setError(getPublishGateReadinessFromError(reason)?.message_zh || "发布未完成，请核对试跑及发布条件后重试。");
    } finally { if (!signal?.aborted) setBusy(false); }
  }

  if (published) return null;
  const blocked = gate?.items.filter(item => !item.passed) ?? [];
  return <Card id={IMPORT_TRIAL_SECTION} className="scroll-mt-20 space-y-3 p-4">
    <h2 className="font-medium">试跑并发布</h2>
    <SkillRunMaterialForm config={config} draft={materials} onChange={setMaterials} compact disabled={busy || activeTrial || restoring} />
    <div className="flex flex-wrap items-center gap-2">
      <Button variant="outline" disabled={busy || activeTrial || restoring || !validation.ready} onClick={() => void start()}>开始试跑</Button>
      {runId && <Button asChild variant="link"><Link href={reportHref(runId)}>查看试跑结果</Link></Button>}
    </div>
    {restoring || activeTrial && !readError ? <p role="status">{restoring ? "正在读取试跑记录…" : "正在试跑，完成后可核对结果。"}</p>
      : trial && !trialReady(trial) ? <p role="status">这次试跑未通过，请查看结果后重新试跑。</p>
      : trial ? <p role="status">试跑已完成，请查看结果后发布。</p>
      : !readError ? <p role="status">请使用当前版本完成一次试跑后再发布。</p> : null}
    {hasEncounter && trial?.status === "success" && <EncounterTrialReview key={trial.run_id}
      skillId={skillId} versionId={versionId} runId={trial.run_id} exactReport={trial} showResult disabled={busy}
      onChange={value => setApproved(value?.approved === true)} />}
    {blocked.map(item => <p key={item.code} role="status">{item.message.replace(/，请回到第③步(?:修改|确认)$/, "")}</p>)}
    {gate && !gate.ready && !blocked.length && <p role="status">发布条件尚未满足，请重新查询。</p>}
    {(gateError || readError) && <p role="alert">{[readError, gateError].filter(Boolean).join(" ")}</p>}
    {(gateError || (readError && runId) || (gate && !gateReady(gate))) &&
      <Button size="sm" variant="outline" disabled={busy} onClick={() => setRefresh(value => value + 1)}>重新查询</Button>
    }
    <Button disabled={busy || !!readError || !trialReady(trial) || !gateReady(gate)}
      onClick={() => void publish()}>发布</Button>
    {error && <p role="alert">{error}</p>}
  </Card>;
}
