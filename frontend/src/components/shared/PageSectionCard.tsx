import * as React from "react";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { cn } from "@/lib/utils";

type PageSectionCardProps = {
  title: string;
  headingLevel?: 1 | 2 | 3;
  hideHeader?: boolean;
  description?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  headerClassName?: string;
  contentClassName?: string;
};

export function PageSectionCard({
  title,
  headingLevel = 2,
  hideHeader = false,
  description,
  action,
  children,
  className,
  headerClassName,
  contentClassName,
}: PageSectionCardProps) {
  const Heading = `h${headingLevel}` as "h1" | "h2" | "h3";
  return (
    <Card className={cn("gap-0 overflow-hidden", className)}>
      {!hideHeader ? <CardHeader className={cn("border-b border-faint", headerClassName)}>
        <div className="space-y-1">
          <CardTitle><Heading>{title}</Heading></CardTitle>
          {description ? <CardDescription>{description}</CardDescription> : null}
        </div>
        {action ? <CardAction>{action}</CardAction> : null}
      </CardHeader> : null}
      <CardContent className={cn("px-0", contentClassName)}>
        {children}
      </CardContent>
    </Card>
  );
}
