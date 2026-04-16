"use client";

import type { EntryShellPolicy } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { EntryShellPolicyPanel } from "../EntryShellPolicyPanel";
import type { WorkflowCatalogScope, WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import { WorkflowStructurePreview } from "./WorkflowStructurePreview";

type WorkflowSettingsDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflowIntent: string;
  onWorkflowIntentChange: (value: string) => void;
  rawWorkflowPreview: string;
  rawWorkflowEditable?: boolean;
  rawWorkflowError?: string | null;
  onRawWorkflowPreviewChange?: (value: string) => void;
  onFormatRawWorkflow?: () => void;
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  isEditMode: boolean;
  createScope: WorkflowCatalogScope;
  skillCode?: string | null;
  visibilityLabel: string;
  studioReturnHref: string;
  entryShellPolicy: EntryShellPolicy;
  onEntryShellPolicyChange: (value: EntryShellPolicy) => void;
};

export function WorkflowSettingsDialog({
  open,
  onOpenChange,
  workflowIntent,
  onWorkflowIntentChange,
  rawWorkflowPreview,
  rawWorkflowEditable = false,
  rawWorkflowError = null,
  onRawWorkflowPreviewChange,
  onFormatRawWorkflow,
  steps,
  conditionDraft,
  isEditMode,
  createScope,
  skillCode,
  visibilityLabel,
  studioReturnHref,
  entryShellPolicy,
  onEntryShellPolicyChange,
}: WorkflowSettingsDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-hidden p-0 sm:max-w-4xl" data-testid="workflow-settings-dialog">
        <div className="flex max-h-[88vh] flex-col">
          <DialogHeader className="border-b border-border-faint px-6 py-5">
            <DialogTitle>流程设置</DialogTitle>
            <DialogDescription>
              这里集中放用途说明、当前可见范围，以及底层 DSL 预览，避免常驻占用右侧编辑空间。
            </DialogDescription>
          </DialogHeader>

          <div className="grid min-h-0 flex-1 gap-6 overflow-y-auto px-6 py-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <div className="space-y-4">
              <div className="rounded-lg border border-border-faint bg-secondary px-4 py-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">{isEditMode ? "编辑态" : "新建态"}</Badge>
                  <Badge variant="secondary">{isEditMode ? visibilityLabel : createScope === "system" ? "系统" : "个人"}</Badge>
                </div>
                <div className="mt-4 space-y-3 text-sm text-muted-foreground">
                  {isEditMode ? (
                    <>
                      <p>技能代码：<code className="rounded bg-background px-1.5 py-0.5 text-[11px]">{skillCode || "-"}</code></p>
                      <p>返回入口：<code className="rounded bg-background px-1.5 py-0.5 text-[11px]">{studioReturnHref}</code></p>
                    </>
                  ) : (
                    <p>
                      当前保存后会进入{createScope === "system" ? "系统" : "个人"}流程目录，后续再回到完整编辑页继续维护版本。
                    </p>
                  )}
                </div>
              </div>

              <div className="space-y-2">
                <Label htmlFor="workflow-intent-settings">用途说明</Label>
                <Textarea
                  id="workflow-intent-settings"
                  rows={6}
                  value={workflowIntent}
                  onChange={(event) => onWorkflowIntentChange(event.target.value)}
                  placeholder="说明这个流程负责串起哪些子技能、适合什么输入场景。"
                />
              </div>

              <div className="rounded-lg border border-border-faint bg-background px-4 py-4">
                <EntryShellPolicyPanel
                  value={entryShellPolicy}
                  skillScope="general"
                  runtimeMode="workflow"
                  onChange={onEntryShellPolicyChange}
                />
              </div>
            </div>

            <div className="space-y-4">
              <div className="space-y-3">
                <div>
                  <div className="text-sm font-medium text-foreground">结构预览</div>
                  <p className="text-xs text-muted-foreground">先看可读的流程走向，再对照 DSL，方便核对主流程与条件分支。</p>
                </div>
                <div className="rounded-lg border border-border-faint bg-background px-4 py-4">
                  <WorkflowStructurePreview steps={steps} condition={conditionDraft} />
                </div>
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <div className="text-sm font-medium text-foreground">
                      {rawWorkflowEditable ? "原始 DSL 编辑" : "DSL 预览"}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {rawWorkflowEditable
                        ? "当前版本超出了当前画布支持范围，改动会直接写回底层流程 DSL。"
                        : "这里显示当前画布对应的底层 DSL，便于核对结构。"}
                    </p>
                  </div>
                  {rawWorkflowEditable && onFormatRawWorkflow ? (
                    <Button type="button" size="sm" variant="outline" onClick={onFormatRawWorkflow}>
                      格式化 DSL
                    </Button>
                  ) : null}
                </div>
                <Textarea
                  className="min-h-[320px] font-mono text-xs"
                  value={rawWorkflowPreview}
                  readOnly={!rawWorkflowEditable}
                  onChange={(event) => onRawWorkflowPreviewChange?.(event.target.value)}
                />
                {rawWorkflowError ? (
                  <p className="text-xs text-danger-fg">{rawWorkflowError}</p>
                ) : rawWorkflowEditable ? (
                  <p className="text-xs text-muted-foreground">只要 JSON 合法且满足流程 DSL 基础结构，就可以继续保存和发布。</p>
                ) : null}
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export default WorkflowSettingsDialog;
