"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Loader2, Plus, Trash2, Eye, Upload } from "lucide-react";
import {
  listSkillScripts,
  uploadSkillScript,
  readSkillScript,
  deleteSkillScript,
  type SkillScript,
} from "@/lib/api";

type ScriptPanelProps = {
  skillId: string;
};

const EXT_LABELS: Record<string, string> = {
  ".py": "Python",
  ".sh": "Shell",
  ".js": "JavaScript",
  ".mjs": "ESM",
};

export default function ScriptPanel({ skillId }: ScriptPanelProps) {
  const [scripts, setScripts] = useState<SkillScript[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [viewContent, setViewContent] = useState<{ filename: string; content: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadScripts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listSkillScripts(skillId);
      setScripts(res.scripts);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载脚本列表失败");
      setScripts([]);
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    void loadScripts();
  }, [loadScripts]);

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";

    setUploading(true);
    setError(null);
    try {
      await uploadSkillScript(skillId, file);
      await loadScripts();
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(filename: string) {
    setConfirmDelete(null);
    setError(null);
    try {
      await deleteSkillScript(skillId, filename);
      await loadScripts();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  }

  async function handleView(filename: string) {
    try {
      const res = await readSkillScript(skillId, filename);
      setViewContent({ filename: res.filename, content: res.content });
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取失败");
    }
  }

  function formatSize(bytes: number) {
    if (bytes < 1024) return `${bytes}B`;
    return `${(bytes / 1024).toFixed(1)}KB`;
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-sm font-medium">预置脚本</CardTitle>
          <div>
            <input
              ref={fileInputRef}
              type="file"
              className="hidden"
              accept=".py,.sh,.js,.mjs"
              onChange={handleUpload}
            />
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
            >
              {uploading ? (
                <Loader2 className="h-3 w-3 mr-1 animate-spin" />
              ) : (
                <Plus className="h-3 w-3 mr-1" />
              )}
              上传脚本
            </Button>
          </div>
        </div>
        <p className="text-xs text-muted-foreground mt-1">
          上传 .py / .sh / .js 脚本，运行时挂载到 /skill/scripts/ 目录（只读）
        </p>
      </CardHeader>
      <CardContent>
        {error && (
          <div className="text-xs text-danger-fg mb-2 px-1">{error}</div>
        )}

        {loading ? (
          <div className="flex justify-center py-6">
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          </div>
        ) : scripts.length === 0 ? (
          <div className="text-center py-6">
            <Upload className="h-8 w-8 text-muted-foreground/50 mx-auto mb-2" />
            <p className="text-xs text-muted-foreground">暂无脚本，点击上方按钮上传</p>
          </div>
        ) : (
          <div className="space-y-1.5">
            {scripts.map((script) => (
              <div
                key={script.filename}
                className="flex items-center gap-2 px-2.5 py-2 rounded-md border border-border-faint hover:bg-secondary transition-colors group"
              >
                <span className="text-sm font-medium truncate flex-1">
                  {script.filename}
                </span>
                <Badge variant="secondary" className="text-[10px] px-1.5 py-0 shrink-0">
                  {EXT_LABELS[script.extension] || script.extension}
                </Badge>
                <span className="text-[10px] text-muted-foreground shrink-0">
                  {formatSize(script.size_bytes)}
                </span>
                <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity shrink-0">
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 w-6 p-0"
                    onClick={() => handleView(script.filename)}
                    title="查看"
                  >
                    <Eye className="h-3 w-3" />
                  </Button>
                  {confirmDelete === script.filename ? (
                    <div className="flex items-center gap-1">
                      <Button
                        variant="destructive"
                        size="sm"
                        className="h-6 text-[10px] px-1.5"
                        onClick={() => handleDelete(script.filename)}
                      >
                        确认
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 text-[10px] px-1.5"
                        onClick={() => setConfirmDelete(null)}
                      >
                        取消
                      </Button>
                    </div>
                  ) : (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 w-6 p-0 text-muted-foreground hover:text-danger-fg"
                      onClick={() => setConfirmDelete(script.filename)}
                      title="删除"
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>

      {/* Script content viewer */}
      <Dialog open={!!viewContent} onOpenChange={(v) => !v && setViewContent(null)}>
        <DialogContent className="max-w-2xl max-h-[70vh] flex flex-col">
          <DialogHeader>
            <DialogTitle className="text-sm">{viewContent?.filename}</DialogTitle>
          </DialogHeader>
          <pre className="flex-1 overflow-auto bg-foreground text-foreground text-xs p-4 rounded-md font-mono whitespace-pre-wrap">
            {viewContent?.content}
          </pre>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
