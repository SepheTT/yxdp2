"use client";

import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { CheckCircle2, XCircle, Info, AlertTriangle } from "lucide-react";

type ToastType = "success" | "error" | "info" | "warning";

type ToastItem = {
    id: number;
    message: string;
    type: ToastType;
};

type ToastContextValue = {
    success: (msg: string) => void;
    error: (msg: string) => void;
    info: (msg: string) => void;
    warning: (msg: string) => void;
};

const ToastContext = createContext<ToastContextValue>({
    success: () => { },
    error: () => { },
    info: () => { },
    warning: () => { },
});

export function useToast() {
    return useContext(ToastContext);
}

let _nextId = 0;

// Visual parity with ui/sonner.tsx only: same semantic tokens, same radius.
// The two toast systems stay separate implementations on purpose.
const BORDER_COLORS: Record<ToastType, string> = {
    success: "border-l-success",
    error: "border-l-danger",
    info: "border-l-info",
    warning: "border-l-warning",
};

const ICONS: Record<ToastType, React.ReactNode> = {
    success: <CheckCircle2 className="size-4 text-success-fg shrink-0" />,
    error: <XCircle className="size-4 text-danger-fg shrink-0" />,
    info: <Info className="size-4 text-info-fg shrink-0" />,
    warning: <AlertTriangle className="size-4 text-warning-fg shrink-0" />,
};

export function ToastProvider({ children }: { children: ReactNode }) {
    const [toasts, setToasts] = useState<ToastItem[]>([]);

    const add = useCallback((message: string, type: ToastType) => {
        const id = ++_nextId;
        setToasts((prev) => [...prev, { id, message, type }]);
        setTimeout(() => {
            setToasts((prev) => prev.filter((t) => t.id !== id));
        }, 3500);
    }, []);

    const value: ToastContextValue = {
        success: useCallback((msg: string) => add(msg, "success"), [add]),
        error: useCallback((msg: string) => add(msg, "error"), [add]),
        info: useCallback((msg: string) => add(msg, "info"), [add]),
        warning: useCallback((msg: string) => add(msg, "warning"), [add]),
    };

    return (
        <ToastContext.Provider value={value}>
            {children}
            <div className="fixed top-6 right-6 z-[9999] flex flex-col gap-2">
                {toasts.map((t) => (
                    <div
                        key={t.id}
                        className={`flex items-center gap-3 px-4 py-3 bg-popover border border-border border-l-[3px] ${BORDER_COLORS[t.type]} rounded-sm shadow-lg text-body animate-fade-in-up max-w-[400px]`}
                    >
                        {ICONS[t.type]}
                        <span>{t.message}</span>
                    </div>
                ))}
            </div>
        </ToastContext.Provider>
    );
}
