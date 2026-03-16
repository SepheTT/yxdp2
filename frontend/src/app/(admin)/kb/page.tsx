"use client";

import { useEffect, useMemo, useState } from "react";
import { Info, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { MultiSelect } from "@/components/ui/multi-select";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { toast } from "sonner";
import {
  KbDocument,
  SkillItem,
  bindKbDocuments,
  listKbDocuments,
  listSkills,
  reindexKbDocument,
  reparseKbDocument,
  uploadKbDocuments
} from "@/lib/api";
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';

const ADMIN_TOKEN_KEY = "admin_token";
function getAdminToken(): string {
  return (typeof window !== "undefined" && localStorage.getItem(ADMIN_TOKEN_KEY)) || "";
}

export default function KbPage(): JSX.Element {
  // Upload form state
  const [uploadDocType, setUploadDocType] = useState<"guideline" | "paper" | "consensus">("guideline");
  const [uploadVersionLabel, setUploadVersionLabel] = useState("");
  const [uploadEffectiveDate, setUploadEffectiveDate] = useState("");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);

  // Bind form state
  const [bindSkillId, setBindSkillId] = useState("");
  const [bindDocumentIds, setBindDocumentIds] = useState<string[]>([]);
  const [bindScope, setBindScope] = useState<"global" | "specific_skill">("specific_skill");

  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [binding, setBinding] = useState(false);
  const [docActionLoading, setDocActionLoading] = useState<Record<string, string>>({});

  // Pagination state for doc table
  const [docPage, setDocPage] = useState(1);
  const [docPageSize, setDocPageSize] = useState(10);

  useEffect(() => {
    void loadAll();
  }, []);

  function sleep(ms: number): Promise<void> {
    return new Promise((resolve) => {
      setTimeout(resolve, ms);
    });
  }

  async function loadSkillsOnly(): Promise<void> {
    setLoadingSkills(true);
    try {
      const skillList = await listSkills();
      setSkills(skillList);
    } catch (error) {
      toast.error(error instanceof Error ? `加载 Skill 失败: ${error.message}` : "加载 Skill 失败");
    } finally {
      setLoadingSkills(false);
    }
  }

  async function loadDocumentsOnly(): Promise<void> {
    setLoadingDocs(true);
    const attempts = 3;
    let lastError: unknown = null;

    for (let i = 1; i <= attempts; i += 1) {
      try {
        const docs = await listKbDocuments();
        setDocuments(docs);
        setLoadingDocs(false);
        return;
      } catch (error) {
        lastError = error;
        if (i < attempts) {
          await sleep(350 * i);
        }
      }
    }

    toast.error(lastError instanceof Error ? `加载文档失败: ${lastError.message}` : "加载文档失败");
    setLoadingDocs(false);
  }

  async function loadAll(): Promise<void> {
    await Promise.allSettled([loadDocumentsOnly(), loadSkillsOnly()]);
  }

  async function handleUpload(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!selectedFiles.length) {
      toast.warning("请先选择文档文件");
      return;
    }

    setUploading(true);
    try {
      const result = await uploadKbDocuments({
        files: selectedFiles,
        doc_type: uploadDocType,
        version_label: uploadVersionLabel.trim() || undefined,
        effective_date: uploadEffectiveDate || undefined
      });
      toast.success(`上传成功，新增 ${result.doc_ids.length} 份文档`);
      setSelectedFiles([]);
      setUploadDocType("guideline");
      setUploadVersionLabel("");
      setUploadEffectiveDate("");
      await loadDocumentsOnly();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function handleBind(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!bindDocumentIds.length) {
      toast.warning("请至少选择一个文档");
      return;
    }
    if (!bindSkillId) {
      toast.warning("请选择一个 Skill");
      return;
    }

    setBinding(true);
    try {
      const result = await bindKbDocuments(bindSkillId, {
        document_ids: bindDocumentIds,
        binding_scope: bindScope
      }, getAdminToken());
      toast.success(`绑定完成，共 ${result.bound_count} 条`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "绑定失败");
    } finally {
      setBinding(false);
    }
  }

  async function onDocumentAction(docId: string, action: "reparse" | "reindex"): Promise<void> {
    setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
    try {
      if (action === "reparse") {
        const result = await reparseKbDocument(docId);
        toast.success(`重解析完成：${result.doc_title}（chunk ${result.chunk_count}）`);
      } else {
        const result = await reindexKbDocument(docId);
        toast.success(`重索引完成：${result.doc_title}（chunk ${result.chunk_count}）`);
      }
      await loadDocumentsOnly();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "文档处理失败");
    } finally {
      setDocActionLoading((prev) => {
        const next = { ...prev };
        delete next[docId];
        return next;
      });
    }
  }

  // Paginate documents client-side
  const paginatedDocs = useMemo(() => {
    const start = (docPage - 1) * docPageSize;
    return documents.slice(start, start + docPageSize);
  }, [documents, docPage, docPageSize]);

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '知识库' }]} />
      <Main>
        <div className="flex flex-col gap-4 w-full">
          {/* Upload Card */}
          <Card>
            <CardHeader>
              <CardTitle>文档上传</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={(e) => void handleUpload(e)}>
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4">
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">文档类型</label>
                    <Select value={uploadDocType} onValueChange={(v) => setUploadDocType(v as "guideline" | "paper" | "consensus")}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="guideline">指南 guideline</SelectItem>
                        <SelectItem value="paper">文献 paper</SelectItem>
                        <SelectItem value="consensus">共识 consensus</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">版本号</label>
                    <Input
                      placeholder="可选"
                      value={uploadVersionLabel}
                      onChange={(e) => setUploadVersionLabel(e.target.value)}
                    />
                  </div>
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">生效日期</label>
                    <Input
                      type="date"
                      value={uploadEffectiveDate}
                      onChange={(e) => setUploadEffectiveDate(e.target.value)}
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="text-sm font-medium mb-1.5 block">
                      上传文件 <span className="text-destructive">*</span>
                    </label>
                    <input
                      type="file"
                      accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                      multiple
                      className="text-sm"
                      onChange={(event) => {
                        const files = event.target.files ? Array.from(event.target.files) : [];
                        setSelectedFiles(files);
                      }}
                    />
                  </div>
                  <div className="flex items-end">
                    <Button type="submit" className="w-full" disabled={uploading}>
                      {uploading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      上传文档
                    </Button>
                  </div>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Bind Card */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <CardTitle>Skill 绑定文档</CardTitle>
              <Button variant="outline" onClick={() => void loadSkillsOnly()} disabled={loadingSkills}>
                {loadingSkills && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                刷新 Skill 列表
              </Button>
            </CardHeader>
            <CardContent>
              <form onSubmit={(e) => void handleBind(e)}>
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4">
                  <div className="md:col-span-1">
                    <label className="text-sm font-medium mb-1.5 block">Skill</label>
                    <Select value={bindSkillId} onValueChange={setBindSkillId}>
                      <SelectTrigger>
                        <SelectValue placeholder={skills.length ? "选择 Skill" : "暂无 Skill，可点右上角刷新"} />
                      </SelectTrigger>
                      <SelectContent>
                        {skills.map((item) => (
                          <SelectItem key={item.skill_id} value={item.skill_id}>
                            {item.skill_name} ({item.skill_code})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="md:col-span-1">
                    <label className="text-sm font-medium mb-1.5 block">文档</label>
                    <MultiSelect
                      options={documents.map((item) => ({
                        label: `${item.doc_title} (${item.doc_id.slice(0, 8)})`,
                        value: item.doc_id
                      }))}
                      value={bindDocumentIds}
                      onChange={setBindDocumentIds}
                      placeholder="选择要绑定的文档"
                    />
                  </div>
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">范围</label>
                    <Select value={bindScope} onValueChange={(v) => setBindScope(v as "global" | "specific_skill")}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="specific_skill">specific_skill</SelectItem>
                        <SelectItem value="global">global</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="flex items-end">
                    <Button type="submit" className="w-full" disabled={binding}>
                      {binding && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      绑定
                    </Button>
                  </div>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Documents List Card */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <CardTitle>知识库文档列表（{documents.length}）</CardTitle>
              <Button variant="outline" onClick={() => void loadDocumentsOnly()} disabled={loadingDocs}>
                {loadingDocs && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                刷新文档
              </Button>
            </CardHeader>
            <CardContent>
              <Alert className="border-blue-200 bg-blue-50 text-blue-800 mb-3">
                <Info className="h-4 w-4" />
                <AlertDescription>
                  页总数/OCR页数在 Phase 1 为近似统计（基于文档结构推断），并非完整 Docling+OCR 精确结果。
                </AlertDescription>
              </Alert>

              {loadingDocs ? (
                <div className="flex justify-center py-12">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : documents.length === 0 ? (
                <div className="flex justify-center py-12 text-sm text-muted-foreground">
                  暂无文档，点击"刷新文档"重试
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <Table className="text-sm min-w-[1600px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-[280px]">文档ID</TableHead>
                          <TableHead className="w-[220px]">文档标题</TableHead>
                          <TableHead className="w-[120px]">类型</TableHead>
                          <TableHead className="w-[120px]">版本</TableHead>
                          <TableHead className="w-[140px]">生效日期</TableHead>
                          <TableHead className="w-[260px]">状态</TableHead>
                          <TableHead className="w-[320px]">已绑定 Skill</TableHead>
                          <TableHead className="w-[90px]">总页数</TableHead>
                          <TableHead className="w-[90px]">OCR页数</TableHead>
                          <TableHead className="w-[90px]">失败页</TableHead>
                          <TableHead className="w-[90px]">质量分</TableHead>
                          <TableHead className="w-[220px]">操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {paginatedDocs.map((record) => (
                          <TableRow key={record.doc_id}>
                            <TableCell className="font-mono text-xs">{record.doc_id}</TableCell>
                            <TableCell>{record.doc_title}</TableCell>
                            <TableCell>{record.doc_type}</TableCell>
                            <TableCell>{record.version_label}</TableCell>
                            <TableCell>{record.effective_date}</TableCell>
                            <TableCell>
                              <div className="flex flex-wrap gap-1">
                                <Badge variant="secondary" className="text-xs">{record.upload_status}</Badge>
                                <Badge variant="secondary" className="text-xs">{record.parse_status}</Badge>
                                <Badge variant="secondary" className="text-xs">{record.index_status}</Badge>
                              </div>
                            </TableCell>
                            <TableCell>
                              {!record.bound_skills?.length ? (
                                <Badge variant="secondary" className="text-xs">未绑定</Badge>
                              ) : (
                                <TooltipProvider>
                                  <div className="flex flex-wrap gap-1">
                                    {record.bound_skills.map((skill) => (
                                      <Tooltip key={`${skill.skill_id}-${skill.skill_code}`}>
                                        <TooltipTrigger asChild>
                                          <Badge variant="secondary" className="text-xs border-blue-200 bg-blue-50 text-blue-700 cursor-default">
                                            {skill.skill_name}
                                          </Badge>
                                        </TooltipTrigger>
                                        <TooltipContent>
                                          <p>{skill.skill_id}</p>
                                        </TooltipContent>
                                      </Tooltip>
                                    ))}
                                  </div>
                                </TooltipProvider>
                              )}
                            </TableCell>
                            <TableCell>{record.total_pages}</TableCell>
                            <TableCell>{record.ocr_pages}</TableCell>
                            <TableCell>{record.parse_failed_pages}</TableCell>
                            <TableCell>{record.quality_score}</TableCell>
                            <TableCell>
                              <div className="flex gap-2">
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={docActionLoading[record.doc_id] === "reparse"}
                                  onClick={() => void onDocumentAction(record.doc_id, "reparse")}
                                >
                                  {docActionLoading[record.doc_id] === "reparse" && (
                                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                  )}
                                  重解析
                                </Button>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={docActionLoading[record.doc_id] === "reindex"}
                                  onClick={() => void onDocumentAction(record.doc_id, "reindex")}
                                >
                                  {docActionLoading[record.doc_id] === "reindex" && (
                                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                  )}
                                  重索引
                                </Button>
                              </div>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                  <DataTablePagination
                    page={docPage}
                    pageSize={docPageSize}
                    total={documents.length}
                    onPageChange={setDocPage}
                    onPageSizeChange={(ps) => { setDocPageSize(ps); setDocPage(1); }}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}
