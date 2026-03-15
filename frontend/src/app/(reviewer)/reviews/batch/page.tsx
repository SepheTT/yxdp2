"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { Inbox, Loader2, X } from "lucide-react";
import { toast } from "sonner";
import {
  type ReviewType,
  type BatchReviewResult,
  REVIEW_TYPE_OPTIONS,
  uploadFiles,
  createBatchReviews,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { MultiSelect } from "@/components/ui/multi-select";

export default function BatchReviewPage() {
  const [files, setFiles] = useState<File[]>([]);
  const [reviewTypes, setReviewTypes] = useState<ReviewType[]>(["stroke_medication_review"]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BatchReviewResult | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFiles = (newFiles: FileList | File[]) => {
    const arr = Array.from(newFiles).filter(
      (f) => f.name.toLowerCase().endsWith(".pdf")
    );
    setFiles((prev) => [...prev, ...arr]);
  };

  const removeFile = (index: number) => {
    setFiles((prev) => prev.filter((_, i) => i !== index));
  };

  const handleSubmit = async () => {
    if (files.length === 0) {
      toast.warning("请先上传文件");
      return;
    }
    if (files.length > 20) {
      toast.warning("单批最多 20 个文件");
      return;
    }
    if (reviewTypes.length === 0) {
      toast.warning("请选择点评类型");
      return;
    }

    setLoading(true);
    try {
      const fileIds = await uploadFiles(files);
      const batchResult = await createBatchReviews({
        file_ids: fileIds,
        review_types: reviewTypes,
        case_name_prefix: "批量点评",
      });
      setResult(batchResult);
      toast.success(`已创建 ${batchResult.total} 个点评任务`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "批量创建失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "任务看板", href: "/reviews" },
          { label: "批量点评" },
        ]}
      />
      <Main>
        <Card className="max-w-[920px] mb-6">
          <CardHeader>
            <CardTitle>批量点评</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex flex-col gap-6">
              {/* Drop zone */}
              <div
                className="border-2 border-dashed rounded-lg p-8 text-center cursor-pointer hover:border-primary/50 transition-colors"
                onClick={() => fileInputRef.current?.click()}
                onDragOver={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
                onDrop={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  handleFiles(e.dataTransfer.files);
                }}
              >
                <Inbox className="w-12 h-12 mx-auto mb-3 text-muted-foreground opacity-40" />
                <p className="text-sm font-medium">点击或拖拽上传病历文件</p>
                <p className="text-xs text-muted-foreground mt-1">
                  支持 PDF 格式，单批最多 20 个文件
                </p>
              </div>
              <input
                ref={fileInputRef}
                type="file"
                multiple
                accept=".pdf,.PDF"
                className="hidden"
                onChange={(e) => {
                  if (e.target.files) handleFiles(e.target.files);
                  e.target.value = "";
                }}
              />

              {/* Selected files */}
              {files.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {files.map((f, i) => (
                    <Badge key={i} variant="secondary" className="gap-1 pr-1">
                      {f.name}
                      <button
                        type="button"
                        className="ml-1 rounded-full hover:bg-muted-foreground/20 p-0.5"
                        onClick={() => removeFile(i)}
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </Badge>
                  ))}
                </div>
              )}

              {/* Review types */}
              <div>
                <div className="mb-2 font-medium text-sm">点评类型</div>
                <MultiSelect
                  options={REVIEW_TYPE_OPTIONS}
                  value={reviewTypes}
                  onChange={(vals) => setReviewTypes(vals as ReviewType[])}
                  placeholder="选择点评类型"
                />
              </div>

              <Button
                size="lg"
                className="w-full"
                disabled={loading || files.length === 0}
                onClick={handleSubmit}
              >
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                开始批量点评 ({files.length} 个文件)
              </Button>
            </div>
          </CardContent>
        </Card>

        {result && (
          <Card className="max-w-[920px]">
            <CardHeader>
              <CardTitle>批量结果 ({result.total} 个)</CardTitle>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>文件</TableHead>
                    <TableHead>Run ID</TableHead>
                    <TableHead>状态</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {result.items.map((item) => (
                    <TableRow key={item.file_id}>
                      <TableCell className="font-mono text-sm">
                        {item.file_id.substring(0, 8)}...
                      </TableCell>
                      <TableCell>
                        {item.run_id ? (
                          <Link
                            href={`/reviews/${item.run_id}`}
                            className="text-primary hover:underline"
                          >
                            {item.run_id.substring(0, 8)}...
                          </Link>
                        ) : (
                          "-"
                        )}
                      </TableCell>
                      <TableCell>{item.status}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}
      </Main>
    </>
  );
}
