"use client";

import Sidebar from "@/components/Sidebar";
import { ToastProvider } from "@/components/Toast";

export function ClientLayout({ children }: { children: React.ReactNode }) {
    return (
        <ToastProvider>
            <div className="app-shell">
                <Sidebar />
                <main className="main-content">{children}</main>
            </div>
        </ToastProvider>
    );
}
