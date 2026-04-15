"use client";

import { ArrowDown, ArrowUp, MoreHorizontal, Plus, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

function getConditionTypeLabel(conditionType: WorkflowConditionDraft["conditionType"]): string {
  if (conditionType === "is_success") return "按成功与否";
  if (conditionType === "contains") return "按文本包含";
  if (conditionType === "not_contains") return "按文本不包含";
  return conditionType;
}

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
    <div className="space-y-3 rounded-lg border border-info-border/60 bg-card px-3 py-3 shadow-sm">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline" className="h-5 rounded-md border-border-faint px-2 text-[10px] text-muted-foreground">
              条件
            </Badge>
            <Badge variant="info" className="h-5 rounded-md px-2 text-[10px]">
              {getConditionTypeLabel(condition.conditionType)}
            </Badge>
            {conditionIssues.length > 0 ? (
              <Badge variant="danger" className="h-5 rounded-md px-2 text-[10px]">
                待补齐 {conditionIssues.length}
              </Badge>
            ) : null}
          </div>
          <div className="text-sm font-semibold text-foreground">条件节点</div>
          <p className="text-xs leading-5 text-muted-foreground">
            根据上一节点结果决定进入是分支还是否分支。
          </p>
        </div>
        <div className="ml-auto flex items-center gap-1 rounded-lg border border-border-faint bg-secondary/70 p-0.5">
          <Button type="button" variant="ghost" size="icon" className="h-7 w-7" onClick={() => onSelectCanvasNode(steps[steps.length - 1]?.nodeId ?? "start_1")} title="上一节点">
            <ArrowUp className="h-3.5 w-3.5" />
          </Button>
          <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => onOpenFullDetail(condition.nodeId)}>
            <ArrowDown className="h-3.5 w-3.5" />
            完整编辑
          </Button>
          <Button type="button" variant="ghost" size="icon" className="h-7 w-7 text-danger-fg hover:text-danger-fg" onClick={onRequestRemoveCondition} title="删除条件">
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" className="h-7 w-7">
                <MoreHorizontal className="h-3.5 w-3.5" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={onSwapConditionBranches}>交换是 / 否分支</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => onCopyBranchToOther("yes")}>是分支复制到否分支</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => onCopyBranchToOther("no")}>否分支复制到是分支</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => onRequestClearBranch("yes")}>清空是分支</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => onRequestClearBranch("no")}>清空否分支</DropdownMenuItem>
              {condition.yesSteps[0] ? (
                <DropdownMenuItem onSelect={() => onSelectCanvasNode(condition.yesSteps[0]?.nodeId ?? null)}>跳到是分支开头</DropdownMenuItem>
              ) : null}
              {condition.noSteps[0] ? (
                <DropdownMenuItem onSelect={() => onSelectCanvasNode(condition.noSteps[0]?.nodeId ?? null)}>跳到否分支开头</DropdownMenuItem>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <div className="space-y-3">
        <div className="space-y-2">
          <label className="text-xs font-medium text-muted-foreground">判断方式</label>
          <Select
            value={condition.conditionType}
            onValueChange={(value) => onUpdateCondition({ conditionType: value as WorkflowConditionDraft["conditionType"] })}
          >
            <SelectTrigger className="h-9 text-sm">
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
              className="h-9 text-sm"
              value={condition.conditionValue}
              onChange={(event) => onUpdateCondition({ conditionValue: event.target.value })}
              placeholder="例如：需要人工复核"
            />
          </div>
        ) : (
          <p className="text-xs text-muted-foreground">
            成功时进入是分支，失败时进入否分支。
          </p>
        )}
      </div>

      {conditionIssues.length > 0 ? (
        <div className="rounded-lg border border-danger-border bg-danger-bg/80 px-3 py-2 text-xs text-danger-fg">
          {conditionIssues.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => onAddBranchStep("yes")}>
          <Plus className="h-3 w-3" />
          是分支加一步
        </Button>
        <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => onAddBranchStep("no")}>
          <Plus className="h-3 w-3" />
          否分支加一步
        </Button>
      </div>
    </div>
  );
}

export default WorkflowConditionEditor;
