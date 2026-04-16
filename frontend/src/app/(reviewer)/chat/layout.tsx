"use client";

import { ChatSessionSidebarNav } from "@/components/chat/ChatSessionSidebarNav";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="relative flex h-full overflow-hidden bg-background">
      <ChatSessionSidebarNav />
      <div className="flex-1 overflow-hidden flex flex-col">
        {children}
      </div>
    </div>
  );
}
