"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  getSkillRunsMaintenanceStatus,
  type SkillRunsMaintenanceStatus,
} from "@/lib/api";

function retryWindowLabel(retryAfterSeconds: number): string {
  if (!Number.isFinite(retryAfterSeconds) || retryAfterSeconds <= 0) {
    return "稍后";
  }
  const minutes = Math.max(1, Math.ceil(retryAfterSeconds / 60));
  return `约 ${minutes} 分钟后`;
}

export function useSkillRunsMaintenanceStatus(): SkillRunsMaintenanceStatus | null {
  const [status, setStatus] = useState<SkillRunsMaintenanceStatus | null>(null);

  useEffect(() => {
    let cancelled = false;
    void getSkillRunsMaintenanceStatus()
      .then((value) => {
        if (!cancelled) {
          setStatus(value);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setStatus(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return status;
}

export function SkillRunsMaintenanceNotice({
  status,
}: {
  status: SkillRunsMaintenanceStatus | null;
}): JSX.Element | null {
  if (!status || status.create_accept) {
    return null;
  }

  return (
    <Alert>
      <AlertDescription className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <div className="font-medium text-foreground">{status.message}</div>
          <div className="text-sm text-muted-foreground">
            新建运行暂时关闭，预计 {retryWindowLabel(status.retry_after_seconds)} 可恢复。已有结果查看不受影响。
          </div>
        </div>
        <Button variant="outline" size="sm" asChild>
          <Link href={status.status_page_path}>查看维护说明</Link>
        </Button>
      </AlertDescription>
    </Alert>
  );
}
