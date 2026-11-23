"use client";
import { patientRecordReadTime } from "@/lib/patient-records";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { SnapshotIdentityOriginal } from "@/components/patient-records/SnapshotIdentityOriginal";
import { RecordReader } from "@/components/patient-records/RecordReader";
import { RecordStatusBanner } from "@/components/patient-records/RecordStatusBanner";
import { RecordProgress } from "@/components/patient-records/RecordProgress";
import { RecordActionDialog } from "@/components/patient-records/RecordActionDialog";
import {
  changePatientRecordVersionStatus,
  confirmPatientRecordIdentity,
  getPatientRecordEncounter,
  getPatientRecordIdentity,
  getPatientRecordVersion,
  matchPatientRecordIdentity,
  uploadPatientRecord,
  type PatientRecordEncounter,
  type PatientRecordIdentityState,
  type PatientRecordMatch,
  type PatientRecordVersion,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  BASIS_TEXT,
  FIELD_LABEL,
  NUMBER_FIELDS,
  buildIdentityValues,
  canWritePatientRecords,
  canManagePatientRecord,
  groupedCandidates,
  initialCandidateSelection,
  modificationBasis,
  needsModificationBasis,
  patientRecordDisplay,
  patientRecordError,
  safeListReturn,
  type BasisChoice,
  type IdentityCandidate,
  type IdentityField,
  type IdentityValue,
} from "@/lib/patient-records";

const ADDABLE: IdentityField[] = [
  "medical_record_no",
  "inpatient_no",
  "admission_count",
  "outpatient_no",
  "national_id",
  "manual_no",
];
const MATCH_LABEL: Record<string, string> = {
  "medical_record_no+admission_count": "病案号和住院次数相同",
  "medical_record_no+admission_date": "病案号和入院日期相同",
  inpatient_no: "住院号相同",
  manual_no: "其他号码相同",
  medical_record_no_only: "病案号相同，仍需核对是否为同一次住院",
};

function matchConflictText(match: PatientRecordMatch): string {
  if (!match.conflicts.length) return " · 未发现号码冲突";
  const fields = match.conflicts
    .map((field) => FIELD_LABEL[field as IdentityField] ?? "是否为同一次住院")
    .join("、");
  return ` · 需要核对：${fields}`;
}

