"use client";

import { useEffect, useRef, useState } from "react";
import {
  BookOpenText,
  FileUp,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
} from "lucide-react";
import { toast } from "sonner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  listKbDocuments,
  type KbDocument,
  uploadKbLibraryDocuments,
} from "@/lib/api";
import type { SkillNormalizerSourceSpec, SkillNormalizerSourceType } from "../types";

type SourceBinderProps = {
  value: SkillNormalizerSourceSpec;
  selectedDocs: KbDocument[];
  onChange: (nextValue: SkillNormalizerSourceSpec, nextDocs: KbDocument[]) => void;
  disabled?: boolean;
};

const SOURCE_OPTIONS: Array<{
  type: SkillNormalizerSourceType;
  title: string;
  description: string;
}> = [
  {
    type: "guideline_doc",
    title: "指南文档",
    description: "适合国家指南、共识和标准路径，支持多份文档绑定。",
  },
  {
    type: "hospital_protocol",
    title: "院内规范",
    description: "适合院内制度、专项管理要求和本院执行细则。",
  },
  {
    type: "clinical_experience",
    title: "经验性草稿",
    description: "仅用于草稿运行与修订，当前不会发布到生产。",
  },
] as const;

function sourceTypeLabel(value: SkillNormalizerSourceType): string {
  return SOURCE_OPTIONS.find((item) => item.type === value)?.title ?? value;
}

function sourceTypeMatchesKbDocType(docType: string | null | undefined, sourceType: SkillNormalizerSourceType): boolean {
  if (sourceType === "guideline_doc") {
    return docType === "guideline_doc" || docType === "guideline";
  }
  if (sourceType === "hospital_protocol") {
    return docType === "hospital_protocol" || docType === "policy";
  }
  return docType === sourceType;
}

function kbDocTypeSourceLabel(docType: string | null | undefined): string {
  if (docType === "guideline") {
    return sourceTypeLabel("guideline_doc");
  }
  if (docType === "policy") {
    return sourceTypeLabel("hospital_protocol");
  }
  return sourceTypeLabel(docType as SkillNormalizerSourceType);
}

function docReadinessBadge(doc: KbDocument): { variant: "success" | "warning" | "outline"; label: string } {
  if (doc.parse_status === "success") {
    return { variant: "success", label: "可用" };
  }
  if (doc.parse_status === "running" || doc.parse_status === "pending") {
    return { variant: "warning", label: "处理中" };
  }
  return { variant: "outline", label: doc.parse_status || "未就绪" };
}

