"use client";
import { useEffect, useRef, useState } from "react";
import { VocabularyImportExport } from "./VocabularyImportExport";
import { toast } from "sonner";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ApiRequestError,
  listVocabularyScopes,
  getVocabularyScope,
  listVocabularyCandidates,
  createVocabularyScope,
  renameVocabularyHospital,
  saveVocabularyDraft,
  reviewVocabularyCandidates,
  publishVocabularyScope,
  type VocabularyScope,
  type VocabularyDetail,
  type VocabularyCandidate,
  type VocabularyAlias,
} from "@/lib/api";

const conceptLabel = (concept: { concept_id: string; label: string }) =>
  (
    ({
      bid: "每日两次",
      qd: "每日一次",
      qid: "每日四次",
      q12h: "每12小时一次",
      q24h: "每24小时一次",
      q1h: "每1小时一次",
      q2h: "每2小时一次",
      q3h: "每3小时一次",
      q4h: "每4小时一次",
      q6h: "每6小时一次",
      q8h: "每8小时一次",
      qod: "隔日一次",
      qw: "每周一次",
      biw: "每周两次",
      hs: "睡前用药",
      st: "立即用药一次",
      qm: "早晨用药",
      qn: "夜间用药",
      prn: "需要时用药",
      preoperative: "术前用药",
      intraoperative: "术中用药",
    }) as Record<string, string>
  )[concept.concept_id] || concept.label;
const dimensionName = (dim: string) =>
  dim === "frequency"
    ? "用药频次"
    : dim === "route"
      ? "给药途径"
      : "待分清的用法";
const statusName: Record<string, string> = {
  pending: "待审核",
  draft: "已确认，未发布",
  published: "已发布",
  rejected: "已拒绝",
};
export function vocabularyError(error: unknown): string {
  if (error instanceof Error && error.message.includes("该医院名称已登记"))
    return "该医院名称已登记，请选择已有医院。";
  if (error instanceof ApiRequestError && error.status === 409)
    return "内容已被其他人修改，请刷新后重新核对。";
  const text = error instanceof Error ? error.message : "";
  if (text.includes("standard_meaning_protected"))
    return "这个写法已有标准含义，不能改成另一种用法。";
  if (text.includes("override_confirmation"))
    return "这个写法会改变公共词库的含义，请明确核对院内约定。";
  if (text.includes("alias_conflict"))
    return "同一写法对应了不同含义，请分开核对后再确认。";
  if (text.includes("target_invalid")) return "请选择与该写法同一类别的含义。";
  if (text.includes("hospital_required"))
    return "来源医院尚未明确，暂时不能收入医院词库。";
  if (error instanceof ApiRequestError && error.status === 403)
    return "您没有操作权限，请联系管理员。";
  if (error instanceof ApiRequestError && error.status === 404)
    return "来源已不可访问，请刷新列表。";
  return "操作未完成，请核对填写内容或刷新后重试。";
}

