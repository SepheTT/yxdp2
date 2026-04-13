"use client";

import { useCallback, useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { ArrowLeft, FileText, RotateCcw } from "lucide-react";

interface SkillRunBarProps {
  skillName: string;
  clinicalIntent?: string | null;
  runtimeMode?: string | null;
  onOpenRunHistory: () => void;
  onNewChat: () => void;
}

export function SkillRunBar({
  skillName,
  clinicalIntent,
  runtimeMode,
  onOpenRunHistory,
  onNewChat,
}: SkillRunBarProps) {
  const router = useRouter();
  const [confirmOpen, setConfirmOpen] = useState(false);

  const handleNewChat = useCallback(() => {
    setConfirmOpen(false);
    onNewChat();
  }, [onNewChat]);

  return (
    <>
      <div className="flex items-center gap-3 border-b border-border-faint bg-white px-4 py-2.5">
        {/* Back button */}
        <Button
          variant="ghost"
          size="sm"
          className="h-8 w-8 p-0 shrink-0"
          onClick={() => router.back()}
        >
          <ArrowLeft className="h-4 w-4" />
        </Button>

        {/* Skill info */}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h1 className="text-caption font-semibold truncate">{skillName}</h1>
            {runtimeMode === "workflow" && (
              <Badge variant="info" className="text-[10px] shrink-0">Workflow</Badge>
            )}
            {runtimeMode === "deep_agent" && (
              <Badge variant="secondary" className="text-[10px] shrink-0">Deep Agent</Badge>
            )}
          </div>
          {clinicalIntent && (
            <p className="text-badge text-muted-foreground truncate mt-0.5">{clinicalIntent}</p>
          )}
        </div>

        {/* Actions */}
        <div className="flex items-center gap-1 shrink-0">
          <Button variant="ghost" size="sm" className="h-8 text-badge" onClick={onOpenRunHistory}>
            <FileText className="h-3.5 w-3.5 mr-1" />
            执行记录
          </Button>
          <Button variant="ghost" size="sm" className="h-8 text-badge" onClick={() => setConfirmOpen(true)}>
            <RotateCcw className="h-3.5 w-3.5 mr-1" />
            重新开始
          </Button>
        </div>
      </div>

      {/* Confirm dialog for "重新开始" */}
      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确定要开始新对话？</AlertDialogTitle>
            <AlertDialogDescription>
              当前对话记录不会丢失，可在执行记录中查看历史。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={handleNewChat}>确定</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
