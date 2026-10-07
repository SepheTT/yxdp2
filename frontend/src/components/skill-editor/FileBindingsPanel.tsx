"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  createFileBinding,
  bindExistingDoc,
  deleteFileBinding,
  listFileBindings,
} from "@/lib/api";
import type { FileBinding, KbSelectableDoc, LibraryFile } from "@/lib/api";
import { Loader2, Plus, Trash2 } from "lucide-react";
import FileBindingPicker from "./FileBindingPicker";

type FileBindingsPanelProps = {
  skillId: string;
  showToast: (type: "success" | "error", text: string) => void;
};

export default function FileBindingsPanel({
  skillId,
  showToast,
}: FileBindingsPanelProps) {
  const [bindings, setBindings] = useState<FileBinding[]>([]);
  const [loading, setLoading] = useState(true);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [confirmUnbindId, setConfirmUnbindId] = useState<string | null>(null);

  const loadBindings = useCallback(async () => {
    setLoading(true);
    try {
      const list = await listFileBindings(skillId);
      setBindings(list);
    } catch {
      showToast("error", "加载文件绑定失败");
    } finally {
      setLoading(false);
    }
  }, [skillId, showToast]);

  useEffect(() => {
    void loadBindings();
  }, [loadBindings]);

  async function handleBind(file: LibraryFile) {
    setPickerOpen(false);
    setActionLoading(file.file_id);
    try {
      await createFileBinding(skillId, { file_id: file.file_id });
      showToast("success", `已绑定: ${file.original_name}`);
      await loadBindings();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "绑定失败";
      if (msg.includes("NOT_READY")) {
        showToast("error", "文件尚未完成索引，无法绑定");
      } else if (msg.includes("already_bound")) {
        showToast("error", "该文件已绑定到此 Skill");
      } else {
        showToast("error", msg);
      }
    } finally {
      setActionLoading(null);
    }
  }

  async function handleBindKbDocument(document: KbSelectableDoc) {
    setPickerOpen(false);
    setActionLoading(document.doc_id);
    try {
      await bindExistingDoc(skillId, { doc_id: document.doc_id, enabled: true });
      showToast("success", `已绑定: ${document.doc_title}`);
      await loadBindings();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "绑定失败");
    } finally {
      setActionLoading(null);
    }
  }

  function requestUnbind(bindingId: string) {
    setConfirmUnbindId(bindingId);
  }

  async function confirmUnbind() {
    if (!confirmUnbindId) return;
    const binding = bindings.find((b) => b.binding_id === confirmUnbindId);
    setConfirmUnbindId(null);
    if (!binding) return;
    setActionLoading(binding.binding_id);
    try {
      await deleteFileBinding(skillId, binding.binding_id);
      showToast("success", `已解绑: ${binding.file_name || binding.doc_title || "文件"}`);
      await loadBindings();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "解绑失败");
    } finally {
      setActionLoading(null);
    }
  }

  const boundFileIds = new Set(
    bindings.map((b) => b.file_id).filter(Boolean) as string[]
  );
  const boundDocumentIds = new Set(bindings.map((binding) => binding.doc_id));

  return (
    <>
      <Card>
        <CardHeader className="py-3 flex flex-row items-center justify-between">
          <CardTitle className="text-sm">资料文件绑定{!loading ? ` · 已绑定 ${bindings.filter(b => b.enabled && (b.binding_role ?? 'reference') === 'reference').length} 份` : ''}</CardTitle>
          <Button
            size="sm"
            variant="outline"
            onClick={() => setPickerOpen(true)}
            className="h-7 text-xs gap-1"
          >
            <Plus className="h-3.5 w-3.5" />
            添加文件
          </Button>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div className="flex items-center justify-center py-8">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            </div>
          ) : bindings.length === 0 ? (
            <div className="text-center py-8 space-y-2">
              <p className="text-sm text-muted-foreground">
                尚未绑定任何资料文件
              </p>
              <p className="text-xs text-muted-foreground">
                点击"添加文件"从资料库中选择文件绑定到此 Skill
              </p>
            </div>
          ) : (
            <div className="space-y-1.5">
              {bindings.map((binding) => (
                <div
                  key={binding.binding_id}
                  className="flex items-center justify-between gap-2 px-3 py-2 rounded-md border border-border-faint bg-secondary group"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="text-sm truncate">
                      {binding.file_name || binding.doc_title || binding.doc_id.slice(0, 8)}
                    </span>
                    <div className="flex items-center gap-1 flex-shrink-0">
                      {binding.file_id ? (
                        <Badge
                          variant="outline"
                          className="text-[10px] px-1.5 py-0"
                        >
                          {binding.binding_scope === "global" ? "全局" : "专属"}
                        </Badge>
                      ) : (
                        <Badge
                          variant="secondary"
                          className="text-[10px] px-1.5 py-0"
                        >
                          旧版
                        </Badge>
                      )}
                    </div>
                  </div>
                  {confirmUnbindId === binding.binding_id ? (
                    <div className="flex items-center gap-1 flex-shrink-0">
                      <Button
                        size="sm"
                        variant="destructive"
                        className="h-6 px-2 text-[11px]"
                        onClick={() => void confirmUnbind()}
                      >
                        确认解绑
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-6 px-1.5 text-[11px]"
                        onClick={() => setConfirmUnbindId(null)}
                      >
                        取消
                      </Button>
                    </div>
                  ) : (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 w-7 p-0 opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground hover:text-danger-fg"
                      disabled={actionLoading === binding.binding_id}
                      onClick={() => requestUnbind(binding.binding_id)}
                      title="解绑"
                    >
                      {actionLoading === binding.binding_id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Trash2 className="h-3.5 w-3.5" />
                      )}
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <FileBindingPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        onSelect={handleBind}
        boundFileIds={boundFileIds}
        boundDocumentIds={boundDocumentIds}
        skillId={skillId}
        onSelectKbDocument={handleBindKbDocument}
      />
    </>
  );
}
