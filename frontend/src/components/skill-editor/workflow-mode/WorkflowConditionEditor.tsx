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
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="info">条件节点</Badge>
        <Badge variant="outline">{condition.conditionType}</Badge>
        <div className="ml-auto flex items-center gap-1">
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
              <DropdownMenuItem onSelect={onSwapConditionBranches}>交换 YES / NO</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => onCopyBranchToOther("yes")}>YES 复制到 NO</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => onCopyBranchToOther("no")}>NO 复制到 YES</DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => onRequestClearBranch("yes")}>清空 YES 分支</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => onRequestClearBranch("no")}>清空 NO 分支</DropdownMenuItem>
              {condition.yesSteps[0] ? (
                <DropdownMenuItem onSelect={() => onSelectCanvasNode(condition.yesSteps[0]?.nodeId ?? null)}>跳到 YES 头部</DropdownMenuItem>
              ) : null}
              {condition.noSteps[0] ? (
                <DropdownMenuItem onSelect={() => onSelectCanvasNode(condition.noSteps[0]?.nodeId ?? null)}>跳到 NO 头部</DropdownMenuItem>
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
          <p className="text-xs text-muted-foreground">
            成功时进入 YES 分支，失败时进入 NO 分支。
          </p>
        )}
      </div>

      {conditionIssues.length > 0 ? (
        <div className="rounded-xl border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
          {conditionIssues.map((message) => (
            <p key={message}>{message}</p>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" className="h-7 text-xs" onClick={() => onAddBranchStep("yes")}>
          <Plus className="h-3 w-3" />
          YES 加一步
        </Button>
        <Button type="button" variant="outline" size="sm" className="h-7 text-xs" onClick={() => onAddBranchStep("no")}>
          <Plus className="h-3 w-3" />
          NO 加一步
        </Button>
      </div>
    </div>
  );
}

export default WorkflowConditionEditor;
