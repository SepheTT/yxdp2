"use client";
import { patientRecordRunReady, patientRecordNotReadyReason } from "@/lib/patient-records";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { RecordActionDialog } from "@/components/patient-records/RecordActionDialog";
import { RecordAskEntry } from "@/components/patient-records/RecordAskEntry";
import { RecordVisitSummary, safeVisitTitle } from "@/components/patient-records/RecordVisitSummary";
import { BatchRecordLaunch } from '@/components/patient-records/BatchRecordLaunch';
import type { BatchResource } from '@/components/skill-run/batch-check-types';
import {
  BATCH_OBJECT_MAX,
  changePatientRecordVersionStatus,
  getPatientRecordEncounter,
  getPatientRecordVersion,
  listPatientRecordEncounters,
  listPatientRecordVersions,
  voidPatientRecordEncounter,
  type PatientRecordEncounter,
  type PatientRecordVersion,
} from "@/lib/api";
import { HisSourceList } from "@/components/patient-records/HisSourceList";
import { useAuth } from "@/lib/auth-context";
import {
  FIELD_LABEL,
  EMPTY_HIS_MESSAGE,
  ONLY_ACTIVE_VERSION_VOID_DESCRIPTION,
  canWritePatientRecords,
  canManagePatientRecord,
  identifierExcerpt,
  parseRecordFilters,
  patientRecordError,
  patientRecordHasEmptySource,
  recordFilterUrl,
  type RecordFilters,
  uniqueIdentifiers,
} from "@/lib/patient-records";

type Row =
  | { kind: "encounter"; encounter: PatientRecordEncounter }
  | { kind: "version"; version: PatientRecordVersion; encounter?: PatientRecordEncounter };
const PAGE_SIZE = 20;

async function collectAll<T>(
  load: (offset: number) => Promise<{ items: T[]; total: number }>,
): Promise<T[]> {
  const all: T[] = [];
  for (let offset = 0; ; offset += 200) {
    const result = await load(offset);
    all.push(...result.items);
    if (all.length >= result.total || result.items.length === 0) return all;
  }
}

function summary(row: Row): string {
  if (row.kind === "version" && !row.encounter) {
    if (row.version.source_kind === "mda_medcase") {
      const number = row.version.source_record_number?.trim();
      return number ? `院内病案 · 病案号 ${number}` : "院内病案";
    }
    return "上传病历";
  }
  const encounter = row.kind === "encounter" ? row.encounter : row.encounter!;
  return [
    ...uniqueIdentifiers(encounter.identifier_summary)
      .filter(item => ["inpatient_no", "outpatient_no"].includes(item.identifier_type))
      .slice(0, 2)
      .map(
        (item) =>
          `${FIELD_LABEL[item.identifier_type as keyof typeof FIELD_LABEL] ?? "号码"} ${identifierExcerpt(item.raw_value, item.identifier_type)}`,
      ),
  ]
    .filter(Boolean)
    .join(" · ");
}
const recordTimestamp = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "medium", timeStyle: "medium",
});

function rowName(row: Row): string {
  if (row.kind === "version" && !row.encounter) return summary(row);
  return safeVisitTitle(row.kind === "encounter" ? row.encounter : row.encounter!);
}

