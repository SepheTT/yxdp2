import React from "react";
import Link from "next/link";
import { cn } from "@/lib/utils";

export type PageHeaderProps = {
  title: string;
  description?: string;
  /** Ancestors only. The component appends the current title. */
  breadcrumbs?: readonly { label: string; href?: string }[];
  className?: string;
};

export function PageHeader({ title, description, breadcrumbs = [], className }: PageHeaderProps) {
  return (
    <header className={cn("space-y-2", className)}>
      {breadcrumbs.length > 0 && (
        <nav aria-label="面包屑" className="text-caption text-muted-foreground">
          <ol className="flex flex-wrap items-center gap-1.5">
            {breadcrumbs.map(({ label, href }, index) => (
              <li className="flex items-center gap-1.5" key={index}>
                {href ? <Link href={href} className="hover:text-foreground hover:underline">{label}</Link> : label}
                <span aria-hidden="true">/</span>
              </li>
            ))}
            <li aria-current="page" className="font-medium text-foreground">{title}</li>
          </ol>
        </nav>
      )}
      <h1 className="text-page-title">{title}</h1>
      {description && <p className="text-body text-muted-foreground">{description}</p>}
    </header>
  );
}
