"use client";
import { EMPTY_HIS_MESSAGE, patientRecordHasEmptySource, patientRecordRunReady, patientRecordNotReadyReason } from "@/lib/patient-records";

import React from "react";
import { RecordRunEntry, RecordRunResults } from "@/components/patient-records/RecordRunSection";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { RecordWorkspace } from "@/components/patient-records/RecordWorkspace";
import { RecordVisitSummary, visitEvidenceHref } from "@/components/patient-records/RecordVisitSummary";
import { RecordAskEntry } from "@/components/patient-records/RecordAskEntry";
import { RecordProgress } from "@/components/patient-records/RecordProgress";
import { RecordStatusBanner } from "@/components/patient-records/RecordStatusBanner";
import { RecordActionDialog } from "@/components/patient-records/RecordActionDialog";
import { RecordVersionPanel } from "@/components/patient-records/RecordVersionPanel";
import { RecordMergeDialog } from "@/components/patient-records/RecordMergeDialog";
import {
  changePatientRecordVersionStatus, getPatientRecordEncounter, getPatientRecordVersion,
  listPatientRecordEncounterVersions, readPatientRecordVersion, voidPatientRecordEncounter,
  type PatientRecordEncounter, type PatientRecordVersion, type PatientRecordProgress,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  FIELD_LABEL, canWritePatientRecords, canManagePatientRecord, identifierExcerpt, patientRecordDisplay, patientRecordError,
  safeListReturn, uniqueIdentifiers, voidVersionSummary,
} from "@/lib/patient-records";
import { formatVersionDisplay } from "@/lib/version-label";
import type { PageFilter } from "@/lib/patient-record-reading";

type Action = { kind: "void-version" | "restore-version"; versionId: string } | { kind: "void-all" };

