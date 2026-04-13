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
  description?: string;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  headerClassName?: string;
  contentClassName?: string;
};

export function PageSectionCard({
  title,
  description,
  action,
  children,
  className,
  headerClassName,
  contentClassName,
}: PageSectionCardProps) {
  return (
    <Card className={cn("gap-0 overflow-hidden", className)}>
      <CardHeader className={cn("border-b border-[rgba(226,232,240,0.5)]", headerClassName)}>
        <div className="space-y-1">
          <CardTitle>{title}</CardTitle>
          {description ? <CardDescription>{description}</CardDescription> : null}
        </div>
        {action ? <CardAction>{action}</CardAction> : null}
      </CardHeader>
      <CardContent className={cn("px-0", contentClassName)}>
        {children}
      </CardContent>
    </Card>
  );
}