export default function PatientRecordUploadPage() {
  const { uploadId } = useParams<{ uploadId: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const from = safeListReturn(params.get("from"));
  const page = Math.max(1, Number(params.get("page")) || 1);
  const { user } = useAuth();
  const canWrite = canWritePatientRecords(user);
  const [version, setVersion] = useState<PatientRecordVersion | null>(null);
  const canManage = canManagePatientRecord(user, version);
  const [identity, setIdentity] = useState<PatientRecordIdentityState | null>(null);
  const [selection, setSelection] = useState<Record<string, string>>({});
  const touched = useRef(new Set<string>());
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<Record<string, boolean>>({});
  const [manual, setManual] = useState<IdentityValue[]>([]);
  const [extra, setExtra] = useState<Record<string, string>>({});
  const [addType, setAddType] = useState<IdentityField>("medical_record_no");
  const [addValue, setAddValue] = useState("");
  const [manualExpanded, setManualExpanded] = useState(false);
  const [basis, setBasis] = useState<BasisChoice>("");
  const [otherBasis, setOtherBasis] = useState("");
  const [mode, setMode] = useState<"new" | "append">("new");
  const [matches, setMatches] = useState<
    { match: PatientRecordMatch; encounter: PatientRecordEncounter }[]
  >([]);
  const [matchLoading, setMatchLoading] = useState(false);
  const [selectedEncounter, setSelectedEncounter] = useState("");
  const [highlight, setHighlight] = useState<IdentityCandidate | null>(null);
  const [progress, setProgress] = useState<{ sent: number; total: number } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [saving, setSaving] = useState(false);
  const [identityCheckOpen, setIdentityCheckOpen] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(uploadId !== "new");
  const [loadNonce, setLoadNonce] = useState(0);
  const [voidOpen, setVoidOpen] = useState(false);
  const actionTrigger = useRef<HTMLElement | null>(null);
  const uploadAbort = useRef<(() => void) | null>(null);
  const query = params.toString();
  const setPage = useCallback(
    (next: number) => {
      const search = new URLSearchParams(query);
      search.set("page", String(next));
      router.replace(`/patient-records/uploads/${encodeURIComponent(uploadId)}?${search}`);
    },
    [query, router, uploadId],
  );
  useEffect(() => {
    if (uploadId === "new" || !user) return;
    let active = true;
    setLoading(true);
    setError("");
    void getPatientRecordVersion(uploadId).then(async (record) => [record,
      canManagePatientRecord(user, record) ? await getPatientRecordIdentity(uploadId) : record.identity_candidates ?? null,
    ] as const)
      .then(([record, state]) => {
        if (!active) return;
        if (record.encounter_id) {
          router.replace(
            `/patient-records/${record.encounter_id}?version=${record.version_id}&from=${encodeURIComponent(from)}`,
          );
          return;
        }
        setVersion(record);
        setIdentity(state);
        setSelection(initialCandidateSelection(state?.candidates ?? []));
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
  }, [uploadId, user, router, from, loadNonce]);
  useEffect(() => {
    if (!canManage || !version || (identity?.status && !["not_started", "running"].includes(identity.status)))
      return;
    let active = true;
    const timer = window.setInterval(() => {
      void getPatientRecordIdentity(version.version_id)
        .then((state) => {
          if (!active) return;
          setIdentity(state);
          const defaults = initialCandidateSelection(state?.candidates ?? []);
          setSelection((previous) => {
            const next = { ...previous };
            for (const [field, id] of Object.entries(defaults))
              if (!touched.current.has(field)) next[field] = id;
            for (const field of Object.keys(next))
              if (!touched.current.has(field) && !(field in defaults)) delete next[field];
            return next;
          });
        })
        .catch((reason) => {
          if (active)
            setError(
              `号码识别状态暂时无法更新：${patientRecordError(reason)}。仍可查看原件或手工添加。`,
            );
        });
    }, 2500);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [canManage, version, identity?.status]);
  useEffect(
    () => () => {
      uploadAbort.current?.();
    },
    [],
  );
  const candidates = identity?.candidates ?? [];
  const hasNumberCandidates = candidates.some((candidate) =>
    NUMBER_FIELDS.includes(candidate.field),
  );
  const showManualForm =
    !hasNumberCandidates || manualExpanded || Boolean(addValue) || manual.length > 0;
  const groups = useMemo(() => groupedCandidates(candidates), [candidates]);
  const values = useMemo(
    () =>
      buildIdentityValues(candidates, selection, edits, [
        ...manual,
        ...Object.entries(extra)
          .filter(([, value]) => value.trim())
          .map(([field, value]) => ({ field: field as IdentityField, value })),
      ]),
    [candidates, selection, edits, manual, extra],
  );
  const modified = needsModificationBasis(candidates, values);
  const basisText = modificationBasis(basis, otherBasis);
  const selectedMatch = matches.find(({ match }) => match.encounter_id === selectedEncounter)?.match;
  const selectableMatch = selectedMatch && selectedMatch.conflicts.length === 0 &&
    selectedMatch.matched_by !== "medical_record_no_only";
  const canSubmit = Boolean(
    version &&
      canManage &&
      version.status === "active" &&
      values.some((value) => NUMBER_FIELDS.includes(value.field)) &&
      (!modified || basisText) &&
      (mode === "new" || selectableMatch),
  );
  useEffect(() => {
    if (
      mode !== "append" ||
      !canManage || !version ||
      !values.some((value) => NUMBER_FIELDS.includes(value.field)) ||
      (modified && !basisText)
    ) {
      setMatches([]);
      setSelectedEncounter("");
      return;
    }
    let active = true;
    setMatchLoading(true);
    setError("");
    const timer = window.setTimeout(() => {
      void matchPatientRecordIdentity(version.version_id, {
        revision: version.revision,
        action: "append",
        values,
        modification_basis: basisText,
      })
        .then(async (result) => {
          const details = await Promise.all(
            result.items.map(async (match) => ({
              match,
              encounter: await getPatientRecordEncounter(match.encounter_id),
            })),
          );
          if (active) {
            setMatches(details);
            setMatchLoading(false);
            setSelectedEncounter((old) => details.some(({ match }) =>
              match.encounter_id === old && match.conflicts.length === 0 &&
              match.matched_by !== "medical_record_no_only") ? old : "");
          }
        })
        .catch((reason) => {
          if (active) {
            setError(patientRecordError(reason));
            setMatchLoading(false);
          }
        });
    }, 300);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [canManage, mode, version, JSON.stringify(values), modified, basisText]);
  function upload(file?: File) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setError("请选择 PDF 文件");
      return;
    }
    setError("");
    setUploading(true);
    setProgress({ sent: 0, total: file.size });
    const task = uploadPatientRecord(file, (sent, total) => setProgress({ sent, total }));
    uploadAbort.current = task.abort;
    void task.promise
      .then((record) => {
        uploadAbort.current = null;
        router.replace(
          `/patient-records/uploads/${record.version_id}?from=${encodeURIComponent(from)}`,
        );
      })
      .catch((reason) => {
        setError(patientRecordError(reason));
      })
      .finally(() => setUploading(false));
  }
  function confirm() {
    if (!version || !canSubmit) return;
    // An in-app dialog, not window.confirm: consistent styling, focus handling and
    // automation (native dialogs are dismissed by headless browsers).
    if (mode === "append" && selectedMatch?.warnings?.some((warning) =>
      warning === "hospital_unconfirmed" || warning === "admission_count_missing")) {
      setIdentityCheckOpen(true);
      return;
    }
    void submitIdentity();
  }
  async function submitIdentity() {
    if (!version || !canSubmit) return;
    const target = selectedMatch;
    setIdentityCheckOpen(false);
    setSaving(true);
    setError("");
    try {
      const saved = await confirmPatientRecordIdentity(version.version_id, {
        revision: version.revision,
        action: mode,
        values,
        modification_basis: basisText,
        ...(mode === "append" && target
          ? { encounter_id: target.encounter_id, encounter_revision: target.revision }
          : {}),
      });
      router.replace(
        `/patient-records/${saved.encounter_id}?version=${saved.version_id}&from=${encodeURIComponent(from)}`,
      );
    } catch (reason) {
      setError(patientRecordError(reason));
    } finally {
      setSaving(false);
    }
  }
  const displayedFields: IdentityField[] = [
    "hospital",
    "source",
    "medical_record_no",
    "inpatient_no",
    "admission_count",
    "outpatient_no",
    "national_id",
    "manual_no",
    "admission_date",
  ];
  const name =
    groups
      .get("name")
      ?.map((item) => item.value)
      .join(" / ") || "尚未识别";
  return (
    <>
      <Header breadcrumbs={[{ label: "病历", href: from }, { label: version?.source_kind === "mda_medcase" ? "读入与确认" : "上传与确认" }]} />
      <Main className="max-w-none space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold">{version?.source_kind === "mda_medcase" ? "读入与确认" : "上传与确认"}</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {version?.source_kind === "mda_medcase" ? "院内病案已读入。请核对原始字段并确认是哪次就诊。" : "一次就诊上传一份完整 PDF。确认号码后可随时查看全部原页。"}
            </p>
          </div>
          <Button variant="outline" onClick={() => router.push(from)}>
            返回列表
          </Button>
        </div>
        {error ? (
          <div role="alert" className="rounded-md border border-destructive p-3 text-sm">
            {error}{" "}
            {uploadId !== "new" && !version ? (
              <Button variant="outline" onClick={() => setLoadNonce((value) => value + 1)}>
                重试
              </Button>
            ) : null}
          </div>
        ) : null}
        {uploadId === "new" ? (
          canWrite ? (
            <div
              className={`rounded-lg border-2 border-dashed p-10 text-center ${dragging ? "border-primary bg-primary/5" : "border-border"}`}
              onDragOver={(event) => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                upload(event.dataTransfer.files[0]);
              }}
            >
              <p>拖入 PDF，或选择文件</p>
              <label className="mt-4 inline-block cursor-pointer rounded-md border border-input px-4 py-2 text-sm focus-within:ring-2 focus-within:ring-ring">
                选择 PDF
                <input
                  aria-label="选择 PDF"
                  type="file"
                  accept=".pdf,application/pdf"
                  className="sr-only"
                  disabled={uploading}
                  onChange={(event) => upload(event.target.files?.[0])}
                />
              </label>
              {progress ? (
                <p role="status" className="mt-4 text-sm">
                  {uploading ? "正在上传" : "已发送"}：{(progress.sent / 1048576).toFixed(1)} /{" "}
                  {(progress.total / 1048576).toFixed(1)} MB ·{" "}
                  {progress.total ? Math.round((progress.sent / progress.total) * 100) : 0}%
                  {progress.sent === progress.total && uploading ? "，正在保存原件…" : ""}
                </p>
              ) : null}
            </div>
          ) : (
            <p role="alert">当前账号只有查看权限，不能上传病历。</p>
          )
        ) : null}
        {loading ? <p role="status">正在读取上传记录…</p> : null}
        {version ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <p>
                {version.source_kind === "mda_medcase" ? "院内病案原件" : version.original_name} · {version.source_kind === "mda_medcase" ? `读取时间：${patientRecordReadTime(version.read_at)}` : `${version.page_count ?? "?"} 页`} ·{" "}
                {version.status === "voided" ? "已作废" : "已接收"}
              </p>
              {canManage && version.status === "active" ? (
                <Button
                  variant="outline"
                  onClick={(event) => {
                    actionTrigger.current = event.currentTarget;
                    setVoidOpen(true);
                  }}
                >
                  {version.source_kind === "mda_medcase" ? "作废这次读入" : "作废这次上传"}
                </Button>
              ) : canManage && version.status === "voided" ? (
                <Button
                  variant="outline"
                  onClick={(event) => {
                    actionTrigger.current = event.currentTarget;
                    setVoidOpen(true);
                  }}
                >
                  {version.source_kind === "mda_medcase" ? "恢复这次读入" : "恢复这次上传"}
                </Button>
              ) : null}
            </div>
            <RecordStatusBanner version={version} identity={identity} />
            <RecordProgress
              versionId={version.version_id}
              canRetry={canManage && version.status === "active"}
              onPage={setPage}
            />
            <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(340px,0.85fr)_minmax(0,1.15fr)]">
              <section className="min-w-0 space-y-5 rounded-lg border border-border bg-card p-4">
                <h2 className="text-lg font-semibold">确认是哪次就诊</h2>
                <p className="text-sm">
                  姓名：{name} <span className="text-muted-foreground">（仅供核对）</span>
                </p>
                {displayedFields.map((field) => {
                  const group = groups.get(field) ?? [];
                  if (!group.length) return null;
                  const current = group.find((item) => item.candidate_id === selection[field]);
                  const conflict = new Set(group.map((item) => item.value)).size > 1;
                  return (
                    <fieldset key={field} className="rounded-md border border-border p-3">
                      <legend className="px-1 text-sm font-medium">
                        {FIELD_LABEL[field]}
                        {conflict ? " · 请选一个" : ""}
                      </legend>
                      <div className="flex flex-wrap gap-2">
                        {group.map((candidate) => (
                          <label
                            key={candidate.candidate_id}
                            className="flex items-start gap-2 rounded border border-border p-2 text-sm"
                          >
                            <input
                              type="radio"
                              name={`candidate-${field}`}
                              checked={selection[field] === candidate.candidate_id}
                              disabled={!canManage || version.status === "voided"}
                              onChange={() => {
                                touched.current.add(field);
                                setSelection((old) => ({
                                  ...old,
                                  [field]: candidate.candidate_id,
                                }));
                                setEdits((old) => {
                                  const next = { ...old };
                                  delete next[field];
                                  return next;
                                });
                              }}
                            />
                            <span>
                              {candidate.value}{" "}
                              <button
                                type="button"
                                className="block text-primary underline"
                                onClick={() => {
                                  setHighlight(candidate);
                                  if (candidate.page_no !== null) setPage(candidate.page_no);
                                }}
                              >
                                {candidate.locator ? "查看原始字段" : `第 ${candidate.page_no} 页 · 查看原文`}
                              </button>
                            </span>
                          </label>
                        ))}
                      </div>
                      {current && field !== "name" && canManage && version.status === "active" ? (
                        editing[field] ? (
                          <label className="mt-2 block text-sm">
                            按原件更正{FIELD_LABEL[field]}
                            <Input
                              className="mt-1"
                              value={edits[field] ?? current.value}
                              onChange={(event) =>
                                setEdits((old) => ({ ...old, [field]: event.target.value }))
                              }
                            />
                          </label>
                        ) : (
                          <Button
                            variant="ghost"
                            size="sm"
                            className="mt-1"
                            onClick={() => setEditing((old) => ({ ...old, [field]: true }))}
                          >
                            修改候选值
                          </Button>
                        )
                      ) : null}
                    </fieldset>
                  );
                })}
                {identity && ["not_started", "running"].includes(identity.status) ? (
                  <p role="status" className="text-sm">
                    正在查找病案号等信息，可以先查看原件
                  </p>
                ) : null}
                {identity?.status === "not_found" || identity?.status === "failed" ? (
                  <p className="text-sm">未识别到号码，可以手工添加。</p>
                ) : null}
                {canManage && version.status === "active" ? (
                  <>
                    {!showManualForm ? (
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() => setManualExpanded(true)}
                      >
                        + 添加其他号码
                      </Button>
                    ) : (
                      <fieldset
                        className="space-y-2 rounded-md border border-border p-3"
                        onFocusCapture={() => setManualExpanded(true)}
                      >
                        <legend className="px-1 text-sm font-medium">添加其他号码</legend>
                        <label className="block text-sm">
                          号码类型
                          <select
                            className="mt-1 block h-10 w-full rounded-md border border-input bg-background px-3"
                            value={addType}
                            onChange={(event) => setAddType(event.target.value as IdentityField)}
                          >
                            {ADDABLE.map((field) => (
                              <option key={field} value={field}>
                                {FIELD_LABEL[field]}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="block text-sm">
                          号码
                          <Input
                            className="mt-1"
                            value={addValue}
                            onChange={(event) => setAddValue(event.target.value)}
                          />
                        </label>
                        <Button
                          type="button"
                          variant="outline"
                          disabled={!addValue.trim()}
                          onClick={() => {
                            setManual((old) => [
                              ...old,
                              { field: addType, value: addValue.trim() },
                            ]);
                            setAddValue("");
                          }}
                        >
                          添加号码
                        </Button>
                        {manual.map((item, index) => (
                          <div key={index} className="flex items-center justify-between text-sm">
                            <span>
                              {FIELD_LABEL[item.field]}：{item.value}（手工确认）
                            </span>
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setManual((old) => old.filter((_, i) => i !== index))}
                            >
                              移除
                            </Button>
                          </div>
                        ))}
                      </fieldset>
                    )}
                    <div className="grid gap-2 sm:grid-cols-2">
                      {(["hospital", "source"] as IdentityField[])
                        .filter((field) => !groups.has(field))
                        .map((field) => (
                          <label key={field} className="text-sm">
                            补充{FIELD_LABEL[field]}
                            <Input
                              className="mt-1"
                              placeholder="按原件填写，可留空"
                              value={extra[field] ?? ""}
                              onChange={(event) =>
                                setExtra((old) => ({ ...old, [field]: event.target.value }))
                              }
                            />
                          </label>
                        ))}
                    </div>
                    {modified ? (
                      <fieldset className="space-y-2 rounded-md border border-border p-3">
                        <legend className="px-1 text-sm font-medium">修改依据</legend>
                        <p className="text-xs text-muted-foreground">
                          手工添加或更正候选值时，请选择依据。
                        </p>
                        {(["correction", "supplement", "other"] as BasisChoice[]).map((choice) => (
                          <label key={choice} className="flex items-center gap-2 text-sm">
                            <input
                              type="radio"
                              name="basis"
                              checked={basis === choice}
                              onChange={() => setBasis(choice)}
                            />
                            {choice === "other"
                              ? "其他（请说明）"
                              : BASIS_TEXT[choice as "correction" | "supplement"]}
                          </label>
                        ))}
                        {basis === "other" ? (
                          <label className="block text-sm">
                            说明
                            <Input
                              className="mt-1"
                              value={otherBasis}
                              onChange={(event) => setOtherBasis(event.target.value)}
                            />
                          </label>
                        ) : null}
                      </fieldset>
                    ) : null}
                    <fieldset className="space-y-2">
                      <legend className="text-sm font-medium">保存方式</legend>
                      <label className="flex gap-2 text-sm">
                        <input
                          type="radio"
                          name="save-mode"
                          checked={mode === "new"}
                          onChange={() => setMode("new")}
                        />
                        新建一次就诊
                      </label>
                      <label className="flex gap-2 text-sm">
                        <input
                          type="radio"
                          name="save-mode"
                          checked={mode === "append"}
                          onChange={() => setMode("append")}
                        />
                        保存为已有就诊的新版本
                      </label>
                    </fieldset>
                    {mode === "append" ? (
                      <div className="space-y-2 rounded-md border border-border p-3 text-sm">
                        <h3 className="font-medium">核对已有就诊（仅同一上传人）</h3>
                        {matchLoading ? <p>正在查找…</p> : null}
                        {!matchLoading && matches.length === 0 ? (
                          <p>没有找到可追加的就诊。请补充医院和号码，或选择新建一次就诊。</p>
                        ) : null}
                        {matches.map(({ match, encounter }) => (
                          <label
                            key={match.encounter_id}
                            className="flex gap-2 rounded border border-border p-2"
                          >
                            <input
                              type="radio"
                              name="encounter-match"
                              checked={selectedEncounter === match.encounter_id}
                              disabled={match.conflicts.length > 0 || match.matched_by === "medical_record_no_only"}
                              onChange={() => setSelectedEncounter(match.encounter_id)}
                            />
                            <span>
                              {patientRecordDisplay(encounter).title} · 已有{" "}
                              {encounter.version_count} 版<br />
                              匹配依据：{MATCH_LABEL[match.matched_by] ?? "号码相同"}
                              {matchConflictText(match)}
                              {match.warnings?.includes("hospital_unconfirmed") ? (
                                <> · 医院未确认，请核对</>
                              ) : null}
                              {match.warnings?.includes("admission_count_missing") ? (
                                <> · 没有住院次数，按入院日期匹配，请核对</>
                              ) : null}
                              {match.conflicts.length > 0 ? <> · 当前不能追加</> : null}
                            </span>
                          </label>
                        ))}
                      </div>
                    ) : null}
                    {!values.some((value) => NUMBER_FIELDS.includes(value.field)) ? (
                      <p className="text-sm text-destructive">请至少确认或添加一个号码。</p>
                    ) : null}
                    {modified && !basisText ? (
                      <p className="text-sm text-destructive">
                        请选择修改依据；选择“其他”时请填写说明。
                      </p>
                    ) : null}
                    <div className="flex flex-wrap gap-2">
                      <Button variant="outline" onClick={() => router.push(from)}>
                        稍后确认
                      </Button>
                      <Button disabled={!canSubmit || saving} onClick={confirm}>
                        {saving ? "正在保存…" : "确认并进入病历"}
                      </Button>
                    </div>
                    <Dialog open={identityCheckOpen} onOpenChange={setIdentityCheckOpen}>
                      <DialogContent>
                        <DialogHeader>
                          <DialogTitle>请核对匹配依据</DialogTitle>
                          <DialogDescription>
                            请对照两份原件，确认是同一次就诊后再追加新版本。
                          </DialogDescription>
                        </DialogHeader>
                        <ul className="list-disc space-y-1 pl-5 text-sm">
                          {selectedMatch?.warnings?.includes("hospital_unconfirmed") ? (
                            <li>医院未确认，请核对</li>
                          ) : null}
                          {selectedMatch?.warnings?.includes("admission_count_missing") ? (
                            <li>没有住院次数，按入院日期匹配，请核对</li>
                          ) : null}
                        </ul>
                        <DialogFooter>
                          <Button variant="outline" onClick={() => setIdentityCheckOpen(false)}>返回核对</Button>
                          <Button onClick={() => void submitIdentity()}>是同一次就诊，追加新版本</Button>
                        </DialogFooter>
                      </DialogContent>
                    </Dialog>
                  </>
                ) : null}
              </section>
              <div className="min-w-0">
                <h2 className="mb-3 text-lg font-semibold">原件核对</h2>
                {version.source_kind === "mda_medcase" ? <SnapshotIdentityOriginal versionId={version.version_id} candidate={highlight} canReadRaw={user?.role === "admin"} /> : <RecordReader
                  versionId={version.version_id}
                  page={Math.min(page, version.page_count ?? 1)}
                  pageCount={version.page_count ?? 1}
                  onPage={setPage}
                  candidate={highlight}
                />}
              </div>
            </div>
          </>
        ) : null}
      </Main>
      {version ? (
        <RecordActionDialog
          open={voidOpen}
          onOpenChange={setVoidOpen}
          returnFocus={actionTrigger.current}
          title={version.status === "active" ? `作废这次${version.source_kind === "mda_medcase" ? "读入" : "上传"}？` : `恢复这次${version.source_kind === "mda_medcase" ? "读入" : "上传"}？`}
          description={
            version.status === "active"
              ? `仅作废这次${version.source_kind === "mda_medcase" ? "读入" : "上传"}，原件会保留，可在已作废列表中恢复。`
              : `仅恢复这次${version.source_kind === "mda_medcase" ? "读入" : "上传"}，之后仍需确认身份。`
          }
          action={version.status === "active" ? "确认作废" : "确认恢复"}
          onConfirm={async () => {
            const updated = await changePatientRecordVersionStatus(
              version.version_id,
              version.status === "active" ? "void" : "restore",
              version.revision,
            );
            setVersion(updated);
          }}
        />
      ) : null}
    </>
  );
}
