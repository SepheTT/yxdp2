"use client";

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import type { WorkflowCatalogScope, WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import { WorkflowStructurePreview } from "./WorkflowStructurePreview";

type WorkflowSettingsDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workflowIntent: string;
  onWorkflowIntentChange: (value: string) => void;
  rawWorkflowPreview: string;
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  isEditMode: boolean;
  createScope: WorkflowCatalogScope;
  skillCode?: string | null;
  visibilityLabel: string;
  studioReturnHref: string;
};

export function WorkflowSettingsDialog({
  open,
  onOpenChange,
  workflowIntent,
  onWorkflowIntentChange,
  rawWorkflowPreview,
  steps,
  conditionDraft,
  isEditMode,
  createScope,
  skillCode,
  visibilityLabel,
  studioReturnHref,
}: WorkflowSettingsDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-hidden p-0 sm:max-w-4xl" data-testid="workflow-settings-dialog">
        <div className="flex max-h-[88vh] flex-col">
          <DialogHeader className="border-b border-border/80 px-6 py-5">
            <DialogTitle>Workflow 设置</DialogTitle>
            <DialogDescription>
              这里集中放用途说明、当前可见范围，以及底层 DSL 预览，避免常驻占用右侧编辑空间。
            </DialogDescription>
          </DialogHeader>

          <div className="grid min-h-0 flex-1 gap-6 overflow-y-auto px-6 py-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <div className="space-y-4">
              <div className="rounded-2xl border border-border/70 bg-muted/15 px-4 py-4">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">{isEditMode ? "编辑态" : "新建态"}</Badge>
                  <Badge variant="secondary">{isEditMode ? visibilityLabel : createScope === "system" ? "系统" : "个人"}</Badge>
                </div>
                <div className="mt-4 space-y-3 text-sm text-muted-foreground">
                  {isEditMode ? (
                    <>
                      <p>Skill Code：<code className="rounded bg-background px-1.5 py-0.5 text-[11px]">{skillCode || "-"}</code></p>
                      <p>返回入口：<code className="rounded bg-background px-1.5 py-0.5 text-[11px]">{studioReturnHref}</code></p>
                    </>
                  ) : (
                    <p>
                      当前保存后会进入{createScope === "system" ? "系统" : "个人"} workflow 目录，后续再回到完整编辑页继续维护版本。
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
                  placeholder="说明这个 workflow 负责串起哪些子 Skill、适合什么输入场景。"
                />
              </div>
            </div>

            <div className="space-y-4">
              <div className="space-y-3">
                <div>
                  <div className="text-sm font-medium text-foreground">结构预览</div>
                  <p className="text-xs text-muted-foreground">先看可读的流程走向，再对照 DSL，方便核对主流程与条件分支。</p>
                </div>
                <div className="rounded-2xl border border-border/70 bg-background/70 px-4 py-4">
                  <WorkflowStructurePreview steps={steps} condition={conditionDraft} />
                </div>
              </div>

              <div className="space-y-2">
                <div className="text-sm font-medium text-foreground">DSL 预览</div>
                <Textarea
                  className="min-h-[320px] font-mono text-xs"
                  value={rawWorkflowPreview}
                  readOnly
                />
              </div>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export default WorkflowSettingsDialog;
