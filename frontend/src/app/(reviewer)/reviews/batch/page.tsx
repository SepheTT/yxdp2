"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Inbox, Layers3, Loader2, UploadCloud, X } from "lucide-react";
import { toast } from "sonner";
import {
  type SkillItem,
  type BatchReviewResult,
  listAnalysisSkills,
  uploadFiles,
  createBatchReviews,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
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

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border/70 bg-background/80",
      ].join(" ")}
    >
      <div className="text-xs font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-xs leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
}

export default function BatchReviewPage() {
  const [files, setFiles] = useState<Array<{ id: string; file: File }>>([]);
  const [selectedSkillIds, setSelectedSkillIds] = useState<string[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BatchReviewResult | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const skillOptions = useMemo(() => {
    return skills.map((skill) => ({
      label: `${skill.skill_name} (${skill.skill_code})`,
      value: skill.skill_id,
    }));
  }, [skills]);

  useEffect(() => {
    let active = true;
    async function loadSkills(): Promise<void> {
      setSkillsLoading(true);
      try {
        const items = await listAnalysisSkills();
        if (!active) return;
        setSkills(items);
      } catch (error) {
        if (!active) return;
        toast.error(error instanceof Error ? error.message : "加载可用分析 Skill 失败");
      } finally {
        if (active) setSkillsLoading(false);
      }
    }
    void loadSkills();
    return () => { active = false; };
  }, []);

  const handleFiles = (newFiles: FileList | File[]) => {
    const arr = Array.from(newFiles).filter(
      (f) => f.name.toLowerCase().endsWith(".pdf")
    );
    setFiles((prev) => [
      ...prev,
      ...arr.map((file) => ({
        id: crypto.randomUUID(),
        file,
      })),
    ]);
  };

  const removeFile = (fileId: string) => {
    setFiles((prev) => prev.filter((item) => item.id !== fileId));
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
    if (selectedSkillIds.length === 0) {
      toast.warning("请选择分析 Skill");
      return;
    }

    setLoading(true);
    try {
      const fileIds = await uploadFiles(files.map(({ file }) => file));
      const batchResult = await createBatchReviews({
        file_ids: fileIds,
        skill_ids: selectedSkillIds,
        case_name_prefix: "批量分析",
      });
      setResult(batchResult);
      toast.success(`已创建 ${batchResult.total} 个分析任务`);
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
          { label: "批量分析" },
        ]}
      />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(79,70,229,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Batch Review</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">批量分析工作台</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  一次上传多份 PDF，并行生成多个审核任务，适合批量处理同一批病例文档。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">已选文件 {files.length} / 20</Badge>
                <Badge variant="secondary" className="bg-background/80">已选 Skill {selectedSkillIds.length} 个</Badge>
                {result ? <Badge variant="success" className="bg-background/80">最近提交 {result.total} 个任务</Badge> : null}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <MetricCard label="待上传文件" value={String(files.length)} hint="只接受 PDF，拖拽和点击都可上传。" />
              <MetricCard label="可用 Skill" value={skillsLoading ? "..." : String(skillOptions.length)} hint="来自已发布的分析 Skill 列表。" />
              <MetricCard label="最近结果" value={result ? String(result.total) : "0"} hint="最近一次创建成功的分析任务数。" tone="success" />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="批量任务准备"
          description="上传文件、选择分析 Skill，然后一次性创建整批审核任务。"
        >
          <div className="space-y-6 px-6 py-5">
            <div
              role="button"
              tabIndex={0}
              aria-label="点击或拖拽上传 PDF 文件"
              className="rounded-[24px] border border-dashed border-border/80 bg-muted/20 px-6 py-10 text-center transition-colors hover:border-primary/40"
              onClick={() => fileInputRef.current?.click()}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  fileInputRef.current?.click();
                }
              }}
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
              <UploadCloud className="mx-auto mb-3 h-12 w-12 text-muted-foreground/60" />
              <p className="text-sm font-medium text-foreground">点击或拖拽上传医疗文档</p>
              <p className="mt-1 text-xs text-muted-foreground">支持 PDF 格式，单批最多 20 个文件</p>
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

            {files.length > 0 ? (
              <div className="flex flex-wrap gap-2">
                {files.map(({ id, file }) => (
                  <Badge key={id} variant="secondary" className="gap-1.5 pr-1">
                    {file.name}
                    <button
                      type="button"
                      className="rounded-full p-0.5 transition-colors hover:bg-muted-foreground/20"
                      onClick={() => removeFile(id)}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </Badge>
                ))}
              </div>
            ) : (
              <EmptyState
                icon={<Inbox className="h-10 w-10" />}
                title="还没有待处理文件"
                description="先拖入一批 PDF，再选择要跑的分析 Skill。"
              />
            )}

            <div className="space-y-2">
              <div className="text-sm font-medium text-foreground">分析 Skill</div>
              <MultiSelect
                options={skillOptions}
                value={selectedSkillIds}
                onChange={(values) => setSelectedSkillIds(values)}
                disabled={skillsLoading}
                placeholder={
                  skillsLoading
                    ? "正在加载可用 Skill..."
                    : skillOptions.length
                      ? "选择要使用的分析 Skill"
                      : "暂无可用 Skill，请先在 Skill 管理中发布"
                }
              />
            </div>

            <Button
              size="lg"
              className="w-full"
              disabled={loading || files.length === 0 || selectedSkillIds.length === 0}
              onClick={handleSubmit}
            >
              {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Layers3 className="mr-2 h-4 w-4" />}
              开始批量分析 ({files.length} 个文件)
            </Button>
          </div>
        </PageSectionCard>

        {result ? (
          <PageSectionCard
            title={`批量结果 (${result.total} 个)`}
            description="保留原来的 runId 跳转方式，方便继续查看单条任务详情。"
          >
            <div className="overflow-x-auto px-6 py-5">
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
                          <Link href={`/reviews/${item.run_id}`} className="text-primary transition-colors hover:text-primary/80 hover:underline">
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
            </div>
          </PageSectionCard>
        ) : null}
      </Main>
    </>
  );
}
