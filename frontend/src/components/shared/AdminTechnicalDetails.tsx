"use client";

import React, { useState, type ReactNode } from "react";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { cn } from "@/lib/utils";

export type AdminTechnicalDetailsProps = {
  children: ReactNode | (() => ReactNode);
  className?: string;
  title?: string;
  authorized?: boolean;
};

export function AdminTechnicalDetails({ authorized, ...props }: AdminTechnicalDetailsProps) {
  return useCanViewTechnicalDetails(authorized) ? <TechnicalDisclosure {...props} /> : null;
}

function TechnicalDisclosure({ children, className, title = "技术详情" }: Omit<AdminTechnicalDetailsProps, "authorized">) {
  const [open, setOpen] = useState(false);
  return (
    <details className={cn("text-sm text-muted-foreground", className)}
      onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer">{title}</summary>
      {open && <div className="mt-2">{typeof children === "function" ? children() : children}</div>}
    </details>
  );
}