export function VocabularyWorkspace({ isAdmin }: { isAdmin: boolean }) {
  const [scopes, setScopes] = useState<VocabularyScope[]>([]);
  const [scopeId, setScopeId] = useState("");
  const [detail, setDetail] = useState<VocabularyDetail | null>(null);
  const [rows, setRows] = useState<VocabularyCandidate[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState("pending");
  const [selected, setSelected] = useState<string[]>([]);
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const [override, setOverride] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [hospitalDialog, setHospitalDialog] = useState<
    "create" | "edit" | null
  >(null);
  const [hospitalName, setHospitalName] = useState("");
  const [basis, setBasis] = useState("");
  const [aliasDialog, setAliasDialog] = useState(false);
  const [aliasIndex, setAliasIndex] = useState<number | null>(null);
  const [alias, setAlias] = useState<VocabularyAlias>({
    text: "",
    dimension: "frequency",
    concept_id: "",
    reason: "",
  });
  const [publishOpen, setPublishOpen] = useState(false);
  const requestVersion = useRef(0);

  useEffect(() => {
    let alive = true;
    listVocabularyScopes()
      .then(({ items }) => {
        if (!alive) return;
        setScopes(items);
        setScopeId(
          (current) =>
            current ||
            items.find((s) => s.kind === "hospital")?.scope_id ||
            "unknown-source",
        );
      })
      .catch((e) => {
        if (alive) {
          setError(vocabularyError(e));
          setLoading(false);
        }
      });
    return () => {
      alive = false;
    };
  }, [refresh]);
  useEffect(() => {
    const version = ++requestVersion.current;
    if (!scopeId) return;
    setLoading(true);
    setDetail(null);
    setRows([]);
    setSelected([]);
    setTarget("");
    setOverride(false);
    setReason("");
    setError("");
    setPublishOpen(false);
    setAliasDialog(false);
    setHospitalDialog(null);
    Promise.all([
      scopeId === "unknown-source"
        ? Promise.resolve(null)
        : getVocabularyScope(scopeId),
      listVocabularyCandidates(scopeId, status, offset),
    ])
      .then(([next, candidates]) => {
        if (version !== requestVersion.current) return;
        setDetail(next);
        setRows(candidates.items);
        setTotal(candidates.total);
      })
      .catch((e) => {
        if (version === requestVersion.current) setError(vocabularyError(e));
      })
      .finally(() => {
        if (version === requestVersion.current) setLoading(false);
      });
    return () => {
      requestVersion.current++;
    };
  }, [scopeId, status, offset, refresh]);

  async function act(operation: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError("");
    try {
      await operation();
      toast.success(message);
      setRefresh((v) => v + 1);
    } catch (e) {
      setError(vocabularyError(e));
      setPublishOpen(false);
    } finally {
      setBusy(false);
    }
  }
  const chosen = rows.filter((r) => selected.includes(r.candidate_id));
  const dims = new Set(chosen.map((r) => r.dimension));
  const chosenDimension = dims.size === 1 ? chosen[0]?.dimension : "";
  useEffect(() => {
    setTarget("");
    setOverride(false);
  }, [chosenDimension]);
  const confirmable =
    detail?.kind === "hospital" &&
    chosen.length > 0 &&
    dims.size === 1 &&
    !dims.has("unclassified");
  const name = (id?: string | null) =>
    (() => {
      const concept = detail?.concepts.find((c) => c.concept_id === id);
      return concept ? conceptLabel(concept) : "未收录";
    })();
  const disabled = busy || loading;
  async function decide(action: "confirm" | "reject" | "ambiguous") {
    await act(
      () =>
        reviewVocabularyCandidates({
          items: chosen.map((r) => ({
            candidate_id: r.candidate_id,
            revision: r.revision,
          })),
          action,
          reason,
          ...(action === "confirm" && detail
            ? {
                scope_id: scopeId,
                scope_revision: detail.revision,
                concept_id: target,
                override_public: override,
              }
            : {}),
        }),
      action === "confirm"
        ? "已收入草稿，发布后才生效。"
        : action === "reject"
          ? "已拒绝这些写法。"
          : "已标记为含义不清，保留待审核。",
    );
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        核对医院里的用药写法，确认它代表的含义。草稿发布后，使用这份医院词库的新任务才按新版识别；已有任务和结果保持原样。
      </p>
      {error && (
        <div role="alert" className="rounded-md border p-3 text-destructive">
          {error}{" "}
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => setRefresh((v) => v + 1)}
          >
            刷新
          </Button>
        </div>
      )}
      <PageSectionCard
        title="1. 选择来源医院"
        description="医院名称按病历中人工确认的名称对应，不使用上传人的单位。"
        contentClassName="p-4 space-y-3"
      >
        <Select
          value={scopeId}
          disabled={disabled}
          onValueChange={(value) => {
            setOffset(0);
            setScopeId(value);
          }}
        >
          <SelectTrigger aria-label="来源医院">
            <SelectValue placeholder="选择医院" />
          </SelectTrigger>
          <SelectContent>
            {scopes.map((s) => (
              <SelectItem key={s.scope_id} value={s.scope_id}>
                {s.kind === "public"
                  ? "公共基础词库（只读）"
                  : s.hospital_name_raw}
              </SelectItem>
            ))}
            <SelectItem value="unknown-source">来源医院不明</SelectItem>
          </SelectContent>
        </Select>
        {detail && (
          <p className="text-sm">
            {detail.active_release_id
              ? "当前医院词库已发布。"
              : "尚未发布医院词库，目前使用公共基础词库。"}
            {detail.approval_basis && ` 名称核对依据：${detail.approval_basis}`}
          </p>
        )}
        {detail && <VocabularyImportExport key={detail.scope_id + ":" + detail.revision} detail={detail} disabled={disabled} meaning={name} onSaved={() => setRefresh(v => v + 1)} />}
        {detail?.base_outdated && (
          <p className="text-sm">
            公共基础词库已有新版。本草稿仍沿用原来的基础版本，本次发布不会自动升级。
          </p>
        )}
        {isAdmin && (
          <div className="flex gap-2">
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => {
                setHospitalName("");
                setBasis("");
                setHospitalDialog("create");
              }}
            >
              登记医院名称
            </Button>
            {detail?.kind === "hospital" && (
              <Button
                variant="outline"
                disabled={disabled}
                onClick={() => {
                  setHospitalName(detail.hospital_name_raw || "");
                  setBasis(detail.approval_basis || "");
                  setHospitalDialog("edit");
                }}
              >
                修改名称对应
              </Button>
            )}
          </div>
        )}
      </PageSectionCard>
      <PageSectionCard
        title="2. 核对待审核写法"
        description="次数和出处只包含您有权查看的资料。相同医院、类别、原始写法合为一行。"
        contentClassName="p-4 space-y-3"
      >
        <Select
          value={status}
          disabled={disabled}
          onValueChange={(v) => {
            setStatus(v);
            setOffset(0);
          }}
        >
          <SelectTrigger aria-label="审核状态">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {Object.entries(statusName).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {loading ? (
          <p role="status">正在读取…</p>
        ) : rows.length === 0 ? (
          <p>暂无{statusName[status]}写法。</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>选择</TableHead>
                <TableHead>类别</TableHead>
                <TableHead>原始写法</TableHead>
                <TableHead>出现次数</TableHead>
                <TableHead>出处</TableHead>
                <TableHead>审核说明</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => (
                <TableRow key={r.candidate_id}>
                  <TableCell>
                    <input
                      type="checkbox"
                      aria-label={`选择${r.raw_text}`}
                      checked={selected.includes(r.candidate_id)}
                      disabled={disabled || r.status !== "pending"}
                      onChange={(e) =>
                        setSelected((v) =>
                          e.target.checked
                            ? [...v, r.candidate_id]
                            : v.filter((id) => id !== r.candidate_id),
                        )
                      }
                    />
                  </TableCell>
                  <TableCell>{dimensionName(r.dimension)}</TableCell>
                  <TableCell className="whitespace-pre-wrap">
                    {r.raw_text}
                  </TableCell>
                  <TableCell>{r.count}</TableCell>
                  <TableCell>
                    <details>
                      <summary>查看出处（{r.sources.length}处）</summary>
                      {r.sources.map((s, i) => (
                        <a
                          className="block text-primary underline"
                          key={i}
                          href={s.href}
                          target="_blank"
                          rel="noreferrer"
                        >
                          出处{i + 1}
                          {s.source_ref.page_no
                            ? ` · 第${s.source_ref.page_no}页`
                            : ""}
                          {s.source_ref.row_no != null
                            ? ` · 第${s.source_ref.row_no}行`
                            : ""}
                          {s.source_ref.sheet
                            ? ` · ${s.source_ref.sheet} ${s.source_ref.anchor || s.source_ref.coordinate || ""}`
                            : ""}
                        </a>
                      ))}
                    </details>
                  </TableCell>
                  <TableCell>
                    {r.decision === "ambiguous"
                      ? "含义不清，待进一步核对。"
                      : statusName[r.status]}{" "}
                    {r.reason}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {(rows.length > 0 || offset > 0) && <div className="flex gap-3 items-center">
          <Button
            variant="outline"
            disabled={disabled || offset === 0}
            onClick={() => setOffset((v) => Math.max(0, v - 50))}
          >
            上一页
          </Button>
          <span>
            共{total}项{total > 0 ? `，第${Math.floor(offset / 50) + 1}页` : ""}
          </span>
          <Button
            variant="outline"
            disabled={disabled || offset + 50 >= total}
            onClick={() => setOffset((v) => v + 50)}
          >
            下一页
          </Button>
          <Button
            variant="outline"
            disabled={disabled || status !== "pending" || rows.length === 0}
            onClick={() => setSelected(rows.map((r) => r.candidate_id))}
          >
            选择本页
          </Button>
          <Button
            variant="ghost"
            disabled={disabled || chosen.length === 0}
            onClick={() => setSelected([])}
          >
            清除选择
          </Button>
        </div>}
        {status === "pending" && chosen.length > 0 && (
          <div className="space-y-3 rounded-md border p-4">
            <p>
              已选{chosen.length}
              项。选中的写法必须是同一类别、同一种含义，才能批量确认。
            </p>
            {scopeId === "unknown-source" && (
              <p>
                来源医院未明确，暂时不能收入医院词库；请先核对病历来源。
              </p>
            )}
            {dims.has("unclassified") && (
              <p>这段用法尚未分清类别和位置，请先核对原文，暂不收录。</p>
            )}
            <Select
              value={target}
              disabled={disabled || !confirmable}
              onValueChange={setTarget}
            >
              <SelectTrigger aria-label="对应含义">
                <SelectValue placeholder="选择对应含义" />
              </SelectTrigger>
              <SelectContent>
                {detail?.concepts
                  .filter((c) => dims.has(c.dimension))
                  .map((c) => (
                    <SelectItem key={c.concept_id} value={c.concept_id}>
                      {conceptLabel(c)}
                      {c.broader_only ? "（仅大类，不能确定具体给药方式）" : ""}
                    </SelectItem>
                  ))}
              </SelectContent>
            </Select>
            <Textarea
              aria-label="审核理由"
              placeholder="说明核对依据或不能确认的原因，请勿填写患者姓名等信息。"
              value={reason}
              disabled={disabled}
              onChange={(e) => setReason(e.target.value)}
            />
            <label className="flex gap-2 text-sm">
              <input
                type="checkbox"
                checked={override}
                disabled={disabled}
                onChange={(e) => setOverride(e.target.checked)}
              />
              我已核对院内约定，允许覆盖含义不明确的公共写法（标准含义不能修改）
            </label>
            <div className="flex flex-wrap gap-2">
              <Button
                disabled={disabled || !confirmable || !target || !reason.trim()}
                onClick={() => decide("confirm")}
              >
                确认并收入草稿
              </Button>
              <Button
                variant="outline"
                disabled={disabled || !chosen.length || !reason.trim()}
                onClick={() => decide("reject")}
              >
                拒绝收录
              </Button>
              <Button
                variant="outline"
                disabled={disabled || !chosen.length || !reason.trim()}
                onClick={() => decide("ambiguous")}
              >
                标记含义不清
              </Button>
            </div>
          </div>
        )}
      </PageSectionCard>
      {detail?.kind === "hospital" && (
        <>
          <PageSectionCard
            title="3. 未发布的草稿"
            description="在这里增改或停用医院写法，保存草稿不会改变正在使用的版本。"
            contentClassName="p-4 space-y-3"
          >
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => {
                setAliasIndex(null);
                setAlias({
                  text: "",
                  dimension: "frequency",
                  concept_id: "",
                  reason: "",
                });
                setAliasDialog(true);
              }}
            >
              添加写法
            </Button>
            {detail.draft_json.aliases.length === 0 ? (
              <p>草稿还没有医院写法。</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>原始写法</TableHead>
                    <TableHead>对应含义</TableHead>
                    <TableHead>依据</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead>操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {detail.draft_json.aliases.map((a, i) => (
                    <TableRow key={`${a.dimension}-${a.text}`}>
                      <TableCell>{a.text}</TableCell>
                      <TableCell>{name(a.concept_id)}</TableCell>
                      <TableCell>{a.reason}</TableCell>
                      <TableCell>
                        {a.active === false
                          ? "已停用，发布后生效"
                          : "已收录到草稿"}
                      </TableCell>
                      <TableCell>
                        <Button
                          variant="ghost"
                          disabled={disabled}
                          onClick={() => {
                            setAliasIndex(i);
                            setAlias({ ...a });
                            setAliasDialog(true);
                          }}
                        >
                          修改
                        </Button>
                        <Button
                          variant="outline"
                          disabled={disabled}
                          onClick={() =>
                            act(
                              () =>
                                saveVocabularyDraft(scopeId, detail.revision, {
                                  ...detail.draft_json,
                                  aliases: detail.draft_json.aliases.map(
                                    (x, index) =>
                                      index === i
                                        ? { ...x, active: x.active === false }
                                        : x,
                                  ),
                                }),
                              "草稿已保存，发布后才生效。",
                            )
                          }
                        >
                          {a.active === false ? "恢复收录" : "停用"}
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </PageSectionCard>
          <PageSectionCard
            title="4. 本次发布会改变什么"
            description="逐项核对与当前版本的区别。首次发布与公共基础词库比较。"
            contentClassName="p-4 space-y-3"
          >
            {detail.diff.length === 0 ? (
              <p>词库内容与当前版本相同。再次发布不会创建重复版本。</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>写法</TableHead>
                    <TableHead>变化</TableHead>
                    <TableHead>原来的含义</TableHead>
                    <TableHead>发布后的含义</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {detail.diff.map((d, i) => (
                    <TableRow key={i}>
                      <TableCell>
                        {dimensionName(d.dimension)} · {d.text}
                      </TableCell>
                      <TableCell>
                        {d.change === "added"
                          ? "新增"
                          : d.change === "removed"
                            ? "停用"
                            : "修改"}
                      </TableCell>
                      <TableCell>
                        {name(d.before?.concept_id)}
                        {d.before?.reason && (
                          <p className="text-sm text-muted-foreground">
                            依据：{d.before.reason}
                          </p>
                        )}
                      </TableCell>
                      <TableCell>
                        {name(d.after?.concept_id)}
                        {d.after?.reason && (
                          <p className="text-sm text-muted-foreground">
                            依据：{d.after.reason}
                          </p>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            {isAdmin ? (
              <Button disabled={disabled} onClick={() => setPublishOpen(true)}>
                核对并发布
              </Button>
            ) : (
              <p>审核完成后，请管理员核对差异并发布。</p>
            )}
          </PageSectionCard>
        </>
      )}
      <Dialog
        open={hospitalDialog !== null}
        onOpenChange={(open) => {
          if (!busy && !open) setHospitalDialog(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {hospitalDialog === "edit" ? "修改医院名称对应" : "登记医院名称"}
            </DialogTitle>
            <DialogDescription>
              填写病历中已人工核对的完整医院名称及依据。相同名称不能登记两次。
            </DialogDescription>
          </DialogHeader>
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <Input
            aria-label="医院名称"
            value={hospitalName}
            onChange={(e) => setHospitalName(e.target.value)}
          />
          <Textarea
            aria-label="名称核对依据"
            value={basis}
            onChange={(e) => setBasis(e.target.value)}
          />
          <DialogFooter>
            <Button
              disabled={busy || !hospitalName.trim() || !basis.trim()}
              onClick={() =>
                act(async () => {
                  const saved =
                    hospitalDialog === "edit" && detail
                      ? await renameVocabularyHospital(
                          scopeId,
                          detail.revision,
                          hospitalName,
                          basis,
                        )
                      : await createVocabularyScope(hospitalName, basis);
                  setHospitalDialog(null);
                  setOffset(0);
                  setScopeId(saved.scope_id);
                }, "医院名称已保存。")
              }
            >
              保存名称对应
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog
        open={aliasDialog}
        onOpenChange={(open) => {
          if (!busy) setAliasDialog(open);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {aliasIndex === null ? "添加写法" : "修改写法"}
            </DialogTitle>
            <DialogDescription>
              只收录有依据的完整写法，不猜测频次或给药方式。
            </DialogDescription>
          </DialogHeader>
          {error && (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          )}
          <Input
            aria-label="原始写法"
            value={alias.text}
            onChange={(e) => setAlias((a) => ({ ...a, text: e.target.value }))}
          />
          <Select
            value={alias.dimension}
            onValueChange={(v) =>
              setAlias((a) => ({
                ...a,
                dimension: v as "frequency" | "route",
                concept_id: "",
              }))
            }
          >
            <SelectTrigger aria-label="写法类别">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="frequency">用药频次</SelectItem>
              <SelectItem value="route">给药途径</SelectItem>
            </SelectContent>
          </Select>
          <Select
            value={alias.concept_id}
            onValueChange={(v) => setAlias((a) => ({ ...a, concept_id: v }))}
          >
            <SelectTrigger aria-label="草稿对应含义">
              <SelectValue placeholder="选择含义" />
            </SelectTrigger>
            <SelectContent>
              {detail?.concepts
                .filter((c) => c.dimension === alias.dimension)
                .map((c) => (
                  <SelectItem key={c.concept_id} value={c.concept_id}>
                    {conceptLabel(c)}
                  </SelectItem>
                ))}
            </SelectContent>
          </Select>
          <Textarea
            aria-label="收录依据"
            value={alias.reason}
            onChange={(e) =>
              setAlias((a) => ({ ...a, reason: e.target.value }))
            }
          />
          <label className="flex gap-2 text-sm">
            <input
              type="checkbox"
              checked={alias.override_public || false}
              onChange={(e) =>
                setAlias((a) => ({ ...a, override_public: e.target.checked }))
              }
            />
            已核对院内约定，允许覆盖含义不明确的公共写法
          </label>
          <DialogFooter>
            <Button
              disabled={
                busy ||
                !alias.text.trim() ||
                !alias.concept_id ||
                !alias.reason.trim()
              }
              onClick={() =>
                detail &&
                act(async () => {
                  const aliases = [...detail.draft_json.aliases];
                  if (aliasIndex === null) aliases.push(alias);
                  else aliases[aliasIndex] = alias;
                  await saveVocabularyDraft(scopeId, detail.revision, {
                    ...detail.draft_json,
                    aliases,
                  });
                  setAliasDialog(false);
                }, "草稿已保存，发布后才生效。")
              }
            >
              保存到草稿
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog
        open={publishOpen}
        onOpenChange={(open) => {
          if (!busy) setPublishOpen(open);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>确认发布这份词库？</DialogTitle>
            <DialogDescription>
              本次有{detail?.diff.length || 0}
              项变化。使用这份医院词库的新任务会按新版识别；已有任务和结果不会改变。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => setPublishOpen(false)}
            >
              返回核对
            </Button>
            <Button
              disabled={busy}
              onClick={() =>
                detail &&
                act(async () => {
                  await publishVocabularyScope(
                    scopeId,
                    detail.revision,
                    detail.draft_hash,
                  );
                  setPublishOpen(false);
                }, "词库已发布，使用这份医院词库的新任务将按新版识别。")
              }
            >
              确认发布
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
