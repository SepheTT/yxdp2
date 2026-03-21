"use client";

import { MessageSquare } from "lucide-react";

export default function ChatIndexPage() {
  return (
    <div className="flex flex-col items-center justify-center h-full gap-3 text-muted-foreground">
      <MessageSquare className="size-12 opacity-20" />
      <div className="text-base font-medium">选择一个对话或新建对话开始</div>
      <div className="text-sm max-w-[320px] text-center leading-relaxed text-muted-foreground/70">
        试试问我临床指南、知识文档等问题
      </div>
    </div>
  );
}
