"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

type Props = {
  label: string;
  active: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  menuClassName?: string;
  children: (close: () => void) => ReactNode;
};

/** The trigger and portalled panel share one hover region, including the gap. */
export function HoverNavigationMenu({ label, active, open, onOpenChange, menuClassName = "", children }: Props) {
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const openedByPointer = useRef(false);
  const panel = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const cancelClose = () => {
    if (closeTimer.current !== null) clearTimeout(closeTimer.current);
    closeTimer.current = null;
  };
  const close = () => { cancelClose(); onOpenChange(false); };
  const enter = (pointerType: string) => {
    if (pointerType === "touch") return;
    cancelClose();
    openedByPointer.current = true;
    onOpenChange(true);
  };
  const leave = () => {
    if (!openedByPointer.current || !open) return;
    cancelClose();
    closeTimer.current = setTimeout(() => { closeTimer.current = null; onOpenChange(false); }, 180);
  };
  useEffect(() => { if (!open) cancelClose(); }, [open]);
  useEffect(() => () => cancelClose(), []);

  return <DropdownMenu open={open} onOpenChange={onOpenChange} modal={false}>
    <DropdownMenuTrigger asChild><button ref={trigger} type="button" className="clinical-submenu-trigger" aria-label={label} aria-current={active ? "page" : undefined}
      onPointerEnter={event => enter(event.pointerType)} onPointerLeave={leave}
      onPointerDown={event => {
        if (event.pointerType === "touch") return;
        openedByPointer.current = true;
        // A click following hover must not immediately toggle the menu shut.
        if (open) event.preventDefault();
      }}
      onKeyDown={event => {
        openedByPointer.current = false;
        cancelClose();
        if (open && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
          event.preventDefault();
          const items = panel.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([data-disabled])');
          const item = event.key === "ArrowUp" ? items?.[items.length - 1] : items?.[0];
          item?.focus();
        }
      }}
    >{label}<ChevronDown size={14} /></button></DropdownMenuTrigger>
    <DropdownMenuContent ref={panel} align="center" side="bottom" sideOffset={8} collisionPadding={12} className={`clinical-hover-menu ${menuClassName}`} aria-label={label}
      onPointerEnter={event => enter(event.pointerType)} onPointerLeave={leave}
      onKeyDownCapture={() => { openedByPointer.current = false; cancelClose(); }}
      onInteractOutside={event => { if (trigger.current?.contains(event.detail.originalEvent.target as Node)) event.preventDefault(); }}
      onCloseAutoFocus={event => { if (openedByPointer.current) event.preventDefault(); }}
    >{children(close)}</DropdownMenuContent>
  </DropdownMenu>;
}
