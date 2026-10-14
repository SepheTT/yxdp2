"use client";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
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
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  confirmVocabularyImport,
  previewVocabularyImport,
  exportVocabulary,
  type VocabularyDetail,
  type VocabularyImportPreview,
  type VocabularyImportResult,
} from "@/lib/api";

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function failureCsv(result: VocabularyImportResult) {
  const cell = (s: string) =>
    '"' + (/^[=+\-@\t\r']/.test(s) ? "'" + s : s).replace(/"/g, '""') + '"';
  const header = [
    "行号",
    "类别",
    "原始写法",
    "对应含义",
    "含义标识",
    "依据",
    "状态",
    "允许覆盖公共写法",
    "失败原因",
  ];
  return new Blob(
    [
      "\ufeff",
      [
        header,
        ...result.failures.map((r) => [
          String(r.row),
          ...Array.from({ length: 7 }, (_, i) => r.values[i] || ""),
          r.reason,
        ]),
      ]
        .map((r) => r.map(cell).join(","))
        .join("\r\n"),
    ],
    { type: "text/csv;charset=utf-8" },
  );
}
const statusLabel = {
  new: "新增",
  update: "将更新",
  conflict: "冲突",
  invalid: "无效",
};

export function VocabularyImportExport({
  detail,
  disabled,
  onSaved,
  meaning = (id) => id,
}: {
  detail: VocabularyDetail;
  disabled: boolean;
  onSaved: () => void;
  meaning?: (id: string) => string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<VocabularyImportPreview | null>(null);
  const [adopt, setAdopt] = useState<number[]>([]);
  const [result, setResult] = useState<VocabularyImportResult | null>(null);
  const [open, setOpen] = useState(false);
  const generation = useRef(0);
  useEffect(
    () => () => {
      generation.current++;
    },
    [detail.scope_id],
  );
  const unavailable = busy || disabled;
  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await operation();
    } catch (e) {
      const message = e instanceof Error ? e.message : "";
      const status = (e as { status?: number } | null)?.status;
      setError(
        status === 409 || message.includes("REVISION_CONFLICT")
          ? "词库已被其他人修改。请关闭窗口、刷新词库后重新上传核对。"
          : status === 403 || message.includes("PERMISSION")
            ? "您没有操作权限，请联系管理员。"
            : /[\u3400-\u9fff]/.test(message)
              ? message
              : "操作未完成，请刷新后重试。",
      );
    } finally {
      setBusy(false);
    }
  }
  async function upload(file?: File) {
    if (!file) return;
    setPreview(null);
    setResult(null);
    setAdopt([]);
    if (file.size > 2 * 1024 * 1024 || !/\.(xlsx|csv)$/i.test(file.name)) {
      setError("请选择不超过2MB的xlsx或CSV文件。");
      return;
    }
    const version = generation.current;
    await run(async () => {
      const next = await previewVocabularyImport(detail.scope_id, file);
      if (version === generation.current) setPreview(next);
    });
  }
  return (
    <div className="space-y-3 rounded-md border p-4">
      <p>
        导出所选词库的全部写法。医院导出当前草稿（含停用项），公共词库只读。文件表头：类别、原始写法、对应含义、含义标识、依据、状态、允许覆盖公共写法。
      </p>
      <div className="flex gap-2">
        <Button
          variant="outline"
          disabled={unavailable}
          onClick={() =>
            run(async () =>
              download(
                await exportVocabulary(detail.scope_id, "xlsx"),
                "用药写法词库.xlsx",
              ),
            )
          }
        >
          导出Excel
        </Button>
        <Button
          variant="outline"
          disabled={unavailable}
          onClick={() =>
            run(async () =>
              download(
                await exportVocabulary(detail.scope_id, "csv"),
                "用药写法词库.csv",
              ),
            )
          }
        >
          导出CSV
        </Button>
        {detail.kind === "hospital" && (
          <Button
            variant="outline"
            disabled={unavailable}
            onClick={() => {
              setOpen(true);
              setPreview(null);
              setResult(null);
              setError("");
            }}
          >
            导入词库
          </Button>
        )}
      </div>
      {!open && error && <p role="alert">{error}</p>}
      <Dialog
        open={open}
        onOpenChange={(value) => {
          if (!busy) {
            generation.current++;
            setOpen(value);
            if (!value && result?.success) onSaved();
          }
        }}
      >
        <DialogContent className="max-w-6xl max-h-[85vh] overflow-auto">
          <DialogHeader>
            <DialogTitle>导入医院词库</DialogTitle>
            <DialogDescription>
              下载模板后沿用表头填写；从下方“可填写的含义”中复制含义标识，系统按这个编号识别对应的用药频次或给药途径。一次最多2000行、2MB。CSV请用UTF-8编码。导入只保存草稿，发布后才生效。
            </DialogDescription>
          </DialogHeader>
          <Button variant="outline" disabled={busy} onClick={() => void run(async () => download(await exportVocabulary(detail.scope_id, "xlsx", true), "用药写法导入模板.xlsx"))}>下载导入模板</Button>
          <p>
            状态填“已启用”或“已停用”，允许覆盖公共写法填“是”或“否”，依据必填。标准含义不能修改；冲突默认保留现有。
          </p>
          <details>
            <summary>查看可填写的含义（Excel文件也有“可选含义”页）</summary>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>类别</TableHead>
                  <TableHead>对应含义</TableHead>
                  <TableHead>含义标识</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {detail.concepts.map((c) => (
                  <TableRow key={c.concept_id}>
                    <TableCell>
                      {c.dimension === "frequency" ? "用药频次" : "给药途径"}
                    </TableCell>
                    <TableCell>{meaning(c.concept_id)}</TableCell>
                    <TableCell>{c.concept_id}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </details>
          <Input
            type="file"
            aria-label="上传词库文件"
            accept=".xlsx,.csv"
            disabled={busy}
            onChange={(e) => {
              void upload(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          {busy && <p role="status">正在处理…</p>}
          {error && (
            <p role="alert">
              {error.includes("REVISION_CONFLICT")
                ? "词库已被其他人修改。请关闭窗口、刷新词库后重新上传核对。"
                : error.includes("PERMISSION")
                  ? "您没有操作权限，请联系管理员。"
                  : error}
            </p>
          )}
          {preview && !result && (
            <>
              <p>
                共{preview.items.length}行：新增
                {preview.items.filter((r) => r.status === "new").length}，将更新
                {preview.items.filter((r) => r.status === "update").length}
                ，冲突
                {preview.items.filter((r) => r.status === "conflict").length}
                ，无效
                {preview.items.filter((r) => r.status === "invalid").length}。
              </p>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => setAdopt([])}
                >
                  冲突全部保留现有
                </Button>
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    setAdopt(
                      preview.items
                        .filter((r) => r.status === "conflict")
                        .map((r) => r.row),
                    )
                  }
                >
                  冲突全部采用导入
                </Button>
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    {[
                      "行号",
                      "原始写法",
                      "导入含义",
                      "现有含义",
                      "结果",
                      "原因",
                      "冲突处理",
                    ].map((h) => (
                      <TableHead key={h}>{h}</TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {preview.items.map((r) => (
                    <TableRow key={r.row}>
                      <TableCell>{r.row}</TableCell>
                      <TableCell>{r.values[1]}</TableCell>
                      <TableCell>
                        {r.values[2]}（{r.values[3]}）<br />
                        {r.values[5]} · 覆盖公共：{r.values[6]}
                        <br />
                        {r.values[4]}
                      </TableCell>
                      <TableCell>
                        {r.existing ? (
                          <>
                            {meaning(r.existing.concept_id)}（
                            {r.existing.concept_id}）<br />
                            {r.existing.active === false
                              ? "已停用"
                              : "已启用"}{" "}
                            · 覆盖公共：
                            {r.existing.override_public ? "是" : "否"}
                            <br />
                            {r.existing.reason}
                          </>
                        ) : (
                          "—"
                        )}
                      </TableCell>
                      <TableCell>{statusLabel[r.status]}</TableCell>
                      <TableCell>{r.reason}</TableCell>
                      <TableCell>
                        {r.status === "conflict" && (
                          <select
                            aria-label={`第${r.row}行冲突处理`}
                            disabled={busy}
                            value={adopt.includes(r.row) ? "adopt" : "keep"}
                            onChange={(e) =>
                              setAdopt((v) =>
                                e.target.value === "adopt"
                                  ? [...v.filter((n) => n !== r.row), r.row]
                                  : v.filter((n) => n !== r.row),
                              )
                            }
                          >
                            <option value="keep">保留现有</option>
                            <option value="adopt">采用导入</option>
                          </select>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <Button
                disabled={busy}
                onClick={() =>
                  run(async () => {
                    const next = await confirmVocabularyImport(
                      detail.scope_id,
                      preview,
                      adopt,
                    );
                    setResult(next);
                  })
                }
              >
                确认导入并保存草稿
              </Button>
            </>
          )}
          {result && (
            <>
              <p role="status">
                成功{result.success}行，跳过{result.skipped}行，失败
                {result.failed}行。
                {result.success ? "已保存的草稿发布后才生效。" : "本次没有写入任何行。"}
              </p>
              {result.failed > 0 && (
                <Button
                  variant="outline"
                  onClick={() =>
                    download(failureCsv(result), "词库导入失败清单.csv")
                  }
                >
                  下载失败清单
                </Button>
              )}
              <Button
                onClick={() => {
                  setOpen(false);
                  if (result.success) onSaved();
                }}
              >
                完成
              </Button>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