export default function SourceBinder({
  value,
  selectedDocs,
  onChange,
  disabled,
}: SourceBinderProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [searchText, setSearchText] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);

  async function refreshDocs(): Promise<KbDocument[]> {
    setLoadingDocs(true);
    setLoadError(null);
    try {
      const result = await listKbDocuments();
      setDocs(result);
      return result;
    } catch (error) {
      const message = error instanceof Error ? error.message : "加载文档失败";
      setLoadError(message);
      return [];
    } finally {
      setLoadingDocs(false);
    }
  }

  useEffect(() => {
    void refreshDocs();
  }, []);

  const filteredDocs = docs
    .filter((doc) => sourceTypeMatchesKbDocType(doc.doc_type, value.type))
    .filter((doc) => {
      const keyword = searchText.trim().toLowerCase();
      return !keyword || doc.doc_title.toLowerCase().includes(keyword);
    })
    .sort((left, right) => right.created_at.localeCompare(left.created_at));

  function updateSelection(nextDocs: KbDocument[]) {
    onChange(
      {
        ...value,
        doc_ids: nextDocs.map((item) => item.doc_id),
      },
      nextDocs,
    );
  }

  function handleSourceTypeChange(nextType: SkillNormalizerSourceType) {
    setSearchText("");
    onChange({ type: nextType, doc_ids: [] }, []);
  }

  function handleToggleDoc(doc: KbDocument, checked: boolean) {
    if (checked) {
      updateSelection([...selectedDocs, doc]);
      return;
    }
    updateSelection(selectedDocs.filter((item) => item.doc_id !== doc.doc_id));
  }

  async function handleUpload(event: React.ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!files.length) {
      return;
    }
    if (value.type === "clinical_experience") {
      return;
    }

    setUploading(true);
    try {
      const result = await uploadKbLibraryDocuments({
        files,
        doc_type: value.type,
      });
      const latestDocs = await refreshDocs();
      const readyDocs = latestDocs.filter(
        (doc) => result.doc_ids.includes(doc.doc_id) && doc.parse_status === "success",
      );
      if (readyDocs.length) {
        updateSelection([...selectedDocs, ...readyDocs].filter(
          (doc, index, list) => list.findIndex((item) => item.doc_id === doc.doc_id) === index,
        ));
        toast.success(`已上传并绑定 ${readyDocs.length} 份${sourceTypeLabel(value.type)}`);
      } else {
        toast.success("文档已上传，待解析完成后可在下方列表中勾选");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "上传文档失败");
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="space-y-4 px-6 py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <div className="text-sm font-medium text-foreground">来源绑定</div>
          <p className="text-sm text-muted-foreground">
            选择这条方法是基于正式文档还是经验性草稿。正式文档模式下，只有解析成功的知识库文档才能进入预览。
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void refreshDocs()}
          disabled={loadingDocs || disabled}
        >
          {loadingDocs ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="mr-1 h-3.5 w-3.5" />}
          刷新文档
        </Button>
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        {SOURCE_OPTIONS.map((option) => {
          const active = value.type === option.type;
          return (
            <button
              key={option.type}
              type="button"
              onClick={() => handleSourceTypeChange(option.type)}
              disabled={disabled}
              className={[
                "rounded-2xl border px-4 py-4 text-left transition-colors",
                active
                  ? option.type === "clinical_experience"
                    ? "border-rose-300 bg-rose-50"
                    : "border-[rgba(8,145,178,0.3)] bg-[rgba(8,145,178,0.05)]"
                  : "border-border bg-white hover:border-[rgba(8,145,178,0.22)] hover:bg-[rgba(8,145,178,0.03)]",
              ].join(" ")}
            >
              <div className="mb-2 flex items-center justify-between">
                <span className="text-sm font-medium text-foreground">{option.title}</span>
                {active ? <Badge variant={option.type === "clinical_experience" ? "danger" : "info"}>当前模式</Badge> : null}
              </div>
              <p className="text-sm leading-6 text-muted-foreground">{option.description}</p>
            </button>
          );
        })}
      </div>

      {value.type === "clinical_experience" ? (
        <Alert className="border-rose-200 bg-rose-50 text-rose-900">
          <ShieldAlert className="h-4 w-4" />
          <AlertTitle>经验性草稿仅保留在草稿路径</AlertTitle>
          <AlertDescription>
            这类方法可以生成预览、试跑、继续修订，也可以点击发布拿到成功状态，
            但不会推送到生产环境。
          </AlertDescription>
        </Alert>
      ) : (
        <div className="space-y-4 rounded-2xl border border-border bg-[rgba(248,250,252,0.72)] p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="text-sm font-medium text-foreground">已选来源类型：{sourceTypeLabel(value.type)}</div>
              <p className="text-sm text-muted-foreground">
                支持上传 PDF 进入知识库，或直接从现有知识库文档中勾选。文档必须解析成功后才能参与预览。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <input
                ref={fileInputRef}
                type="file"
                accept="application/pdf"
                className="hidden"
                onChange={handleUpload}
              />
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading || disabled}
              >
                {uploading ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <FileUp className="mr-1 h-3.5 w-3.5" />}
                上传 PDF
              </Button>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Search className="h-4 w-4 text-muted-foreground" />
            <Input
              value={searchText}
              onChange={(event) => setSearchText(event.target.value)}
              placeholder={`搜索 ${sourceTypeLabel(value.type)} 标题`}
              disabled={disabled}
            />
          </div>

          {selectedDocs.length ? (
            <div className="flex flex-wrap gap-2">
              {selectedDocs.map((doc) => (
                <Badge key={doc.doc_id} variant="info" className="rounded-full px-3 py-1">
                  {doc.doc_title}
                </Badge>
              ))}
            </div>
          ) : null}

          {loadError ? (
            <Alert variant="destructive">
              <ShieldAlert className="h-4 w-4" />
              <AlertTitle>文档列表加载失败</AlertTitle>
              <AlertDescription>{loadError}</AlertDescription>
            </Alert>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {filteredDocs.length ? (
                filteredDocs.map((doc) => {
                  const selected = selectedDocs.some((item) => item.doc_id === doc.doc_id);
                  const badge = docReadinessBadge(doc);
                  const ready = doc.parse_status === "success";
                  return (
                    <label
                      key={doc.doc_id}
                      className={[
                        "flex gap-3 rounded-2xl border p-4 transition-colors",
                        selected
                          ? "border-[rgba(8,145,178,0.3)] bg-[rgba(8,145,178,0.05)]"
                          : "border-border bg-white",
                        !ready && "opacity-70",
                      ].join(" ")}
                    >
                      <Checkbox
                        checked={selected}
                        disabled={!ready || disabled}
                        onCheckedChange={(checked) => handleToggleDoc(doc, Boolean(checked))}
                      />
                      <div className="min-w-0 flex-1 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="space-y-1">
                            <div className="truncate text-sm font-medium text-foreground">{doc.doc_title}</div>
                            <div className="text-xs text-muted-foreground">
                              版本 {doc.version_label || "-"} · 创建于 {new Date(doc.created_at).toLocaleString("zh-CN", { hour12: false })}
                            </div>
                          </div>
                          <Badge variant={badge.variant}>{badge.label}</Badge>
                        </div>
                        <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                          <span className="rounded-full bg-secondary px-2 py-1">来源类型：{kbDocTypeSourceLabel(doc.doc_type)}</span>
                          <span className="rounded-full bg-secondary px-2 py-1">索引状态：{doc.index_status}</span>
                        </div>
                        {!ready ? (
                          <div className="text-xs text-amber-700">
                            解析尚未完成，完成后才能作为正式来源进入预览。
                          </div>
                        ) : null}
                      </div>
                    </label>
                  );
                })
              ) : (
                <div className="col-span-full rounded-2xl border border-dashed border-border px-4 py-10 text-center">
                  <BookOpenText className="mx-auto mb-3 h-5 w-5 text-muted-foreground" />
                  <p className="text-sm font-medium text-foreground">当前没有可选的 {sourceTypeLabel(value.type)}</p>
                  <p className="mt-1 text-sm text-muted-foreground">
                    先上传 PDF，或切到 KB 页面补充并解析成功后再回来勾选。
                  </p>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