export default function PatientRecordsPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const search = searchParams.toString();
  const filters = useMemo(() => parseRecordFilters(search), [search]);
  const { user } = useAuth();
  const canWrite = canWritePatientRecords(user);
  const tab = canWrite && filters.tab === "his" ? "his" : "mine";
  const isAdmin = user?.role === "admin";
  const hasUser = Boolean(user);
  const userId = user?.user_id;
  const userRole = user?.role;
  const accessProfile = user?.access_profile;
  const [query, setQuery] = useState("");
  const [uploaderDraft, setUploaderDraft] = useState(filters.uploader);
  const [rows, setRows] = useState<Row[]>([]);
  const [readyVersionIds, setReadyVersionIds] = useState<Set<string>>(new Set());
  const [versionsById, setVersionsById] = useState<Map<string, PatientRecordVersion>>(new Map());
  const [batchResources, setBatchResources] = useState<BatchResource[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [actionRow, setActionRow] = useState<Row | null>(null);
  const [action, setAction] = useState<"void" | "restore">("void");
  const actionTrigger = useRef<HTMLElement | null>(null);
  const update = useCallback(
    (patch: Partial<RecordFilters>) => {
      router.replace(recordFilterUrl({ ...filters, ...patch }));
    },
    [filters, router],
  );
  useEffect(() => {
    try {
      setQuery(
        filters.qref ? (sessionStorage.getItem(`patient-record-search:${filters.qref}`) ?? "") : "",
      );
    } catch {
      setQuery("");
    }
  }, [filters.qref]);
  useEffect(() => setUploaderDraft(filters.uploader), [filters.uploader]);
  useEffect(() => {
    if (!isAdmin || uploaderDraft.trim() === filters.uploader) return;
    const timer = window.setTimeout(() => update({ uploader: uploaderDraft.trim(), page: 1 }), 400);
    return () => window.clearTimeout(timer);
  }, [filters.uploader, isAdmin, update, uploaderDraft]);
  useEffect(() => {
    setLoading(true);
    if (!hasUser || tab !== "mine") return;
    let active = true;
    setError("");
    if (filters.status === "voided") setBatchResources([]);
    const uploader = isAdmin ? filters.uploader.trim() || undefined : undefined;
    void Promise.all([
      collectAll((offset) => listPatientRecordVersions(filters.status, uploader, 200, offset)),
      collectAll((offset) => listPatientRecordEncounters("active", uploader, 200, offset)),
      collectAll((offset) => listPatientRecordEncounters("voided", uploader, 200, offset)),
    ])
      .then(([versions, activeEncounters, voidedEncounters]) => {
        if (!active) return;
        const ready = new Set(versions.filter(patientRecordRunReady).map((v) => v.version_id));
        const defaultVersions = new Map(activeEncounters.map(item => [item.encounter_id, item.default_readable_version_id]));
        setReadyVersionIds(ready);
        setBatchResources(previous => previous.filter(resource =>
          filters.status === "active" && ready.has(resource.version_id) &&
          defaultVersions.get(resource.encounter_id) === resource.version_id,
        ));
        setVersionsById(new Map(versions.map(v => [v.version_id, v])));
        const known = new Map(
          [...activeEncounters, ...voidedEncounters].map((item) => [item.encounter_id, item]),
        );
        const encounters = filters.status === "active" ? activeEncounters : [];
        // Recovery is version-scoped; the backend has no whole-encounter restore.
        const versionRows = versions
          .filter((item) => filters.status === "voided" || !item.encounter_id)
          .map(
            (version): Row => ({
              kind: "version",
              version,
              encounter: version.encounter_id
                ? known.get(version.resolved_encounter_id || version.encounter_id) : undefined,
            }),
          );
        setRows(
          [
            ...encounters.map((encounter): Row => ({ kind: "encounter", encounter })),
            ...versionRows,
          ].sort((a, b) =>
            (b.kind === "encounter" ? b.encounter.created_at : b.version.created_at).localeCompare(
              a.kind === "encounter" ? a.encounter.created_at : a.version.created_at,
            ),
          ),
        );
        setLoading(false);
      })
      .catch((reason) => {
        if (active) {
          setError(patientRecordError(reason));
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [filters.status, filters.uploader, isAdmin, revision, hasUser, userId, userRole, accessProfile, tab]);
  const visible = rows.filter((row) => {
    const pending = row.kind === "version" && !row.version.encounter_id;
    if (filters.processing === "pending" && !pending) return false;
    if (filters.processing === "received" && pending) return false;
    const haystack = [
      rowName(row),
      summary(row),
      ...Object.values(row.kind === "encounter" ? row.encounter.visit_summary || {} : row.version.visit_summary || {})
        .map(field => field.value),
      row.kind === "version" && row.version.source_kind === "mda_medcase" ? row.version.source_record_number : "",
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query.trim().toLowerCase());
  });
  const pageCount = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const page = Math.min(filters.page, pageCount);
  const current = visible.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map(row => {
    const pending = row.kind === "version" && !row.version.encounter_id;
    const shownVersion = row.kind === "encounter"
      ? versionsById.get(row.encounter.default_readable_version_id || row.encounter.latest_active_version_id || "")
      : row.version;
    const emptySource = filters.status === "active" && (patientRecordHasEmptySource(shownVersion)
      || (row.kind === "encounter" && row.encounter.default_empty_source === true));
    const ready = row.kind === "encounter" && readyVersionIds.has(row.encounter.default_readable_version_id ?? "");
    const processing = shownVersion?.processing;
    const organizing = [processing?.recognition?.status, processing?.directory?.status, processing?.classification?.status]
      .some(status => status === "running" || status === "pending" || status === "queued");
    const state = filters.status === "voided" ? "已作废"
      : emptySource ? EMPTY_HIS_MESSAGE : pending ? "待确认身份" : ready ? "可运行检查"
      : organizing ? "正在整理" : "暂不可运行";
    const knownReason = organizing || processing?.classification?.status === "paused"
      ? patientRecordNotReadyReason(shownVersion) : null;
    const reason = state === "正在整理" || state === "暂不可运行"
      ? knownReason || "请打开病历查看处理情况。" : null;
    return { row, pending, shownVersion, state, reason, emptySource };
  });
  const showRecordStatus = current.some(({ state }) => state !== "可运行检查");
  function changeQuery(value: string) {
    setQuery(value);
    const qref = value ? filters.qref || crypto.randomUUID() : "";
    try {
      if (qref) sessionStorage.setItem(`patient-record-search:${qref}`, value);
      else if (filters.qref) sessionStorage.removeItem(`patient-record-search:${filters.qref}`);
    } catch {
      /* search still works in this tab */
    }
    update({ qref, page: 1 });
  }
  function href(row: Row) {
    const from = encodeURIComponent(recordFilterUrl(filters));
    return row.kind === "encounter"
      ? `/patient-records/${row.encounter.encounter_id}?from=${from}`
      : row.version.encounter_id
        ? `/patient-records/${row.version.resolved_encounter_id || row.version.encounter_id}?version=${row.version.version_id}&from=${from}`
        : `/patient-records/uploads/${row.version.version_id}?from=${from}`;
  }
  const target = actionRow;
  const isWhole = target?.kind === "encounter";
  const count = isWhole ? target.encounter.active_version_count : 1;
  const wholeVoidDescription =
    `将作废当前共 ${count} 个有效上传版本，并从默认列表隐藏。` +
    "原件和处理结果保留，可在“已作废”中恢复。";
  return (
    <>
      <Header breadcrumbs={[{ label: "病历" }]} />
      <Main className="max-w-none space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold">病历中心</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              查看自己和本科室同事上传的病历；管理员可以查看全部。
            </p>
          </div>
          {canWrite && tab === "mine" ? (
            <Button
              onClick={() =>
                router.push(
                  `/patient-records/uploads/new?from=${encodeURIComponent(recordFilterUrl(filters))}`,
                )
              }
            >
              上传病历
            </Button>
          ) : null}
        </div>
        <Tabs value={tab} onValueChange={(value) => router.push(recordFilterUrl({
          ...filters, tab: value === "his" ? "his" : undefined,
        }))} className="space-y-5">
          <TabsList className="self-start">
            <TabsTrigger value="mine">可查看病历</TabsTrigger>
            {canWrite ? <TabsTrigger value="his">院内病案</TabsTrigger> : null}
          </TabsList>
          {tab === "his" ? <TabsContent value="his">
            <HisSourceList from={recordFilterUrl(filters)} page={filters.hisPage ?? 1}
              onPageChange={(hisPage) => update({ hisPage })} />
          </TabsContent> : null}
          <TabsContent value="mine" className="space-y-5">
        <div className="flex flex-wrap gap-3 rounded-lg border border-border bg-card p-4">
          <label className="min-w-56 flex-1 text-sm">
            搜索病案号、就诊号、科室或诊断
            <Input
              className="mt-1"
              value={query}
              onChange={(event) => changeQuery(event.target.value)}
              placeholder="在当前可见病历中查找"
            />
          </label>
          <label className="text-sm">
            身份状态
            <select
              className="mt-1 block h-10 rounded-md border border-input bg-background px-3"
              value={filters.processing}
              onChange={(event) =>
                update({ processing: event.target.value as RecordFilters["processing"], page: 1 })
              }
            >
              <option value="all">全部</option>
              <option value="pending">待确认身份</option>
              <option value="received">身份已确认</option>
            </select>
          </label>
          <label className="text-sm">
            记录
            <select
              className="mt-1 block h-10 rounded-md border border-input bg-background px-3"
              value={filters.status}
              onChange={(event) =>
                update({ status: event.target.value as RecordFilters["status"], page: 1 })
              }
            >
              <option value="active">有效</option>
              <option value="voided">显示已作废</option>
            </select>
          </label>
          {isAdmin ? (
            <label className="text-sm">
              上传人账号
              <Input
                className="mt-1"
                value={uploaderDraft}
                onChange={(event) => setUploaderDraft(event.target.value)}
                placeholder="输入账号编号"
              />
            </label>
          ) : null}
        </div>
        {canWrite && !loading && !error && filters.status === "active" && batchResources.length > 0
          ? <BatchRecordLaunch resources={batchResources} onClear={() => setBatchResources([])} /> : null}
        {error ? (
          <div role="alert" className="rounded-md border border-destructive p-4 text-sm">
            {error}{" "}
            <Button variant="outline" onClick={() => setRevision((value) => value + 1)}>
              重试
            </Button>
          </div>
        ) : null}
        {loading ? (
          <p role="status" className="text-sm text-muted-foreground">
            正在读取病历列表…
          </p>
        ) : null}
        {!loading && !error && current.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border p-12 text-center">
            <p>
              {visible.length === 0 && rows.length > 0
                ? "没有符合当前条件的病历。"
                : canWrite
                  ? "还没有可查看的病历。请先到院内病案读入这次就诊。"
                  : "还没有可查看的病历。"}
            </p>
            {canWrite && rows.length === 0 && filters.status === "active" ? (
              <div className="mt-4 flex justify-center gap-3">
                <Button onClick={() => update({ tab: "his" })}>去院内病案</Button>
                <Button variant="outline" onClick={() => router.push("/patient-records/uploads/new")}>上传病历 PDF</Button>
              </div>
            ) : null}
          </div>
        ) : null}
        {!loading && current.length > 0 ? (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  {canWrite ? <TableHead>选择</TableHead> : null}
                  <TableHead>病历</TableHead>
                  <TableHead>就诊概要</TableHead>
                  {showRecordStatus && <TableHead>病历状态</TableHead>}
                  <TableHead className="w-80">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {current.map(({ row, pending, shownVersion, state, reason, emptySource }) => {
                  const id =
                    row.kind === "encounter" ? row.encounter.encounter_id : row.version.version_id;
                  const record = row.kind === "encounter" ? row.encounter : row.version;
                  const canManage = canManagePatientRecord(user, record);
                  const sourceTime = shownVersion?.read_at || shownVersion?.created_at;
                  const timestamp = sourceTime ? new Date(sourceTime) : null;
                  return (
                    <TableRow key={`${row.kind}:${id}`}>
                      {canWrite ? <TableCell><input type="checkbox" aria-label={`选择病历 ${rowName(row)}`}
                        checked={batchResources.some((v) => v.encounter_id === id)}
                        disabled={filters.status !== 'active' || row.kind !== 'encounter' || !readyVersionIds.has(row.encounter.default_readable_version_id || '') ||
                          (batchResources.length >= BATCH_OBJECT_MAX && !batchResources.some((v) => v.encounter_id === id))}
                        onChange={() => {
                          if (row.kind !== 'encounter' || !row.encounter.default_readable_version_id) return;
                          setBatchResources((prev) => prev.some((v) => v.encounter_id === id) ? prev.filter((v) => v.encounter_id !== id)
                            : [...prev, { encounter_id: id, version_id: row.encounter.default_readable_version_id! }]);
                        }} /></TableCell> : null}
                      <TableCell className="font-medium">
                        <div>{rowName(row)}</div>
                        {timestamp && !Number.isNaN(timestamp.getTime()) && <div className="text-xs font-normal text-muted-foreground">
                          {shownVersion?.source_kind === "mda_medcase" ? "读入" : "上传"} · {recordTimestamp.format(timestamp)}
                        </div>}
                        {record.uploaded_by !== userId ? (
                          <div className="text-xs font-normal text-muted-foreground">上传人：{record.uploader_name || "未填写姓名"}</div>
                        ) : null}
                      </TableCell>
                      <TableCell className="max-w-md break-words">
                        <RecordVisitSummary summary={row.kind === "encounter" ? row.encounter.visit_summary : row.version.visit_summary} />
                      </TableCell>
                      {showRecordStatus && <TableCell>
                        <span>{state}</span>
                        {reason ? <p className="text-xs text-muted-foreground">{reason}</p> : null}
                      </TableCell>}
                      <TableCell>
                        <div className="flex items-center gap-1">
                          <Button variant="link" size="sm" onClick={() => router.push(href(row))}>
                            {pending && filters.status === "active"
                              ? canManage
                                ? "去确认"
                                : "查看原件"
                              : "查看"}
                          </Button>
                          <RecordAskEntry
                            key={`ask-${row.kind === "encounter" ? row.encounter.default_readable_version_id : row.version.version_id}`}
                            encounterId={row.kind === "encounter" ? row.encounter.resolved_encounter_id || row.encounter.encounter_id
                              : row.version.resolved_encounter_id || row.version.encounter_id}
                            versionId={row.kind === "encounter" ? row.encounter.default_readable_version_id : row.version.version_id}
                            unavailableReason={filters.status === "voided" ? "这个版本已作废，请恢复后再提问。"
                              : emptySource ? EMPTY_HIS_MESSAGE : undefined}
                            showUnavailableReason={!emptySource}
                          />
                          {canManage ? (
                            <DropdownMenu modal={false}>
                              <DropdownMenuTrigger asChild>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  aria-label={`更多操作：${rowName(row)}`}
                                  onClick={(event) => {
                                    actionTrigger.current = event.currentTarget;
                                  }}
                                >
                                  更多
                                </Button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="end">
                                <DropdownMenuItem
                                  onSelect={() => {
                                    setActionRow(row);
                                    setAction(filters.status === "voided" ? "restore" : "void");
                                  }}
                                >
                                  {filters.status === "voided" ? "恢复" : "作废"}
                                </DropdownMenuItem>
                              </DropdownMenuContent>
                            </DropdownMenu>
                          ) : null}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            <div className="flex items-center justify-end gap-3 text-sm">
              <span>
                共 {visible.length} 条 · 第 {page} / {pageCount} 页
              </span>
              <Button
                variant="outline"
                disabled={page <= 1}
                onClick={() => update({ page: page - 1 })}
              >
                上一页
              </Button>
              <Button
                variant="outline"
                disabled={page >= pageCount}
                onClick={() => update({ page: page + 1 })}
              >
                下一页
              </Button>
            </div>
          </>
        ) : null}
          </TabsContent>
        </Tabs>
      </Main>
      {target ? (
        <RecordActionDialog
          open={Boolean(target)}
          onOpenChange={(open) => {
            if (!open) setActionRow(null);
          }}
          returnFocus={actionTrigger.current}
          title={action === "void" ? "作废这份病历？" : "恢复这份病历？"}
          description={
            action === "void"
              ? count === 1
                ? ONLY_ACTIVE_VERSION_VOID_DESCRIPTION
                : isWhole
                  ? wholeVoidDescription
                  : `仅作废当前上传版本。原件和处理结果保留，可在“已作废”中恢复。`
              : `仅恢复当前上传版本；同一次就诊的其他作废版本不会自动恢复。`
          }
          action={action === "void" ? "确认作废" : "确认恢复"}
          canConfirm={target.kind === "encounter"
            ? target.encounter.active_version_count > 0
            : target.version.status === (action === "void" ? "active" : "voided")}
          onConflict={async () => {
            if (target.kind === "encounter") {
              setActionRow({ kind: "encounter", encounter: await getPatientRecordEncounter(target.encounter.encounter_id) });
            } else {
              const current = await getPatientRecordVersion(target.version.version_id);
              setActionRow({ ...target, version: current });
            }
            setRevision((value) => value + 1);
          }}
          onConfirm={async () => {
            if (target.kind === "encounter")
              await voidPatientRecordEncounter(
                target.encounter.encounter_id,
                target.encounter.revision,
              );
            else
              await changePatientRecordVersionStatus(
                target.version.version_id,
                action,
                target.version.revision,
              );
            setRevision((value) => value + 1);
          }}
        />
      ) : null}
    </>
  );
}
