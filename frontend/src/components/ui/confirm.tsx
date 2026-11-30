"use client";

import { useEffect, useState } from "react";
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

type PendingConfirm = { message: string; resolve: (ok: boolean) => void };

let queue: PendingConfirm[] = [];
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((listener) => listener());
}

/** In-app confirmation. Resolves true only when the user chooses 确定. */
export function confirm(message: string): Promise<boolean> {
  return new Promise((resolve) => {
    queue = [...queue, { message, resolve }];
    emit();
  });
}

function settle(item: PendingConfirm, ok: boolean) {
  if (queue[0] !== item) return;
  queue = queue.slice(1);
  item.resolve(ok);
  emit();
}

export function ConfirmHost() {
  const [, setTick] = useState(0);
  const current = queue[0] ?? null;

  useEffect(() => {
    const listener = () => setTick((value) => value + 1);
    listeners.add(listener);
    listener();
    return () => {
      listeners.delete(listener);
    };
  }, []);

  return (
    <AlertDialog
      open={Boolean(current)}
      onOpenChange={(open) => {
        if (!open && current) settle(current, false);
      }}
    >
      <AlertDialogContent centered>
        <AlertDialogHeader>
          <AlertDialogTitle>请确认</AlertDialogTitle>
          <AlertDialogDescription className="whitespace-pre-line">{current?.message}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>取消</AlertDialogCancel>
          <AlertDialogAction
            onClick={(event) => {
              event.preventDefault();
              if (current) settle(current, true);
            }}
          >
            确定
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
