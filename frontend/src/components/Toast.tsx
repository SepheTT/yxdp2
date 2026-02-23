"use client";

import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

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

    const ICONS: Record<ToastType, string> = {
        success: "✓",
        error: "✕",
        info: "ℹ",
        warning: "⚠",
    };

    return (
        <ToastContext.Provider value={value}>
            {children}
            <div className="toast-container">
                {toasts.map((t) => (
                    <div key={t.id} className={`toast toast-${t.type}`}>
                        <span style={{ fontWeight: 600 }}>{ICONS[t.type]}</span>
                        <span>{t.message}</span>
                    </div>
                ))}
            </div>
        </ToastContext.Provider>
    );
}
