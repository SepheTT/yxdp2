"use client";

import { ArrowDown, ArrowLeftRight, ArrowUp, Boxes, Copy, Eraser, Plus, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

type WorkflowConditionEditorProps = {
  condition: WorkflowConditionDraft;
  steps: WorkflowStepDraft[];
  conditionIssues: string[];
  onSelectCanvasNode: (nodeId: string | null) => void;
  onOpenFullDetail: (nodeId: string) => void;
  onUpdateCondition: (patch: Partial<WorkflowConditionDraft>) => void;
  onAddBranchStep: (branch: "yes" | "no") => void;
  onFocusCatalogForTarget: (target: "yes" | "no") => void;
  onSwapConditionBranches: () => void;
  onCopyBranchToOther: (branch: "yes" | "no") => void;
  onRequestClearBranch: (branch: "yes" | "no") => void;
  onRequestRemoveCondition: () => void;
};

export function WorkflowConditionEditor({
  condition,
  steps,
  conditionIssues,
  onSelectCanvasNode,
  onOpenFullDetail,
  onUpdateCondition,
  onAddBranchStep,
  onFocusCatalogForTarget,
  onSwapConditionBranches,
  onCopyBranchToOther,
  onRequestClearBranch,
  onRequestRemoveCondition,
}: WorkflowConditionEditorProps) {
  return (
    <div className="space-y-4 rounded-2xl border border-info/30 bg-info-bg/30 px-4 py-4">
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="info">条件节点</Badge>
          <Badge variant="outline">{condition.conditionType}</Badge>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onSelectCanvasNode(steps[steps.length - 1]?.nodeId ?? "start_1")}
            >
              <ArrowUp className="h-3.5 w-3.5" />
              上一节点
            </Button>
            {condition.yesSteps[0] ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onSelectCanvasNode(condition.yesSteps[0]?.nodeId ?? null)}
              >
                选中 YES 头部
              </Button>
            ) : null}
            {condition.noSteps[0] ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onSelectCanvasNode(condition.noSteps[0]?.nodeId ?? null)}
              >
                选中 NO 头部
              </Button>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenFullDetail(condition.nodeId)}
            >
              <ArrowDown className="h-3.5 w-3.5" />
              展开完整编辑
            </Button>
          </div>
        </div>
        <p className="text-sm text-muted-foreground">
          当前条件节点位于主流程末尾。这里可以直接改判断方式和匹配文本，再配合 YES / NO 的分支动作继续扩展。
        </p>
      </div>
      <div className="grid gap-4 lg:grid-cols-[0.9fr_1.1fr]">
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">判断方式</label>
          <Select
            value={condition.conditionType}
            onValueChange={(value) => onUpdateCondition({ conditionType: value as WorkflowConditionDraft["conditionType"] })}
          >
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="is_success">上一节点是否成功</SelectItem>
              <SelectItem value="contains">输出包含指定文本</SelectItem>
              <SelectItem value="not_contains">输出不包含指定文本</SelectItem>
            </SelectContent>
          </Select>
        </div>

        {condition.conditionType !== "is_success" ? (
          <div className="space-y-2">
            <label className="text-xs font-medium text-muted-foreground">匹配文本</label>
            <Input
              value={condition.conditionValue}
              onChange={(event) => onUpdateCondition({ conditionValue: event.target.value })}
              placeholder="例如：需要人工复核"
            />
          </div>
        ) : (
          <div className="rounded-2xl border border-border/70 bg-background/70 px-3 py-3 text-sm text-muted-foreground">
            会根据上一主流程节点的执行结果，在成功时进入 yes 分支，失败时进入 no 分支。
          </div>
        )}
      </div>

      {conditionIssues.length > 0 ? (
        <div className="rounded-2xl border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
          {conditionIssues.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => onAddBranchStep("yes")}>
          <Plus className="h-3.5 w-3.5" />
          YES 分支加一步
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("yes")}>
          <Boxes className="h-3.5 w-3.5" />
          去目录补 YES
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => onAddBranchStep("no")}>
          <Plus className="h-3.5 w-3.5" />
          NO 分支加一步
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => onFocusCatalogForTarget("no")}>
          <Boxes className="h-3.5 w-3.5" />
          去目录补 NO
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={onSwapConditionBranches}>
          <ArrowLeftRight className="h-3.5 w-3.5" />
          交换 YES / NO
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => onCopyBranchToOther("yes")}>
          <Copy className="h-3.5 w-3.5" />
          YES 复制到 NO
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => onCopyBranchToOther("no")}>
          <Copy className="h-3.5 w-3.5" />
          NO 复制到 YES
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => onRequestClearBranch("yes")}>
          <Eraser className="h-3.5 w-3.5" />
          清空 YES
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => onRequestClearBranch("no")}>
          <Eraser className="h-3.5 w-3.5" />
          清空 NO
        </Button>
        <Button type="button" variant="ghost" size="sm" className="text-danger-fg hover:text-danger-fg" onClick={onRequestRemoveCondition}>
          <X className="h-3.5 w-3.5" />
          删除条件
        </Button>
      </div>
    </div>
  );
}

export default WorkflowConditionEditor;