export default function PatientRecordDetailPage() {
  const { encounterId } = useParams<{ encounterId: string }>();
  const params = useSearchParams();
  const query = params.toString();
  const requestedVersion = params.get("version");
  const requestedPage = Math.max(1, Number(params.get("page")) || 1);
  const requestedUnit = params.get("unit");
  const from = safeListReturn(params.get("from"));
  const router = useRouter();
  const { user } = useAuth();
  const canWrite = canWritePatientRecords(user);
  const [encounter, setEncounter] = useState<PatientRecordEncounter | null>(null);
  const [versions, setVersions] = useState<PatientRecordVersion[]>([]);
  const [version, setVersion] = useState<PatientRecordVersion | null>(null);
  const canManage = canManagePatientRecord(user, version);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const [switchingId, setSwitchingId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [action, setAction] = useState<Action | null>(null);
  const actionTrigger = useRef<HTMLElement | null>(null);
  const versionTrigger = useRef<HTMLButtonElement | null>(null);
  const requestSerial = useRef(0);
  const shownVersion = useRef<PatientRecordVersion | null>(null);
  const shownEncounterId = useRef("");
  const displayedLocation = useRef<{ page: number; unit: string | null }>({ page: 1, unit: null });
  const lastRefresh = useRef(-1);
  const [refresh, setRefresh] = useState(0);
  const [filter, setFilter] = useState<PageFilter>("all");
  const [progress, setProgress] = useState<PatientRecordProgress | null>(null);
  const [readingRefresh, setReadingRefresh] = useState(0);
  const [originalRequest, setOriginalRequest] = useState(0);
  const setQuery = useCallback((patch: Record<string, string | null>) => {
    const next = new URLSearchParams(query);
    Object.entries(patch).forEach(([key, value]) => {
      if (value === null) next.delete(key);
      else next.set(key, value);
    });
    router.replace(`/patient-records/${encodeURIComponent(encounterId)}?${next}`);
  }, [query, router, encounterId]);
  const setQueryRef = useRef(setQuery);
  setQueryRef.current = setQuery;

  useEffect(() => {
    if (!user) return;
    if (shownEncounterId.current === encounterId &&
      requestedVersion === shownVersion.current?.version_id && lastRefresh.current === refresh) return;
    const ticket = ++requestSerial.current;
    lastRefresh.current = refresh;
    const initial = shownEncounterId.current !== encounterId || !shownVersion.current;
    if (initial) {
      shownEncounterId.current = encounterId;
      shownVersion.current = null;
      setEncounter(null);
      setVersions([]);
      setVersion(null);
      setLoading(true);
      setError("");
      setUnavailable(false);
    } else {
      setSwitchingId(requestedVersion);
    }
    setSwitchError("");
    void (async () => {
      const [record, list] = await Promise.all([
        getPatientRecordEncounter(encounterId),
        listPatientRecordEncounterVersions(encounterId),
      ]);
      // A record without a readable version still permits explicit original/progress reading.
      const fallback = record.default_readable_version_id ??
        record.latest_active_version_id ?? record.latest_uploaded_version_id ?? list.items.at(-1)?.version_id;
      const selection = requestedVersion || (record.default_readable_version_id ? undefined : fallback || undefined);
      const selected = await readPatientRecordVersion(encounterId, selection);
      const detail = await getPatientRecordVersion(selected.version_id);
      if (ticket !== requestSerial.current) return;
      setEncounter(record);
      setVersions(list.items);
      setVersion(detail);
      shownVersion.current = detail;
      setLoading(false);
      setSwitchingId(null);
      setFilter("all");
      setProgress(null);
      displayedLocation.current = { page: requestedPage, unit: requestedUnit };
      if (!requestedVersion) setQueryRef.current({ version: detail.version_id });
    })().catch((reason) => {
      if (ticket !== requestSerial.current) return;
      setSwitchingId(null);
      if (!initial && shownVersion.current) {
        setSwitchError(`版本切换失败：${patientRecordError(reason)}。仍显示原版本。`);
        if (requestedVersion !== shownVersion.current.version_id) {
          setQueryRef.current({ version: shownVersion.current.version_id,
            page: String(displayedLocation.current.page), unit: displayedLocation.current.unit });
        }
      } else {
        const status = typeof reason === "object" && reason !== null && "status" in reason
          ? Number(reason.status) : 0;
        setUnavailable(status === 403 || status === 404);
        setError(patientRecordError(reason));
        setLoading(false);
      }
    });
    return () => { requestSerial.current++; };
  }, [encounterId, requestedVersion, refresh, user]);

  async function reloadAfterConflict() {
    const [record, list] = await Promise.all([
      getPatientRecordEncounter(encounterId),
      listPatientRecordEncounterVersions(encounterId),
    ]);
    setEncounter(record);
    setVersions(list.items);
    if (shownVersion.current) {
      const detail = await getPatientRecordVersion(shownVersion.current.version_id);
      setVersion(detail);
      shownVersion.current = detail;
    }
  }

  const actionVersion = action?.kind === "void-all" ? null :
    versions.find((item) => item.version_id === action?.versionId) ?? null;
  const actionStillAvailable = action?.kind === "void-all"
    ? Boolean(encounter?.active_version_count)
    : action?.kind === "void-version" ? actionVersion?.status === "active"
      : actionVersion?.status === "voided";
  const switching = Boolean(version && requestedVersion && requestedVersion !== version.version_id);
  if (!switching && version) displayedLocation.current = { page: requestedPage, unit: requestedUnit };
  const page = Math.min(switching ? displayedLocation.current.page : requestedPage, version?.page_count ?? 1);
  const unit = switching ? displayedLocation.current.unit : requestedUnit;
  const otherIdentifiers = uniqueIdentifiers(encounter?.identifier_summary ?? [])
    .filter((item) => item.identifier_type !== "medical_record_no")
    .slice(0, 2)
    .map((item) =>
      `${FIELD_LABEL[item.identifier_type as keyof typeof FIELD_LABEL] ?? "号码"} ${identifierExcerpt(item.raw_value, item.identifier_type)}`)
    .join(" · ");
  const display = encounter ? patientRecordDisplay(encounter, "header") : null;
  const subtitle = display?.subtitle || otherIdentifiers;
  const emptySource = version?.status === "active" && patientRecordHasEmptySource(version);
  const versionLabel = formatVersionDisplay({ versionNumber: version?.upload_sequence, createdAt: version?.created_at });
  const actionVersionLabel = formatVersionDisplay({ versionNumber: actionVersion?.upload_sequence, createdAt: actionVersion?.created_at });
  const wholeVoidDescription =
    `将作废当前共 ${encounter?.active_version_count ?? 0} 个有效上传版本，并从默认列表隐藏。` +
    "原件和处理结果保留，可在“已作废”中恢复。";
  const redirectId = encounter?.redirect_required ? encounter.resolved_encounter_id : null;
  const redirectHref = redirectId
    ? `/patient-records/${encodeURIComponent(redirectId)}?version=${encodeURIComponent(version?.version_id ?? "")}&from=${encodeURIComponent(from)}`
    : "";

  return (
    <>
      <Header breadcrumbs={[{ label: "病历", href: from }, { label: "病历详情" }]} />
      <Main className="max-w-none space-y-3">
        {loading ? (
          <p role="status" className="text-sm">正在读取病历…</p>
        ) : error || !encounter || !version ? (
          <div role="status" className="rounded-lg border border-border bg-card p-8 text-center">
            <p>{unavailable ? "没有找到这份病历，可能已被删除或您没有查看权限。" : error || "没有找到这份病历。"}</p>
            <Button className="mt-4" variant="outline" onClick={() => router.push(from)}>返回病历中心</Button>
          </div>
        ) : (
          <>
            {redirectId ? (
              <div role="status" className="rounded-md border border-border bg-card p-3 text-sm">
                这条记录已合并到“{display?.title}”。当前内容仍可查看。
                <Button variant="link" onClick={() => router.push(redirectHref)}>查看合并后的记录</Button>
              </div>
            ) : null}
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <Button variant="ghost" className="mb-2 px-0" onClick={() => router.push(from)}>← 返回病历中心</Button>
                <h1 className="break-words text-2xl font-semibold">{display?.title}</h1>
                {subtitle ? <p className="mt-1 break-words text-sm text-muted-foreground">{subtitle}</p> : null}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <RecordAskEntry key={`ask-${version.version_id}`}
                  encounterId={encounter.resolved_encounter_id || encounter.encounter_id}
                  versionId={version.version_id} disabled={switching || Boolean(switchingId)}
                  unavailableReason={version.status !== "active" ? "这个版本已作废，请恢复后再提问。"
                    : emptySource ? EMPTY_HIS_MESSAGE
                    : !versions.find(item => item.version_id === version.version_id)?.is_readable
                      ? "病历还没有可读取的内容，处理完成后请刷新再提问。" : undefined}
                  showUnavailableReason={!emptySource} />
                <RecordRunEntry key={version.version_id}
                  encounterId={encounter.resolved_encounter_id || encounter.encounter_id}
                  versionId={version.version_id} disabled={!canWrite || version.status !== "active" || switching}
                  unavailableReason={!patientRecordRunReady(version) ? patientRecordNotReadyReason(version) : undefined} />
                <Button ref={versionTrigger} variant="outline" onClick={() => setPanelOpen(true)}>
                  上传版本{versionLabel ? ` · ${versionLabel}` : ""}
                </Button>
                {canManage && !redirectId ? (
                  <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                      <Button variant="outline" onClick={(event) => { actionTrigger.current = event.currentTarget; }}>
                        操作
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      {version.status === "active" ? (
                        <DropdownMenuItem onSelect={() => setAction({ kind: "void-version", versionId: version.version_id })}>
                          作废此版本
                        </DropdownMenuItem>
                      ) : (
                        <DropdownMenuItem onSelect={() => setAction({ kind: "restore-version", versionId: version.version_id })}>
                          恢复此版本
                        </DropdownMenuItem>
                      )}
                      {encounter.active_version_count > 0 ? (
                        <DropdownMenuItem onSelect={() => setAction({ kind: "void-all" })}>作废整份病历</DropdownMenuItem>
                      ) : null}
                      <DropdownMenuItem onSelect={() => setMergeOpen(true)}>与我的其他记录合并</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                ) : null}
              </div>
            </div>
            <RecordVisitSummary summary={version.visit_summary}
              evidenceHref={field => visitEvidenceHref(encounter.encounter_id, version.version_id, field)} />
            {notice ? <p role="status" className="rounded-md border border-border p-3 text-sm">{notice}</p> : null}
            {switchError ? <p role="alert" className="rounded-md border border-destructive p-3 text-sm">{switchError}</p> : null}
            {switchingId ? <p role="status" className="text-sm">正在切换版本，当前内容仍为{versionLabel ?? "原先查看的版本"}。</p> : null}
            {version.status === "voided" ? <RecordStatusBanner version={version} /> : null}
            {encounter.voided ? (
              <p role="status" className="rounded-md border border-border bg-card p-3 text-sm">
                这条记录的有效版本均已作废。可在上传版本中选择一个版本恢复。
              </p>
            ) : null}
            {version.version_id !== encounter.default_readable_version_id && encounter.default_readable_version_id ? (
              <div role="status" className="rounded-md border border-border bg-card p-3 text-sm">
                当前查看：{versionLabel ?? "已固定的版本"}。后续上传不会改变这里的内容。
                <Button variant="link" onClick={() => setQuery({
                  version: encounter.default_readable_version_id, page: "1", unit: null,
                })}>查看最新有效版本</Button>
              </div>
            ) : null}
            <RecordProgress
              key={`progress-${version.version_id}`}
              versionId={version.version_id}
              showEmptySourceMessage={!emptySource}
              canRetry={canManage && version.status === "active"}
              onFilter={setFilter}
              onPage={(next) => {
                setOriginalRequest((value) => value + 1);
                setQuery({ page: String(next), unit: null });
              }}
              compact
              onUpdate={(value) => {
                if (value.version_id !== version.version_id) return;
                setProgress(value);
                if (value.facts?.status === "published" && !patientRecordRunReady(version)) {
                  void getPatientRecordVersion(version.version_id).then((detail) => {
                    if (shownVersion.current?.version_id === detail.version_id) {
                      setVersion(detail); shownVersion.current = detail;
                    }
                  }).catch(() => undefined);
                }
              }}
              onRetry={() => setReadingRefresh((value) => value + 1)}
              refreshKey={readingRefresh}
            />
            <RecordRunResults key={encounter.resolved_encounter_id || encounter.encounter_id}
              encounterId={encounter.resolved_encounter_id || encounter.encounter_id} />
            <RecordWorkspace
              key={version.version_id}
              versionId={version.version_id}
              sourceKind={version.source_kind}
              hasPublished={version.processing?.classification?.has_published}
              progress={progress?.version_id === version.version_id ? progress : null}
              explicitPage={params.has("page")}
              canReadRaw={user?.role === "admin"}
              showEmptySourceMessage={!emptySource}
              detailId={params.get("detail")}
              parseRunId={params.get("parse") || undefined}
              highlightStart={Number(params.get("start"))}
              highlightEnd={Number(params.get("end"))}
              onSnapshotLocation={(detail, unitId, start, end) => setQuery({version: version.version_id, detail, unit: unitId ?? null, start: start === undefined ? null : String(start), end: end === undefined ? null : String(end)})}
              page={page}
              initialUnitId={unit}
              pageCount={version.page_count ?? 1}
              onPage={(next) => setQuery({ page: String(next), unit: null })}
              onLocateUnit={(next, unitId) => setQuery({ page: String(next), unit: unitId })}
              filter={filter}
              onFilter={setFilter}
              canRetry={canManage && version.status === "active"}
              refreshKey={`${readingRefresh}:${version.source_kind === "mda_medcase" ? progress?.document_structure?.status ?? "" : progress?.updated_at ?? ""}`}
              originalRequest={originalRequest}
              onRetry={() => setReadingRefresh((value) => value + 1)}
            />
          </>
        )}
      </Main>
      {version && encounter ? (
        <RecordVersionPanel
          open={panelOpen} onOpenChange={setPanelOpen} versions={versions}
          currentId={version.version_id} defaultId={encounter.default_readable_version_id}
          recordId={encounter.resolved_encounter_id || encounter.encounter_id}
          canWrite={canManage && !redirectId} switchingId={switchingId}
              onView={(id) => { setPanelOpen(false); setQuery({ version: id, parse: null, page: "1", unit: null, detail: null, start: null, end: null }); }}
          onAction={(kind, versionId) => { actionTrigger.current = versionTrigger.current; setAction({ kind, versionId }); }}
          returnFocus={versionTrigger.current}
        />
      ) : null}
      {action && encounter && (action.kind === "void-all" || actionVersion) ? (
        <RecordActionDialog
          open onOpenChange={(open) => { if (!open) setAction(null); }}
          returnFocus={actionTrigger.current}
          title={action.kind === "restore-version" ? "恢复这个版本？" :
            action.kind === "void-all" ? "作废这份病历？" : "作废这个版本？"}
          description={!actionStillAvailable ? "内容已变化，这项操作现在无需再做。请关闭后核对最新状态。" :
            action.kind === "void-all" ? wholeVoidDescription :
            action.kind === "void-version" && actionVersion ? voidVersionSummary(actionVersion, versions) :
              `仅恢复${actionVersionLabel ?? "这个版本"}，同一次就诊的其他作废版本不会自动恢复。`}
          action={action.kind === "restore-version" ? "确认恢复" : "确认作废"}
          canConfirm={Boolean(actionStillAvailable)}
          onConflict={reloadAfterConflict}
          onConfirm={async () => {
            if (action.kind === "void-all") {
              await voidPatientRecordEncounter(encounter.resolved_encounter_id || encounter.encounter_id,
                encounter.resolved_revision ?? encounter.revision);
            } else if (actionVersion) {
              await changePatientRecordVersionStatus(actionVersion.version_id,
                action.kind === "void-version" ? "void" : "restore", actionVersion.revision);
            }
            setRefresh((value) => value + 1);
          }}
        />
      ) : null}
      {mergeOpen && encounter ? (
        <RecordMergeDialog open={mergeOpen} onOpenChange={setMergeOpen} source={encounter}
          returnFocus={actionTrigger.current}
          onResolved={setNotice}
          onMerged={(targetId) => router.push(`/patient-records/${encodeURIComponent(targetId)}?from=${encodeURIComponent(from)}`)}
        />
      ) : null}
    </>
  );
}
