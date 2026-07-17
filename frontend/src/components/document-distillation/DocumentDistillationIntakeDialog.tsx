"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import { ChevronDown, Loader2, Upload } from "lucide-react";

import {
  createDocumentDistillationIntake,
  listDocumentDistillationModels,
  type DocumentDistillationModel,
  type DocumentWorkspaceSummary,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { documentDistillationParseStrategyLabel } from "@/lib/document-distillation-workbench";

type ParseStrategy = "fast" | "vlm_ocr" | "force_vlm_ocr" | "mineru_table_first";

function recommendedParseStrategy(file: File | null, fallback: ParseStrategy): ParseStrategy {
  if (!file) return fallback;
  return file.name.toLowerCase().endsWith(".pdf") ? "mineru_table_first" : "fast";
}

export function DocumentDistillationIntakeDialog({
  documents,
  onCreated,
  defaultDocument,
  defaultParseStrategy = "fast",
  defaultSourceAuthority = "",
  defaultSourceDocType = "guideline",
  triggerLabel = "上传文档",
  triggerVariant = "default",
  triggerTestId = "primary-action",
}: {
  documents: DocumentWorkspaceSummary[];
  onCreated: (result: { document_id: string; run_id: string }) => void;
  defaultDocument?: { document_id: string; title: string };
  defaultParseStrategy?: ParseStrategy;
  defaultSourceAuthority?: string;
  defaultSourceDocType?: string;
  triggerLabel?: string;
  triggerVariant?: "default" | "outline";
  triggerTestId?: string;
}) {
  const [open, setOpen] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [authority, setAuthority] = useState("");
  const [docType, setDocType] = useState("guideline");
  const [documentId, setDocumentId] = useState("new");
  const [clearance, setClearance] = useState<"local_only" | "cleared">("local_only");
  const [parseStrategy, setParseStrategy] = useState<ParseStrategy>(defaultParseStrategy);
  const [modelId, setModelId] = useState("");
  const [models, setModels] = useState<DocumentDistillationModel[]>([]);
  const [modelAuthorized, setModelAuthorized] = useState(false);
  const [ocrAuthorized, setOcrAuthorized] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const documentOptions = useMemo(() => {
    if (!defaultDocument || documents.some((item) => item.document_id === defaultDocument.document_id)) return documents;
    return [
      {
        document_id: defaultDocument.document_id,
        title: defaultDocument.title,
        source_authority: defaultSourceAuthority,
        current_task: "",
        pending_review_count: 0,
        open_feedback_count: 0,
        chat_status: "not_published" as const,
        updated_at: "",
      },
      ...documents,
    ];
  }, [defaultDocument, defaultSourceAuthority, documents]);

  useEffect(() => {
    if (!open) return;
    setDocumentId(defaultDocument?.document_id || "new");
    setTitle(defaultDocument?.title || "");
    setAuthority(defaultSourceAuthority);
    setDocType(defaultSourceDocType);
    setParseStrategy(defaultParseStrategy);
    setAdvanced(false);
    setFile(null);
    setModelAuthorized(false);
    setOcrAuthorized(false);
    setError("");
  }, [
    defaultDocument?.document_id,
    defaultDocument?.title,
    defaultParseStrategy,
    defaultSourceAuthority,
    defaultSourceDocType,
    open,
  ]);

  useEffect(() => {
    if (!open || models.length) return;
    void listDocumentDistillationModels()
      .then((result) => {
        setModels(result.models);
        setModelId(result.models[0]?.model_id || "");
      })
      .catch((cause) => setError(cause instanceof Error ? cause.message : String(cause)));
  }, [open, models.length]);

  async function submit() {
    if (!file || !title.trim() || !authority.trim() || !modelId || !modelAuthorized || (parseStrategy !== "fast" && !ocrAuthorized)) {
      setError("请补齐文件、标题、来源机构、模型及本次解析所需的传输授权");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await createDocumentDistillationIntake({
        file,
        source_title: title.trim(),
        source_doc_type: docType,
        source_authority: authority.trim(),
        document_id: documentId === "new" ? undefined : documentId,
        source_clearance: clearance,
        parse_strategy: parseStrategy,
        ocr_transmission_authorized: ocrAuthorized,
        model_transmission_authorized: modelAuthorized,
        model_id: modelId,
        review_mode: "human_only",
      });
      setOpen(false);
      onCreated(result);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant={triggerVariant} data-testid={triggerTestId}><Upload className="size-4" />{triggerLabel}</Button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} className="max-h-[88vh] max-w-2xl overflow-y-auto">
        <DialogHeader><DialogTitle>上传蒸馏文档</DialogTitle></DialogHeader>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="文件"><Input type="file" accept=".pdf,.docx,.md,.txt" onChange={(event) => {
            const next = event.target.files?.[0] || null;
            setFile(next);
            setParseStrategy(recommendedParseStrategy(next, defaultParseStrategy));
            setOcrAuthorized(false);
            if (next && !title) setTitle(next.name.replace(/\.[^.]+$/, ""));
          }} /></Field>
          <Field label="作为已有文档的新版本">
            <Select value={documentId} onValueChange={setDocumentId}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>
              <SelectItem value="new">新建文档</SelectItem>
              {documentOptions.map((item) => <SelectItem key={item.document_id} value={item.document_id}>{item.title}</SelectItem>)}
            </SelectContent></Select>
          </Field>
          <Field label="标题"><Input value={title} onChange={(event) => setTitle(event.target.value)} /></Field>
          <Field label="来源机构"><Input value={authority} onChange={(event) => setAuthority(event.target.value)} /></Field>
          <Field label="文档类型"><Select value={docType} onValueChange={setDocType}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>
            <SelectItem value="guideline">指南</SelectItem><SelectItem value="review_consensus">共识</SelectItem><SelectItem value="drug_label">说明书</SelectItem><SelectItem value="local_policy">本院规则</SelectItem><SelectItem value="other">其他</SelectItem>
          </SelectContent></Select></Field>
        </div>
        <label className="flex items-start gap-2 border-l-2 border-border pl-3 text-sm">
          <Checkbox checked={modelAuthorized} onCheckedChange={(value) => setModelAuthorized(value === true)} />
          <span>确认允许所选模型接收该文档内容用于本次蒸馏。</span>
        </label>
        {parseStrategy !== "fast" ? <label className="flex items-start gap-2 border-l-2 border-border pl-3 text-sm">
          <Checkbox checked={ocrAuthorized} onCheckedChange={(value) => setOcrAuthorized(value === true)} />
          <span>确认允许本次完整识别服务处理该 PDF 页面。</span>
        </label> : null}
        <button type="button" className="flex items-center gap-1 text-sm font-medium" onClick={() => setAdvanced((value) => !value)}>
          <ChevronDown className={`size-4 transition-transform ${advanced ? "rotate-180" : ""}`} />高级设置
        </button>
        {advanced ? <div className="grid gap-4 border-t pt-4 sm:grid-cols-3">
          <Field label="解析方式"><Select value={parseStrategy} onValueChange={(value) => { setParseStrategy(value as ParseStrategy); setOcrAuthorized(false); }}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent>{(["mineru_table_first", "fast", "vlm_ocr", "force_vlm_ocr"] as ParseStrategy[]).map((value) => <SelectItem key={value} value={value}>{documentDistillationParseStrategyLabel(value)}</SelectItem>)}</SelectContent></Select></Field>
          <Field label="蒸馏模型"><Select value={modelId} onValueChange={setModelId}><SelectTrigger><SelectValue placeholder="选择模型" /></SelectTrigger><SelectContent>
            {models.map((model) => <SelectItem key={model.model_id} value={model.model_id}>{model.display_name || model.model_alias}</SelectItem>)}
          </SelectContent></Select></Field>
          <Field label="许可范围"><Select value={clearance} onValueChange={(value) => setClearance(value as typeof clearance)}><SelectTrigger><SelectValue /></SelectTrigger><SelectContent><SelectItem value="local_only">仅本机</SelectItem><SelectItem value="cleared">已获授权</SelectItem></SelectContent></Select></Field>
        </div> : null}
        {error ? <p className="text-sm text-danger-fg">{error}</p> : null}
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={() => setOpen(false)}>取消</Button><Button onClick={() => void submit()} disabled={busy}>{busy ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}上传并创建文档</Button></div>
      </DialogContent>
    </Dialog>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <div className="space-y-1"><Label className="text-xs text-muted-foreground">{label}</Label>{children}</div>;
}
